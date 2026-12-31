"""Readiness is independent of permission and of actual file/actuator state."""
import unittest,json,subprocess,time
import test_updater as t
from catalog import operator_readiness,project_readiness
from server import Controller,READINESS_JS

def fixtures(self):
    b0=t.release(t.B,"1.0.0",depends=[(t.A,"1.0.0")]);b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(b0);self.allowed.add(t.B);self.gh.cat["releases"] += [b0[0],b1[0]]
    self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]});self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
    return t.A+"@1.0.1",b1[0]["id"]

def test_current_precheck_then_covered_then_deselect(self):
    a,b=fixtures(self)
    models=operator_readiness(self.engine.entries,self.engine.installed,t.CORE,{})
    self.assertTrue(project_readiness(models[a],{})["ready"]);self.assertEqual(project_readiness(models[a],{})["impact"],1);self.assertFalse(project_readiness(models[b],{})["ready"])
    self.assertFalse(project_readiness(models[b],{t.A:"unapproved-release"})["ready"])
    selected={t.A:a,t.B:b}
    self.assertTrue(project_readiness(models[a],selected)["ready"]);self.assertEqual(project_readiness(models[a],selected)["impact"],0)
    self.assertTrue(project_readiness(models[b],selected)["ready"])
    self.assertEqual(project_readiness(models[b],selected)["covered"],1)
    self.assertFalse(project_readiness(models[b],{})["ready"])
    ctl=Controller(self.engine);p=ctl.render().decode()
    self.assertIn("Update available",p);self.assertIn("Requires "+t.A+" 1.0.1 · installed 1.0.0",p)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[a,b]})
    q=ctl.render().decode()
    self.assertIn("Covered by selection",q);self.assertIn("Requires "+t.A+" 1.0.1 · installed 1.0.0",q)
    self.assertEqual(ctl.preview["ids"],[a,b]);self.assertTrue(ctl.preview["dependency_warnings"])
    self.assertEqual(self.supervisor.calls.count("restart"),0)

def test_unhealthy_dependency_stays_orange_when_version_covered(self):
    a,b=fixtures(self)
    models=operator_readiness(self.engine.entries,self.engine.installed,t.CORE,{t.A:"NOT_READY"})
    selected={t.A:a,t.B:b}
    result=project_readiness(models[b],selected)
    self.assertEqual(result["covered"],1);self.assertFalse(result["ready"])
    self.assertTrue(any("NOT_READY" in row["text"] for row in models[b]["rows"]))
    self.assertFalse(project_readiness(models[a],selected)["ready"])

def test_good_card_goes_orange_when_selected_provider_wrong(self):
    a,b=fixtures(self)
    # B's target requirement is deliberately compatible with installed A, not selected A.
    self.engine.entries[b]["dependencies"]=[{"domain":t.A,"required_version":"1.0.0"}]
    models=operator_readiness(self.engine.entries,self.engine.installed,t.CORE,{})
    self.assertTrue(project_readiness(models[b],{})["ready"])
    self.assertFalse(project_readiness(models[b],{t.A:a})["ready"])

def test_sync_avoids_repeated_inventory_scan(self):
    self.engine.sync();ctl=Controller(self.engine);normal=self.engine.refresh_inventory;calls=[]
    def scan():
        calls.append(1);return normal()
    self.engine.refresh_inventory=scan
    ctl.post({"csrf":[ctl.csrf],"action":["sync"]})
    deadline=time.monotonic()+5
    while ctl.running and time.monotonic()<deadline:time.sleep(.01)
    self.assertFalse(ctl.running)
    self.assertEqual(len(calls),1)

for fn in (test_current_precheck_then_covered_then_deselect,test_unhealthy_dependency_stays_orange_when_version_covered,test_good_card_goes_orange_when_selected_provider_wrong,test_sync_avoids_repeated_inventory_scan):
    setattr(t.UpdaterTests,fn.__name__,fn)

