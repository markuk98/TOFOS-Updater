"""Exact files-only recovery and isolated TEST diagnostic; no live HA calls."""
import json, unittest, time
from datetime import datetime,timezone,timedelta
import test_updater as t
from catalog import *
from transaction import DAIKIN_POST_SETUP_DOMAIN,DAIKIN_POST_SETUP_VERSION,durable_write
from unittest.mock import patch
from clients import Supervisor
from server import Controller

D=DAIKIN_POST_SETUP_DOMAIN; V=DAIKIN_POST_SETUP_VERSION; EID="A"*26; REPO_NAME="example/private-releases"
DAIKIN_POST_SETUP_COMMIT="c"*40
DAIKIN_POST_SETUP_ROOT="projects/TOFOS_automations/test/4.0.2/custom_components/"+D
class InactiveSupervisor(t.FakeSupervisor):
    def __init__(self,live,domain):
        super().__init__(live);self.domain=domain;self.active_domain=False;self.actual.pop(domain,None)
    def health(self):
        state,cfg=super().health()
        if cfg and self.active_domain:cfg["components"].append(self.domain)
        return state,cfg
    def restart(self):
        result=super().restart();self.actual.pop(self.domain,None);return result
class FakeHTTP:
    def __init__(self,values):self.values=values;self.calls=[]
    def call(self,path,method="GET",body=None,**kw):
        self.calls.append((path,method,body))
        return self.values[path]

class GH(t.FakeGH):
    def validated(self,raw,allowed):
        rows=validate_catalog(raw,allowed,repository=REPO_NAME)
        for e in rows.values():e["source_repo"]=REPO_NAME
        return rows

def prepare(self,accepted=False):
    pin=hash_bytes(canonical([REPO_NAME.casefold(),DAIKIN_POST_SETUP_COMMIT,DAIKIN_POST_SETUP_ROOT]))
    patched=patch("transaction.DAIKIN_POST_SETUP_SOURCE_PIN",pin);patched.start();self.addCleanup(patched.stop)
    e,b=t.release(D,V)
    b["manifest.json"]=canonical({"domain":D,"version":V,"config_flow":True})
    e["manifest_sha256"]=hash_bytes(b["manifest.json"])
    e["files"]=[{"path":p,"size":len(x),"sha256":hash_bytes(x),"git_blob_sha":git_blob(x)} for p,x in b.items()]
    e.update(source_commit=DAIKIN_POST_SETUP_COMMIT,source_root=DAIKIN_POST_SETUP_ROOT,status="staging",
             ha_compatibility={"verified_versions":[]},manual_activation_required=True,manual_acceptance_required=True,
             automatic_update_all_eligible=False,runtime_entity=None,runtime_states=[],read_only_probe=None,
             runtime_version=V,unconfigured_install={"core":t.CORE,"post_install":"Setup separate; polling off","allow_absent":True,"required_loaded_domains":[]})
    self.allowed={t.A,D};self.gh=GH([*self.pairs,(e,b)]);self.gh.cat["source_repository"]=REPO_NAME
    self.supervisor=InactiveSupervisor(self.live,D);self.engine=self.new()
    reg=self.config/".storage"/"core.config_entries";reg.parent.mkdir()
    reg.write_bytes(canonical({"data":{"entries":[]}}))
    self.engine.sync();p=self.engine.preview([e["id"]],auto_restart=False)
    self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False)
    self.supervisor.restarts=["AMBIGUOUS"]
    p=self.engine.pending_preview("restart");result=self.engine.pending_action(p["plan_hash"],"restart")
    self.assertEqual(result["phase"],"DEGRADED")
    reg.write_bytes(canonical({"data":{"entries":[{"domain":D,"entry_id":EID,"data":{"poll_enabled":False},"options":{},"disabled_by":None}]}}))
    self.supervisor.active_domain=True
    self.supervisor.daikin_post_setup_probe=lambda cfg,not_before,entry_id:"LOADED_VERSION_VERIFIED" if entry_id==EID else "NOT_VERIFIED"
    return e,reg,result

def test_daikin_post_setup_operator_recovery(self):
    e,reg,j=prepare(self);before=scan_tree(self.live/D);entry_before=reg.read_bytes()
    self.engine.automatic_recheck();self.assertEqual(self.engine.read()["phase"],"DEGRADED")
    ctl=Controller(self.engine)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_recovery"]})
    p=ctl.preview;self.assertEqual(p["activation_evidence"],"DAIKIN_POST_SETUP_VERIFIED_RESTART_ACK_UNCERTAIN")
    self.assertIn("Daikin exact files",ctl.render().decode())
    ctl.post({"csrf":[ctl.csrf],"action":["confirm"],"confirmation":[ctl.preview_token]})
    deadline=time.monotonic()+5
    while ctl.running and time.monotonic()<deadline:time.sleep(.01)
    result=self.engine.public_journal();self.assertEqual(result["phase"],"COMPLETED")
    self.assertEqual(scan_tree(self.live/D),before);self.assertEqual(reg.read_bytes(),entry_before)
    self.assertEqual(result["id"],j["id"]);self.assertEqual(self.supervisor.calls.count("restart"),1)
    self.assertNotIn("RESTART_ACCEPTED",[x["phase"] for x in result["events"]])
    with self.assertRaisesRegex(Rejected,"FIRST_INSTALL_CONFIG_ENTRY_EXISTS"):self.engine.rollback_preview()

