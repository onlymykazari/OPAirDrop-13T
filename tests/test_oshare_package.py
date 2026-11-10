#!/usr/bin/env python3
"""Exercise the shared OShare package resolver and WebUI app-state helper."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OSharePackage(unittest.TestCase):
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
        (self.base / 'pm-calls').write_text('')
        code = (ROOT / 'module/bin/common.sh').read_text()
        code = code.replace('STATE=/data/adb/opairshare', "STATE='" + str(self.state) + "'")
        code = code.replace('/proc/uptime', str(self.base / 'uptime'))
        (self.base / 'uptime').write_text('42 10\n')
        (self.bin / 'common.sh').write_text(code.replace('/system/bin/', str(self.tools) + '/'))
        (self.bin / 'webui-status.sh').write_text((ROOT / 'module/bin/webui-status.sh').read_text())
        (self.tools / 'timeout').write_text('#!/bin/sh\nshift\nexec "$@"\n')
        (self.tools / 'pm').write_text('''#!/bin/sh
pkg=
for arg in "$@"; do pkg=$arg; done
printf '%s\\n' "$pkg" >> "$OSHARE_PM_LOG"
case " $OSHARE_PRESENT " in
    *" $pkg "*) printf 'package:/system_ext/priv-app/OShare/OShare.apk\\n';;
    *) exit 1;;
esac
''')
        (self.tools / 'pidof').write_text('''#!/bin/sh
case " $OSHARE_RUNNING " in *" $1 "*) echo 42; exit 0;; esac
exit 1
''')
        for name in ('timeout', 'pm', 'pidof'):
            (self.tools / name).chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.tools) + os.pathsep + os.environ['PATH'], OSHARE_PM_LOG=str(self.base / 'pm-calls'))

    def run_helper(self, operation, present='', running=''):
        self.env['OSHARE_PRESENT'] = present
        self.env['OSHARE_RUNNING'] = running
        script = '''. "$1/bin/common.sh"
. "$1/bin/webui-status.sh"
case "$2" in
    pkg) oshare_pkg;;
    state) oshare_app_state;;
esac
'''
        return subprocess.run(['sh', '-c', script, 'oshare-test', str(self.module), operation],
                              env=self.env, capture_output=True, text=True, timeout=10)

    def test_resolves_the_only_installed_regional_package(self):
        self.assertEqual(self.run_helper('pkg', 'com.coloros.oshare').stdout.strip(), 'com.coloros.oshare')
        self.assertEqual(self.run_helper('pkg', 'com.oneplus.oshare').stdout.strip(), 'com.oneplus.oshare')

    def test_coloros_wins_when_both_names_are_present(self):
        self.assertEqual(self.run_helper('pkg', 'com.oneplus.oshare com.coloros.oshare').stdout.strip(), 'com.coloros.oshare')

    def test_missing_oshare_reports_failure(self):
        result = self.run_helper('pkg', '')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), '')

    def test_running_host_skips_package_manager(self):
        for present in ('com.coloros.oshare', 'com.oneplus.oshare'):
            with self.subTest(present=present):
                (self.base / 'pm-calls').write_text('')
                self.assertEqual(self.run_helper('state', present, present).stdout.strip(), 'running')
                self.assertEqual((self.base / 'pm-calls').read_text().strip(), '')

    def test_idle_and_missing_states_use_the_installed_package(self):
        (self.base / 'pm-calls').write_text('')
        self.assertEqual(self.run_helper('state', 'com.oneplus.oshare').stdout.strip(), 'idle')
        self.assertIn('com.oneplus.oshare', (self.base / 'pm-calls').read_text())
        (self.base / 'pm-calls').write_text('')
        self.assertEqual(self.run_helper('state', 'com.coloros.oshare').stdout.strip(), 'idle')
        self.assertIn('com.coloros.oshare', (self.base / 'pm-calls').read_text())
        self.assertEqual(self.run_helper('state', '').stdout.strip(), 'not_installed')


if __name__ == '__main__':
    unittest.main(verbosity=2)
