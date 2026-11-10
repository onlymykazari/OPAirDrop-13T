#!/usr/bin/env python3
"""Exercise provider release teardown: never force-stop a receiving Mosey process."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ProviderRelease(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.module = self.base / 'module'
        self.bin = self.module / 'bin'
        self.bin.mkdir(parents=True)
        self.state = self.base / 'state'
        self.state.mkdir()
        self.tools = self.base / 'tools'
        self.tools.mkdir()
        self.calls = self.base / 'calls'
        self.calls.write_text('')
        (self.tools / 'sh').symlink_to('/bin/sh')
        (self.tools / 'getprop').write_text('#!/bin/sh\necho "${RECEIVE_READY:-0}"\n')
        (self.tools / 'getprop').chmod(0o755)
        (self.tools / 'id').write_text('#!/bin/sh\necho 0\n')
        (self.tools / 'id').chmod(0o755)
        (self.tools / 'pidof').write_text('#!/bin/sh\necho 42\n')
        (self.tools / 'pidof').chmod(0o755)
        (self.bin / 'app-check.sh').write_text('#!/bin/sh\nexit 0\n')
        (self.bin / 'app-check.sh').chmod(0o755)
        (self.bin / 'common.sh').write_text(f'''STATE='{self.state}'
PKG=com.google.android.mosey
COMP=$PKG/.ExternalSharingService
SERVICE=test.native
init_state() {{ :; }}
same_boot() {{ [ -e "$1" ]; }}
pid_live() {{ return 0; }}
active_services() {{ printf 'ExternalSharingService\\napp=ProcessRecord\\nisFgsDelegate=true\\n'; }}
framework() {{ printf '%s\\n' "$*" >> '{self.calls}'; case "$*" in "service check "*) printf ': found\\n';; esac; }}
''')
        (self.bin / 'transfer-idle.sh').write_text('#!/bin/sh\nexit "${TRANSFER_BUSY:-0}"\n')
        (self.bin / 'transfer-idle.sh').chmod(0o755)
        script = (ROOT / 'module/bin/provider.sh').read_text().replace('/system/bin/', str(self.tools) + '/')
        self.script = self.bin / 'provider.sh'
        self.script.write_text(script)
        self.env = dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ['PATH'])

    def release(self, ready='0', busy='0'):
        self.calls.write_text('')
        self.env['RECEIVE_READY'] = ready
        self.env['TRANSFER_BUSY'] = busy
        result = subprocess.run(['sh', str(self.script), 'release'], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result, self.calls.read_text()

    def test_active_receive_keeps_the_process_alive(self):
        result, calls = self.release(ready='1')
        # Disabling the package would also stop it, so nothing may be torn down.
        self.assertEqual(calls.strip(), '')
        self.assertIn('retained', result.stdout)

    def test_idle_session_releases_the_process(self):
        _, calls = self.release(ready='0', busy='0')
        self.assertIn('force-stop --user 0 com.google.android.mosey', calls)

    def test_busy_transfer_keeps_the_process_alive(self):
        result, calls = self.release(ready='0', busy='9')
        self.assertEqual(calls.strip(), '')
        self.assertIn('retained', result.stdout)

    def test_ensure_clears_the_stopped_state_left_by_release(self):
        self.calls.write_text('')
        result = subprocess.run(['sh', str(self.script), 'ensure'], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('pm unstop --user 0 com.google.android.mosey', self.calls.read_text())
        self.assertIn('PROVIDER_READY', result.stdout)

    def test_owned_delegate_is_released(self):
        (self.state / 'delegate-owned').write_text('boot')
        _, calls = self.release(ready='0')
        self.assertIn('set-foreground-service-delegate --user 0 com.google.android.mosey stop', calls)
        self.assertFalse((self.state / 'delegate-owned').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
