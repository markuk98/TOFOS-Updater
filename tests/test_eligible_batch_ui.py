"""Synthetic V1.22 UI and planner tests; no Home Assistant service or network."""
import base64,hashlib,json,subprocess,unittest
from html.parser import HTMLParser
import test_pending_dependency_review as f
from catalog import review_batch_choices
from server import Controller,BATCH_JS,BATCH_HASH,CSS

class Page(HTMLParser):
    def __init__(self,text):
        super().__init__();self.cards=[];self.inputs=[];self.feed(text)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="div" and "release-card" in a.get("class","").split():self.cards.append((a.get("id"),a["class"]))
        if tag=="input":self.inputs.append(a)

class EligibleUITests(unittest.TestCase):
    setUp=f.PendingDependencyTests.setUp
    tearDown=f.PendingDependencyTests.tearDown
    install=f.PendingDependencyTests.install
    new=f.PendingDependencyTests.new

    def add(self,pair,install=False):
        self.github.add(pair);self.allowed.add(pair[0]["domain"])
        if install:self.install(pair)

    def view(self):
        self.engine=self.new();self.engine.sync()
        ctl=Controller(self.engine)
        return ctl,ctl.render().decode()

    def check_ids(self,text):
        return {a["value"] for a in Page(text).inputs if a.get("name")=="selected"
                and a.get("type")=="checkbox" and a.get("data-batch-eligible")=="yes"}

    def test_order_latest_blocked_earlier_eligible_and_neutral(self):
        newest=f.release(f.A,"1.0.2","1.0.0");newest[0]["status"]="staging";self.add(newest)
        blocked=f.release(f.B,"1.0.1","1.0.0");blocked[0]["status"]="staging";self.add(blocked)
        c=f.release(f.C,"1.0.0");self.add(c,True)
        c1=f.release(f.C,"1.0.1","1.0.0");self.add(c1)
        d="tofos_up_to_date";self.add(f.release(d,"1.0.0"),True)
        ctl,page=self.view();cards=Page(page).cards
        by=dict(cards)
        self.assertIn("card-eligible",by["cc-"+f.A])
        self.assertIn("card-eligible",by["cc-"+f.C])
        self.assertIn("card-blocked",by["cc-"+f.B])
        self.assertIn("card-current",by["cc-"+d])
        self.assertLess(page.index('id="cc-'+f.C+'"'),page.index('id="cc-'+f.B+'"'))
        self.assertIn("Earlier compatible release available below",page)
        self.assertIn("Newer release available · Blocked",page)
        self.assertIn("This release is not approved",page)
        self.assertIn("Up to date (files verified)",page)
        self.assertEqual(self.check_ids(page),{self.a1[0]["id"],c1[0]["id"]})
        master=[a for a in Page(page).inputs if a.get("id")=="select-all-eligible"][0]
        self.assertNotIn("name",master)
        ctl.post({"csrf":[ctl.csrf],"action":["preview_all"]})
        self.assertEqual(set(ctl.preview["ids"]),self.check_ids(page))
        self.assertFalse(ctl.preview["auto_restart"])
        self.assertEqual(self.sup.restarts,0)
        self.assertEqual(self.sup.actual[f.A],"1.0.0")
        self.assertIn("Confirm exact plan",ctl.render().decode())

    def test_group_dependency_closure_and_reverse(self):
        # B consumes installed A, blocks A-only update; new B requires new A.
        self.b0[0]["dependencies"]=[{"domain":f.A,"required_version":"1.0.0"}]
        self.a1[0]["dependencies"]=[]
        b1=f.release(f.B,"1.0.1","1.0.0",[(f.A,"1.0.1")]);self.add(b1)
        ctl,page=self.view()
        choices=review_batch_choices(ctl.engine.entries,ctl.engine.installed,ctl.engine.core)
        self.assertEqual(choices["ids"],[self.a1[0]["id"],b1[0]["id"]])
        self.assertIsNone(choices["individual"][self.a1[0]["id"]]["reason"])
        self.assertEqual(choices["individual"][self.a1[0]["id"]]["ids"],choices["ids"])
        self.assertIn("Preview also includes",page)
        self.assertEqual(self.check_ids(page),set(choices["ids"]))
        ctl.post({"csrf":[ctl.csrf],"action":["preview_all"]})
        self.assertEqual(ctl.preview["ids"],choices["ids"])
        self.assertEqual(self.sup.restarts,0)

    def test_local_drift_and_manual_excluded_not_hidden(self):
        (self.live/f.B/"local.py").write_text("x=1")
        c=f.release(f.C,"1.0.0");self.add(c,True)
        c1=f.release(f.C,"1.0.1","1.0.0");self.add(c1)
        ctl,page=self.view()
        self.assertEqual(self.check_ids(page),{c1[0]["id"]})
        self.assertIn('value="'+self.a1[0]["id"]+'" data-batch-eligible="no"',page)
        self.assertIn("local file differences require explicit review",page)
        self.assertIn("Manual restart required",page)
        ctl.post({"csrf":[ctl.csrf],"action":["preview_all"]})
        self.assertEqual(ctl.preview["ids"],[c1[0]["id"]])
        self.assertEqual(self.sup.restarts,0)

    def test_newest_eligible_version_selected(self):
        a2=f.release(f.A,"1.0.2","1.0.0");self.add(a2)
        ctl,page=self.view()
        self.assertEqual(self.check_ids(page),{a2[0]["id"]})
        self.assertIn('id="select-all-eligible"',page)
        self.assertIn("An older release remains available",page)
        self.assertIn('value="'+self.a1[0]["id"]+'" data-batch-eligible="no"',page)
        self.assertIn('value="'+a2[0]["id"]+'" data-batch-eligible="yes"',page)

    def test_incompatible_reverse_not_auto_selected(self):
        self.b0[0]["dependencies"]=[{"domain":f.A,"required_version":"1.0.0"}]
        c=f.release(f.C,"1.0.0");self.add(c,True)
        c1=f.release(f.C,"1.0.1","1.0.0");self.add(c1)
        ctl,page=self.view()
        self.assertEqual(self.check_ids(page),{c1[0]["id"]})
        self.assertIn("An installed consumer does not accept this update",page)
        self.assertIn("card-review",dict(Page(page).cards)["cc-"+f.A])
        self.assertLess(page.index('id="cc-'+f.C+'"'),page.index('id="cc-'+f.A+'"'))
        ctl.post({"csrf":[ctl.csrf],"action":["preview_all"]})
        self.assertEqual(ctl.preview["ids"],[c1[0]["id"]])
        self.assertEqual(self.sup.restarts,0)

    def test_manual_first_and_dependency_group_never_auto(self):
        self.b0[0]["dependencies"]=[]
        b1=f.release(f.B,"1.0.1","1.0.0")
        b1[0].update(status="staging",ha_compatibility={"verified_versions":[]},
                     manual_activation_required=True,manual_acceptance_required=True,
                     automatic_update_all_eligible=False,
                     first_install={"core":f.CORE,"post_install":"Review first install","require_no_config_entry":True})
        self.add(b1)
        self.a1[0]["dependencies"]=[{"domain":f.B,"required_version":"1.0.1"}]
        ctl,page=self.view()
        choices=review_batch_choices(ctl.engine.entries,ctl.engine.installed,ctl.engine.core)
        self.assertEqual(choices["ids"],[])
        self.assertEqual(self.check_ids(page),set())
        self.assertIn("explicitly",page)
        self.assertNotIn('id="select-all-eligible"',page)

