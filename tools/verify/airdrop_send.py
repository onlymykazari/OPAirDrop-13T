#!/usr/bin/env python3
"""Experimental Mac -> phone AirDrop send via OpenDrop, driven by our own scan.

``opendrop`` ships a ``send`` command but performs discovery with the Python
``zeroconf`` package.  On current macOS that discovery path is not guaranteed
to work over AWDL, so this wrapper feeds OpenDrop its discovery result from
``airdrop_scan.py`` (which uses Apple's own mDNS responder bound to awdl0) and
then invokes ``opendrop send``.

Status: experimental.  It is the second gate of the verification harness —
only meaningful once the discovery gate passes *and* the phone's receive host
is accepting invitations.  An accepted invitation also needs a human (or an
unlocked, UI-automated phone) to confirm the transfer, so a declined/failed
send is not by itself a protocol failure; the JSON result records the exact
stage that failed.

Usage:
    tools/verify/setup_mac_env.sh                       # once, to install OpenDrop
    python3 tools/verify/airdrop_send.py --scan /tmp/scan.json --file /tmp/hello.txt
    python3 tools/verify/airdrop_send.py --scan ... --file ... --peer-index 0 --out send.json

Exit codes: 0 sent, 1 send failed at the AirDrop stage, 3 harness/environment
problem (no peer, no OpenDrop, missing address).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

SCHEMA = "opairshare.airdrop-send.v1"


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def load_json(path: str) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def awdl_peers(scan: dict) -> list[dict]:
    peers = scan.get("peers") or []
    result = []
    for peer in peers:
        modes = peer.get("modes") or []
        interface = (peer.get("interface") or "").lower()
        if "awdl" in modes or interface.startswith("awdl0"):
            if peer.get("addresses"):
                result.append(peer)
    return result


def opendrop_report(peer: dict) -> dict:
    """OpenDrop's discover.last.json entry format (see opendrop/cli.py)."""
    instance = str(peer.get("instance") or "")
    try:
        identifier = instance if len(instance) == 12 else instance
    except Exception:
        identifier = instance
    txt = peer.get("txt") or {}
    try:
        flags = int(str(txt.get("flags"))) if txt.get("flags") is not None else 0x88
    except (TypeError, ValueError):
        flags = 0x88
    return {
        "name": None,
        "address": peer["addresses"][0],
        "port": int(peer.get("port") or 8770),
        "id": identifier,
        "flags": flags,
        "discoverable": True,
    }


