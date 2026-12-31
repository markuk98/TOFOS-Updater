"""Exact user selection, warnings only after selection, status semantics."""
import test_updater as t
from server import Controller,operator_choices,dock_status
from catalog import operator_plan

def add_consumer(self):
    b0=t.release(t.B,"1.0.0",depends=[(t.A,"1.0.0")]);b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(b0);self.allowed.add(t.B);self.gh.cat["releases"] += [b0[0],b1[0]];self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
    return b1[0]["id"]

def test_exact_operator_ui_visible_preselection_warnings(self):
    bid=add_consumer(self);aid=self.pairs[1][0]["id"]
    ctl=Controller(self.engine);page=ctl.render().decode()
    self.assertNotIn("Dependency warning:",page);self.assertNotIn("runtime health/identity warning",page)
    self.assertNotIn('class="card release-card card-blocked"',page)
    self.assertIn('class="card release-card card-eligible" id="cc-'+t.A+'"',page)
    self.assertIn('class="card release-card card-review" id="cc-'+t.B+'"',page)
    self.assertIn("Requires ",page)
    self.assertIn("Update available",page)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[]})
    self.assertIsNone(ctl.preview)
    self.assertEqual(ctl.message,"No updates selected.")
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[aid]})
    self.assertEqual(ctl.preview["ids"],[aid])
    self.assertTrue(ctl.preview["dependency_warnings"])
    page=ctl.render().decode()
    self.assertIn("Dependency warning:",page);self.assertNotIn("Your decision whether to proceed",page);self.assertEqual(page.count('id="confirm-advisory"'),1)
    summary=page.split('id="review-versions"',1)[1].split('</section>',1)[0]
    self.assertIn('class="review-row-green"',summary)
    self.assertNotIn('class="review-row-orange"',summary)
    self.assertIn('id="review-consumer-impact"',page)
    self.assertIn(t.B,page.split('id="confirm-advisory"',1)[1].split('</p>',1)[0])
    self.assertNotIn(t.A,page.split('id="confirm-advisory"',1)[1].split('</p>',1)[0])
    self.assertIn("Confirm exact plan",page)
    ctl.post({"csrf":[ctl.csrf],"action":["cancel"]})
    self.assertNotIn("Dependency warning:",ctl.render().decode())
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[bid]})
    self.assertEqual(ctl.preview["ids"],[bid]);self.assertTrue(ctl.preview["dependency_warnings"])
    ctl.post({"csrf":[ctl.csrf],"action":["cancel"]})
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[aid,bid]})
    self.assertEqual(ctl.preview["ids"],[aid,bid])
    self.assertTrue(ctl.preview["dependency_warnings"],"Covered current installed warning remains visible")
    page=ctl.render().decode();self.assertNotIn('id="confirm-advisory"',page)
    self.assertIn("Covered by selection",page)
    self.assertEqual(self.supervisor.calls.count("restart"),0)

def test_exact_operator_confirms_only_selected_provider(self):
    bid=add_consumer(self);aid=self.pairs[1][0]["id"]
    p=self.engine.preview([aid],operator_selected=True,auto_restart=False)
    self.assertEqual(p["ids"],[aid])
    r=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False,operator_selected=True)
    self.assertEqual(r["phase"],"RESTART_PENDING",r);self.assertTrue(r["dependency_warnings"])
    q=self.engine.pending_preview("restart");r=self.engine.pending_action(q["plan_hash"],"restart")
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(self.supervisor.actual[t.B],"1.0.0")
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_operator_no_runtime_identity_can_warn_install_restart(self):
    self.supervisor.actual[t.A]="9.9.9"
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],operator_selected=True,auto_restart=True)
    self.assertIn(t.A,p["runtime_warnings"])
    r=self.engine.apply(p["plan_hash"],p["ids"],operator_selected=True)
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertEqual(self.supervisor.calls.count("restart"),1)
    self.assert_new()

def test_operator_ambiguous_ack_normal_core_no_lock(self):
    self.supervisor.restarts=["AMBIGUOUS"]
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],operator_selected=True)
    r=self.engine.apply(p["plan_hash"],p["ids"],operator_selected=True)
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertTrue(r["runtime_unverified"])
    self.assertEqual(r["activation_evidence"],"OPERATOR_ACCEPTED_FILES_RESTART_UNCONFIRMED")
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_operator_real_failure_is_red_and_does_not_restart(self):
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],operator_selected=True)
    self.gh.bad=True
    r=self.engine.apply(p["plan_hash"],p["ids"],operator_selected=True)
    self.assertEqual(r["phase"],"ABORTED",r);self.assert_old()
    self.assertEqual(dock_status("Completed",None,False,None,r,False,None,"")[0],"error")

def test_operator_green_orange_dock(self):
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],operator_selected=True)
    p["kind"]="apply"
    self.assertEqual(dock_status("",None,False,p,None,False,None,"")[0:2],("success","Good to go"))
    p["runtime_warnings"]={t.A:"NOT_READY"}
    self.assertEqual(dock_status("",None,False,p,None,False,None,"")[0],"waiting")

for f in (test_exact_operator_ui_visible_preselection_warnings,test_exact_operator_confirms_only_selected_provider,test_operator_no_runtime_identity_can_warn_install_restart,test_operator_ambiguous_ack_normal_core_no_lock,test_operator_real_failure_is_red_and_does_not_restart,test_operator_green_orange_dock):
    setattr(t.UpdaterTests,f.__name__,f)

def test_operator_actual_config_failure_rolls_back(self):
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],operator_selected=True)
    self.supervisor.checks=["FAIL","PASS"]
    r=self.engine.apply(p["plan_hash"],p["ids"],operator_selected=True)
    self.assertEqual(r["phase"],"ROLLED_BACK",r)
    self.assert_old();self.assertNotIn("restart",self.supervisor.calls)

def test_operator_health_warning_for_dependency_even_if_selected_update_covers(self):
    bid=add_consumer(self);aid=self.pairs[1][0]["id"]
    normal=self.supervisor.runtime_probe
    def probe(e,cfg,not_before=None,review_not_ready=False):
        result=normal(e,cfg,not_before)
        return "NOT_READY" if e["domain"]==t.A and e["runtime_version"]=="1.0.0" and result=="LOADED_VERSION_VERIFIED" else result
    self.supervisor.runtime_probe=probe
    p=self.engine.preview([aid,bid],operator_selected=True)
    self.assertEqual(p["ids"],[aid,bid]);self.assertIn(t.A,p["runtime_warnings"])
    self.assertTrue(any(w["provider"]==t.A and w.get("selected_provider")=="1.0.1" for w in p["dependency_warnings"]))
    r=self.engine.apply(p["plan_hash"],p["ids"],operator_selected=True)
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertEqual(self.supervisor.calls.count("restart"),1)

t.UpdaterTests.test_operator_actual_config_failure_rolls_back=test_operator_actual_config_failure_rolls_back
t.UpdaterTests.test_operator_health_warning_for_dependency_even_if_selected_update_covers=test_operator_health_warning_for_dependency_even_if_selected_update_covers