class BrowserProjection(unittest.TestCase):
    def test_dynamic_coverage_never_changes_checkbox(self):
        program=r"""
const vm=require('node:vm');
const mk=(value,domain)=>({value,checked:false,dataset:{domain},listeners:[],addEventListener(e,fn){this.listeners.push(fn)}});
const a=mk('a@2','a'),wrong=mk('a@3','a'),b=mk('b@2','b');
function widget(rows){let title={},badges=rows.map(()=>({})),items=rows.map(()=>({})),classes=new Set(['card-review']);let label={classList:{remove(){},add(){}}};
const card={classList:{contains:x=>classes.has(x),remove:(...v)=>v.forEach(x=>classes.delete(x)),add:x=>classes.add(x)},querySelector:()=>label};
const w={dataset:{primary:'yes',model:JSON.stringify({rows})},closest:()=>card,querySelector:s=>{if(s==='.readiness-title')return title;let i=Number(s.match(/[0-9]+/)[0]);return s.includes('projection')?badges[i]:items[i];}};
return {w,title,badges,classes};}
let requirement={kind:'require',domain:'a',ok:false,cover:['a@2']};
let one=widget([requirement]);let two=widget([requirement,{kind:'static',domain:'a',ok:false,cover:[]}]);let three=widget([{...requirement,severity:'red'}]);let four=widget([{kind:'consumer',domain:'b',ok:false,cover:['b@2']}]);
const document={getElementById:()=>({dataset:{selected:'{}'}}),querySelectorAll:s=>s.startsWith('.update-readiness')?[one.w,two.w,three.w,four.w]:[a,wrong,b]};
vm.runInNewContext(SCRIPT,{document});
function check(x,m){if(!x)throw Error(m)}
function change(x,on){x.checked=on;x.listeners.forEach(fn=>fn())}
check(one.classes.has('card-review'),'initial dependency not orange');
check(three.classes.has('card-major'),'missing dependency not red');
check(four.classes.has('card-eligible'),'provider own readiness must remain green');
change(a,true);
check(one.classes.has('card-eligible')&&one.badges[0].textContent==='Covered by selection','matching choice not green');
check(two.classes.has('card-review'),'health warning must never become green');
check(three.classes.has('card-eligible'),'covered red dependency not green');
check(!b.checked,'auto selection is prohibited');
change(a,false);check(one.classes.has('card-review'),'deselect not orange');check(three.classes.has('card-major'),'deselect not red');
change(wrong,true);check(one.classes.has('card-review')&&one.badges[0].textContent==='Selected version does not match','wrong provider was accepted');
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(READINESS_JS))],check=True)

def test_red_missing_dependency_is_selectable_and_single_warning(self):
    self.pairs[1][0]["dependencies"]=[{"domain":t.B,"required_version":"1.0.1"}]
    self.engine.sync();ctl=Controller(self.engine)
    page=ctl.render().decode()
    self.assertIn('class="card release-card card-major" id="cc-'+t.A+'"',page)
    self.assertIn('data-batch-eligible="yes" data-domain="'+t.A+'"',page)
    self.assertNotIn('id="confirm-advisory"',page)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[t.A+"@1.0.1"]})
    page=ctl.render().decode()
    self.assertIn('class="review-row-red"',page)
    self.assertEqual(page.count('>Copy warnings</button>'),1)
    self.assertEqual(page.count('id="confirm-advisory"'),1)
    self.assertIn("Copy warnings",page)
    self.assertLess(page.index('id="confirm-advisory"'),page.index('Confirm exact plan</button>'))
    self.assertIn(t.A, page.split('id="confirm-advisory"',1)[1].split('</p>',1)[0])
    self.assertEqual(ctl.preview["ids"],[t.A+"@1.0.1"])

def test_review_uses_fresh_runtime_observation(self):
    a,b=fixtures(self)
    ctl=Controller(self.engine);ctl.render()
    normal=self.supervisor.runtime_probe
    def probe(e,cfg,not_before=None,review_not_ready=False):
        return "NOT_READY" if e["domain"]==t.A else normal(e,cfg,not_before,review_not_ready)
    self.supervisor.runtime_probe=probe
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[a,b]})
    page=ctl.render().decode()
    self.assertIn('class="review-row-orange"',page)
    self.assertEqual(page.count('id="confirm-advisory"'),1)
    self.assertIn("Current "+t.A+" runtime: NOT_READY",page)

t.UpdaterTests.test_red_missing_dependency_is_selectable_and_single_warning=test_red_missing_dependency_is_selectable_and_single_warning
t.UpdaterTests.test_review_uses_fresh_runtime_observation=test_review_uses_fresh_runtime_observation

def test_two_consumer_impacts_are_not_provider_readiness(self):
    a,b=fixtures(self)
    c="tofos_third";c0=t.release(c,"1.0.0",depends=[(t.A,"1.0.0")]);c1=t.release(c,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(c0);self.allowed.add(c);self.gh.cat["releases"] += [c0[0],c1[0]];self.gh.files.update({c0[0]["id"]:c0[1],c1[0]["id"]:c1[1]})
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
    ctl=Controller(self.engine);page=ctl.render().decode()
    self.assertIn('class="card release-card card-eligible" id="cc-'+t.A+'"',page)
    for d in (t.B,c):self.assertIn('class="card release-card card-review" id="cc-'+d+'"',page)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[a]})
    page=ctl.render().decode()
    for d in (t.B,c):self.assertIn(d,page.split('id="review-consumer-impact"',1)[1].split('</section>',1)[0])
    self.assertIn('class="review-row-green"',page.split('id="review-versions"',1)[1].split('</section>',1)[0])
    self.assertEqual(page.count('id="confirm-advisory"'),1)
    self.assertIn("Issue · review warnings",page)
    ctl.post({"csrf":[ctl.csrf],"action":["cancel"]})
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[a,b,c1[0]["id"]]})
    page=ctl.render().decode()
    self.assertNotIn('id="review-consumer-impact"',page)
    self.assertNotIn('id="confirm-advisory"',page)
    self.assertEqual(page.split('id="review-versions"',1)[1].split('</section>',1)[0].count('class="review-row-green"'),3)

t.UpdaterTests.test_two_consumer_impacts_are_not_provider_readiness=test_two_consumer_impacts_are_not_provider_readiness
