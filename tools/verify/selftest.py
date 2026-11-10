#!/usr/bin/env python3
"""Self-test for the verification harness decision logic (no device needed).

Runs ``judge.py`` against synthetic scan/phone evidence bundles and asserts the
expected pass / fail / undetermined / harness-error outcomes.  This keeps the
"one-click verdict" honest: if someone loosens or breaks the matching rules,
this test fails.

The fixtures are synthetic and only exercise the judge.  They are never a
substitute for a real measurement: the ``pass`` fixture shows what a positive
run must look like (a peer advertised over awdl0 and tied to the phone name).

Usage: python3 tools/verify/selftest.py
Exit codes: 0 all cases behave as specified, 1 a case regressed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
JUDGE = os.path.join(HERE, "judge.py")

HOST_OK = {
    "platform": "macOS-26-arm64",
    "awdl0": {"present": True, "up": True, "link_local": "fe80::1", "mac": "aa:bb:cc:dd:ee:ff"},
    "wifi": {"power": "On", "interface": "en0"},
    "airdrop_discoverable_mode": "Contacts Only",
}
SELFTEST_OK = {"ok": True, "detail": "registered on awdl0(if=16), browse saw ['x']"}


def scan(peers=None, selftest=None, notes=None, verdict=None):
    peers = peers or []
    data = {
        "schema": "opairshare.airdrop-scan.v1",
        "generated_at": "2026-01-01T00:00:00+08:00",
        "host": HOST_OK,
        "selftest": selftest if selftest is not None else SELFTEST_OK,
        "peers": peers,
        "notes": notes or [],
        "verdict": verdict or ("found" if peers else "none"),
    }
    return data


AWDL_PEER = {
    "instance": "a1b2c3d4e5f6",
    "name": "a1b2c3d4e5f6._airdrop._tcp.local.",
    "regtype": "_airdrop._tcp.",
    "domain": "local.",
    "ifindex": 16,
    "interface": "awdl0",
    "modes": ["awdl"],
    "txt": {"flags": "651"},
    "host": "CPH2723.local.",
    "port": 8770,
    "addresses": ["fe80::1234:5678:9abc:def0%awdl0"],
    "resolved": True,
    "event_count": 3,
}

EN0_PEER = dict(AWDL_PEER, interface="en0", modes=["any+awdl"], ifindex=14)

SELF_PEER = dict(
    AWDL_PEER,
    instance="5557569ec6b1",
    host="86d22ad2-5446-4139-a709-fd8eda54ac5f.local.",
    addresses=["fe80::20bc:a8ff:fe2c:3f9d%awdl0"],
    eui64_mac="22:bc:a8:2c:3f:9d",
    neighbor_mac="22:bc:a8:2c:3f:9d",
    self_advertisement=True,
)
PHONE_PEER = dict(
    AWDL_PEER,
    instance="abcdef123456",
    host="phone-ad.local.",
    eui64_mac="6a:c4:73:42:fa:c5",
    addresses=["fe80::68c4:73ff:fe42:fac5%awdl0"],
)


def phone(awdl_active=False, field5=True):
    target = "armed=1 fault=0 vdev=3 peers=1" if awdl_active else "armed=0 fault=0 vdev=255 peers=0"
    channel = (
        "cookie=0 busy=0 fault=0 error=0 accepting=1 vdev=3 freq=5745"
        if awdl_active
        else "cookie=0 busy=0 fault=0 error=0 accepting=0 vdev=255 freq=0"
    )
    return {
        "schema": "opairshare.phone-evidence.v1",
        "ok": True,
        "device": {
            "ro.product.model": "CPH2723",
            "ro.build.display.id": "CPH2723_16.0.9.401(EX01)",
            "boot_id": "test-boot",
        },
        "screen": {"wakefulness": "Awake", "locked_heuristic": False},
        "awdl": {
            "target_state_raw": target,
            "channel_state_raw": channel,
            "rx_mac_filter_raw": "used=0 armed=0 pending=0 active=0 fault=0 vdev=255 freq=0",
            "armed": 1 if awdl_active else 0,
            "vdev": 3 if awdl_active else 255,
            "accepting": 1 if awdl_active else 0,
            "session_active": awdl_active,
            "mosey0": {"exists": awdl_active, "ifindex": 5 if awdl_active else None,
                       "mac": "6a:c4:73:42:fa:c5"},
        },
        "native_start": {
            "trace_lines": ["adapter_loaded config_bytes=0->0"]
            + (["field5_true config_bytes=0->2"] if field5 else []),
            "adapter_loaded": True,
            "field5_true": field5,
            "wrapper_invoked": field5,
        },
        "startup": {"last_stage": "RECEIVE_GATE_OPEN", "receive_gate_open": True, "receive_host_ready": True},
        "supervisor": {"background_receive_host_disabled": False},
        "wifi": {"enabled": True, "connected": True, "frequency_mhz": 5745, "coex_same149_ok": True},
        "airdrop_name": {"model": "CPH2723", "effective_default": "CPH2723",
                         "candidates_for_mdns_match": ["CPH2723"]},
        "logcat": {"advertising_started_event": awdl_active, "discovery_started_event": awdl_active,
                   "last_startup_stage": "RECEIVE_ADVERTISING" if awdl_active else None,
                   "startup_stages": [], "logcat_note": ""},
    }


CASES = [
    {
        "name": "pass: peer over awdl0 matched to phone name",
        "scan": scan([AWDL_PEER]),
        "phone": phone(awdl_active=True),
        "expect": {"verdict": "pass", "exit": 0},
    },
    {
        "name": "undetermined: phone inactive, no peers",
        "scan": scan([]),
        "phone": phone(awdl_active=False),
        "expect": {"verdict": "undetermined", "exit": 2},
    },
    {
        "name": "fail: phone active but nothing seen",
        "scan": scan([]),
        "phone": phone(awdl_active=True),
        "expect": {"verdict": "fail", "exit": 1},
    },
    {
        "name": "harness-error: AWDL DNS-SD self-test failed",
        "scan": scan([], selftest={"ok": False, "detail": "browse saw []"}),
        "phone": phone(awdl_active=False),
        "expect": {"verdict": "harness-error", "exit": 3},
    },
    {
        "name": "undetermined: peer only seen off awdl0",
        "scan": scan([EN0_PEER]),
        "phone": phone(awdl_active=False),
        "expect": {"verdict": "undetermined", "exit": 2},
    },
    {
        "name": "fail: only this Mac's own loopback AirDrop record is seen",
        "scan": scan([SELF_PEER]),
        "phone": phone(awdl_active=True),
        "expect": {"verdict": "fail", "exit": 1},
    },
    {
        "name": "pass: peer MAC equals phone mosey0 MAC",
        "scan": scan([PHONE_PEER]),
        "phone": phone(awdl_active=True),
        "expect": {"verdict": "pass", "exit": 0},
    },
]


def run_case(case: dict, workdir: str) -> list[str]:
    errors: list[str] = []
    scan_path = os.path.join(workdir, "scan.json")
    phone_path = os.path.join(workdir, "phone.json")
    out_path = os.path.join(workdir, "verdict.json")
    with open(scan_path, "w", encoding="utf-8") as handle:
        json.dump(case["scan"], handle)
    with open(phone_path, "w", encoding="utf-8") as handle:
        json.dump(case["phone"], handle)
    proc = subprocess.run(
        [sys.executable, JUDGE, "--scan", scan_path, "--phone", phone_path, "--out", out_path],
        capture_output=True,
        text=True,
    )
    if proc.returncode != case["expect"]["exit"]:
        errors.append(
            f"exit {proc.returncode} != {case['expect']['exit']} (stderr: {proc.stderr[-300:]})"
        )
    try:
        with open(out_path, "r", encoding="utf-8") as handle:
            verdict = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"verdict unreadable: {exc}")
        return errors
    overall = verdict.get("overall", {}).get("verdict")
    if overall != case["expect"]["verdict"]:
        errors.append(f"overall {overall!r} != {case['expect']['verdict']!r}")
    return errors


def main() -> int:
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for index, case in enumerate(CASES):
            workdir = os.path.join(tmp, f"case{index}")
            os.makedirs(workdir, exist_ok=True)
            errors = run_case(case, workdir)
            if errors:
                failures += 1
                print(f"FAIL  {case['name']}")
                for error in errors:
                    print(f"      {error}")
            else:
                print(f"ok    {case['name']}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} judge self-test cases passed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