def main(argv: list[str] | None = None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    venv = os.path.join(here, ".venv")
    parser = argparse.ArgumentParser(description="Send a file to an AirDrop peer over AWDL using OpenDrop.")
    parser.add_argument("--scan", required=True, help="airdrop_scan.py JSON output")
    parser.add_argument("--file", required=True, help="file to send")
    parser.add_argument("--peer-index", type=int, default=0, help="index into the AWDL peer list")
    parser.add_argument(
        "--opendrop",
        default=os.path.join(venv, "bin", "opendrop"),
        help="opendrop executable (default tools/verify/.venv/bin/opendrop)",
    )
    parser.add_argument(
        "--home",
        default=os.path.join(here, ".opendrop-home"),
        help="HOME for the OpenDrop child process (keys/discovery report live here)",
    )
    parser.add_argument("--interface", default="awdl0", help="AWDL interface (default awdl0)")
    parser.add_argument("--sender-name", default=None, help="sender name shown on the phone")
    parser.add_argument("--sender-model", default="MacBook", help="sender model shown on the phone")
    parser.add_argument("--timeout", type=float, default=180.0, help="send timeout in seconds")
    parser.add_argument("--out", help="write result JSON here")
    args = parser.parse_args(argv)

    result: dict = {
        "schema": SCHEMA,
        "generated_at": now_iso(),
        "scan": os.path.abspath(args.scan),
        "file": os.path.abspath(args.file),
        "attempted": False,
        "success": False,
        "reason": "",
        "target": None,
        "log": None,
        "stdout_tail": None,
    }

    def finish(code: int) -> int:
        text = json.dumps(result, indent=2, ensure_ascii=False)
        print(text)
        if args.out:
            os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(text + "\n")
        return code

    scan = load_json(args.scan)
    if not scan:
        result["reason"] = f"scan JSON not readable: {args.scan}"
        return finish(3)
    if not os.path.isfile(args.file):
        result["reason"] = f"file not found: {args.file}"
        return finish(3)
    if not os.access(args.opendrop, os.X_OK):
        result["reason"] = (
            "OpenDrop is not installed; run tools/verify/setup_mac_env.sh first"
        )
        return finish(3)

    peers = awdl_peers(scan)
    if not peers:
        result["reason"] = "no AWDL AirDrop peer with a resolvable IPv6 address in the scan"
        return finish(3)
    if args.peer_index < 0 or args.peer_index >= len(peers):
        result["reason"] = (
            f"peer index {args.peer_index} out of range (0..{len(peers) - 1})"
        )
        return finish(3)

    peer = peers[args.peer_index]
    result["target"] = {
        "instance": peer.get("instance"),
        "host": peer.get("host"),
        "port": peer.get("port"),
        "address": peer["addresses"][0],
        "interface": peer.get("interface"),
    }

    os.makedirs(args.home, exist_ok=True)
    opendrop_dir = os.path.join(args.home, ".opendrop")
    os.makedirs(opendrop_dir, exist_ok=True)
    report_path = os.path.join(opendrop_dir, "discover.last.json")
    # OpenDrop resolves "-r 0" against this one-entry discovery report, which
    # keeps receiver selection deterministic and independent of its own
    # zeroconf-based discovery.
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump([opendrop_report(peer)], handle)
        handle.write("\n")

    env = dict(os.environ)
    env["HOME"] = os.path.abspath(args.home)
    argv_cmd = [
        args.opendrop,
        "send",
        "-r",
        "0",
        "-f",
        os.path.abspath(args.file),
        "--interface",
        args.interface,
    ]
    if args.sender_name:
        argv_cmd += ["--name", args.sender_name]
    if args.sender_model:
        argv_cmd += ["--model", args.sender_model]

    log_path = os.path.join(
        os.path.dirname(os.path.abspath(args.out)) if args.out else args.home,
        "opendrop-send.log",
    )
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    started = time.monotonic()
    result["attempted"] = True
    stdout = ""
    stderr = ""
    try:
        proc = subprocess.run(
            argv_cmd, capture_output=True, text=True, timeout=args.timeout, env=env, check=False
        )
        stdout, stderr = proc.stdout or "", proc.stderr or ""
        result["returncode"] = proc.returncode
        if proc.returncode == 0 and "Uploading has been successful" in stdout:
            result["success"] = True
            result["reason"] = "receiver accepted and upload completed"
        elif "Receiver declined" in stdout:
            result["reason"] = "receiver declined the invitation"
        else:
            result["reason"] = (
                "opendrop send did not report success; see stdout_tail/log for the stage "
                "(connection, TLS handshake, /Ask or /Upload)"
            )
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        result["reason"] = f"opendrop send timed out after {args.timeout}s"
    except OSError as exc:
        result["reason"] = f"could not execute opendrop: {exc}"

    result["duration_seconds"] = round(time.monotonic() - started, 2)
    result["stdout_tail"] = stdout.strip().splitlines()[-12:]
    result["stderr_tail"] = stderr.strip().splitlines()[-12:]
    result["log"] = log_path
    with open(log_path, "w", encoding="utf-8") as handle:
        handle.write("$ " + " ".join(argv_cmd) + "\n\n")
        handle.write("=== stdout ===\n" + stdout + "\n=== stderr ===\n" + stderr + "\n")
    return finish(0 if result["success"] else 1)


if __name__ == "__main__":
    sys.exit(main())
