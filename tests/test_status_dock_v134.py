"""One job-status presenter, tested through actual Controller and read-only mock jobs."""
import unittest,threading,time
from server import dock_status,dock_html,Controller,CSS
import test_updater as t
class DockPresentation(unittest.TestCase):
    def status(self,message="Completed",label=None,running=False,preview=None,j=None,scheduled=False,err=None,result="",failed=False):
        return dock_status(message,label,running,preview,j,scheduled,err,result,failed)
    def test_all_busy_jobs_single_running_tone(self):
        for label in ("Sync catalogue","Verify release files","Install selected releases","Restart HA","Rollback","Automatic verification"):
            tone,title,summary,body=self.status(label=label,running=True,j={"phase":"CHECKING"})
            self.assertEqual((tone,title),("running","Running"));self.assertIn(label,summary)
            html=dock_html((tone,title,summary,body),None,{})
            self.assertIn('id="job-status-dock"',html);self.assertIn('class="dock-progress"',html)
            self.assertGreater(html.index('dock-progress'),html.index('</details>'))
    def test_waiting_error_and_complete_distinct(self):
        self.assertEqual(self.status(j={"phase":"RESTART_PENDING"})[:2],("waiting","Restart pending"))
        self.assertEqual(self.status(j={"phase":"DEGRADED"},scheduled=True)[:2],("waiting","Verifying"))
        self.assertEqual(self.status(j={"phase":"MANUAL_RECOVERY"})[:2],("error","Recovery required"))
        self.assertEqual(self.status(label="Verify release files")[:2],("success","Complete"))
        self.assertEqual(self.status(preview={"kind":"apply"})[:2],("waiting","Review ready"))
        self.assertEqual(self.status(err="specific block")[:2],("error","Action needed"))
        self.assertEqual(self.status(result="cancelled")[:2],("idle","Cancelled"))
    def test_fixed_bottom_safe_area_and_copy(self):
        self.assertIn("position:fixed;inset-inline:0;bottom:0",CSS)
        self.assertIn("padding-bottom:calc(116px + env(safe-area-inset-bottom,0px))",CSS)
        html=dock_html(self.status(err="copy",message="Specific error"),"COPYABLE",{"phase":"DEGRADED"})
        self.assertIn('COPYABLE',html);self.assertIn("job-status-details",html);self.assertIn("aria-live",html)
def test_status_dock_actual_sync_job(self):
    self.engine.sync();ctl=Controller(self.engine)
    gate=threading.Event();normal=self.engine.sync
    def slow():
        gate.wait(2);return normal()
    self.engine.sync=slow
    ctl.post({"csrf":[ctl.csrf],"action":["sync"]})
    page=ctl.render().decode()
    self.assertEqual(page.count('id="job-status-dock"'),1)
    self.assertIn('job-dock dock-running',page);self.assertIn('Sync catalogue</span>',page)
    self.assertNotIn('A job is running. You can leave this page.',page)
    gate.set();end=time.monotonic()+4
    while ctl.running and time.monotonic()<end:time.sleep(.01)
    page=ctl.render().decode();self.assertIn('job-dock dock-success',page);self.assertIn('Sync catalogue</span>',page)
    self.assertNotIn("restart",self.supervisor.calls)
t.UpdaterTests.test_status_dock_actual_sync_job=test_status_dock_actual_sync_job
