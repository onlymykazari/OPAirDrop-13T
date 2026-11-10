#!/usr/bin/env python3
"""Exercise permission granting for a data-app Mosey install."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PERMISSIONS = [
    'android.permission.NEARBY_WIFI_DEVICES', 'android.permission.ACCESS_LOCAL_NETWORK',
    'android.permission.BLUETOOTH_SCAN', 'android.permission.BLUETOOTH_ADVERTISE',
    'android.permission.ACCESS_FINE_LOCATION', 'android.permission.ACCESS_COARSE_LOCATION',
    'android.permission.ACCESS_BACKGROUND_LOCATION', 'android.permission.ACCESS_MEDIA_LOCATION',
]


class GrantPermissions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.module = self.base / 'module'
        self.bin = self.module / 'bin'
        self.bin.mkdir(parents=True)
        self.state = self.base / 'state'
        self.state.mkdir()
        self.calls = self.base / 'calls'
        self.calls.write_text('')
        (self.bin / 'common.sh').write_text(
            "STATE='" + str(self.state) + "'\n"
            "PKG=com.google.android.mosey\n"
            "init_state() { :; }\n"
            "framework() {\n"
            "    printf '%s\\n' \"$*\" >> '" + str(self.calls) + "'\n"
            "    [ -z \"${FAIL_PERMISSION:-}\" ] && return 0\n"
            "    case \"$*\" in *\"$FAIL_PERMISSION\"*) return 1;; esac\n"
            "}\n")
        self.script = self.bin / 'grant-permissions.sh'
        self.script.write_text((ROOT / 'module/bin/grant-permissions.sh').read_text())
        self.env = dict(os.environ, FAIL_PERMISSION='')

    def grant(self, fail=''):
        self.calls.write_text('')
        self.env['FAIL_PERMISSION'] = fail
        return subprocess.run(['sh', str(self.script)], env=self.env,
                              capture_output=True, text=True, timeout=10)

    def test_all_permissions_granted(self):
        result = self.grant()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('skipped', result.stdout)
        self.assertEqual(self.calls.read_text().strip().splitlines(), ['pm grant --user 0 com.google.android.mosey ' + p for p in PERMISSIONS])

    def test_unavailable_signature_permission_is_skipped_not_fatal(self):
        result = self.grant(fail='android.permission.ACCESS_LOCAL_NETWORK')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Permission grant skipped: android.permission.ACCESS_LOCAL_NETWORK', result.stdout)
        self.assertIn('note: 1 permission grants unavailable', result.stdout)
        self.assertEqual(len(self.calls.read_text().strip().splitlines()), len(PERMISSIONS))

    def test_all_unavailable_still_continues(self):
        result = self.grant(fail='android.permission.')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'note: {len(PERMISSIONS)} permission grants unavailable', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
