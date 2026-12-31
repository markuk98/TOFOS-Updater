"""Functional health is advisory; identity and file integrity remain required."""
import unittest
import test_updater as t
from server import Controller

def not_ready(self):
    original=self.supervisor.runtime_probe
    def probe(e,cfg,not_before=None,review_not_ready=False):
        result=original(e,cfg,not_before)
        if result=="LOADED_VERSION_VERIFIED":
            return "LOADED_VERSION_NOT_READY:NOT_READY" if review_not_ready else "NOT_READY"
        return result
    self.supervisor.runtime_probe=probe

def test_health_warning_preview_and_install(self):
    not_ready(self)
    p=self.plan()
    self.assertEqual(p["runtime_warnings"],{t.A:"LOADED_VERSION_NOT_READY:NOT_READY"})
    ctl=Controller(self.engine)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":p["ids"]})
    self.assertIn("Warnings present. Continue at your own risk.",ctl.render().decode())
    r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(r["functional_acceptance_pending"],{t.A:"LOADED_VERSION_NOT_READY:NOT_READY"})
    self.assertEqual(r["runtime_warnings"],{t.A:"LOADED_VERSION_NOT_READY:NOT_READY"})
    self.assertEqual(self.supervisor.calls.count("restart"),1)
    self.assert_new()

def test_health_warning_manual_restart(self):
    not_ready(self)
    self.engine.sync();p=self.engine.preview(auto_restart=False)
    r=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False)
    self.assertEqual(r["phase"],"RESTART_PENDING",r)
    q=self.engine.pending_preview("restart")
    r=self.engine.pending_action(q["plan_hash"],"restart")
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(r["functional_acceptance_pending"],{t.A:"LOADED_VERSION_NOT_READY:NOT_READY"})
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_health_warning_never_waives_wrong_version(self):
    not_ready(self);self.supervisor.actual[t.A]="9.9.9"
    p=self.plan()
    with self.assertRaisesRegex(t.Rejected,"ORIGINAL_RUNTIME_NOT_VERIFIED"):
        self.engine.apply(p["plan_hash"],p["ids"])
    self.assert_old();self.assertNotIn("restart",self.supervisor.calls)

def test_paired_update_dependency_satisfied_warn_only(self):
    b0=t.release(t.B,"1.0.0",depends=[(t.A,"1.0.0")]);b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(b0);self.allowed.add(t.B);self.gh.cat["releases"] += [b0[0],b1[0]];self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();not_ready(self)
    self.engine.sync();p=self.engine.preview([b1[0]["id"],self.pairs[1][0]["id"]])
    self.assertEqual(p["ids"],[self.pairs[1][0]["id"],b1[0]["id"]])
    r=self.engine.apply(p["plan_hash"],p["ids"])
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertEqual(set(r["functional_acceptance_pending"]),{t.A,t.B})
    self.assertEqual(self.supervisor.calls.count("restart"),1)

for f in (test_health_warning_preview_and_install,test_health_warning_manual_restart,test_health_warning_never_waives_wrong_version,test_paired_update_dependency_satisfied_warn_only):
    setattr(t.UpdaterTests,f.__name__,f)

def test_ambiguous_ack_fresh_target_identity_completes(self):
    def restart():
        self.supervisor.calls.append("restart")
        self.supervisor.actual[t.A]="1.0.1"
        return "AMBIGUOUS"
    self.supervisor.restart=restart
    not_ready(self)
    r=self.run_apply()
    self.assertEqual(r["phase"],"COMPLETED",r)
    self.assertEqual(r["activation_evidence"],"TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN")
    self.assertIn(t.A,r["functional_acceptance_pending"])
    self.assertNotIn("RESTART_ACCEPTED",[x["phase"] for x in r["events"]])
    self.assertEqual(self.supervisor.calls.count("restart"),1)

t.UpdaterTests.test_ambiguous_ack_fresh_target_identity_completes=test_ambiguous_ack_fresh_target_identity_completes

class RealShedSensorProbe(unittest.TestCase):
    def test_sensor_not_ready_is_identity_only_with_service_and_version(self):
        from clients import Supervisor
        from test_clients import FakeHTTP
        from transaction import Engine
        from types import SimpleNamespace
        d="tofos_load_shedding"
        entry={"domain":d,"runtime_entity":"sensor.tofos_load_shedding_beta_health","runtime_version":"4.0.12","runtime_states":["READY"],"read_only_probe":d+".diagnostics"}
        state={"state":"NOT_READY","attributes":{"version":"4.0.12","mode":"OFF","source_scope":"CANARY","physical_writes":False},"last_updated":"2026-12-31T09:00:00+00:00"}
        s=Supervisor("test")
        s.http=FakeHTTP({"/core/api/states/"+entry["runtime_entity"]:state,"/core/api/services":[{"domain":d,"services":{"diagnostics":{}}}]})
        cfg={"components":[d]}
        engine=SimpleNamespace(supervisor=s)
        self.assertEqual(s.runtime_probe(entry,cfg),"NOT_READY")
        self.assertEqual(Engine._installation_probe(engine,entry,cfg),"LOADED_VERSION_NOT_READY:NOT_READY")
        state["attributes"]["mode"]="ON"
        self.assertEqual(Engine._installation_probe(engine,entry,cfg),"LOADED_VERSION_NOT_READY:NOT_READY")
        self.assertEqual(Engine._installation_probe(engine,entry,cfg,"2026-12-31T09:01:00+00:00"),"STALE_RUNTIME")
        state["attributes"]["version"]="4.0.13"
        self.assertEqual(Engine._installation_probe(engine,entry,cfg),"VERSION_MISMATCH")
        state["attributes"]["version"]="4.0.12"
        s.http.answers["/core/api/services"]=[]
        self.assertEqual(Engine._installation_probe(engine,entry,cfg),"SERVICE_MISSING")
        self.assertTrue(all(c[1]=="GET" for c in s.http.calls))
