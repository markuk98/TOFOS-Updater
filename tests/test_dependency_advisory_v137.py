"""Explicit operator plans warn about unresolved declared dependencies."""
import test_updater as t
from server import Controller,review_batch_choices

def add(self,pair,installed=False):
    self.gh.cat["releases"].append(pair[0]);self.gh.files[pair[0]["id"]]=pair[1]
    self.allowed.add(pair[0]["domain"])
    if installed:self.install(pair)
def setup_consumer(self):
    b0=t.release(t.B,"1.0.0",depends=[(t.A,"1.0.0")]);add(self,b0,True)
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new()

def test_reverse_companion_latest_automatically_included(self):
    setup_consumer(self)
    b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.0")]);add(self,b1)
    b2=t.release(t.B,"1.0.2","1.0.0",depends=[(t.A,"1.0.1")]);add(self,b2)
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]])
    self.assertEqual(p["ids"],[self.pairs[1][0]["id"],b2[0]["id"]])
    self.assertNotIn("dependency_warnings",p)
    reviewed=review_batch_choices(self.engine.entries,self.engine.installed,t.CORE)
    self.assertEqual(reviewed["ids"],p["ids"])
    r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_declared_reverse_conflict_warn_and_explicit_apply(self):
    setup_consumer(self); self.engine.sync()
    ctl=Controller(self.engine);ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[self.pairs[1][0]["id"]]})
    p=ctl.preview;page=ctl.render().decode()
    self.assertEqual(p["ids"],[self.pairs[1][0]["id"]])
    self.assertIn("Dependency warning:",page);self.assertNotIn("You decide whether to continue",page);self.assertEqual(page.count('id="confirm-advisory"'),1)
    self.assertEqual(p["dependency_warnings"][0]["consumer"],t.B)
    self.assertEqual(p["dependency_warnings"][0]["provider"],t.A)
    self.assertEqual(p["dependency_warnings"][0]["observed"],"1.0.1")
    self.assertEqual(self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False,operator_selected=True)["phase"],"RESTART_PENDING")
    q=self.engine.pending_preview("restart")
    r=self.engine.pending_action(q["plan_hash"],"restart")
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertTrue(r["dependency_warnings"])
    self.assertIn("Complete with warnings",Controller(self.engine).render().decode())
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_warning_does_not_waive_config_check(self):
    setup_consumer(self);self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]])
    self.supervisor.checks=["FAIL","PASS"]
    r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
    self.assertNotIn("restart",self.supervisor.calls)

def test_warning_does_not_waive_file_identity(self):
    setup_consumer(self);self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]])
    self.gh.bad=True;r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"ABORTED",r);self.assert_old();self.assertNotIn("restart",self.supervisor.calls)

def test_warning_records_missing_dependency_without_installing_it(self):
    self.pairs[1][0]["dependencies"]=[{"domain":t.B,"required_version":"1.0.1"}]
    self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]])
    self.assertEqual(p["ids"],[self.pairs[1][0]["id"]])
    self.assertIsNone(p["dependency_warnings"][0]["observed"])
    r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertFalse((self.live/t.B).exists())

def test_warning_graph_change_after_selection_still_requires_repreview(self):
    setup_consumer(self);self.engine.sync();p=self.engine.preview([self.pairs[1][0]["id"]],auto_restart=False)
    r=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False)
    self.assertEqual(r["phase"],"RESTART_PENDING",r)
    q=self.engine.pending_preview("restart")
    self.gh.cat["releases"][-1]["dependencies"][0]["required_version"]="1.0.2"
    r=self.engine.pending_action(q["plan_hash"],"restart")
    self.assertEqual(r["phase"],"RESTART_PENDING")
    self.assertEqual(self.supervisor.calls.count("restart"),0)

for f in (test_reverse_companion_latest_automatically_included,test_declared_reverse_conflict_warn_and_explicit_apply,test_warning_does_not_waive_config_check,test_warning_does_not_waive_file_identity,test_warning_records_missing_dependency_without_installing_it,test_warning_graph_change_after_selection_still_requires_repreview):
    setattr(t.UpdaterTests,f.__name__,f)

def test_accepted_restart_runtime_unverified_is_warning(self):
    normal=self.supervisor.runtime_probe
    def probe(e,cfg,not_before=None,review_not_ready=False):
        if e["runtime_version"]=="1.0.1":return "NOT_LOADED"
        return normal(e,cfg,not_before)
    self.supervisor.runtime_probe=probe
    r=self.run_apply()
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(r["runtime_unverified"],{t.A:"NOT_LOADED"})
    self.assertEqual(r["activation_evidence"],"RESTART_ACCEPTED_FILES_VERIFIED_RUNTIME_UNCONFIRMED")
    self.assertEqual(self.supervisor.calls.count("restart"),1)
    self.assertIn("Files verified; runtime not fully verified",Controller(self.engine).render().decode())
    self.engine.sync();self.engine.preview([])

t.UpdaterTests.test_accepted_restart_runtime_unverified_is_warning=test_accepted_restart_runtime_unverified_is_warning

def test_operator_unlock_exact_files_with_uncertain_restart(self):
    self.supervisor.restarts=["AMBIGUOUS"]
    r=self.run_apply();self.assertEqual(r["phase"],"DEGRADED")
    ctl=Controller(self.engine);ctl.post({"csrf":[ctl.csrf],"action":["preview_recovery"]})
    p=ctl.preview;self.assertEqual(p["kind"],"keep_files_warning")
    self.assertIn("Keep files with warnings &amp; unlock",ctl.render().decode())
    r=self.engine.keep_files_warning(p["plan_hash"])
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(r["runtime_unverified"],{t.A:"VERSION_MISMATCH"})
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_operator_unlock_cannot_ignore_file_corruption(self):
    self.supervisor.restarts=["AMBIGUOUS"];self.run_apply()
    (self.live/t.A/"unexpected.py").write_text("x=1")
    with self.assertRaisesRegex(t.Rejected,"RECOVERY_NOT_VERIFIED"):self.engine.recovery_preview()
    self.assertEqual(self.engine.read()["phase"],"DEGRADED")
    self.assertEqual(self.supervisor.calls.count("restart"),1)

t.UpdaterTests.test_operator_unlock_exact_files_with_uncertain_restart=test_operator_unlock_exact_files_with_uncertain_restart
t.UpdaterTests.test_operator_unlock_cannot_ignore_file_corruption=test_operator_unlock_cannot_ignore_file_corruption

def test_operator_unlock_after_core_returns_from_timeout(self):
    self.supervisor.states=["UNKNOWN"]
    r=self.run_apply();self.assertEqual(r["phase"],"MANUAL_RECOVERY")
    self.supervisor.state="RUNNING"
    p=self.engine.recovery_preview();self.assertEqual(p["kind"],"keep_files_warning")
    r=self.engine.keep_files_warning(p["plan_hash"])
    self.assertEqual(r["phase"],"COMPLETED")
    self.assertEqual(self.supervisor.calls.count("restart"),1)
t.UpdaterTests.test_operator_unlock_after_core_returns_from_timeout=test_operator_unlock_after_core_returns_from_timeout
