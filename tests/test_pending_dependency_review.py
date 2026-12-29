"""Synthetic isolated pending dependency-review fixtures; no HA or network."""
import copy,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tofos_updater/updater"))
from catalog import canonical,hash_bytes,git_blob,scan_tree,code_identity,REPO,Rejected
from transaction import Engine

A,B,C="tofos_demo","tofos_second","tofos_third"
CORE="2026.12.2"
def release(d,v,prev=None,deps=()):
    files={"__init__.py":("VERSION="+repr(v)+"\n").encode(),
           "manifest.json":canonical({"domain":d,"version":v})}
    e={"id":d+"@"+v,"domain":d,"name":d,"release_label":v,"manifest_version":v,
       "status":"approved","source_commit":("a" if v=="1.0.0" else "b")*40,
       "source_root":"projects/TOFOS_automations/test/"+v+"/custom_components/"+d,
       "manifest_sha256":hash_bytes(files["manifest.json"]),
       "files":[{"path":p,"size":len(x),"sha256":hash_bytes(x),"git_blob_sha":git_blob(x)} for p,x in files.items()],
       "dependencies":[{"domain":dd,"required_version":vv} for dd,vv in deps],
       "ha_compatibility":{"verified_versions":[CORE]},"manual_activation_required":False,
       "manual_acceptance_required":False,"manual_prerequisites":[],"automatic_update_all_eligible":True,
       "rollback_approved":True,"restart_required":True,"read_only_probe":d+".check",
       "runtime_entity":"sensor."+d+"_status","runtime_version":v,"runtime_states":["READY"],
       "supersedes":[d+"@"+prev] if prev else [],"notes":"synthetic","install_doc":"test","install_order":1}
    return e,files

class Git:
    def __init__(self,pairs):
        self.cat={"schema_version":1,"source_repository":REPO,"releases":[e for e,_ in pairs]}
        self.files={e["id"]:f for e,f in pairs}
    def add(self,pair):
        e,f=pair;self.cat["releases"].append(e);self.files[e["id"]]=f
    def sync(self):return "c"*40,hash_bytes(canonical(self.cat)),copy.deepcopy(self.cat)
    def verify_release_tree(self,e):assert set(e["files"])==set(self.files[e["id"]])
    def fetch(self,e,p):return self.files[e["id"]][p]

class Sup:
    def __init__(self,live):
        self.live=live;self.actual={};self.restarts=0;self.now=0;self.after_check=None;self.inactive=set();self.migrating=False
        self.activate()
    def activate(self):
        self.actual={p.name:json.loads((p/"manifest.json").read_bytes())["version"]
                     for p in self.live.iterdir() if p.name not in self.inactive}
    def core_version(self):return CORE
    def health(self):return "RUNNING",{"components":[*self.actual,"mqtt"],"version":CORE}
    def migration(self):return self.migrating
    def check(self):
        result=self.after_check() if self.after_check else None
        return result or "PASS"
    def restart(self):
        self.restarts+=1;self.activate();return "ACCEPTED"
    def runtime_probe(self,e,cfg,not_before=None):
        return "LOADED_VERSION_VERIFIED" if self.actual.get(e["domain"])==e["runtime_version"] else "VERSION_MISMATCH"
    def clock(self):return self.now
    def sleep(self,seconds):self.now+=seconds

class PendingDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();base=Path(self.temp.name)
        self.config=base/"config";self.config.mkdir();self.live=self.config/"custom_components";self.live.mkdir()
        self.data=base/"data";self.data.mkdir()
        self.a0=release(A,"1.0.0");self.a1=release(A,"1.0.1","1.0.0",[(B,"1.0.0")])
        self.b0=release(B,"1.0.0")
        self.install(self.a0);self.install(self.b0)
        self.github=Git([self.a0,self.a1,self.b0]);self.sup=Sup(self.live)
        self.allowed={A,B};self.engine=self.new()
    def tearDown(self):self.temp.cleanup()
    def install(self,pair):
        e,fs=pair;root=self.live/e["domain"];root.mkdir(exist_ok=True)
        for p,b in fs.items():(root/p).write_bytes(b)
    def new(self):
        return Engine(self.config,self.data,self.github,self.sup,self.allowed,enable_apply=True,
                      timeout=20,clock=self.sup.clock,sleep=self.sup.sleep)
    def stage(self,ids=None,auto=False):
        self.engine.sync();p=self.engine.preview(ids or [self.a1[0]["id"]],auto_restart=auto)
        j=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=auto)
        self.assertEqual(j["phase"],"COMPLETED" if auto else "RESTART_PENDING",j)
        return self.engine.read()
    def pending(self,action="restart"):
        p=self.engine.pending_preview(action)
        return self.engine.pending_action(p["plan_hash"],action)
    def blocked(self,reason):
        j=self.pending()
        self.assertEqual(j["phase"],"RESTART_PENDING",j)
        self.assertIn(reason,j["detail"]);self.assertEqual(self.sup.restarts,0)
        self.assertEqual(self.pending("cancel")["phase"],"ROLLED_BACK")
        self.assertEqual(self.sup.restarts,0)
    def test_unchanged_and_rollback(self):
        j=self.stage()
        self.assertEqual(j["dependency_review"]["external"][B]["baseline_id"],self.b0[0]["id"])
        self.engine=self.new()
        self.assertEqual(self.pending()["phase"],"COMPLETED");self.assertEqual(self.sup.restarts,1)
        p=self.engine.rollback_preview()
        self.assertEqual(self.engine.rollback(p["plan_hash"])["phase"],"ROLLED_BACK")
        self.assertEqual(self.sup.restarts,2)
    def test_dependency_new_drift_cancel(self):
        self.stage();local=self.live/B/"local.py";local.write_text("local=1")
        self.blocked("PENDING_DEPENDENCY_CHANGED")
        self.assertTrue(local.exists())
    def test_explicit_prior_drift_fingerprint(self):
        local=self.live/B/"local.py";local.write_text("local=1")
        j=self.stage()
        self.assertEqual(j["dependency_review"]["external"][B]["state"],"DRIFT_OR_UNKNOWN")
        local.write_text("local=2")
        self.blocked("PENDING_DEPENDENCY_CHANGED")
    def test_prior_drift_still_unchanged_and_runtime_gate(self):
        (self.live/B/"local.py").write_text("local=1")
        self.stage();self.sup.actual[B]="unknown"
        j=self.pending();self.assertEqual(j["phase"],"RESTART_PENDING",j)
        self.assertIn("PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED",j["detail"])
        self.sup.actual[B]="1.0.0"
        self.assertEqual(self.pending()["phase"],"COMPLETED")
    def test_new_reverse_consumer_conflict_and_cancel(self):
        self.stage()
        c=release(C,"1.0.0",deps=[(A,"1.0.0")]);self.github.add(c);self.install(c)
        self.blocked("PENDING_DEPENDENCY_REVERSE_CONFLICT")
        self.assertTrue((self.live/C/"manifest.json").exists())
    def test_new_compatible_reverse_consumer(self):
        self.stage()
        c=release(C,"1.0.0",deps=[(A,"1.0.1")])
        c[0]["dependencies"][0]["compatible_versions"]=["1.0.0"]
        self.github.add(c);self.install(c)
        self.assertEqual(self.pending()["phase"],"COMPLETED")
    def test_new_reverse_consumer_blocks_rollback(self):
        self.stage()
        c=release(C,"1.0.0",deps=[(A,"1.0.1")]);self.github.add(c);self.install(c)
        self.blocked("PENDING_DEPENDENCY_REVERSE_ROLLBACK_CONFLICT")
    def test_existing_reverse_consumer_changed(self):
        c=release(C,"1.0.0",deps=[(A,"1.0.0")])
        c[0]["dependencies"][0]["compatible_versions"]=["1.0.1"]
        self.github.add(c);self.install(c)
        self.stage();(self.live/C/"drift.py").write_text("x=1")
        self.blocked("PENDING_DEPENDENCY_REVERSE_CHANGED")
    def test_target_graph_catalogue_change(self):
        self.stage();self.a1[0]["dependencies"][0]["compatible_versions"]=["1.0.1"]
        self.blocked("PENDING_DEPENDENCY_GRAPH_CHANGED")
    def test_change_during_configuration_check(self):
        self.stage()
        def change():
            (self.live/B/"drift.py").write_text("x=1")
            self.sup.after_check=None
        self.sup.after_check=change
        self.blocked("PENDING_DEPENDENCY_CHANGED")
    def test_auto_restart_gate(self):
        self.engine.sync();p=self.engine.preview([self.a1[0]["id"]])
        def change():
            (self.live/B/"drift.py").write_text("x=1")
            self.sup.after_check=None
        self.sup.after_check=change
        j=self.engine.apply(p["plan_hash"],p["ids"])
        self.assertEqual(j["phase"],"ROLLED_BACK",j)
        self.assertIn("PENDING_DEPENDENCY_CHANGED",j["detail"])
        self.assertEqual(self.sup.restarts,0)
    def test_legacy_pending_exact_graph_and_completed_rollback(self):
        j=self.stage();j.pop("dependency_review")
        self.engine._write(j,"RESTART_PENDING","Legacy fixture")
        self.assertEqual(self.pending()["phase"],"COMPLETED")
        self.assertIn("dependency_review",self.engine.read())
        j=self.engine.read();j.pop("dependency_review")
        self.engine._write(j,"COMPLETED","Legacy completed")
        p=self.engine.rollback_preview();self.assertEqual(self.engine.rollback(p["plan_hash"])["phase"],"ROLLED_BACK")
    def test_legacy_unknown_alternative_dependency_cancel(self):
        self.a1[0]["dependencies"][0]["compatible_versions"]=["1.0.1"]
        j=self.stage();j.pop("dependency_review")
        self.engine._write(j,"RESTART_PENDING","Legacy fixture")
        self.blocked("PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED")
    def test_catalogue_unavailable_still_cancellable(self):
        self.stage()
        def failed():raise Rejected("offline")
        self.github.sync=failed
        self.blocked("PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE")
    def test_external_activation_conflict_and_no_restart(self):
        self.stage();(self.live/B/"drift.py").write_text("x=1");self.sup.activate()
        j=self.engine.pending_status()
        self.assertEqual(j["phase"],"MANUAL_RECOVERY",j)
        self.assertIn("External activation dependency/release review required",j["detail"])
        self.assertEqual(self.sup.restarts,0)
    def _act_during_final_sync(self, action):
        self.engine.sync();p=self.engine.preview([self.a1[0]["id"]])
        sync=self.github.sync
        called=False
        def hooked():
            nonlocal called
            if not called and json.loads((self.live/A/"manifest.json").read_bytes())["version"]=="1.0.1":
                called=True;action()
            return sync()
        self.github.sync=hooked
        result=self.engine.apply(p["plan_hash"],p["ids"])
        self.assertTrue(called)
        return result
    def test_auto_external_activation_during_final_sync(self):
        result=self._act_during_final_sync(self.sup.activate)
        self.assertEqual(result["phase"],"COMPLETED",result)
        self.assertIn("external activation",result["detail"])
        self.assertEqual(self.sup.restarts,0)
        self.assertTrue((self.data/"transactions"/result["id"]/"backup"/A/"manifest.json").is_file())
    def test_auto_external_activation_during_failed_configuration(self):
        self.engine.sync();p=self.engine.preview([self.a1[0]["id"]])
        def failed():
            self.sup.activate()
            self.sup.after_check=None
            return "FAIL"
        self.sup.after_check=failed
        j=self.engine.apply(p["plan_hash"],p["ids"])
        self.assertEqual(j["phase"],"MANUAL_RECOVERY",j)
        self.assertIn("External activation",j["detail"])
        self.assertEqual(self.sup.restarts,0)
        self.assertEqual(json.loads((self.live/A/"manifest.json").read_bytes())["version"],"1.0.1")
    def test_auto_migration_starts_during_final_sync(self):
        j=self._act_during_final_sync(lambda:setattr(self.sup,"migrating",True))
        self.assertEqual(j["phase"],"MANUAL_RECOVERY",j)
        self.assertEqual(self.sup.restarts,0)
        self.assertEqual(json.loads((self.live/A/"manifest.json").read_bytes())["version"],"1.0.1")
    def test_auto_unknown_runtime_during_final_sync(self):
        j=self._act_during_final_sync(lambda:self.sup.actual.update({A:"unknown"}))
        self.assertEqual(j["phase"],"MANUAL_RECOVERY",j)
        self.assertEqual(self.sup.restarts,0)
        self.assertEqual(json.loads((self.live/A/"manifest.json").read_bytes())["version"],"1.0.1")
    def test_auto_final_original_probe_detects_external_restart(self):
        self.engine.sync();p=self.engine.preview([self.a1[0]["id"]])
        probe=self.sup.runtime_probe
        count=0
        def hooked(e,cfg,not_before=None):
            nonlocal count
            if e.get("runtime_version")=="1.0.0" and e.get("domain")==A:
                count+=1
                if count==3:self.sup.activate()
            return probe(e,cfg,not_before)
        self.sup.runtime_probe=hooked
        j=self.engine.apply(p["plan_hash"],p["ids"])
        self.assertEqual(j["phase"],"COMPLETED",j)
        self.assertEqual(self.sup.restarts,0)
    def test_mixed_absent_file_only_selected_dependency(self):
        c,fs=release(C,"1.0.1",deps=[(A,"1.0.1")])
        fs["manifest.json"]=canonical({"domain":C,"version":"1.0.1","config_flow":True,"dependencies":["mqtt"]})
        c.update(status="staging",manual_activation_required=True,manual_acceptance_required=True,
                 automatic_update_all_eligible=False,ha_compatibility={"verified_versions":[]},
                 runtime_entity=None,runtime_version=None,runtime_states=[],read_only_probe=None,
                 manifest_sha256=hash_bytes(fs["manifest.json"]),
                 files=[{"path":p,"size":len(x),"sha256":hash_bytes(x),"git_blob_sha":git_blob(x)} for p,x in fs.items()],
                 unconfigured_install={"core":CORE,"post_install":"Separate setup","allow_absent":True,"required_loaded_domains":["mqtt"]})
        self.github.add((c,fs));self.allowed.add(C);self.sup.inactive.add(C);self.engine=self.new()
        registry=self.config/".storage";registry.mkdir();(registry/"core.config_entries").write_bytes(canonical({"data":{"entries":[]}}))
        j=self.stage([c["id"],self.a1[0]["id"]])
        self.assertEqual(j["dependency_review"]["targets"][C]["dependencies"][A]["required_version"],"1.0.1")
        self.assertEqual(self.pending()["phase"],"COMPLETED")
        p=self.engine.rollback_preview();self.assertEqual(self.engine.rollback(p["plan_hash"])["phase"],"ROLLED_BACK")
        self.assertFalse((self.live/C).exists())
