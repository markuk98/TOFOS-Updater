"""Individual first install, never batch, exact original and protected rollback."""
import test_updater as t
from catalog import *
from server import Controller
def setup(self,entries=()):
    target=self.gh.cat["releases"][1]
    target.update(status="staging",ha_compatibility={"verified_versions":[]},manual_acceptance_required=True,manual_activation_required=True,automatic_update_all_eligible=False)
    target["first_install"]={"core":t.CORE,"post_install":"Verify runtime before creating config entry","require_no_config_entry":True}
    registry=self.config/".storage"/"core.config_entries";registry.parent.mkdir()
    registry.write_bytes(canonical({"data":{"entries":list(entries)}}))
    self.engine.sync();return target,registry
def test_individual_first_install(self):
    target,registry=setup(self)
    self.assertEqual(self.engine.preview()["ids"],[])
    with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_EXPLICIT_RESTART_REQUIRED"):self.engine.preview([target["id"]])
    ctl=Controller(self.engine);page=ctl.render().decode()
    self.assertIn("Approved for individual first installation",page)
    self.assertIn(">Preview update</button>",page)
    self.assertNotIn(">Preview Update All</button>",page)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[target["id"]]})
    self.assertIn("First installation requires setup after restart.",ctl.render().decode())
    p=ctl.preview
    self.assertEqual(self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False,operator_selected=True)["phase"],"RESTART_PENDING")
    self.assertNotIn("restart",self.supervisor.calls)
    p=self.engine.pending_preview("restart")
    self.assertEqual(self.engine.pending_action(p["plan_hash"],"restart")["phase"],"COMPLETED")
    self.assert_new();self.assertEqual(self.supervisor.calls.count("restart"),1)
    registry.write_bytes(canonical({"data":{"entries":[{"domain":t.A,"data":{"secret":"not exposed"}}]}}))
    with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_CONFIG_ENTRY_EXISTS"):self.engine.rollback_preview()
    self.assert_new()
    registry.write_bytes(canonical({"data":{"entries":[]}}))
    p=self.engine.rollback_preview()
    self.assertEqual(self.engine.rollback(p["plan_hash"])["phase"],"ROLLED_BACK")
    self.assert_old()
def test_first_install_refuses_config_entry_and_missing_registry(self):
    target,registry=setup(self,[{"domain":t.A}])
    with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_CONFIG_ENTRY_EXISTS"):self.engine.preview([target["id"]],auto_restart=False)
    registry.unlink()
    with self.assertRaisesRegex(Rejected,"CONFIG_ENTRY_REGISTRY_UNAVAILABLE"):self.engine.preview([target["id"]],auto_restart=False)
    self.assert_old();self.assertNotIn("restart",self.supervisor.calls)
def test_first_install_never_dependency_or_batch(self):
    target,registry=setup(self)
    b0=t.release(t.B,"1.0.0");b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(b0);self.gh.cat["releases"] += [b0[0],b1[0]];self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
    self.allowed.add(t.B);self.engine=self.new();self.engine.sync()
    for selection in ([b1[0]["id"]],None):
        with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_SINGLE_ONLY"):self.engine.preview(selection,auto_restart=False)
    p=self.engine.preview([target["id"],b1[0]["id"]],auto_restart=False)
    self.assertEqual(set(p["ids"]),{target["id"],b1[0]["id"]})
    self.assert_old();self.assertNotIn("restart",self.supervisor.calls)
def test_first_install_refuses_revocation_and_config_entry_before_restart(self):
    target,registry=setup(self)
    p=self.engine.preview([target["id"]],auto_restart=False)
    self.assertEqual(self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False)["phase"],"RESTART_PENDING")
    p=self.engine.pending_preview("restart")
    registry.write_bytes(canonical({"data":{"entries":[{"domain":t.A}]}}))
    self.assertEqual(self.engine.pending_action(p["plan_hash"],"restart")["phase"],"MANUAL_RECOVERY")
    self.assertNotIn("restart",self.supervisor.calls)
def test_first_install_requires_exact_core_and_cannot_be_approved_flag(self):
    target,registry=setup(self)
    target["first_install"]["core"]="2026.12.1";self.engine.sync()
    with self.assertRaisesRegex(Rejected,"SELECTION_NOT_ELIGIBLE"):self.engine.preview([target["id"]],auto_restart=False)
    target["status"]="approved"
    with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_INVALID"):self.engine.sync()
for fn in (test_individual_first_install,test_first_install_refuses_config_entry_and_missing_registry,test_first_install_never_dependency_or_batch,test_first_install_refuses_revocation_and_config_entry_before_restart,test_first_install_requires_exact_core_and_cannot_be_approved_flag):setattr(t.UpdaterTests,fn.__name__,fn)
