"""Actual updater entry points with isolated component folders and mocked GitHub/Supervisor.
These are NOT live HA/Supervisor tests.
"""
import sys, tempfile, unittest, copy, json, os, threading, urllib.request, urllib.parse, urllib.error, time
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app/tofos_updater/updater"))
from catalog import *
from transaction import Engine
from server import Controller,Server

CORE="2026.12.2"
A="tofos_demo";B="tofos_second"
def release(d,v,prev=None,status="approved",depends=()):
    bodies={"__init__.py":("VERSION = "+repr(v)+"\n").encode(),
        "manifest.json":canonical({"domain":d,"version":v}),
        "details/info.json":canonical({"release":v})}
    if v=="1.0.0":bodies["old.py"]=b"old=True\n"
    e={"id":d+"@"+v,"domain":d,"name":d,"release_label":"V"+v,"manifest_version":v,
       "status":status,"source_commit": "a"*40 if v=="1.0.0" else "b"*40,
       "source_root":"projects/TOFOS_automations/test/"+v+"/custom_components/"+d,
       "manifest_sha256":hash_bytes(bodies["manifest.json"]),"files":[{"path":p,"size":len(b),"sha256":hash_bytes(b),"git_blob_sha":git_blob(b)} for p,b in bodies.items()],
       "dependencies":[{"domain":dd,"required_version":dv} for dd,dv in depends],
       "ha_compatibility":{"verified_versions":[CORE]},"manual_activation_required":False,
       "manual_acceptance_required":False,"manual_prerequisites":[],"automatic_update_all_eligible":True,
       "rollback_approved":True,"restart_required":True,"read_only_probe":d+".check",
       "runtime_entity":"sensor."+d+"_status","runtime_version":v,"runtime_states":["READY"],
       "supersedes":[d+"@"+prev] if prev else [],"notes":"test release","install_doc":"test","install_order":1}
    return e,bodies

class FakeGH:
    def __init__(self,pairs):
        self.cat={"schema_version":1,"source_repository":REPO,"releases":[e for e,_ in pairs]}
        self.files={e["id"]:files for e,files in pairs};self.ref="c"*40;self.bad=False;self.tree_bad=False
    def sync(self):return self.ref,hash_bytes(canonical(self.cat)),copy.deepcopy(self.cat)
    def verify_release_tree(self,e):
        if self.tree_bad:raise Rejected("GITHUB_RELEASE_TREE_MISMATCH")
        assert set(e["files"])==set(self.files[e["id"]])
    def fetch(self,e,path):
        b=self.files[e["id"]][path]
        return b+b"x" if self.bad and path=="__init__.py" else b
class SimClock:
    def __init__(self):self.now=0
    def monotonic(self):return self.now
    def sleep(self,x):self.now+=x
class FakeSupervisor:
    def __init__(self,live):
        self.live=live;self.calls=[];self.checks=[];self.restarts=[];self.states=[];self.state="RUNNING";self.migrating=False
        self.actual={d:json.loads((live/d/"manifest.json").read_bytes())["version"] for d in os.listdir(live) if (live/d/"manifest.json").exists()}
    def core_version(self):return CORE
    def health(self):
        self.calls.append("health")
        return self.state,{"components":list(self.actual),"version":CORE,"state":"RUNNING","recovery_mode":False,"safe_mode":False} if self.state=="RUNNING" else None
    def migration(self):return self.migrating
    def check(self):self.calls.append("check");return self.checks.pop(0) if self.checks else "PASS"
    def restart(self):
        self.calls.append("restart")
        r=self.restarts.pop(0) if self.restarts else "ACCEPTED"
        if r=="ACCEPTED":
            self.actual={d:json.loads((self.live/d/"manifest.json").read_bytes())["version"] for d in os.listdir(self.live) if (self.live/d/"manifest.json").exists()}
            self.state=self.states.pop(0) if self.states else "RUNNING"
        return r
    def runtime_probe(self,e,cfg,not_before=None):
        return "LOADED_VERSION_VERIFIED" if self.actual.get(e["domain"])==e["runtime_version"] else "VERSION_MISMATCH"
class Crash(BaseException):pass

