"""Deferred restart tests use isolated local dirs; no live HA mutations."""
import threading,time,urllib.request,urllib.parse,urllib.error,unittest
import test_updater as t
from test_canary import CanaryTests
from catalog import *
from canary import CANARY_DOMAIN,CANARY_TARGET
from server import Controller,Server
from transaction import Engine
def deferred(self):
    self.engine.sync();p=self.engine.preview(auto_restart=False)
    r=self.engine.apply(p["plan_hash"],p["ids"],auto_restart=False)
    self.assertEqual(r["phase"],"RESTART_PENDING",r)
    self.assert_new();self.assertEqual(self.supervisor.actual[t.A],"1.0.0")
    self.assertNotIn("restart",self.supervisor.calls)
    return r

def test_deferred_durable_and_restart(self):
    r=deferred(self);self.engine=self.new()
    self.assertEqual(self.engine.recover()["phase"],"RESTART_PENDING")
    self.engine.sync()
    with self.assertRaisesRegex(Rejected,"PREVIOUS_TRANSACTION"):self.engine.preview()
    p=self.engine.pending_preview("restart");result=self.engine.pending_action(p["plan_hash"],"restart")
    self.assertEqual(result["phase"],"COMPLETED",result)
    self.assertEqual(self.supervisor.calls.count("restart"),1)
    with self.assertRaisesRegex(Rejected,"NO_PENDING_RESTART"):self.engine.pending_action(p["plan_hash"],"restart")
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_deferred_cancel(self):
    deferred(self);p=self.engine.pending_preview("cancel")
    r=self.engine.pending_action(p["plan_hash"],"cancel")
    self.assertEqual(r["phase"],"ROLLED_BACK");self.assert_old()
    self.assertNotIn("restart",self.supervisor.calls)

def test_deferred_external_activation(self):
    deferred(self);p=self.engine.pending_preview("restart")
    self.supervisor.actual[t.A]="1.0.1"
    r=self.engine.pending_action(p["plan_hash"],"restart")
    self.assertEqual(r["phase"],"COMPLETED",r);self.assertNotIn("restart",self.supervisor.calls)

def test_deferred_old_runtime_and_unknown_wait(self):
    deferred(self);self.supervisor.state="STARTING"
    self.assertEqual(self.engine.recover()["phase"],"RESTART_PENDING")
    self.supervisor.state="RUNNING";self.supervisor.actual[t.A]="unknown"
    self.assertEqual(self.engine.pending_status()["phase"],"MANUAL_RECOVERY")
    self.assertNotIn("restart",self.supervisor.calls)

def test_pending_file_and_config_drift(self):
    deferred(self);p=self.engine.pending_preview("restart")
    self.supervisor.checks=["FAIL"]
    self.assertEqual(self.engine.pending_action(p["plan_hash"],"restart")["phase"],"MANUAL_RECOVERY")
    self.assertNotIn("restart",self.supervisor.calls)

def test_pending_tampered_file_no_restart(self):
    deferred(self);p=self.engine.pending_preview("restart")
    (self.live/t.A/"extra.py").write_text("x=1")
    self.assertEqual(self.engine.pending_action(p["plan_hash"],"restart")["phase"],"MANUAL_RECOVERY")
    self.assertNotIn("restart",self.supervisor.calls)

def test_plan_policy_hash_and_pending_scope(self):
    self.engine.sync();p=self.engine.preview(auto_restart=False)
    with self.assertRaisesRegex(Rejected,"STALE_OR_EMPTY_PLAN"):
        self.engine.apply(p["plan_hash"],p["ids"],auto_restart=True)
    self.assert_old();deferred(self)
    p=self.engine.pending_preview("restart")
    with self.assertRaisesRegex(Rejected,"STALE_PENDING_PLAN"):
        self.engine.pending_action(p["plan_hash"],"cancel")
    self.assertNotIn("restart",self.supervisor.calls)
    self.engine=self.new(apply=False)
    with self.assertRaisesRegex(Rejected,"APPLY_DISABLED"):
        self.engine.pending_action(p["plan_hash"],"restart")

def test_pending_ambiguous_restart(self):
    deferred(self);p=self.engine.pending_preview("restart");self.supervisor.restarts=["AMBIGUOUS"]
    r=self.engine.pending_action(p["plan_hash"],"restart")
    self.assertEqual(r["phase"],"DEGRADED");self.engine.recover()
    self.assertEqual(self.supervisor.calls.count("restart"),1)

def test_deferred_http(self):
    self.ordinary();ctl=Controller(self.engine)
    srv=Server(("127.0.0.1",0),ctl,allowed_peers=("127.0.0.1",));thr=threading.Thread(target=srv.serve_forever,daemon=True);thr.start()
    url="http://127.0.0.1:"+str(srv.server_address[1])+"/"
    def post(**kw):
        res=urllib.request.urlopen(urllib.request.Request(url,data=urllib.parse.urlencode(dict(csrf=ctl.csrf,**kw),doseq=True).encode()),timeout=10)
        return res.read().decode()
    def done():
        deadline=time.monotonic()+5
        while ctl.running and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(ctl.running)
    try:
        page=urllib.request.urlopen(url).read().decode()
        self.assertNotIn('name="auto_restart" value="yes">',page)
        self.assertIn("position:sticky",page)
        self.assertIn("sessionStorage",page)
        self.assertIn("Managed with updates",page)
        self.assertIn("Verify release files",page)
        page=post(action="preview_selected",selected=CANARY_TARGET)
        self.assertIn("Unchecked: restart manually.",page)
        self.assertIn('name="auto_restart" value="yes">',page)
        token=ctl.preview_token
        post(action="confirm",confirmation=token);done()
        self.assertEqual(self.engine.public_journal()["phase"],"RESTART_PENDING")
        self.assertNotIn("restart",self.sup.calls)
        page=urllib.request.urlopen(url).read().decode()
        self.assertIn("Restart pending",page);self.assertIn("Last update: RESTART_PENDING",page)
        self.assertNotIn("Preview update</button>",page)
        self.assertEqual(page.count('value="preview_pending_restart_top"'),1)
        page=post(action="preview_pending_restart_status");self.assertIn("Restart Home Assistant now?",page);self.assertIn("Restart HA now",page)
        post(action="confirm",confirmation=ctl.preview_token);done()
        self.assertEqual(self.engine.public_journal()["phase"],"COMPLETED")
        self.assertEqual(self.sup.calls.count("restart"),1)
        self.assertEqual(self.sup.actual[CANARY_DOMAIN],"1.0.2")
    finally:srv.shutdown();srv.server_close();thr.join()

for fn in [test_deferred_durable_and_restart,test_deferred_cancel,test_deferred_external_activation,test_deferred_old_runtime_and_unknown_wait,test_pending_file_and_config_drift,test_pending_tampered_file_no_restart,test_plan_policy_hash_and_pending_scope,test_pending_ambiguous_restart]:
    setattr(t.UpdaterTests,fn.__name__,fn)
class PendingHTTP(unittest.TestCase):
    setUp=CanaryTests.setUp
    tearDown=CanaryTests.tearDown
    make=CanaryTests.make
    ordinary=CanaryTests.ordinary
    test_deferred_http=test_deferred_http
del CanaryTests
