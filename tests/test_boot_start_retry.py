#!/usr/bin/env python3
"""Exercise the bounded boot-start retry state machine with a scripted control.sh."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BootStartRetry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.module = self.base / 'module'
        self.bin = self.module / 'bin'
        self.bin.mkdir(parents=True)
        self.state = self.base / 'state'
        self.state.mkdir()
        (self.state / 'autostart').touch()
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        # Boot candidates: unlocked by default, so retries do not wait.
        (self.base / 'unlocked').write_text('true')
        dispatch = self.tools / 'dispatch.py'
        dispatch.write_text('''#!/usr/bin/env python3
import os, pathlib, sys
base=pathlib.Path(os.environ['BOOT_TEST']);name=pathlib.Path(sys.argv[0]).name;a=sys.argv[1:]
if name=='getprop':
    if a[0]=='sys.user.0.ce_available':
        print((base/'unlocked').read_text().strip())
    elif a[0]=='sys.boot_completed':
        print('1')
elif name=='dumpsys':
    print('State: RUNNING_UNLOCKED' if (base/'unlocked').read_text().strip()=='true' else 'State: RUNNING_LOCKED')
elif name=='sleep':
    slept=base/'slept'
    with slept.open('a') as out:out.write((a[0] if a else '')+'\\n')
    if (base/'user-stop').exists():(base/'state/boot-retry-active').unlink(missing_ok=True)
    unlock_after=base/'unlock-after'
    if unlock_after.exists() and len(slept.read_text().splitlines()) >= int(unlock_after.read_text().strip()):
        (base/'unlocked').write_text('true')
elif name=='timeout':
    os.execvp('/bin/sh', ['/bin/sh','-c','shift; exec "$@"','timeout',*a])
elif name=='log':
    pass
else:
    raise RuntimeError((name,a))
''')
        dispatch.chmod(0o755)
        for name in ('getprop', 'dumpsys', 'sleep', 'timeout', 'log'):
            (self.tools / name).symlink_to(dispatch)
        (self.tools / 'sh').symlink_to('/bin/sh')
        (self.base / 'codes').write_text('')
        (self.base / 'attempts').write_text('0')
        self.control = self.bin / 'control.sh'
        self.control.write_text('''#!/bin/sh
base=$BOOT_TEST
n=$(cat "$base/attempts" 2>/dev/null || echo 0)
n=$((n+1));printf '%s' "$n" > "$base/attempts"
code=$(sed -n "${n}p" "$base/codes" 2>/dev/null)
case "$code" in ''|*[!0-9]*) code=0;; esac
if [ "$code" != 0 ] && [ -e "$base/rollback-incomplete" ];then
    touch "$base/state/qca-swapped"
fi
exit "$code"
''')
        self.common = self.base / 'common.sh'
        code = (ROOT / 'module/bin/common.sh').read_text()
        code = code.replace('STATE=/data/adb/opairshare', "STATE='" + str(self.state) + "'")
        code = code.replace('/proc/uptime', str(self.base / 'uptime'))
        (self.base / 'uptime').write_text('42.125 10.00\n')
        self.common.write_text(code.replace('/system/bin/', str(self.tools) + '/'))
        self.env = dict(os.environ, BOOT_TEST=str(self.base), PATH=str(self.tools) + os.pathsep + os.environ['PATH'])

    def run_retry(self, codes, attempts=3):
        (self.base / 'codes').write_text('\n'.join(str(c) for c in codes) + '\n')
        (self.base / 'attempts').write_text('0')
        script = '''MODDIR=$1/module
. "$1/common.sh"
boot_start_with_retries "$2"
echo "rc=$?"
'''
        return subprocess.run(['sh', '-c', script, 'boot-test', str(self.base), str(attempts)],
                              env=self.env, capture_output=True, text=True, timeout=30)

    def attempt_count(self):
        return int((self.base / 'attempts').read_text().strip() or '0')

    def log_text(self):
        return (self.state / 'boot-start.log').read_text()

    def test_first_attempt_success_leaves_no_markers(self):
        result = self.run_retry([0])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('rc=0', result.stdout)
        self.assertEqual(self.attempt_count(), 1)
        self.assertFalse((self.state / 'disabled').exists())
        self.assertFalse((self.state / 'boot-retry-active').exists())

    def test_transient_provider_failure_retries_after_unlock(self):
        result = self.run_retry([6, 0])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('rc=0', result.stdout)
        self.assertEqual(self.attempt_count(), 2)
        self.assertFalse((self.state / 'disabled').exists())
        self.assertFalse((self.state / 'boot-retry-active').exists())
        log = self.log_text()
        self.assertIn('boot start attempt 1 failed rc=6', log)
        self.assertIn('retrying boot start in 15s', log)

    def test_deterministic_failure_is_not_retried(self):
        result = self.run_retry([3, 0])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('rc=3', result.stdout)
        self.assertEqual(self.attempt_count(), 1)
        self.assertTrue((self.state / 'disabled').exists())
        self.assertIn('non-transient error', self.log_text())

    def test_incomplete_rollback_is_not_retried(self):
        (self.base / 'rollback-incomplete').touch()
        result = self.run_retry([6, 0])
        self.assertIn('rc=6', result.stdout)
        self.assertEqual(self.attempt_count(), 1)
        self.assertTrue((self.state / 'disabled').exists())
        self.assertIn('rollback incomplete', self.log_text())

    def test_attempts_are_bounded(self):
        result = self.run_retry([6, 6, 6], attempts=3)
        self.assertIn('rc=6', result.stdout)
        self.assertEqual(self.attempt_count(), 3)
        self.assertTrue((self.state / 'disabled').exists())
        self.assertFalse((self.state / 'boot-retry-active').exists())

    def test_explicit_stop_cancels_pending_retries(self):
        # A stop arriving while the retry is waiting for unlock cancels it.
        (self.base / 'unlocked').write_text('false')
        (self.base / 'user-stop').touch()
        result = self.run_retry([6, 6, 6])
        self.assertIn('rc=6', result.stdout)
        self.assertEqual(self.attempt_count(), 1)
        self.assertTrue((self.state / 'disabled').exists())
        self.assertIn('boot retry cancelled', self.log_text())

    def test_locked_boot_waits_for_unlock_before_retrying(self):
        # Locked at the first probe, unlocked after two poll intervals.
        (self.base / 'unlocked').write_text('false')
        (self.base / 'unlock-after').write_text('2')
        result = self.run_retry([6, 0])
        self.assertIn('rc=0', result.stdout)
        self.assertEqual(self.attempt_count(), 2)
        self.assertFalse((self.state / 'disabled').exists())
        self.assertEqual((self.base / 'slept').read_text().split()[:2], ['5', '5'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
