"""V1.24 browser-facing UI checks. No live HA or GitHub."""
import base64,hashlib,json,subprocess,unittest,threading,urllib.request,urllib.parse,time
from html.parser import HTMLParser
from catalog import Rejected
from server import Controller,Server,COPY_JS,COPY_HASH,CSS,review_copy_text,copy_error_html,transaction_copy_text
import test_updater as t
A=t.A
import test_pending_dependency_review as f
import test_eligible_batch_ui as u

class CopyFields(HTMLParser):
    def __init__(self,page):
        super().__init__();self.values=[];self.buttons=[];self.inside=False;self.field=[];self.inputs=[];self.feed(page)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="textarea" and a.get("class")=="copy-error-text":
            self.inside=True;self.field=[];assert "readonly" in a
        if tag=="button" and "copy-error-button" in a.get("class","").split():self.buttons.append(a)
        if tag=="input":self.inputs.append(a)
    def handle_data(self,data):
        if self.inside:self.field.append(data)
    def handle_endtag(self,tag):
        if tag=="textarea" and self.inside:
            self.inside=False;self.values.append("".join(self.field))

class CopyContract(unittest.TestCase):
    def test_exact_escaped_text_no_unreviewed_exception_or_journal(self):
        explanation='Safety block: tofos_demo observed <script>alert(1)</script> & "value".'
        exc=Rejected("ORIGINAL_RUNTIME_NOT_VERIFIED:tofos_demo",explanation)
        expected=explanation+"\nTechnical reason: ORIGINAL_RUNTIME_NOT_VERIFIED:tofos_demo"
        page=copy_error_html(review_copy_text(exc))
        fields=CopyFields(page)
        self.assertEqual(fields.values,[expected]);self.assertNotIn("<script>",page)
        self.assertEqual(fields.buttons[0]["type"],"button");self.assertNotIn("name",fields.buttons[0])
        self.assertIn("aria-live",page);self.assertIn("min-height:44px",CSS)
        self.assertIsNone(review_copy_text(Rejected("raw-token-secret")))
        self.assertIsNone(review_copy_text(Rejected("UNREVIEWED","Safety block: raw-token-secret")))
        self.assertEqual(copy_error_html("x"*16385),"")
        self.assertIsNone(transaction_copy_text({"phase":"DEGRADED","detail":"raw journal secret"}))
        journal={"phase":"DEGRADED","detail":"Core running; one or more versions, restart outcome or files not verified; review","updated":"2026-12-29T12:30:00Z","events":[{"detail":"raw journal secret"}],"versions":[{"domain":"tofos_demo","from":"1.0.0","to":"1.0.1"}],"id":"sensitive-id"}
        out=transaction_copy_text(journal)
        self.assertIn("Transaction status: DEGRADED",out);self.assertIn("tofos_demo: 1.0.0 → 1.0.1",out)
        self.assertNotIn("secret",out);self.assertNotIn("sensitive-id",out)
        pending={"phase":"RESTART_PENDING","detail":"Dependency review required; cancel or resolve before restarting; raw journal secret\nTechnical reason: PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED:tofos_demo"}
        self.assertIn("PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED:tofos_demo",transaction_copy_text(pending));self.assertNotIn("raw journal secret",transaction_copy_text(pending))
        pending["phase"]="COMPLETED";self.assertIsNone(transaction_copy_text(pending))
    def test_node_copy_exact_success_and_truthful_fallback(self):
        program=r"""
const vm=require('node:vm');
const value='Actual state: SOURCE_MISSING\nExpected: RUNNING\nTechnical reason: ORIGINAL_RUNTIME_NOT_VERIFIED';
async function run(mode){
  let copied=[],selected=0,focused=0,range=[],prevented=0;
  const text={hidden:true,value,focus(o){if(!o.preventScroll)throw Error('scroll');focused++},select(){selected++},setSelectionRange(a,b){range=[a,b]}};
  const feedback={textContent:''},button={listener:null,addEventListener(k,f){this.listener=f}};
  const box={querySelector:s=>s==='.copy-error-button'?button:s==='.copy-error-text'?text:feedback};
  const navigator=mode==='absent'?{}:{clipboard:{async writeText(x){if(mode==='denied')throw Error('permission');copied.push(x)}}};
  vm.runInNewContext(SCRIPT,{document:{querySelectorAll:()=>[box]},navigator});
  for(let i=0;i<2;i++)await button.listener({preventDefault(){prevented++}});
  if(prevented!==2)throw Error('default action not prevented');
  if(mode==='success'){
    if(copied.length!==2||copied.some(x=>x!==value)||!text.hidden||feedback.textContent!=='Copied error.'||selected!==0)throw Error('incorrect clipboard');
  }else{
    if(copied.length||text.hidden||selected!==2||focused!==2||range[1]!==value.length||!feedback.textContent.includes('Clipboard not available')||feedback.textContent.includes('Copied error.'))throw Error('dishonest fallback');
  }
}
(async()=>{for(const x of ['success','denied','absent'])await run(x)})().catch(e=>{console.error(e);process.exit(1)});
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(COPY_JS))],check=True)
        self.assertEqual(COPY_HASH,base64.b64encode(hashlib.sha256(COPY_JS.encode()).digest()).decode())
        self.assertNotIn("submit",COPY_JS);self.assertNotIn("scrollTo",COPY_JS);self.assertNotIn("innerHTML",COPY_JS)
    def test_actual_http_csp_and_preview_copy(self):
        fixture=t.UpdaterTests();fixture.setUp();srv=None
        try:
            (fixture.live/A/"local.py").write_text("local=1")
            fixture.engine.sync();ctl=Controller(fixture.engine)
            fixture.supervisor.runtime_probe_observation=lambda *args:("NOT_READY",{"state":"STARTING","version":"1.0.0","checked_at":"2026-12-29T12:30:00Z","secret":"SHOULD_NOT_COPY"})
            srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",))
            worker=threading.Thread(target=srv.serve_forever,daemon=True);worker.start()
            url="http://127.0.0.1:"+str(srv.server_address[1])+"/"
            self.assertEqual(CopyFields(urllib.request.urlopen(url).read().decode()).values,[])
            req=urllib.request.Request(url,data=urllib.parse.urlencode({"csrf":ctl.csrf,"action":"preview_selected","selected":A+"@1.0.1"}).encode())
            response=urllib.request.urlopen(req);page=response.read().decode()
            self.assertIn("'sha256-"+COPY_HASH+"'",response.headers["Content-Security-Policy"])
            fields=CopyFields(page);self.assertGreaterEqual(len(fields.values),3)
            self.assertTrue(all(x==ctl.message==ctl.copy_error for x in fields.values))
            self.assertIn("Observed version: 1.0.0; observed health: STARTING",fields.values[0])
            self.assertNotIn("SHOULD_NOT_COPY",fields.values[0])
            self.assertNotIn("restart",fixture.supervisor.calls)
        finally:
            if srv:srv.shutdown();srv.server_close();worker.join()
            fixture.tearDown()

class ChecklistContract(unittest.TestCase):
    def test_real_blocked_and_ordinary_cards(self):
        fixture=u.EligibleUITests();fixture.setUp()
        try:
            blocked=f.release(f.B,"1.0.1","1.0.0")
            blocked[0].update(status="staging",manual_acceptance_required=True,rollback_approved=False,ha_compatibility={"verified_versions":[]})
            fixture.add(blocked)
            _,page=fixture.view()
            ordinary=page.split('id="cc-'+f.A+'"',1)[1].split('id="cc-',1)[0]
            bad=page.split('id="cc-'+f.B+'"',1)[1].split('id="cc-',1)[0]
            self.assertNotIn('class="requirements-checklist"',ordinary)
            check=bad.split('class="requirements-checklist"',1)[1].split('</details>',1)[0]
            for value in ("NOT_APPROVED","MANUAL_GATE","NOT_ROLLBACK_APPROVED","HA_VERSION_NOT_VERIFIED","Not checked","Runtime health","Met","Failed","Needs action"):
                self.assertIn(value,check)
            self.assertNotIn("<input",check);self.assertNotIn("<button",check)
            self.assertNotIn("Runtime health</b> <small class=\"requirement-state\">Met",check)
        finally:fixture.tearDown()
    def test_local_review_and_dependency_reason(self):
        fixture=u.EligibleUITests();fixture.setUp()
        try:
            (fixture.live/f.B/"local.py").write_text("x=1")
            _,page=fixture.view()
            card=page.split('id="cc-'+f.A+'"',1)[1].split('id="cc-',1)[0]
            check=card.split('class="requirements-checklist"',1)[1].split('</details>',1)[0]
            self.assertIn(f.B,check);self.assertIn("Explicit review / restart",check);self.assertIn("Cached catalogue plan compatible; runtime not checked",check)
            self.assertNotIn("<input",check)
        finally:fixture.tearDown()

class TransactionLock(unittest.TestCase):
    def test_joint_degraded_lock_top_review_and_existing_confirmation(self):
        fixture=f.PendingDependencyTests();fixture.setUp()
        try:
            # Two selected updates and a third available update.
            b1=f.release(f.B,"1.0.1","1.0.0")
            fixture.a1[0]["dependencies"]=[{"domain":f.B,"required_version":"1.0.1"}]
            fixture.github.add(b1)
            c0=f.release(f.C,"1.0.0");c1=f.release(f.C,"1.0.1","1.0.0")
            fixture.install(c0);fixture.github.add(c0);fixture.github.add(c1);fixture.allowed.add(f.C)
            fixture.sup.activate();fixture.engine=fixture.new();fixture.engine.sync()
            normal=fixture.sup.runtime_probe
            def probe(e,cfg,not_before=None,review_not_ready=False):
                val=normal(e,cfg,not_before)
                if val=="LOADED_VERSION_VERIFIED" and e["domain"]==f.B and e["runtime_version"]=="1.0.1":
                    return "LOADED_VERSION_NOT_READY:SOURCE_MISSING" if review_not_ready else "NOT_READY"
                return val
            fixture.sup.runtime_probe=lambda e,cfg,not_before=None,review_not_ready=False:probe(e,cfg,not_before,False)
            p=fixture.engine.preview([fixture.a1[0]["id"],b1[0]["id"]],auto_restart=True)
            result=fixture.engine.apply(p["plan_hash"],p["ids"],auto_restart=True)
            self.assertEqual(result["phase"],"COMPLETED")
            self.assertTrue(result["runtime_unverified"])
            j=fixture.engine.read();j.pop("runtime_unverified",None);j.pop("activation_evidence",None)
            fixture.engine._write(j,"DEGRADED","Legacy updater journal awaiting functional review")
            fixture.sup.runtime_probe=probe
            ctl=Controller(fixture.engine);ctl.message="Completed";page=ctl.render().decode()
            top=page.split('class="selection-lock',1)[1].split('</div>',1)[0]
            self.assertIn("Update selection locked · DEGRADED",top)
            self.assertIn('value="preview_keep_degraded"',page.split('Component releases',1)[0])
            self.assertIn('id="job-status-dock" class="job-dock dock-waiting"',page);self.assertIn("Waiting for runtime evidence",page)
            inputs=CopyFields(page).inputs
            self.assertFalse(any(x.get("type")=="checkbox" and x.get("name") in {"selected","managed"} for x in inputs))
            ctl.post({"csrf":[ctl.csrf],"action":["preview_keep_degraded"]})
            self.assertEqual(ctl.preview["kind"],"keep")
            self.assertIn("SOURCE_MISSING",ctl.render().decode())
            ctl.post({"csrf":[ctl.csrf],"action":["confirm"],"confirmation":[ctl.preview_token]})
            deadline=time.monotonic()+5
            while ctl.running and time.monotonic()<deadline:time.sleep(.01)
            self.assertEqual(fixture.engine.public_journal()["phase"],"COMPLETED")
            self.assertEqual(fixture.sup.restarts,1)
            page=ctl.render().decode()
            self.assertNotIn('class="selection-lock',page)
            self.assertTrue(any(x.get("type")=="checkbox" and x.get("name")=="selected" for x in CopyFields(page).inputs))
        finally:fixture.tearDown()
    def test_pending_restart_and_manual_lock_no_force(self):
        fixture=f.PendingDependencyTests();fixture.setUp()
        try:
            j=fixture.stage();ctl=Controller(fixture.engine);page=ctl.render().decode()
            self.assertIn("Update selection locked · RESTART_PENDING",page)
            self.assertIn('value="preview_pending_restart_top"',page.split("Component releases",1)[0])
            fixture.engine._write(j,"MANUAL_RECOVERY","Pending runtime could not be established; inspect before any restart")
            page=ctl.render().decode()
            self.assertIn("Update selection locked · MANUAL_RECOVERY",page)
            self.assertNotIn('value="preview_pending_restart_top"',page)
            self.assertIn("Do not force another restart or update",page)
            self.assertEqual(fixture.sup.restarts,0)
        finally:fixture.tearDown()

class CancelScroll(unittest.TestCase):
    def test_mobile_origin_card_batch_fallback_and_other_actions(self):
        from server import SCROLL_JS,SCRIPT_HASH
        program=r"""
