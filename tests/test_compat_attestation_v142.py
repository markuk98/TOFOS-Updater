"""Compatibility attestation is advisory for explicit reviewed installs, never global sync failure."""
import unittest
import test_updater as t
from catalog import Rejected,validate_catalog,eligible,operator_choices,operator_readiness,project_readiness
from server import Controller

def test_empty_attestation_sync_review_apply(self):
    a=self.pairs[1][0]["id"]
    self.gh.cat["releases"][1]["ha_compatibility"]["verified_versions"]=[]
    b0=t.release(t.B,"1.0.0"); b1=t.release(t.B,"1.0.1","1.0.0")
    self.install(b0); self.allowed.add(t.B)
    self.gh.cat["releases"] += [b0[0],b1[0]]
    self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
    b=b1[0]["id"]
    ent=self.engine.entries
    self.assertEqual(eligible(ent[a],self.engine.installed[t.A],t.CORE),["HA_VERSION_NOT_VERIFIED"])
    self.assertIn(a,operator_choices(ent,self.engine.installed,t.CORE));self.assertIn(b,operator_choices(ent,self.engine.installed,t.CORE))
    self.assertNotIn(a,self.engine.preview()["ids"]);self.assertIn(b,self.engine.preview()["ids"])
    readiness=operator_readiness(ent,self.engine.installed,t.CORE,{})
    self.assertEqual(project_readiness(readiness[a],{})["severity"],"orange")
    self.assertEqual(project_readiness(readiness[b],{})["severity"],"green")
    self.assertEqual(project_readiness(readiness[a],{t.A:a,t.B:b})["severity"],"orange")
    ctl=Controller(self.engine)
    self.assertIn("has not been verified for this release",ctl.render().decode())
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[a,b]})
    self.assertEqual(set(ctl.preview["ids"]),{a,b})
    self.assertTrue(any(w.get("consumer")==t.A and w.get("provider")=="Home Assistant Core" for w in ctl.preview["dependency_warnings"]))
    page=ctl.render().decode()
    self.assertIn("confirm-advisory",page);self.assertIn("review-row-orange",page)
    p=ctl.preview
    r=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=p["auto_restart"],operator_selected=True)
    self.assertEqual(r["phase"],"RESTART_PENDING",r)
    self.assertEqual(self.supervisor.calls.count("restart"),0)
    pending=self.engine.pending_preview("restart")
    r=self.engine.pending_action(pending["plan_hash"],"restart")
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(self.supervisor.calls.count("restart"),1)
    self.assert_new()
    self.assertEqual(self.supervisor.actual[t.B],"1.0.1")

def test_invalid_attestation_still_rejected(self):
    for bad in ["2026.12.2",[None],["not-a-version"]]:
        self.gh.cat["releases"][1]["ha_compatibility"]["verified_versions"]=bad
        with self.assertRaises(Rejected):self.engine.sync()

def test_staging_remains_unselectable(self):
    e=self.gh.cat["releases"][1]
    e["status"]="staging";e["ha_compatibility"]["verified_versions"]=[]
    self.engine.sync()
    self.assertNotIn(e["id"],operator_choices(self.engine.entries,self.engine.installed,t.CORE))
    self.assertEqual(self.engine.download_only(e["id"])["status"],"VERIFIED_DOWNLOAD_ONLY")
for fn in (test_empty_attestation_sync_review_apply,test_invalid_attestation_still_rejected,test_staging_remains_unselectable):
    setattr(t.UpdaterTests,fn.__name__,fn)
if __name__ == "__main__":
    suite=unittest.TestSuite(t.UpdaterTests(fn.__name__) for fn in (test_empty_attestation_sync_review_apply,test_invalid_attestation_still_rejected,test_staging_remains_unselectable))
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
