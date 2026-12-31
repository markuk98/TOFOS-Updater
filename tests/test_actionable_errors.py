"""V1.23 real bounded runtime and planner explanation contract; synthetic HTTP only."""
import unittest
from datetime import datetime,timezone
from catalog import Rejected,explain_rejection,build_plan
from clients import Supervisor,HTTPFailure
from transaction import Engine
from test_clients import FakeHTTP
from test_updater import release,CORE
from server import esc
ACCOUNTING={"domain":"tofos_accounting_v4","runtime_entity":"sensor.tofos_accounting_status","runtime_version":"4.22.18","runtime_states":["RUNNING","READY"]}
PATH="/core/api/states/sensor.tofos_accounting_status"
class RuntimeExplanations(unittest.TestCase):
    def setUp(self):
        self.supervisor=Supervisor("NEVER_DISPLAY_THIS_TOKEN")
        self.engine=object.__new__(Engine);self.engine.supervisor=self.supervisor
        self.cfg={"components":[ACCOUNTING["domain"]]}
        self.raw={"state":"SOURCE_MISSING","attributes":{"version":"4.22.18","last_error":"NEVER_DISPLAY_THIS_TOKEN"},"last_updated":"2026-12-29T12:30:00Z"}
        self.supervisor.http=FakeHTTP({PATH:self.raw})
    def refusal(self,state="RUNNING",cfg=None,code="ORIGINAL_RUNTIME_NOT_VERIFIED"):
        with self.assertRaisesRegex(Rejected,code) as err:
            self.engine._require_runtime(ACCOUNTING,self.cfg if cfg is None else cfg,state,code)
        return explain_rejection(err.exception)
    def test_accounting_startup_actual_observed_and_wait(self):
        message=self.refusal()
        for part in ("SOURCE_MISSING","4.22.18","2026-12-29T12:30:00+00:00","next actual ten-minute sample","No additional restart","NOT_READY"):
            self.assertIn(part,message)
        self.assertNotIn("NEVER_DISPLAY_THIS_TOKEN",message)
        self.assertEqual(len(self.supervisor.http.calls),1)
    def test_unknown_redacted_version_invalid_and_absent(self):
        self.raw["state"]="NEVER_DISPLAY_THIS_TOKEN";self.raw["attributes"]["version"]="NEVER_DISPLAY_THIS_TOKEN"
        msg=self.refusal(code="DEPENDENCY_RUNTIME_NOT_VERIFIED")
        self.assertNotIn("NEVER_DISPLAY_THIS_TOKEN",msg);self.assertNotIn("ten-minute sample",msg)
        self.assertIn("redacted",msg);self.assertIn("unverified",msg)
        msg=self.refusal(cfg={"components":[]})
        self.assertIn("NOT_LOADED",msg);self.assertIn("not loaded",msg)
        self.assertIn("CORE_STARTING",self.refusal(state="STARTING"))
        self.assertEqual(len(self.supervisor.http.calls),1)
    def test_version_and_http_failure_then_healthy(self):
        self.raw["state"]="RUNNING";self.raw["attributes"]["version"]="4.22.17"
        msg=self.refusal()
        self.assertIn("VERSION_MISMATCH",msg);self.assertIn("4.22.17",msg)
        self.supervisor.http.answers[PATH]=HTTPFailure("HTTP_REFUSED",404)
        self.assertIn("HTTP_REFUSED (404)",self.refusal())
        self.raw["attributes"]["version"]="4.22.18";self.supervisor.http.answers[PATH]=self.raw
        self.engine._require_runtime(ACCOUNTING,self.cfg,"RUNNING","ORIGINAL_RUNTIME_NOT_VERIFIED")
    def test_unavailable_has_no_invented_sample_time(self):
        self.raw["state"]="unavailable";self.raw["last_updated"]="not a time"
        msg=self.refusal()
        self.assertIn("unavailable",msg);self.assertIn("last source update: not verified",msg);self.assertNotIn("ten-minute",msg)
