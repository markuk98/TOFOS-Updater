"""Exact version summary UI, real Controller preview with isolated mock HA."""
import unittest
import test_updater as t
from server import Controller,reviewed_versions_html,CSS

class SummaryTests(unittest.TestCase):
    def test_controlled_and_escaped_rows(self):
        data=[{"domain":"x","from":None,"to":"1.0.2","original_absent":True,"unconfigured_install":{"test":True}},
              {"domain":"y","from":"1.0.1","to":"1.0.2","local_dependencies":[{"domain":"x"}]}]
        out=reviewed_versions_html(data,{"x@1.0.2":{"name":"TOFOS <x>"}})
        self.assertEqual(out.count('aria-label="Explicit review required"'),2)
        self.assertIn('Not installed → V1.00.02',out)
        self.assertIn('&lt;x&gt;',out);self.assertNotIn('<x>',out)
        self.assertNotIn('aria-label="Plan checked"',out)

def test_review_summary_exact_batch(self):
    b0=t.release(t.B,"1.0.0");b1=t.release(t.B,"1.0.1","1.0.0",depends=[(t.A,"1.0.1")])
    self.install(b0);self.allowed.add(t.B)
    self.gh.cat["releases"] += [b0[0],b1[0]]
    self.gh.files.update({b0[0]["id"]:b0[1],b1[0]["id"]:b1[1]})
    self.supervisor=t.FakeSupervisor(self.live);self.engine=self.new();self.engine.sync()
    ctl=Controller(self.engine)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[t.A+"@1.0.1",b1[0]["id"]]})
    page=ctl.render().decode();summary=page.split('id="review-versions"',1)[1].split('</section>',1)[0]
    self.assertEqual(ctl.preview["ids"],[t.A+"@1.0.1",t.B+"@1.0.1"])
    self.assertEqual(summary.count('aria-label="Warning to review"'),2)
    self.assertEqual(summary.count('V1.00.00 → V1.00.01'),2)
    self.assertLess(summary.index(t.A),summary.index(t.B))
    self.assertIn('not installed yet',summary)
    self.assertLess(page.index('id="review-versions"'),page.index('Confirm exact plan</button>'))
    self.assertIn('<details class="review-technical">',page)
    self.assertIn('2 non-cache files will be removed',page)
    self.assertIn('id="job-status-dock"',page);self.assertIn('Issue · review warnings',page)
    self.assertIn('position:fixed;inset-inline:0;bottom:0',CSS)
    self.assertIsNone(self.engine.public_journal())
    self.assertNotIn("restart",self.supervisor.calls)
    ctl.post({"csrf":[ctl.csrf],"action":["cancel"]})
    self.assertNotIn('id="review-versions"',ctl.render().decode())

def test_controlled_details_stay_open(self):
    (self.live/t.A/"local.py").write_text("x=1")
    self.engine.sync();ctl=Controller(self.engine)
    ctl.post({"csrf":[ctl.csrf],"action":["preview_selected"],"selected":[t.A+"@1.0.1"]})
    page=ctl.render().decode()
    self.assertIn('<details class="review-technical" open>',page)
    self.assertIn('aria-label="Explicit review required"',page)
    self.assertIn('you choose whether to restart now or later',page)
    self.assertNotIn("restart",self.supervisor.calls)

t.UpdaterTests.test_review_summary_exact_batch=test_review_summary_exact_batch
t.UpdaterTests.test_controlled_details_stay_open=test_controlled_details_stay_open
