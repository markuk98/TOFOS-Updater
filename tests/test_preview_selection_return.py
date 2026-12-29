"""V1.25 actual ingress, browser-local selection and refusal viewport regression."""
import base64,hashlib,json,subprocess,threading,time,urllib.request,urllib.parse,unittest
from html.parser import HTMLParser
import test_updater as t
from server import Controller,Server,SELECTION_JS,SELECTION_HASH,SCROLL_JS,BATCH_JS

class Marker(HTMLParser):
    def __init__(self,text):
        super().__init__();self.marker={};self.feed(text)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if a.get("id")=="selection-context":self.marker=a

class SelectionHTTP(unittest.TestCase):
    def setUp(self):
        self.fixture=t.UpdaterTests();self.fixture.setUp()
        # Real selected batch, two targets, one local-drift baseline.
        a=self.fixture
        b0=t.release(t.B,"1.0.0");b1=t.release(t.B,"1.0.1","1.0.0")
        a.install(b0);a.allowed.add(t.B);a.gh.cat["releases"] += [b0[0],b1[0]]
        a.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
        (a.live/t.A/"local.py").write_text("x=1")
        a.supervisor=t.FakeSupervisor(a.live);a.engine=a.new();a.engine.sync()
        self.ctl=Controller(a.engine);self.srv=Server(("127.0.0.1",0),self.ctl,allowed_peers=("127.0.0.1",))
        self.worker=threading.Thread(target=self.srv.serve_forever,daemon=True);self.worker.start()
        self.url="http://127.0.0.1:"+str(self.srv.server_address[1])+"/"
        self.ids=[t.A+"@1.0.1",t.B+"@1.0.1"]
    def tearDown(self):
        self.srv.shutdown();self.srv.server_close();self.worker.join();self.fixture.tearDown()
    def get(self):
        response=urllib.request.urlopen(self.url)
        self.assertIn("'sha256-"+SELECTION_HASH+"'",response.headers["Content-Security-Policy"])
        return response.read().decode()
    def post(self,**kwargs):
        request=urllib.request.Request(self.url,data=urllib.parse.urlencode({"csrf":self.ctl.csrf,**kwargs},doseq=True).encode())
        return urllib.request.urlopen(request,timeout=10).read().decode()
    def token(self,page):
        return Marker(page).marker["data-identity"]
    def test_refused_preview_inline_same_identity_then_cancel_and_no_install(self):
        page=self.get();identity=self.token(page);self.assertRegex(identity,r"^[a-f0-9]{64}$")
        self.fixture.supervisor.runtime_probe_observation=lambda *args:("NOT_READY",{"state":"STARTING","version":"1.0.0"})
        refused=self.post(action="preview_selected",selected=self.ids)
        self.assertEqual(self.token(refused),identity)
        self.assertEqual(Marker(refused).marker["data-result"],"refused")
        inline=refused.split('id="preview-selection-refused"',1)[1].split('id="batch-selection"',1)[0]
        self.assertIn("Selection not previewed",inline);self.assertIn("ORIGINAL_RUNTIME_NOT_VERIFIED",inline);self.assertIn("Copy error",inline)
        self.assertIn("No update was applied",inline);self.assertIn('role="alert"',inline)
        self.assertIsNone(self.ctl.preview)
        self.fixture.supervisor.runtime_probe_observation=lambda *args:("LOADED_VERSION_VERIFIED",{})
        reviewed=self.post(action="preview_selected",selected=self.ids)
        self.assertEqual(Marker(reviewed).marker["data-result"],"review")
        self.assertEqual(self.token(reviewed),identity)
        self.assertEqual(set(self.ctl.preview["ids"]),set(self.ids))
        cancelled=self.post(action="cancel")
        self.assertEqual(self.token(cancelled),identity)
        self.assertEqual(Marker(cancelled).marker["data-result"],"cancelled")
        self.assertIn("Preview cancelled",cancelled);self.assertIsNone(self.ctl.preview)
        self.assertNotIn("restart",self.fixture.supervisor.calls)
        self.assertIsNone(self.fixture.engine.public_journal())
    def test_changed_local_inventory_and_sync_invalidate_identity(self):
        identity=self.token(self.get())
        (self.fixture.live/t.A/"local.py").write_text("x=2")
        changed=self.get();self.assertNotEqual(identity,self.token(changed))
        self.fixture.supervisor.runtime_probe_observation=lambda *args:("NOT_READY",{"state":"STARTING","version":"1.0.0"})
        refused=self.post(action="preview_selected",selected=self.ids)
        self.assertNotEqual(identity,self.token(refused))
        changed_id=self.token(refused)
        self.post(action="sync")
        deadline=time.monotonic()+5
        while self.ctl.running and time.monotonic()<deadline:time.sleep(.01)
        self.assertNotEqual(changed_id,self.token(self.get()))
        self.assertEqual(Marker(self.get()).marker["data-result"],"")
    def test_catalogued_group_exact_preview_and_stale_or_missing_target_refused(self):
        group="compatible-test"
        for e in self.fixture.gh.cat["releases"]:
            if e["id"] in self.ids:e["install_group"]=group
        self.fixture.engine.sync()
        page=self.get();identity=self.token(page)
        group_markup=page.split('class="panel group-preview"',1)[1].split('</form>',1)[0]
        self.assertIn("Select all compatible updates",group_markup)
        self.assertIn("Review compatible group",group_markup)
        self.assertIn("Manual restart required",group_markup)
        for target in self.ids:self.assertIn(target,group_markup)
        partial=self.post(action="preview_group",install_group=group,group_identity=identity,selected=self.ids[:1])
        self.assertIn("GROUP_SELECTION_CHANGED",partial);self.assertIsNone(self.ctl.preview)
        self.fixture.supervisor.runtime_probe_observation=lambda *args:("LOADED_VERSION_VERIFIED",{})
        full=self.post(action="preview_group",install_group=group,group_identity=identity,selected=self.ids)
        self.assertEqual(set(self.ctl.preview["ids"]),set(self.ids));self.assertFalse(self.ctl.preview["auto_restart"])
        self.assertIn("Review apply plan",full);self.assertIsNone(self.fixture.engine.public_journal())
        self.post(action="cancel")
        (self.fixture.live/t.A/"local.py").write_text("x=2")
        stale=self.post(action="preview_group",install_group=group,group_identity=identity,selected=self.ids)
        self.assertIn("GROUP_SELECTION_CHANGED",stale);self.assertIsNone(self.ctl.preview)
        self.assertNotIn("restart",self.fixture.supervisor.calls)
    def test_group_no_hidden_closure_or_partial_blocked_group(self):
        from server import compatible_catalogue_groups
        group="compatible-test"
        for e in self.fixture.gh.cat["releases"]:
            if e["id"] in self.ids:e["install_group"]=group
        self.fixture.engine.sync()
        e=self.fixture.engine;self.assertEqual(set(compatible_catalogue_groups(e.entries,e.installed,e.core)[group]),set(self.ids))
        e.entries[self.ids[1]]["status"]="staging"
        self.assertNotIn(group,compatible_catalogue_groups(e.entries,e.installed,e.core))
        e.entries[self.ids[1]]["status"]="approved"
        # A third target outside the group is mandatory. Never add it silently.
        c0=t.release("tofos_third","1.0.0");c1=t.release("tofos_third","1.0.1","1.0.0")
        self.fixture.install(c0);self.fixture.allowed.add("tofos_third")
        self.fixture.gh.cat["releases"].extend([c0[0],c1[0]])
        self.fixture.gh.files.update({c0[0]["id"]:c0[1],c1[0]["id"]:c1[1]})
        for entry in self.fixture.gh.cat["releases"]:
            if entry["id"]==self.ids[0]:entry["dependencies"]=[{"domain":"tofos_third","required_version":"1.0.1"}]
        e.allowed.add("tofos_third");e.sync()
        self.assertNotIn(group,compatible_catalogue_groups(e.entries,e.installed,e.core))
    def test_core_version_change_fails_closed_until_sync(self):
        first=self.token(self.get())
        self.assertRegex(first,r"^[a-f0-9]{64}$")
        self.fixture.supervisor.core_version=lambda:"2026.12.3"
        self.assertEqual(self.token(self.get()),"")
    def test_management_and_catalogue_changes_invalidate_identity(self):
        first=self.token(self.get());v=self.fixture.engine.view()
        self.post(action="manage",managed=[t.A],catalogue_digest=v["catalogue"]["digest"],selection_digest=v["selection_digest"])
        second=self.token(self.get());self.assertNotEqual(first,second)
        self.fixture.gh.ref="f"*40
        self.fixture.engine.sync()
        self.assertNotEqual(second,self.token(self.get()))