class PlannerExplanations(unittest.TestCase):
    def test_local_drift_group_and_reverse_conflict(self):
        a0,_=release("tofos_a","1.0.0");a1,_=release("tofos_a","1.0.1","1.0.0")
        b0,_=release("tofos_b","1.0.0");b1,_=release("tofos_b","1.0.1","1.0.0")
        a1["dependencies"]=[{"domain":"tofos_b","required_version":"1.0.1"}]
        entries={x["id"]:x for x in (a0,a1,b0,b1)}
        inst={"tofos_a":{"installed_version":"1.0.0","state":"DRIFT_OR_UNKNOWN","version_match_id":a0["id"]},"tofos_b":{"installed_version":"1.0.0","state":"MATCHED","match_id":b0["id"]}}
        with self.assertRaisesRegex(Rejected,"LOCAL_BASELINE_SINGLE_ONLY") as err:
            build_plan(entries,inst,CORE,[a1["id"]])
        msg=explain_rejection(err.exception)
        self.assertIn("Review warning",msg);self.assertIn(b1["id"],msg);self.assertIn("Tick every",msg)
        self.assertEqual(build_plan(entries,inst,CORE,[a1["id"],b1["id"]]),[b1["id"],a1["id"]])
        a0["dependencies"]=[{"domain":"tofos_b","required_version":"1.0.0"}]
        with self.assertRaisesRegex(Rejected,"INSTALLED_CONSUMER_DEPENDENCY_CONFLICT") as err:
            build_plan(entries,inst,CORE,[b1["id"]])
        self.assertIn("tofos_a 1.0.0 requires tofos_b 1.0.0",explain_rejection(err.exception))

class HTTPEntryPoint(unittest.TestCase):
    def test_actual_ingress_preview_and_apply_refusals(self):
        from test_updater import UpdaterTests,A
        from server import Controller,Server
        import urllib.request,urllib.parse,threading,time
        fixture=UpdaterTests();fixture.setUp()
        srv=None
        try:
            fixture.engine.sync()
            ctl=Controller(fixture.engine);srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",))
            worker=threading.Thread(target=srv.serve_forever,daemon=True);worker.start()
            url="http://127.0.0.1:"+str(srv.server_address[1])+"/"
            def post(**data):
                return urllib.request.urlopen(urllib.request.Request(url,data=urllib.parse.urlencode({"csrf":ctl.csrf,**data},doseq=True).encode()),timeout=10).read().decode()
            target=A+"@1.0.1"
            (fixture.live/A/"local.py").write_text("x=1")
            page=post(action="preview_selected",selected=[target],auto_restart="yes")
            self.assertIn("Review local differences or setup requirements",page);self.assertIn("Local file comparison",page)
            post(action="cancel")
            fixture.supervisor.runtime_probe_observation=lambda *args:("NOT_READY",{"state":"STARTING","version":"1.0.0","checked_at":"2026-12-29T12:30:00Z"})
            page=post(action="preview_selected",selected=[target])
            self.assertIn("runtime health/identity warning",page);self.assertIn("NOT_READY",page)
            self.assertIn("observed 1.0.0; health STARTING",page)
            self.assertIn('role="status"',page)
            self.assertIsNotNone(ctl.preview)
            post(action="cancel")
            # Exact selection remains available even if the runtime identity
            # warning changes before apply. Files are staged, not restarted.
            (fixture.live/A/"local.py").unlink()
            fixture.engine.sync()
            fixture.supervisor.runtime_probe_observation=lambda *args:("VERSION_MISMATCH",{"version":"9.9.9","state":"RUNNING"})
            post(action="preview_selected",selected=[target])
            self.assertIsNotNone(ctl.preview_token)
            post(action="confirm",confirmation=ctl.preview_token)
            deadline=time.monotonic()+5
            while ctl.running and time.monotonic()<deadline:time.sleep(.01)
            page=urllib.request.urlopen(url).read().decode()
            self.assertIn("RESTART_PENDING",page)
            self.assertIn("VERSION_MISMATCH",fixture.engine.public_journal()["runtime_warnings"][A])
            self.assertNotIn("restart",fixture.supervisor.calls)
            self.assertEqual(fixture.engine.public_journal()["phase"],"RESTART_PENDING")
        finally:
            if srv:srv.shutdown();srv.server_close();worker.join()
            fixture.tearDown()