class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name)
        self.config=self.base/"config";self.config.mkdir();self.live=self.config/"custom_components";self.live.mkdir()
        self.data=self.base/"data";self.data.mkdir()
        self.pairs=[release(A,"1.0.0"),release(A,"1.0.1","1.0.0")]
        self.allowed={A}
        self.install(self.pairs[0])
        self.gh=FakeGH(self.pairs);self.supervisor=FakeSupervisor(self.live);self.clock=SimClock()
        self.engine=self.new()
        self.original=scan_tree(self.live/A)
    def tearDown(self):self.tmp.cleanup()
    def install(self,pair):
        e,files=pair;folder=self.live/e["domain"];folder.mkdir()
        for path,b in files.items():
            dest=folder/path;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(b)
    def new(self,apply=True,hook=None):
        return Engine(self.config,self.data,self.gh,self.supervisor,self.allowed,timeout=20,enable_apply=apply,clock=self.clock.monotonic,sleep=self.clock.sleep,hook=hook)
    def plan(self):
        self.engine.sync();return self.engine.preview()
    def run_apply(self):
        p=self.plan();return self.engine.apply(p["plan_hash"],p["ids"])
    def assert_old(self):self.assertEqual(scan_tree(self.live/A),self.original)
    def assert_new(self):
        self.assertEqual(json.loads((self.live/A/"manifest.json").read_bytes())["version"],"1.0.1")
        self.assertFalse((self.live/A/"old.py").exists())

    def test_success_exact_update_and_one_restart(self):
        result=self.run_apply()
        self.assertEqual(result["phase"],"COMPLETED",result)
        self.assert_new();self.assertEqual(self.supervisor.calls.count("restart"),1)
        self.assertEqual(scan_tree(self.data/"transactions"/result["id"]/"backup"/A),self.original)
        self.assertEqual(self.supervisor.actual[A],"1.0.1")
        self.assertTrue((self.data/"transactions"/result["id"]/"journal.json").exists())

    def test_sync_and_stage_download_are_read_only(self):
        self.gh.cat["releases"][1]["status"]="staging"
        self.engine.sync()
        self.assertEqual(self.engine.preview()["ids"],[])
        self.assertEqual(self.engine.download_only(A+"@1.0.1")["status"],"VERIFIED_DOWNLOAD_ONLY")
        self.assert_old();self.assertEqual(self.supervisor.calls.count("restart"),0)
        self.assertFalse((self.config/".tofos_updater").exists())

    def test_apply_default_disabled(self):
        self.engine=self.new(apply=False);p=self.plan()
        with self.assertRaisesRegex(Rejected,"APPLY_DISABLED"):self.engine.apply(p["plan_hash"],p["ids"])
        self.assert_old()

    def test_stale_plan_after_local_edit_or_catalogue_ref(self):
        p=self.plan();self.gh.ref="e"*40
        with self.assertRaisesRegex(Rejected,"STALE_OR_EMPTY_PLAN"):self.engine.apply(p["plan_hash"],p["ids"])
        self.assert_old()
        p=self.plan();(self.live/A/"local.py").write_text("changed=1")
        with self.assertRaisesRegex(Rejected,"LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED"):self.engine.apply(p["plan_hash"],p["ids"])
        self.assertTrue((self.live/A/"local.py").exists())

    def test_hash_mismatch_and_incomplete_tree_never_swap(self):
        self.gh.bad=True;r=self.run_apply();self.assertEqual(r["phase"],"ABORTED");self.assert_old()
        self.gh.bad=False;self.gh.tree_bad=True;r=self.run_apply();self.assertEqual(r["phase"],"ABORTED");self.assert_old()
        self.assertNotIn("restart",self.supervisor.calls)

    def test_invalid_python_never_swap(self):
        e=self.gh.cat["releases"][1]; f=self.gh.files[e["id"]];b=b"invalid python !";f["__init__.py"]=b
        for row in e["files"]:
            if row["path"]=="__init__.py":row.update(size=len(b),sha256=hash_bytes(b),git_blob_sha=git_blob(b))
        r=self.run_apply();self.assertEqual(r["phase"],"ABORTED");self.assertIn("SYNTAX",r["detail"]);self.assert_old()

    def test_failed_configuration_check_rolls_back_without_restart(self):
        self.supervisor.checks=["FAIL","PASS"]
        r=self.run_apply();self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),0)

    def test_refused_restart_rolls_back_without_duplicate(self):
        self.supervisor.restarts=["REFUSED"]
        r=self.run_apply();self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),1)

    def test_confirmed_startup_failure_restore_and_once(self):
        self.supervisor.states=["UNAVAILABLE","RUNNING"]
        r=self.run_apply();self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),2)

    def test_recovery_mode_rolls_back(self):
        self.supervisor.states=["RECOVERY","RUNNING"]
        r=self.run_apply();self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),2)

    def test_failed_rollback_restart_stops(self):
        self.supervisor.states=["UNAVAILABLE"];self.supervisor.restarts=["ACCEPTED","REFUSED"]
        r=self.run_apply();self.assertEqual(r["phase"],"MANUAL_RECOVERY",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),2)
        self.engine.recover();self.assertEqual(self.supervisor.calls.count("restart"),2)

    def test_auth_uncertain_restart_no_duplicate(self):
        self.supervisor.restarts=["AMBIGUOUS"]
        r=self.run_apply();self.assertEqual(r["phase"],"DEGRADED",r);self.assert_new()
        self.assertEqual(self.supervisor.calls.count("restart"),1)

    def test_unknown_health_not_automatic_repair(self):
        self.supervisor.states=["UNKNOWN"]
        r=self.run_apply();self.assertEqual(r["phase"],"MANUAL_RECOVERY",r);self.assert_new()
        self.assertEqual(self.supervisor.calls.count("restart"),1)

    def test_migration_preflight_refused(self):
        self.supervisor.migrating=True;p=self.plan()
        with self.assertRaisesRegex(Rejected,"CORE_NOT_READY"):self.engine.apply(p["plan_hash"],p["ids"])
        self.assert_old()

    def test_restart_recovery_after_rename_interruption(self):
        for marker in ("AFTER_OLD_RENAME","AFTER_NEW_RENAME"):
            # Each branch has independent last journal, first rollback terminates safely.
            def hook(phase,j):
                if phase==marker:raise Crash()
            self.engine=self.new(hook=hook)
            with self.assertRaises(Crash):self.run_apply()
            self.engine=self.new();r=self.engine.recover()
            self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertNotIn("restart",self.supervisor.calls)

    def test_interrupted_restart_request_not_repeated(self):
        def hook(phase,j):
            if phase=="RESTART_REQUESTED":raise Crash()
        self.engine=self.new(hook=hook)
        with self.assertRaises(Crash):self.run_apply()
        self.engine=self.new();r=self.engine.recover()
        self.assertEqual(r["phase"],"DEGRADED",r);self.assert_new()
        self.assertEqual(self.supervisor.calls.count("restart"),0)

    def test_interrupted_accepted_restart_resumes(self):
        def hook(phase,j):
            if phase=="RESTART_ACCEPTED":raise Crash()
        self.engine=self.new(hook=hook)
        with self.assertRaises(Crash):self.run_apply()
        self.assertEqual(self.supervisor.calls.count("restart"),1)
        self.engine=self.new();r=self.engine.recover()
        self.assertEqual(r["phase"],"COMPLETED",r);self.assert_new()
        self.assertEqual(self.supervisor.calls.count("restart"),1)

    def test_manual_rollback_after_success(self):
        r=self.run_apply();self.assertEqual(r["phase"],"COMPLETED",r)
        p=self.engine.rollback_preview();r=self.engine.rollback(p["plan_hash"])
        self.assertEqual(r["phase"],"ROLLED_BACK",r);self.assert_old()
        self.assertEqual(self.supervisor.calls.count("restart"),2)

    def test_backup_tamper_refuses_restore(self):
        def hook(phase,j):
            if phase=="AFTER_NEW_RENAME":raise Crash()
        self.engine=self.new(hook=hook)
        with self.assertRaises(Crash):self.run_apply()
        j=self.engine.read();(self.data/"transactions"/j["id"]/"backup"/A/"__init__.py").write_text("tampered=1")
        self.engine=self.new();r=self.engine.recover()
        self.assertEqual(r["phase"],"MANUAL_RECOVERY",r);self.assert_new()
        self.assertEqual(self.supervisor.calls.count("restart"),0)

    def test_local_symlink_and_traversal_refusal(self):
        (self.live/A/"evil.py").symlink_to(self.base/"secret")
        self.engine.sync();self.assertEqual(self.engine.installed[A]["state"],"UNSAFE_OR_INVALID")
        self.assertFalse(self.engine.preview()["ids"])
        e=copy.deepcopy(self.gh.cat);e["releases"][1]["files"][0]["path"]="../escape"
        with self.assertRaises(Rejected):validate_catalog(e,self.allowed)

    def test_duplicate_case_and_manifest_mismatch(self):
        e=copy.deepcopy(self.gh.cat);x=copy.deepcopy(e["releases"][1]["files"][0]);x["path"]=x["path"].upper();e["releases"][1]["files"].append(x)
        with self.assertRaises(Rejected):validate_catalog(e,self.allowed)
        e=self.gh.cat["releases"][1];b=canonical({"domain":B,"version":"1.0.1"})
        self.gh.files[e["id"]]["manifest.json"]=b
        e["manifest_sha256"]=hash_bytes(b)
        for f in e["files"]:
            if f["path"]=="manifest.json":f.update(size=len(b),sha256=hash_bytes(b),git_blob_sha=git_blob(b))
        r=self.run_apply();self.assertEqual(r["phase"],"ABORTED");self.assert_old()

    def test_dependency_closure_and_conflict(self):
        a0,a1=self.pairs;b0=release(B,"1.0.0");b1=release(B,"1.0.1","1.0.0",depends=[(A,"1.0.1")])
        self.install(b0);self.allowed.add(B)
        self.gh=FakeGH([a0,a1,b0,b1]);self.supervisor=FakeSupervisor(self.live);self.engine=self.new()
        self.engine.sync()
        p=self.engine.preview([B+"@1.0.1"]);self.assertEqual(p["ids"],[A+"@1.0.1",B+"@1.0.1"])
        r=self.engine.apply(p["plan_hash"],p["ids"]);self.assertEqual(r["phase"],"COMPLETED",r)
        self.assertEqual(self.supervisor.calls.count("restart"),1)

    def test_dependency_cycle_and_unavailable(self):
        a0,a1=self.pairs;b0=release(B,"1.0.0");b1=release(B,"1.0.1","1.0.0",depends=[(A,"1.0.1")])
        a1[0]["dependencies"]=[{"domain":B,"required_version":"1.0.1"}]
        self.install(b0);self.allowed.add(B)
        self.gh=FakeGH([a0,a1,b0,b1]);self.supervisor=FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
        with self.assertRaisesRegex(Rejected,"DEPENDENCY_CYCLE"):self.engine.preview([A+"@1.0.1"])
        self.gh.cat["releases"][3]["status"]="staging";self.engine.sync()
        p=self.engine.preview([A+"@1.0.1"])
        self.assertEqual(p["ids"],[A+"@1.0.1"])
        self.assertTrue(p["dependency_warnings"])

    def test_real_http_ingress_boundary_csrf_and_preview(self):
        ctl=Controller(self.engine)
        srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",))
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        url="http://127.0.0.1:"+str(srv.server_address[1])+"/"
        def post(**data):
            return urllib.request.urlopen(urllib.request.Request(url,data=urllib.parse.urlencode(data,doseq=True).encode()),timeout=10).read().decode()
        try:
            page=urllib.request.urlopen(url).read().decode()
            self.assertIn("TOFOS Updater",page)
            self.assertNotIn("https://github.com/settings/personal-access-tokens",page)
            with self.assertRaises(urllib.error.HTTPError) as err:post(action="sync",csrf="wrong")
            self.assertEqual(err.exception.code,400)
            ctl.engine.sync(); self.assertIn("Review",post(action="preview_all",csrf=ctl.csrf,auto_restart="yes"))
            token=ctl.preview_token;self.assertTrue(token)
            post(action="confirm",csrf=ctl.csrf,confirmation=token)
            deadline=time.monotonic()+5
            while ctl.running and time.monotonic()<deadline:time.sleep(0.01)
            self.assertEqual(self.engine.public_journal()["phase"],"COMPLETED")
            self.assert_new()
            with self.assertRaises(urllib.error.HTTPError):post(action="confirm",csrf=ctl.csrf,confirmation=token)
            self.assertEqual(self.supervisor.calls.count("restart"),1)
        finally:srv.shutdown();srv.server_close();thread.join()

if __name__=="__main__":unittest.main(verbosity=2)
