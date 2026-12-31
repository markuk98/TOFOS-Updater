"""Journal-only auto-recheck exercised through engine and Controller job entrypoint."""
import time, copy
from datetime import datetime, timezone, timedelta
import test_updater as t
from transaction import durable_write, AUTO_RECHECK_LIMIT
from catalog import canonical, scan_tree
from server import Controller

A=t.A

def ambiguous(self):
    self.supervisor.restarts=['AMBIGUOUS']
    j=self.run_apply()
    self.assertEqual(j['phase'],'DEGRADED')
    return j

def age(self, attempts=None):
    j=self.engine.read();rec=j['automatic_verification'];rec['last_checked']=(datetime.now(timezone.utc)-timedelta(seconds=31)).isoformat()
    if attempts is not None:rec['attempts']=attempts
    durable_write(self.engine.active,canonical(j));return j

def test_auto_ambiguous_late_ready(self):
    old=ambiguous(self);before=scan_tree(self.live/A)
    first=self.engine.automatic_recheck();self.assertEqual(first['automatic_verification']['status'],'WAITING')
    self.assertEqual(first['automatic_verification']['reason'],'INSTALLED_RUNTIME_NOT_VERIFIED:'+A+':VERSION_MISMATCH')
    self.assertFalse(self.engine.automatic_verification_due())
    age(self);self.supervisor.actual[A]='1.0.1';ctl=Controller(self.engine)
    self.assertTrue(ctl.automatic_recheck_tick());end=time.monotonic()+4
    while ctl.running and time.monotonic()<end:time.sleep(.01)
    j=self.engine.public_journal();self.assertEqual(j['phase'],'COMPLETED');self.assertEqual(j['id'],old['id'])
    self.assertEqual(j['activation_evidence'],'TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN')
    self.assertEqual(j['automatic_verification']['attempts'],2)
    self.assertNotIn('RESTART_ACCEPTED',[x['phase'] for x in j['events']])
    self.assertEqual(scan_tree(self.live/A),before);self.assertEqual(self.supervisor.calls.count('restart'),1)
    self.assertEqual(scan_tree(self.data/'transactions'/old['id']/'backup'/A),self.original)
    self.assertFalse(ctl.automatic_recheck_tick())

def test_auto_accepted_runtime_delayed(self):
    normal=self.supervisor.runtime_probe
    def probe(e,cfg,not_before=None):
        v=normal(e,cfg,not_before)
        return 'NOT_READY' if e['runtime_version']=='1.0.1' else v
    self.supervisor.runtime_probe=probe
    r=self.run_apply();self.assertEqual(r['phase'],'COMPLETED');self.assertTrue(r['runtime_unverified'])
    j=self.engine.read();j.pop("runtime_unverified",None);j.pop("activation_evidence",None)
    self.engine._write(j,"DEGRADED","Legacy updater journal awaiting runtime review")
    result=self.engine.automatic_recheck();self.assertEqual(result['phase'],'DEGRADED');self.assertEqual(result['automatic_verification']['status'],'WAITING')
    age(self);self.supervisor.runtime_probe=normal
    self.assertEqual(self.engine.automatic_recheck()['phase'],'COMPLETED')
    self.assertEqual(self.supervisor.calls.count('restart'),1)

def test_auto_unknown_health_eventually_recovers(self):
    self.supervisor.states=['UNKNOWN'];self.assertEqual(self.run_apply()['phase'],'MANUAL_RECOVERY')
    self.assertEqual(self.engine.automatic_recheck()['automatic_verification']['status'],'WAITING')
    age(self);self.supervisor.state='RUNNING';self.assertEqual(self.engine.automatic_recheck()['phase'],'COMPLETED')
    self.assertEqual(self.supervisor.calls.count('restart'),1)