def test_daikin_post_setup_wrong_file_or_source_locked(self):
    e,reg,j=prepare(self);(self.live/D/"extra.py").write_text("drift")
    with self.assertRaisesRegex(Rejected,"PENDING_TARGET_CHANGED"):self.engine.degraded_preview()
    (self.live/D/"extra.py").unlink();e["source_commit"]="d"*40
    with self.assertRaisesRegex(Rejected,"PENDING_RELEASE_NOT_APPROVED"):self.engine.degraded_preview()
    self.assertEqual(self.engine.read()["phase"],"DEGRADED")

def test_daikin_post_setup_refuses_enabled_polling_and_multiple_entries(self):
    e,reg,j=prepare(self)
    rows=[{"domain":D,"entry_id":EID,"data":{"poll_enabled":False},"options":{"poll_enabled":True}}]
    reg.write_bytes(canonical({"data":{"entries":rows}}))
    with self.assertRaisesRegex(Rejected,"DAIKIN_DISCONNECTED_SETUP_NOT_VERIFIED"):self.engine.degraded_preview()
    rows[0]["options"]={};rows.append(dict(rows[0],entry_id="B"*26))
    reg.write_bytes(canonical({"data":{"entries":rows}}))
    with self.assertRaisesRegex(Rejected,"DAIKIN_SINGLE_ENTRY_NOT_VERIFIED"):self.engine.degraded_preview()

def test_daikin_post_setup_configuration_refusal(self):
    e,reg,j=prepare(self);self.supervisor.checks=["FAIL"];p=self.engine.degraded_preview()
    with self.assertRaisesRegex(Rejected,"CONFIGURATION_NOT_VERIFIED"):self.engine.keep_degraded(p["plan_hash"])
    self.assertEqual(self.engine.read()["phase"],"DEGRADED")
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_daikin_post_setup_no_generic_bypass(self):
    e,reg,result=prepare(self);j=self.engine.read();j["versions"][0]["source_commit"]="b"*40
    durable_write(self.engine.active,canonical(j))
    with self.assertRaisesRegex(Rejected,"RESTART_NOT_VERIFIED"):self.engine.degraded_preview()
for fn in list(globals().values()):
    if callable(fn) and getattr(fn,"__name__","").startswith("test_daikin_"):setattr(t.UpdaterTests,fn.__name__,fn)

class Probe(unittest.TestCase):
    def setUp(self):
        self.s=Supervisor("mock");self.now=datetime.now(timezone.utc);self.pid="a"*32+":2";self.cfg={"components":[D]}
        self.status={"state":"OBSERVE","last_updated":self.now.isoformat(),"attributes":{"version":V,"owner_mode":"READ_ONLY","commissioning":True,"history":"COMMISSIONING_PENDING","last_success_utc":None,"poll_id":self.pid}}
        self.snapshot={"state":self.pid,"last_updated":self.now.isoformat(),"attributes":{"schema":"tofos_daikin_device_snapshot_v1","domain":D,"version":V,"entry_id":EID,"owner_mode":"READ_ONLY","status":"OBSERVE","quality":"OBSERVE","ok":False,"last_success_utc":None,"poll_id":self.pid,"fields":{str(i):{"quality":"WAITING","raw_value":None,"value":None,"observed_at_utc":None} for i in range(29)},"monitor":{"schema":"tofos_heat_pump_monitor_sources_v1","entry_id":EID,"version":V,"status":"OBSERVE","owner_mode":"READ_ONLY","quality":"WAITING","daikin_poll_id":self.pid,"thermal_power_kw":None,"electrical_power_kw":None,"cop_live":None}}}
        self.http={"/core/api/services":[{"domain":D,"services":{k:{} for k in ("check","diagnostics","sources","snapshot","monitor")}}],"/core/api/states/sensor.tofos_daikin_altherma_status":self.status,"/core/api/states/sensor.tofos_daikin_altherma_poll_snapshot":self.snapshot};self.s.http=FakeHTTP(self.http)
    def check(self):return self.s.daikin_post_setup_probe(self.cfg,(self.now-timedelta(seconds=8)).isoformat(),EID)
    def test_exact_gets_only(self):
        self.assertEqual(self.check(),"LOADED_VERSION_VERIFIED")
        self.assertTrue(all(method=="GET" for _,method,_ in self.s.http.calls))
    def test_stale_version_and_active_refused(self):
        self.status["last_updated"]=(self.now-timedelta(seconds=120)).isoformat()
        self.assertEqual(self.check(),"STALE_RUNTIME")
        self.status["last_updated"]=self.now.isoformat();self.snapshot["attributes"]["version"]="4.0.3"
        self.assertEqual(self.check(),"VERSION_MISMATCH")
        self.snapshot["attributes"]["version"]=V;self.snapshot["attributes"]["fields"]["0"]["quality"]="VALID"
        self.assertEqual(self.check(),"NOT_READY")
    def test_entry_poll_identity_and_service_proof(self):
        self.snapshot["attributes"]["entry_id"]="B"*26;self.assertEqual(self.check(),"NOT_READY")
        self.snapshot["attributes"]["entry_id"]=EID;self.status["attributes"]["poll_id"]="b"*32+":2"
        self.assertEqual(self.check(),"NOT_VERIFIED")
        self.status["attributes"]["poll_id"]=self.pid;self.http["/core/api/services"][0]["services"]["device_command"]={}
        self.assertEqual(self.check(),"SERVICE_MISSING")