const vm=require('node:vm');
let store=null;
function page({y=0,cardY=1200,batchY=200,review=false,dialog=false,missingCard=false}={}) {
  const callbacks={},window={scrollY:y,scrollTo(_x,newY){this.scrollY=newY},addEventListener(k,fn){callbacks[k]=fn}};
  let make=(id,pos)=>({id,getBoundingClientRect(){return {top:pos-window.scrollY}}});
  const card=make('cc-tofos_demo',cardY),batch=make('batch-controls',batchY);
  const document={querySelectorAll:()=>[],querySelector:()=>null,
    getElementById:id=>id===card.id&&!missingCard?card:id===batch.id?batch:id==='exact-plan-review'&&review?{}:id==='restart-confirmation'&&dialog?{}:null,
    addEventListener(k,fn){callbacks[k]=fn}};
  vm.runInNewContext(SCRIPT,{window,document,location:{pathname:'/ingress'},sessionStorage:{getItem(){return store},setItem(_k,v){store=v}},requestAnimationFrame:fn=>fn()});
  return {window,submit(action,where='none',fallback=false){
    const button={name:'action',value:action};
    const form={querySelector:()=>button,closest:sel=>sel==='.card[id]'&&where==='card'?card:sel==='#batch-controls'&&where==='batch'?batch:null};
    callbacks.submit({target:form,submitter:fallback?null:button});
  },hide(){callbacks.pagehide()}};
}
function assert(v,msg){if(!v)throw Error(msg)}
// A selected card sat 100px below viewport before preview. Cancellation
// from a distant shared review preserves card position even after pagehide.
store=JSON.stringify({y:1100,open:[]});
let p=page();p.submit('preview_selected','card');p.hide();
assert(JSON.parse(store).reviewOrigin.anchor.top===100,'origin not captured');
p=page({review:true});p.window.scrollY=6400;p.submit('cancel');p.hide();
let saved=JSON.parse(store);assert(saved.y===1100&&saved.anchor.id==='cc-tofos_demo'&&!saved.reviewOrigin,'cancel origin overwritten on pagehide');
p=page({cardY:1050});assert(p.window.scrollY===950,'relative card restore failed');
// Batch form origin; Safari/dialog requestSubmit may not specify submitter.
store=JSON.stringify({y:180,open:[]});p=page();p.submit('preview_all','batch',true);p.hide();
p=page({dialog:true});p.window.scrollY=5600;p.submit('cancel','none',true);p.hide();
saved=JSON.parse(store);assert(saved.anchor.id==='batch-controls'&&saved.y===180,'batch origin lost');
p=page({batchY:160});assert(p.window.scrollY===140,'batch relative restore failed');
// No card or vanished card: numeric viewport, not removed review's bottom.
store=JSON.stringify({y:300,open:[]});p=page();p.submit('preview_rollback');p.hide();
p=page({review:true});p.window.scrollY=9500;p.submit('cancel');p.hide();
p=page();assert(p.window.scrollY===300,'numeric fallback lost');
// Confirmation retains ordinary scroll behavior, clears stale preview origin.
store=JSON.stringify({y:1100,open:[]});p=page();p.submit('preview_selected','card');p.hide();
p=page({review:true});p.window.scrollY=1800;p.submit('confirm','none');p.hide();
saved=JSON.parse(store);assert(saved.y===1800&&!saved.reviewOrigin,'confirmation unexpectedly restored cancellation origin');
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(SCROLL_JS))],check=True)
        self.assertEqual(SCRIPT_HASH,base64.b64encode(hashlib.sha256(SCROLL_JS.encode()).digest()).decode())