class BatchScriptTests(unittest.TestCase):
    def test_toggle_only_eligible_no_form_submit(self):
        program="""
const vm=require('node:vm');
function box(yes,checked=false){return {checked,dataset:{batchEligible:yes?'yes':'no'},listeners:{},addEventListener(k,f){this.listeners[k]=f}};}
const a=box(true),b=box(true),manual=box(false,true),master=box(false),info={textContent:''};
const document={getElementById:id=>id==='select-all-eligible'?master:info,querySelectorAll:()=>[a,b,manual]};
vm.runInNewContext(SCRIPT,{document});
if(master.checked||master.indeterminate||!manual.checked)throw Error('initial state changed');
master.checked=true;master.listeners.change();
if(!a.checked||!b.checked||manual.checked||!master.checked)throw Error('selected unsafe manual or omitted eligible');
b.checked=false;b.listeners.change();
if(master.checked||!master.indeterminate)throw Error('mixed state not reflected');
master.checked=true;master.listeners.change();
master.checked=false;master.listeners.change();
if(a.checked||b.checked||master.checked||master.indeterminate)throw Error('deselect failed');
manual.checked=true;manual.listeners.change();
if(!manual.checked||master.checked)throw Error('explicit manual selection unavailable');
if(!info.textContent.includes('1 selected'))throw Error('selection count missing');
"""
        subprocess.run(["node","-e",program.replace("SCRIPT",json.dumps(BATCH_JS))],check=True)
        self.assertEqual(BATCH_HASH,base64.b64encode(hashlib.sha256(BATCH_JS.encode()).digest()).decode())
        self.assertNotIn("submit",BATCH_JS)
        self.assertIn("@media(prefers-color-scheme:light)",CSS)
        self.assertIn("@media(max-width:900px)",CSS)