class BrowserReturn(unittest.TestCase):
    def test_node_exact_selection_restore_only_and_manual_count(self):
        program=r"""
const vm=require('node:vm');let store={};
const identity='a'.repeat(64),other='b'.repeat(64);
const key='tofos-updater-selection:/app';
const mk=(value,checked=false,eligible=false,disabled=false)=>({value,checked,disabled,dataset:{batchEligible:eligible?'yes':'no'},addEventListener(){}});
function page(result,id,boxes,master=null){
 let listeners={},info={textContent:''},feedback={textContent:''};
 const marker={dataset:{identity:id,result}};
 const document={getElementById:x=>x==='selection-context'?marker:x==='batch-selection-count'?info:x==='select-all-eligible'?master:x==='selection-return-status'?feedback:null,
 querySelectorAll:()=>boxes,addEventListener(k,f){listeners[k]=f}};
 const context={document,location:{pathname:'/app'},sessionStorage:{getItem:k=>store[k]??null,setItem:(k,v)=>store[k]=v,removeItem:k=>delete store[k]}};
 vm.runInNewContext(SELECT,context);vm.runInNewContext(BATCH,context);
 return {info,feedback,submit(action,formId='batch-selection'){listeners.submit({target:{id:formId},submitter:{name:'action',value:action}})}};
}
function check(ok,msg){if(!ok)throw Error(msg)}
let a=mk('a',true,true),b=mk('b',true),c=mk('c',false,true),p=page('',identity,[a,b,c]);
p.submit('preview_selected');check(JSON.parse(store[key]).ids.join(',')==='a,b','explicit selection not captured');
a=mk('a',false,true);b=mk('b',false);c=mk('c',false,true);p=page('refused',identity,[a,b,c]);check(a.checked&&b.checked&&!c.checked&&!store[key],'refused selection not restored once');
check(p.info.textContent==='2 selected · 2 eligible for automatic selection','manual count missing');check(p.feedback.textContent.includes('Restored 2'),'feedback missing');
// Successful preview retains state even with zero rendered checkboxes, then cancel returns.
p.submit('preview_selected');p=page('review',identity,[]);check(!!store[key],'review discarded selection');p.submit('cancel','');
a=mk('a');b=mk('b');c=mk('c');p=page('cancelled',identity,[a,b,c]);check(a.checked&&b.checked&&!c.checked&&!store[key],'cancel restore failed');check(p.info.textContent==='2 selected · 0 eligible for automatic selection','manual-only count missing');
// Current rendered IDs and disabled inputs only; even if marker compromised, never select a missing/disabled target.
p.submit('preview_selected');a=mk('a',false,false,true);c=mk('c');p=page('refused',identity,[a,c]);check(!a.checked&&!c.checked,'disabled/stale target restored');
// Changed identity, refresh or confirmation discard consent; nothing is submitted.
a=mk('a',true);p=page('',identity,[a]);p.submit('preview_selected');a=mk('a');p=page('refused',other,[a]);check(!a.checked&&!store[key],'changed identity restored stale selection');check(p.feedback.textContent.includes('not restored'),'stale selection feedback missing');
a=mk('a',true);p=page('',identity,[a]);p.submit('preview_selected');p.submit('sync','');check(!store[key],'sync did not clear');
p.submit('preview_selected');p=page('review',identity,[]);p.submit('confirm','');check(!store[key],'confirm did not clear');
"""
        subprocess.run(["node","-e",program.replace("SELECT",json.dumps(SELECTION_JS)).replace("BATCH",json.dumps(BATCH_JS))],check=True)
        self.assertEqual(SELECTION_HASH,base64.b64encode(hashlib.sha256(SELECTION_JS.encode()).digest()).decode())
        self.assertNotIn("requestSubmit",SELECTION_JS)
    def test_node_refusal_restores_origin_and_focuses_inline_error(self):
        program=r"""
const vm=require('node:vm');let store=JSON.stringify({y:1100,open:[],reviewOrigin:{y:1100,anchor:{id:'batch-controls',top:100}}});
let focused=0;
const window={scrollY:7000,innerHeight:600,scrollTo(x,y){this.scrollY=y},addEventListener(){}},
 batch={id:'batch-controls',getBoundingClientRect(){return {top:1200-window.scrollY}}},
 error={id:'preview-selection-refused',focus(o){if(!o.preventScroll)throw Error('focus scroll');focused++},getBoundingClientRect(){return {top:1350-window.scrollY}}};
const document={querySelectorAll:()=>[],querySelector:()=>null,getElementById(id){return id===batch.id?batch:id===error.id?error:null},addEventListener(){}};
vm.runInNewContext(SCRIPT,{document,window,location:{pathname:'/app'},sessionStorage:{getItem(){return store},setItem(k,v){store=v}},requestAnimationFrame:f=>f()});
if(window.scrollY!==1100||focused!==1)throw Error('did not restore origin and focus inline refusal');
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(SCROLL_JS))],check=True)