def test_auto_hard_file_and_backup_failure(self):
    j=ambiguous(self);self.supervisor.actual[A]='1.0.1';(self.live/A/'extra.py').write_text('changed')
    v=self.engine.automatic_recheck();self.assertEqual(v['automatic_verification']['status'],'BLOCKED');self.assertEqual(v['automatic_verification']['reason'],'PENDING_TARGET_CHANGED:'+A)
    self.assertEqual(v['phase'],'DEGRADED');self.assertFalse(self.engine.automatic_verification_due());self.assertEqual(self.supervisor.calls.count('restart'),1)

def test_auto_withdrawn_release_stays_locked(self):
    ambiguous(self);self.supervisor.actual[A]='1.0.1';self.gh.cat['releases'][1]['status']='withdrawn'
    v=self.engine.automatic_recheck();self.assertEqual(v['automatic_verification']['status'],'BLOCKED');self.assertEqual(v['automatic_verification']['reason'],'PENDING_RELEASE_NOT_APPROVED');self.assertEqual(v['phase'],'DEGRADED')

def test_auto_failed_config_not_dismissed(self):
    ambiguous(self);self.supervisor.actual[A]='1.0.1';self.supervisor.checks=['FAIL']
    v=self.engine.automatic_recheck();self.assertEqual(v['automatic_verification']['status'],'BLOCKED');self.assertEqual(v['automatic_verification']['reason'],'CONFIGURATION_CHECK_FAILED');self.assertEqual(v['phase'],'DEGRADED')

def test_auto_exhaustion_persists_across_process_restart(self):
    ambiguous(self);self.engine.automatic_recheck();age(self,AUTO_RECHECK_LIMIT-1)
    v=self.engine.automatic_recheck();self.assertEqual(v['automatic_verification']['status'],'EXHAUSTED');self.engine=self.new();self.assertFalse(self.engine.automatic_verification_due());self.assertEqual(self.engine.read()['phase'],'DEGRADED')

def test_auto_skip_operator_review_and_rollback(self):
    ambiguous(self);ctl=Controller(self.engine);ctl.preview={'kind':'keep'};self.assertFalse(ctl.automatic_recheck_tick());self.assertIsNone(self.engine.public_journal()['automatic_verification'])
    j=self.engine.read();self.engine._write(j,'MANUAL_RECOVERY','Original files restored after interruption; inspect Core before manual restart');self.assertFalse(self.engine.automatic_verification_due())

def test_auto_ui_shows_reason_and_progress(self):
    ambiguous(self);self.engine.automatic_recheck();ctl=Controller(self.engine);page=ctl.render().decode()
    self.assertIn('Waiting for Core and component verification',page);self.assertIn('check 1 / 20',page);self.assertIn('VERSION_MISMATCH',page);self.assertIn('Copy error',page)
    self.assertIn('Update selection locked',page)

def test_auto_recheck_rejects_drift_during_config_check(self):
    ambiguous(self);self.supervisor.actual[A]='1.0.1'
    def check():
        (self.live/A/'unexpected.py').write_text('drift')
        return 'PASS'
    self.supervisor.check=check
    v=self.engine.automatic_recheck();self.assertEqual(v['phase'],'DEGRADED');self.assertEqual(v['automatic_verification']['status'],'BLOCKED')

def test_auto_recheck_rejects_stale_target_evidence(self):
    ambiguous(self);self.supervisor.actual[A]='1.0.1';normal=self.supervisor.runtime_probe
    self.supervisor.runtime_probe=lambda e,cfg,not_before=None:'STALE_RUNTIME' if not_before else normal(e,cfg,not_before)
    v=self.engine.automatic_recheck();self.assertEqual(v['phase'],'DEGRADED');self.assertEqual(v['automatic_verification']['status'],'WAITING');self.assertIn('STALE_RUNTIME',v['automatic_verification']['reason'])

for fn in list(globals().values()):
    if callable(fn) and getattr(fn,'__name__','').startswith('test_auto_'):setattr(t.UpdaterTests,fn.__name__,fn)
