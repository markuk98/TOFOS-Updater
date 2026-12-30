"""Strict response-only probe for Shed .02/.03 (fake Supervisor only)."""
import copy,unittest
from datetime import datetime,timezone,timedelta
from catalog import *
from clients import Supervisor
from test_clients import FakeHTTP
from test_updater import release

D="tofos_load_shedding"
REG="/core/api/services"
DIAG="/core/api/services/tofos_load_shedding/diagnostics?return_response"
CANARY="/core/api/services/tofos_load_shedding/canary_test_status?return_response"
SPEC={"domain":D,"runtime_entity":None,"runtime_version":"4.0.2","runtime_states":[],"read_only_probe":D+".diagnostics","runtime_probe_kind":"shed_beta_diagnostics"}
def iso(dt):return dt.isoformat()
class ShedProbe(unittest.TestCase):
    def setUp(self):
        self.s=Supervisor("mock-token");self.cfg={"components":[D]};self.now=datetime.now(timezone.utc)
        self.diag={"ok":True,"domain":D,"version":"4.0.2","checked_at_utc":iso(self.now),"status":"OFF","owner_mode":"OFF","production_writes_approved":False,"operating_authority":"CORE_MAPPING_OBSERVER","core_mapping_mode":"OBSERVE","load_count":0,"private":"NEVER_DISCLOSE"}
        self.canary={"ok":True,"version":"4.0.2","scope":"CANARY_ONLY","mode":"OFF","physical_writes":False,"production_writes_approved":False,"events":[]}
        self.responses={REG:[{"domain":D,"services":{"diagnostics":{},"canary_test_status":{},"set_mode":{}}}],DIAG:{"changed_states":[],"service_response":self.diag},CANARY:{"changed_states":[],"service_response":self.canary}}
        self.s.http=FakeHTTP(self.responses)
    def test_exact_catalog_and_fixed_endpoints(self):
        for v in ("4.0.2","4.0.3","4.0.4","4.0.5"):
            spec={**SPEC,"runtime_version":v};e,_=release(D,v,"4.0.1");e.update(spec)
            cat={"schema_version":1,"source_repository":REPO,"releases":[e]};self.assertTrue(runtime_probe_available(e));validate_catalog(cat,{D})
            self.diag["version"]=self.canary["version"]=v
            self.s.http.calls.clear()
            observed={}
            self.assertEqual(self.s.runtime_probe(spec,self.cfg,iso(self.now-timedelta(seconds=1)),observation=observed),"LOADED_VERSION_VERIFIED")
            self.assertEqual(self.s.http.calls,[(REG,"GET",None),(DIAG,"POST",{}),(CANARY,"POST",{})])
            self.assertEqual(observed["state"],"OFF");self.assertNotIn("NEVER_DISCLOSE",str(observed))
        for change in ({"runtime_version":"4.0.1"},{"runtime_version":"4.0.6"},{"manifest_version":"4.0.4"},{"runtime_version":"4.00.03"},{"domain":"tofos_other"},{"read_only_probe":D+".set_mode"},{"runtime_entity":"sensor.tofos_shed"},{"runtime_states":["OFF"]}):
            forged={**SPEC,**change};self.s.http.calls.clear()
            with self.assertRaises(Rejected):runtime_probe_kind(forged)
            self.assertEqual(self.s.runtime_probe(forged,{"components":[forged["domain"]]}),"NOT_VERIFIED")
            self.assertEqual(self.s.http.calls,[])
    def test_reject_non_off_or_non_boolean(self):
        for key,bad in (("ok",1),("domain","tofos_other"),("status","ACTIVE"),("owner_mode","TEST"),("production_writes_approved",0),("production_writes_approved",True),("operating_authority","LOAD_SHEDDING_OWNER"),("core_mapping_mode","ACTIVE")):
            prior=self.diag[key];self.diag[key]=bad
            self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,review_not_ready=True),"NOT_READY")
            self.diag[key]=prior
        for key,bad in (("ok",False),("scope","production"),("mode","TEST"),("physical_writes",True),("production_writes_approved",True),("physical_writes",0)):
            prior=self.canary[key];self.canary[key]=bad
            self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,review_not_ready=True),"NOT_READY")
            self.canary[key]=prior
        for answer in (self.diag,self.canary):
            answer["version"]="4.0.3";self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"VERSION_MISMATCH");answer["version"]="4.0.2"
    def test_explain_active_canary_test_not_misleading_off(self):
        self.canary["mode"]="TEST";observed={}
        self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,observation=observed),"NOT_READY")
        self.assertEqual(observed["state"],"TEST");self.assertEqual(observed["canary_test_mode"],"TEST")
    def test_stale_boundary_freshness_and_service_envelope(self):
        for key in (DIAG,CANARY):
            r=self.responses[key];r["changed_states"]=[{"entity_id":"switch.x"}];self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"NOT_VERIFIED");r["changed_states"]=[]
            v=r.pop("changed_states");self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"NOT_VERIFIED");r["changed_states"]=v
        for stamp in (iso(self.now-timedelta(seconds=61)),iso(self.now+timedelta(seconds=6))):
            self.diag["checked_at_utc"]=stamp
            self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"STALE_RUNTIME")
        for stamp in ("bad",self.now.replace(tzinfo=None).isoformat(),None):
            self.diag["checked_at_utc"]=stamp
            self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"NOT_READY")
        self.diag["checked_at_utc"]=iso(self.now-timedelta(seconds=2))
        self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,iso(self.now-timedelta(seconds=1))),"STALE_RUNTIME")
        self.diag["checked_at_utc"]=iso(self.now)
        self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,iso(self.now-timedelta(seconds=1))),"LOADED_VERSION_VERIFIED")
        self.assertEqual(self.s.runtime_probe(SPEC,self.cfg,iso(self.now+timedelta(seconds=10))),"STALE_RUNTIME")
        self.responses[REG]=[{"domain":D,"services":{"diagnostics":{}}}]
        self.assertEqual(self.s.runtime_probe(SPEC,self.cfg),"SERVICE_MISSING")
        self.assertEqual(self.s.runtime_probe(SPEC,{"components":[]}),"NOT_LOADED")
