#!/usr/bin/env python3
"""Collect read-only AirDrop/OShare runtime evidence from the OnePlus 13T.

This is the phone-side half of the OPAirDrop end-to-end verification harness.
It uses only ``adb`` read commands and ``su -c`` reads: nothing is written to
the device, no service is started or stopped, and no screen interaction is
required.  The device-side read script is piped through stdin, so no file is
pushed to /data/local/tmp either.

The output is a self-contained evidence bundle:

    <out>/
      phone.json                 structured summary used by judge.py
      raw/props.txt              device identity
      raw/sysfs-params.txt       opairshare/passthru driver parameters
      raw/logcat-full.txt        raw logcat snapshot (threadtime)
      raw/logcat-airdrop.txt     logcat filtered to AirDrop/mosey/OShare/AWDL
      raw/startup-trace.log      module startup stages
      raw/config-trace.log       native FFI wrapper trace (field5_true marker)
      raw/supervisor.log         supervisor tail
      raw/boot-start.log         boot start log
      raw/receive-warmup.log     receive host warmup log
      raw/wifi-status.txt        ``cmd wifi status``
      raw/power.txt              screen/keyguard state
      raw/window.txt             current focus
      raw/processes.txt          mosey/opairshare/oshare process identities
      raw/packages.txt           mosey/OShare package state
      raw/mosey-dumpsys.txt      dumpsys package com.google.android.mosey
      raw/interfaces.txt         ip link + /proc/net/dev
      raw/state-dir.txt          /data/adb/opairshare listing
      raw/state-files.txt        best-effort read of state files
      raw/lsposed-verbose-grep.txt  LSPosed verbose log matches

Usage:
    python3 tools/verify/collect_phone_evidence.py --out /tmp/phone-evidence
    python3 tools/verify/collect_phone_evidence.py --serial ba614ca1 --logcat-lines 80000

Exit codes:
    0  evidence collected
    2  adb missing or no usable device
    3  device reachable but evidence collection failed unexpectedly
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

SCHEMA = "opairshare.phone-evidence.v1"
MODULE_PARAMS = "/sys/module/qca_cld3_peach_v2/parameters"
STATE_DIR = "/data/adb/opairshare"
LSPD_LOG_DIR = "/data/adb/lspd/log"
LOGCAT_FILTER = r"OShare|oshare|MoseyController|mosey|opairshare|OPAirShare|AWDL|awdl|wonder|passthru|_airdrop|AirDrop"

KSV_VALUES = {"true", "false", "null", "none", "unknown"}


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _clean(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def _kv_pairs(text: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for match in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)", text or ""):
        pairs[match.group(1)] = match.group(2)
    return pairs


def _int(value, default=None):
    if value is None:
        return default
    try:
        return int(str(value), 10)
    except (TypeError, ValueError):
        return default


class Adb:
    def __init__(self, serial: str | None, timeout: float = 25.0):
        self.serial = serial
        self.timeout = timeout
        self.adb = shutil.which("adb")
        self.errors: list[str] = []

    def _base(self) -> list[str]:
        if not self.adb:
            raise RuntimeError("adb not found in PATH")
        return [self.adb] + (["-s", self.serial] if self.serial else [])

    def run(self, argv: list[str], stdin: str | None = None, timeout: float | None = None) -> str:
        try:
            proc = subprocess.run(
                self._base() + argv,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=timeout or self.timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.errors.append(f"{' '.join(argv)}: {exc}")
            return f"<error: {exc}>"
        out = _clean(proc.stdout)
        err = _clean(proc.stderr)
        if proc.returncode != 0:
            self.errors.append(
                f"{' '.join(argv)} -> rc={proc.returncode}: {(err or out).strip()[:400]}"
            )
        return out if out.strip() else err

    def shell_script(self, script: str) -> str:
        return self.run(["shell", "su", "-c", "sh -s"], stdin=script)

    def su(self, command: str) -> str:
        return self.run(["shell", "su", "-c", command])

    def shell(self, command: str) -> str:
        return self.run(["shell", command])


def collect_props(adb: Adb) -> dict:
    props = {}
    for key in (
        "ro.product.model",
        "ro.product.name",
        "ro.product.device",
        "ro.build.version.release",
        "ro.build.version.sdk",
        "ro.build.display.id",
        "ro.board.platform",
        "ro.vendor.oplus.market.enname",
        "ro.boot.hardware",
    ):
        props[key] = adb.shell(f"getprop {key}").strip()
    props["kernel"] = adb.shell("uname -srm").strip()
    props["boot_id"] = adb.su("cat /proc/sys/kernel/random/boot_id").strip()
    uptime = adb.su("cat /proc/uptime").strip().split()
    props["uptime_seconds"] = _int(uptime[0].split(".")[0]) if uptime else None
    props["date"] = adb.shell("date -Iseconds").strip()
    return props


def collect_screen(adb: Adb) -> dict:
    power = adb.shell('dumpsys power | grep -E "mWakefulness=|mScreenOn|mHolding" | head -8')
    window = adb.shell(
        'dumpsys window | grep -E "mCurrentFocus|mFocusedApp|mDreamingLockscreen|mKeyguardShowing|KeyguardShowing" | head -8'
    )
    wakefulness = None
    match = re.search(r"mWakefulness=(\w+)", power)
    if match:
        wakefulness = match.group(1)
    focus = None
    match = re.search(r"mCurrentFocus=(\S+)", window)
    if match:
        focus = match.group(1)
    keyguard_showing = bool(re.search(r"(mKeyguardShowing|KeyguardShowing)=true", window))
    asleep = wakefulness in {"Dozing", "Asleep", "Unknown"}
    locked = asleep or keyguard_showing or (focus or "").startswith("Window{") and "NotificationShade" in (focus or "")
    return {
        "wakefulness": wakefulness,
        "focus": focus,
        "keyguard_showing": keyguard_showing,
        "locked_heuristic": bool(locked),
        "power_raw": power.strip(),
        "window_raw": window.strip(),
    }


def _first_pid(text: str):
    for token in text.split():
        pid = _int(token)
        if pid and pid > 0:
            return pid
    return None


def collect_processes(adb: Adb, artifacts: str | None = None) -> dict:
    out = {
        "mosey_server": _first_pid(adb.shell("pidof mosey_server")),
        "mosey_app": _first_pid(adb.shell("pidof com.google.android.mosey")),
        "oshare": _first_pid(adb.shell("pidof com.oneplus.oshare")),
    }
    raw = adb.su(
        "ps -A -o PID,PPID,USER,NAME,ARGS 2>/dev/null | grep -E "
        "'mosey_server|com.google.android.mosey|com.oneplus.oshare|ui-lifecycle' "
        "| grep -vE 'grep|ps -A' | head -20"
    )
    out["raw"] = raw.strip()
    out["supervisor_pid"] = _first_pid(adb.su("pgrep -f ui-lifecycle.sh"))
    out["server_pid_file"] = _int(adb.su(f"cat {STATE_DIR}/server.pid").strip())
    if artifacts:
        _write(os.path.join(artifacts, "processes.txt"), raw + "\n" + json.dumps(out, indent=2))
        out["raw_file"] = "raw/processes.txt"
    return out


def collect_sysfs(adb: Adb) -> dict:
    script = (
        f"P={MODULE_PARAMS}\n"
        "for f in $P/*; do\n"
        "  n=${f##*/}\n"
        "  case $n in\n"
        "    opairshare_*|passthru_*)\n"
        "      printf '%s=' \"$n\"\n"
        "      cat \"$f\" 2>&1 || true\n"
        "      ;;\n"
        "  esac\n"
        "done\n"
    )
    raw = adb.shell_script(script)
    params = {}
    for line in raw.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            if re.fullmatch(r"[a-z0-9_]+", key):
                stripped = value.strip()
                if stripped.startswith("cat:"):
                    params[key] = ""
                else:
                    params[key] = stripped
    target = _kv_pairs(params.get("opairshare_awdl_target_state", ""))
    channel = _kv_pairs(params.get("opairshare_channel_state", ""))
    rx_filter = _kv_pairs(params.get("opairshare_awdl_rx_mac_filter", ""))
    flow = _kv_pairs(params.get("opairshare_awdl_flow_state", ""))

    iface_script = (
        "for k in ifindex tx_bytes rx_bytes tx_packets rx_packets; do\n"
        "  printf '%s=' \"$k\"\n"
        "  cat /sys/class/net/mosey0/statistics/$k 2>/dev/null || cat /sys/class/net/mosey0/$k 2>&1 || true\n"
        "done\n"
        "printf 'address='; cat /sys/class/net/mosey0/address 2>/dev/null || true\n"
    )
    iface_raw = adb.shell_script(iface_script)
    mosey0 = {}
    for line in iface_raw.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            mosey0[key] = value.strip()
    exists = bool(mosey0.get("ifindex")) and "No such file" not in str(mosey0.get("ifindex"))
    flow_state = {
        "raw": params.get("opairshare_awdl_flow_state"),
        "enabled": _int(flow.get("enabled")),
    }
    session_active = bool(
        _int(target.get("armed")) == 1
        or (_int(target.get("vdev"), 255) not in (None, 255))
        or (_int(channel.get("vdev"), 255) not in (None, 255))
        or exists
    )
    return {
        "parameters": params,
        "target_state_raw": params.get("opairshare_awdl_target_state"),
        "channel_state_raw": params.get("opairshare_channel_state"),
        "rx_mac_filter_raw": params.get("opairshare_awdl_rx_mac_filter"),
        "flow_state_raw": params.get("opairshare_awdl_flow_state"),
        "armed": _int(target.get("armed")),
        "vdev": _int(target.get("vdev")),
        "peers": _int(target.get("peers")),
        "accepting": _int(channel.get("accepting")),
        "channel_vdev": _int(channel.get("vdev")),
        "freq": _int(channel.get("freq")),
        "rx_filter_used": _int(rx_filter.get("used")),
        "rx_filter_armed": _int(rx_filter.get("armed")),
        "flow_enabled": _int(flow.get("enabled")),
        "session_active": session_active,
        "mosey0": {
            "exists": exists,
            "ifindex": _int(mosey0.get("ifindex")) if exists else None,
            "tx_bytes": _int(mosey0.get("tx_bytes")),
            "rx_bytes": _int(mosey0.get("rx_bytes")),
            "mac": mosey0.get("address"),
        },
        "raw_file": "raw/sysfs-params.txt",
    }


def collect_native_start(adb: Adb, artifacts: str) -> dict:
    config_trace = adb.su(f"cat {STATE_DIR}/config-trace.log")
    _write(os.path.join(artifacts, "config-trace.log"), config_trace)
    receipts = [
        line.strip()
        for line in config_trace.splitlines()
        if line.strip() and not line.startswith("<error")
    ]
    names = [line.split()[0] for line in receipts]
    return {
        "trace_lines": receipts,
        "adapter_loaded": "adapter_loaded" in names,
        "resolved_mosey_start_5": "resolved_mosey_start_5" in names,
        "field5_true": "field5_true" in names,
        "original_start_success": "original_start_success" in names,
        "original_start_failed": "original_start_failed" in names,
        "wrapper_invoked": "field5_true" in names,
        "raw_file": "raw/config-trace.log",
    }


def collect_startup(adb: Adb, artifacts: str) -> dict:
    trace = adb.su(f"cat {STATE_DIR}/startup-trace.log")
    _write(os.path.join(artifacts, "startup-trace.log"), trace)
    stages = []
    for line in trace.splitlines():
        match = re.search(r"STARTUP stage=(\w+)(?: elapsed_ms=(\d+))?", line)
        if match:
            stages.append(
                {
                    "stage": match.group(1),
                    "elapsed_ms": _int(match.group(2)),
                }
            )
    return {
        "stages": stages,
        "stage_names": [s["stage"] for s in stages],
        "last_stage": stages[-1]["stage"] if stages else None,
        "receive_gate_open": any(s["stage"] == "RECEIVE_GATE_OPEN" for s in stages),
        "receive_host_ready": any(s["stage"] == "RECEIVE_HOST_READY" for s in stages),
        "raw_file": "raw/startup-trace.log",
    }


def collect_supervisor(adb: Adb, artifacts: str) -> dict:
    supervisor = adb.su(f"tail -300 {STATE_DIR}/supervisor.log")
    _write(os.path.join(artifacts, "supervisor.log"), supervisor)
    boot_start = adb.su(f"cat {STATE_DIR}/boot-start.log")
    _write(os.path.join(artifacts, "boot-start.log"), boot_start)
    receive_warmup = adb.su(f"cat {STATE_DIR}/receive-warmup.log")
    _write(os.path.join(artifacts, "receive-warmup.log"), receive_warmup)
    lines = [line for line in supervisor.splitlines() if line.strip()]
    # Only the lines after the most recent SUPERVISOR_START describe the
    # current supervisor session; older lines are history from previous starts.
    session_start = 0
    for index, line in enumerate(lines):
        if line.startswith("SUPERVISOR_START"):
            session_start = index
    session_lines = lines[session_start:]
    bg_disabled_lines = [
        line for line in session_lines if "background receive host disabled" in line
    ]
    return {
        "tail_lines": len(lines),
        "session_lines": len(session_lines),
        "last_lines": session_lines[-8:],
        "background_receive_host_disabled": bool(bg_disabled_lines),
        "background_receive_host_disabled_count": len(bg_disabled_lines),
        "coex_blocked": any("COEX_BLOCKED" in line for line in session_lines),
        "coex_wifi_blocked": any("coex-wifi-blocked" in line for line in session_lines),
        "provider_ready": any("PROVIDER_READY" in line for line in session_lines),
        "boot_start_raw": boot_start.strip(),
        "receive_warmup_tail": receive_warmup.strip().splitlines()[-5:],
        "raw_files": [
            "raw/supervisor.log",
            "raw/boot-start.log",
            "raw/receive-warmup.log",
        ],
    }


def collect_wifi(adb: Adb, artifacts: str) -> dict:
    wifi = adb.shell("cmd wifi status")
    _write(os.path.join(artifacts, "wifi-status.txt"), wifi)
    ssid = re.search(r'SSID: "([^"]+)"', wifi)
    freq = re.search(r"Frequency: (\d+)MHz", wifi)
    state = re.search(r"Supplicant state: (\w+)", wifi)
    freq_mhz = _int(freq.group(1)) if freq else None
    return {
        "enabled": "Wifi is enabled" in wifi,
        "connected": "Wifi is connected" in wifi,
        "ssid": ssid.group(1) if ssid else None,
        "frequency_mhz": freq_mhz,
        "supplicant_state": state.group(1) if state else None,
        "coex_same149_ok": freq_mhz == 5745,
        "coex_required_frequency_mhz": 5745,
        "raw_file": "raw/wifi-status.txt",
    }


def collect_logcat(adb: Adb, artifacts: str, lines: int) -> dict:
    full = adb.shell(f"logcat -d -b all -v threadtime -t {lines}")
    if "Unknown buffer" in full or "unexpected" in full.lower()[:400] or not full.strip():
        full = adb.shell(f"logcat -d -v threadtime -t {lines}")
    _write(os.path.join(artifacts, "logcat-full.txt"), full)
    filtered_lines = [
        line
        for line in full.splitlines()
        if re.search(LOGCAT_FILTER, line) and "adbd" not in line
    ]
    filtered = "\n".join(filtered_lines)
    _write(os.path.join(artifacts, "logcat-airdrop.txt"), filtered)

    stages = []
    events = []
    hooks = []
    for line in filtered_lines:
        match = re.search(r"OShareAirDrop: .*?STARTUP stage=(\w+)(?: elapsed_ms=(\d+))?", line)
        if match:
            stages.append({"stage": match.group(1), "elapsed_ms": _int(match.group(2))})
        match = re.search(r"OShare event=(\w+) status=(-?\d+)", line)
        if match:
            events.append({"event": match.group(1), "status": _int(match.group(2))})
        if "hooked " in line or "hooks installed" in line:
            hooks.append(line.split("OShareAirDrop: ")[-1].strip())
    daemon_lines = [line for line in filtered_lines if "mosey_daemon" in line]
    daemon_joined = "\n".join(daemon_lines)
    peer_macs = sorted(set(re.findall(r"New peer at ([0-9a-f:]{17})", daemon_joined)))
    tx_counts = [int(value) for value in re.findall(r"data_tx_frame_count: (\d+)", daemon_joined)]
    rx_counts = [int(value) for value in re.findall(r"data_rx_frame_count: (\d+)", daemon_joined)]
    empty_services = daemon_joined.count("synthetic_mdns_services: {}")
    service_blocks = re.findall(r"synthetic_mdns_services: \{([^}]*)\}", daemon_joined)
    service_blocks = [block for block in service_blocks if block.strip()]
    daemon_config = ""
    for line in daemon_lines:
        if "Creating mosey daemon" in line or "Starting mosey0" in line:
            daemon_config = line.split("mosey_daemon: ")[-1].strip()
    mosey_daemon = {
        "lines": len(daemon_lines),
        "config_line": daemon_config,
        "discovered_peer_macs": peer_macs,
        "max_data_tx_frame_count": max(tx_counts) if tx_counts else None,
        "max_data_rx_frame_count": max(rx_counts) if rx_counts else None,
        "synthetic_mdns_empty_observations": empty_services,
        "synthetic_mdns_nonempty_observations": service_blocks[-3:],
    }
    unique_stages = []
    seen = set()
    for stage in stages:
        if stage["stage"] not in seen:
            seen.add(stage["stage"])
            unique_stages.append(stage)
    return {
        "lines_scanned": len(full.splitlines()),
        "filtered_lines": len(filtered_lines),
        "startup_stages": unique_stages,
        "last_startup_stage": unique_stages[-1]["stage"] if unique_stages else None,
        "osshare_events": events[-30:],
        "advertising_started_event": any(e["event"] == "advertising_started" for e in events),
        "discovery_started_event": any(e["event"] == "discovery_started" for e in events),
        "hooks": hooks[-10:],
        "has_mosey_tag": any("MoseyController" in line for line in filtered_lines),
        "mosey_daemon": mosey_daemon,
        "oshare_airdrop_lines": sum(1 for line in full.splitlines() if "OShareAirDrop" in line),
        "logcat_note": (
            "no OShareAirDrop lines in the current logcat snapshot; the ring buffer "
            "may have rotated — rely on startup-trace/config-trace"
            if sum(1 for line in full.splitlines() if "OShareAirDrop" in line) == 0
            else ""
        ),
        "raw_files": ["raw/logcat-full.txt", "raw/logcat-airdrop.txt"],
    }


def collect_packages(adb: Adb, artifacts: str) -> dict:
    listing = adb.shell("pm list packages | grep -iE 'mosey|oshare'")
    _write(os.path.join(artifacts, "packages.txt"), listing)
    dumpsys = adb.shell(
        "dumpsys package com.google.android.mosey | grep -E 'codePath|versionName|firstInstallTime|lastUpdateTime|flags=|userId=' | head -20"
    )
    _write(os.path.join(artifacts, "mosey-dumpsys.txt"), dumpsys)
    oshare_dump = adb.shell(
        "dumpsys package com.oneplus.oshare | grep -E 'codePath|versionName|firstInstallTime|userId=' | head -10"
    )
    _write(os.path.join(artifacts, "oshare-dumpsys.txt"), oshare_dump)
    return {
        "list_raw": listing.strip(),
        "mosey_installed": "com.google.android.mosey" in listing,
        "oshare_installed": "com.oneplus.oshare" in listing,
        "mosey_code_path": _grep_value(dumpsys, "codePath"),
        "mosey_version": _grep_value(dumpsys, "versionName"),
        "mosey_user_id": _grep_value(dumpsys, "userId"),
        "raw_files": ["raw/packages.txt", "raw/mosey-dumpsys.txt", "raw/oshare-dumpsys.txt"],
    }


def collect_airdrop_name(adb: Adb) -> dict:
    configured = adb.shell("settings get global opairshare_airdrop_name_hex").strip()
    decoded = None
    if configured and configured.lower() not in KSV_VALUES and re.fullmatch(r"[0-9a-fA-F]+", configured):
        try:
            decoded = bytes.fromhex(configured).decode("utf-8")
        except ValueError:
            decoded = None
    market_name = adb.shell("getprop ro.vendor.oplus.market.enname").strip()
    model = adb.shell("getprop ro.product.model").strip()
    default = None
    if market_name and market_name.lower() not in KSV_VALUES:
        default = market_name
    elif model:
        default = model
    return {
        "configured_hex": configured or None,
        "configured_decoded": decoded,
        "market_enname": market_name or None,
        "model": model or None,
        "effective_default": default,
        "candidates_for_mdns_match": list(dict.fromkeys(v for v in (decoded, default, model) if v)),
    }


def collect_dmesg(adb: Adb, artifacts: str) -> dict:
    text = adb.su("dmesg 2>/dev/null | grep -iE 'wonder|passthru|opairshare|awdl|cnss.*fw|wlan.*fw' | tail -120")
    _write(os.path.join(artifacts, "dmesg-awdl.txt"), text)
    lines = [line for line in text.splitlines() if line.strip()]
    return {
        "lines": len(lines),
        "tail": lines[-10:],
        "raw_file": "raw/dmesg-awdl.txt",
    }


def collect_settings(adb: Adb, artifacts: str) -> dict:
    text = adb.shell("settings list global | grep -i opairshare")
    _write(os.path.join(artifacts, "settings-global.txt"), text)
    values = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return {"values": values, "raw_file": "raw/settings-global.txt"}


def collect_interfaces(adb: Adb, artifacts: str) -> dict:
    links = adb.shell_script("ip -br link 2>/dev/null || ifconfig -a 2>/dev/null\n")
    dev = adb.su("cat /proc/net/dev")
    _write(os.path.join(artifacts, "interfaces.txt"), links + "\n=== /proc/net/dev ===\n" + dev)
    return {
        "has_mosey0": "mosey0" in links,
        "raw_file": "raw/interfaces.txt",
    }


def collect_state_files(adb: Adb, artifacts: str) -> dict:
    listing = adb.su(f"ls -la {STATE_DIR}/")
    _write(os.path.join(artifacts, "state-dir.txt"), listing)
    candidates = [
        "delegate-owned",
        "supervisor-ready",
        "ui-session",
        "native-stop.txt",
        "ui-native-stop.txt",
        "coex-wifi-blocked",
        "coex-off",
        "autostart",
    ]
    read = {}
    errors = []
    for name in candidates:
        value = adb.su(f"cat {STATE_DIR}/{name}")
        stripped = value.strip()
        if stripped.startswith("<error") or "Permission denied" in stripped or "No such file" in stripped:
            read[name] = None
            errors.append(f"{name}: {stripped[:120]}")
        else:
            read[name] = stripped[:400]
    _write(
        os.path.join(artifacts, "state-files.txt"),
        "\n".join(f"{name}={value!r}" for name, value in read.items()),
    )
    return {
        "files": read,
        "errors": errors,
        "coex_wifi_blocked": read.get("coex-wifi-blocked") is not None,
        "ui_session_present": read.get("ui-session") is not None,
        "raw_files": ["raw/state-dir.txt", "raw/state-files.txt"],
    }


def collect_lsposed(adb: Adb, artifacts: str) -> dict:
    latest = adb.su(
        f"ls -t {LSPD_LOG_DIR}/verbose_*.log 2>/dev/null | head -1"
    ).strip()
    if not latest or latest.startswith("<error") or "No such file" in latest:
        _write(os.path.join(artifacts, "lsposed-verbose-grep.txt"), "")
        return {"latest": None, "matches": 0}
    grep = adb.su(
        f"grep -iE 'com.oneplus.oshare|com.google.android.mosey|opairshare|airdrop|hooking|hooked' {latest} | tail -160"
    )
    _write(os.path.join(artifacts, "lsposed-verbose-grep.txt"), grep)
    lines = [line for line in grep.splitlines() if line.strip()]
    return {
        "latest": os.path.basename(latest),
        "matches": len(lines),
        "hooking_lines": sum(1 for line in lines if "hooking" in line.lower() or "hooked" in line.lower()),
        "raw_file": "raw/lsposed-verbose-grep.txt",
    }


def _grep_value(text: str, key: str) -> str | None:
    match = re.search(rf"{re.escape(key)}=(\S+)", text)
    return match.group(1) if match else None


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", errors="replace") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")


def counters_snapshot(adb: Adb) -> dict:
    """Cheap read-only snapshot of the AWDL data counters (used before/after a scan)."""
    script = (
        "printf 'TX_BYTES='; cat /sys/class/net/mosey0/statistics/tx_bytes 2>/dev/null || echo 0\n"
        "printf 'RX_BYTES='; cat /sys/class/net/mosey0/statistics/rx_bytes 2>/dev/null || echo 0\n"
        "printf 'TX_PACKETS='; cat /sys/class/net/mosey0/statistics/tx_packets 2>/dev/null || echo 0\n"
        "printf 'RX_PACKETS='; cat /sys/class/net/mosey0/statistics/rx_packets 2>/dev/null || echo 0\n"
        "printf 'TARGET='; cat /sys/module/qca_cld3_peach_v2/parameters/opairshare_awdl_target_state 2>/dev/null || true\n"
        "printf 'CHANNEL='; cat /sys/module/qca_cld3_peach_v2/parameters/opairshare_channel_state 2>/dev/null || true\n"
    )
    raw = adb.shell_script(script)
    values: dict = {"raw": raw}
    for line in raw.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            if key in ("TX_BYTES", "RX_BYTES", "TX_PACKETS", "RX_PACKETS"):
                values[key.lower()] = _int(value.strip(), 0)
            elif key in ("TARGET", "CHANNEL"):
                values[key.lower()] = value.strip()
    values["timestamp"] = now_iso()
    values["mosey0_exists"] = any(
        key in values and values.get(key) not in (None, 0)
        for key in ("tx_bytes", "rx_bytes")
    ) or "TARGET" in raw
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect read-only AirDrop evidence from the phone.")
    parser.add_argument("--out", default="tools/verify/runs/phone-evidence", help="output directory")
    parser.add_argument("--serial", help="adb serial (default: only connected device)")
    parser.add_argument("--logcat-lines", type=int, default=40000, help="logcat snapshot size")
    parser.add_argument("--skip-logcat", action="store_true", help="skip the logcat snapshot")
    parser.add_argument("--tar", help="also pack the evidence bundle into this .tar.gz path")
    parser.add_argument(
        "--counters-only",
        metavar="PATH",
        help="only dump mosey0 counter snapshot JSON to PATH (used around a scan)",
    )
    args = parser.parse_args(argv)

    if args.counters_only:
        adb = Adb(args.serial)
        snapshot = {"schema": "opairshare.phone-counters.v1", "collected_at": now_iso()}
        if not adb.adb:
            snapshot["error"] = "adb not found in PATH"
        else:
            devices = adb.run(["devices"])
            if not re.search(r"\bdevice\b", devices) or "unauthorized" in devices:
                snapshot["error"] = "no usable adb device"
            else:
                snapshot.update(counters_snapshot(adb))
        os.makedirs(os.path.dirname(os.path.abspath(args.counters_only)), exist_ok=True)
        with open(args.counters_only, "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        print(json.dumps(snapshot, ensure_ascii=False))
        return 0 if "error" not in snapshot else 2

    out = os.path.abspath(args.out)
    artifacts = os.path.join(out, "raw")
    os.makedirs(out, exist_ok=True)

    adb = Adb(args.serial)
    if not adb.adb:
        print(json.dumps({"schema": SCHEMA, "collected_at": now_iso(), "ok": False,
                          "error": "adb not found in PATH"}, ensure_ascii=False))
        return 2

    devices = adb.run(["devices", "-l"])
    if not re.search(r"\bdevice\b", devices) or "unauthorized" in devices:
        print(json.dumps({"schema": SCHEMA, "collected_at": now_iso(), "ok": False,
                          "error": "no usable adb device", "adb_devices": devices},
                         ensure_ascii=False))
        return 2

    report: dict = {
        "schema": SCHEMA,
        "collected_at": now_iso(),
        "ok": False,
        "adb": {"devices": devices.strip()},
        "errors": [],
    }
    try:
        report["device"] = collect_props(adb)
        report["screen"] = collect_screen(adb)
        report["processes"] = collect_processes(adb, artifacts)
        report["awdl"] = collect_sysfs(adb)
        report["native_start"] = collect_native_start(adb, artifacts)
        report["startup"] = collect_startup(adb, artifacts)
        report["supervisor"] = collect_supervisor(adb, artifacts)
        report["wifi"] = collect_wifi(adb, artifacts)
        report["packages"] = collect_packages(adb, artifacts)
        report["airdrop_name"] = collect_airdrop_name(adb)
        report["interfaces"] = collect_interfaces(adb, artifacts)
        report["dmesg"] = collect_dmesg(adb, artifacts)
        report["settings"] = collect_settings(adb, artifacts)
        report["state"] = collect_state_files(adb, artifacts)
        report["lsposed"] = collect_lsposed(adb, artifacts)
        if args.skip_logcat:
            report["logcat"] = {"skipped": True}
        else:
            report["logcat"] = collect_logcat(adb, artifacts, args.logcat_lines)
        report["ok"] = True
    except Exception as exc:  # keep the partial bundle for diagnosis
        report["errors"].append(f"collection: {exc}")
    report["errors"].extend(adb.errors)
    report["artifacts"] = artifacts

    path = os.path.join(out, "phone.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    if args.tar:
        with tarfile.open(args.tar, "w:gz") as archive:
            archive.add(out, arcname="phone-evidence")

    awdl = report.get("awdl", {})
    native = report.get("native_start", {})
    screen = report.get("screen", {})
    summary = (
        f"phone={report.get('device', {}).get('ro.product.model')} "
        f"screen={'locked' if screen.get('locked_heuristic') else 'unlocked'} "
        f"awdl_session={'active' if awdl.get('session_active') else 'inactive'} "
        f"vdev={awdl.get('vdev')} mosey0={'yes' if awdl.get('mosey0', {}).get('exists') else 'no'} "
        f"field5_true={'yes' if native.get('field5_true') else 'no'} "
        f"receipts={len(native.get('trace_lines') or [])}"
    )
    print(summary)
    print(path)
    if not report["ok"]:
        for error in report["errors"][:5]:
            print(f"error: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
