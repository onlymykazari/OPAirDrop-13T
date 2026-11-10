#!/usr/bin/env python3
"""Turn a Mac-side AWDL scan and a phone-side evidence bundle into a verdict.

The judge is deliberately conservative: it only reports ``pass`` when a peer
seen over AWDL can be tied to the phone, and it never turns "could not test"
into a failure of the port.  Every verdict names what was measured, what is
missing, and what the next gating condition is.

Inputs are the JSON files produced by ``airdrop_scan.py`` and
``collect_phone_evidence.py``.  The verdict is printed as JSON and,
optionally, written to a file together with a short Markdown summary.

Verdict semantics
-----------------
pass          A peer advertising ``_airdrop._tcp`` over AWDL was observed from
              the Mac and matched to the phone (by AirDrop name/model, or by
              unique co-occurrence with an active phone-side AWDL session).
fail          The Mac-side tooling and/or phone-side state allow a conclusion
              that the phone is not discoverable, e.g. the phone says it is
              advertising over AWDL but nothing was seen, or the Mac's AWDL
              DNS-SD path is broken while the phone is advertising.
undetermined  The test could not be run to a conclusion (usually the phone
              never established an AWDL session).  ``missing_conditions``
              lists exactly what has to change first.
harness-error The harness itself is misconfigured/unusable (missing scan,
              unsupported host, broken DNS-SD self-test).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

VERDICT_SCHEMA = "opairshare.airdrop-verdict.v1"
AWDL_IFACE = "awdl0"


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def load_json(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def check(checks: list[dict], ident: str, status: str, detail: str) -> None:
    checks.append({"id": ident, "status": status, "detail": detail})


def peer_matches(peer: dict, tokens: list[str]) -> bool:
    haystack = " ".join(
        [
            str(peer.get("instance") or ""),
            str(peer.get("name") or ""),
            str(peer.get("host") or ""),
            " ".join(peer.get("txt") or {}),
            " ".join(str(v) for v in (peer.get("txt") or {}).values() if v),
        ]
    ).lower()
    return any(token and len(token) >= 3 and token.lower() in haystack for token in tokens)


def peers_on_awdl(peers: list[dict]) -> list[dict]:
    """Peers proven to be advertised on awdl0 (not just "any interface")."""
    result = []
    for peer in peers:
        modes = peer.get("modes") or []
        interface = (peer.get("interface") or "").lower()
        if "awdl" in modes or interface.startswith(AWDL_IFACE):
            result.append(peer)
    return result


def describe_peer(peer: dict) -> dict:
    return {
        "instance": peer.get("instance"),
        "host": peer.get("host"),
        "port": peer.get("port"),
        "addresses": peer.get("addresses") or [],
        "interface": peer.get("interface"),
        "modes": peer.get("modes") or [],
        "txt": peer.get("txt") or {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge an OPAirDrop end-to-end measurement.")
    parser.add_argument("--scan", required=True, help="airdrop_scan.py JSON output")
    parser.add_argument("--phone", help="collect_phone_evidence.py phone.json")
    parser.add_argument(
        "--expect",
        action="append",
        default=[],
        help="expected AirDrop/mDNS name token for the phone (repeatable)",
    )
    parser.add_argument("--send-result", help="airdrop_send.py JSON output (optional)")
    parser.add_argument("--counters-before", help="phone mosey0 counters before the scan")
    parser.add_argument("--counters-after", help="phone mosey0 counters after the scan")
    parser.add_argument("--out", help="write verdict JSON here")
    parser.add_argument("--markdown", help="write a Markdown summary here")
    parser.add_argument("--label", default="", help="label embedded in the verdict, e.g. run id")
    args = parser.parse_args(argv)

    scan = load_json(args.scan)
    phone = load_json(args.phone)
    send = load_json(args.send_result)
    counters_before = load_json(args.counters_before)
    counters_after = load_json(args.counters_after)

    verdict: dict = {
        "schema": VERDICT_SCHEMA,
        "generated_at": now_iso(),
        "label": args.label,
        "inputs": {
            "scan": os.path.abspath(args.scan) if args.scan else None,
            "phone": os.path.abspath(args.phone) if args.phone else None,
            "send_result": os.path.abspath(args.send_result) if args.send_result else None,
        },
        "checks": [],
        "discovery": {"verdict": "undetermined", "reason": "", "matched_peers": []},
        "phone_advertising": {"state": "unknown", "detail": ""},
        "send": {"attempted": bool(send)},
        "overall": {"verdict": "undetermined", "reason": "", "exit_code": 2},
        "missing_conditions": [],
        "next_steps": [],
    }
    checks = verdict["checks"]

    # --- host tooling ------------------------------------------------------
    host_ok = False
    if not scan:
        check(checks, "scan.present", "fail", f"scan JSON not found: {args.scan}")
    else:
        host = scan.get("host") or {}
        awdl = host.get("awdl0") or {}
        check(
            checks,
            "host.awdl0",
            "pass" if awdl.get("present") and awdl.get("up") else "fail",
            f"awdl0 present={awdl.get('present')} up={awdl.get('up')} "
            f"link_local={awdl.get('link_local')} mac={awdl.get('mac')}",
        )
        selftest = scan.get("selftest") or {}
        passes = bool(selftest.get("ok"))
        check(
            checks,
            "host.dnssd_selftest",
            "pass" if passes else "fail",
            selftest.get("detail") or "self-test not run",
        )
        check(
            checks,
            "host.airdrop_mode",
            "info",
            f"AirDrop discoverable mode on Mac: {host.get('airdrop_discoverable_mode')} "
            "(does not gate Mac-side discovery of others)",
        )
        host_ok = bool(
            awdl.get("present") and awdl.get("up") and passes and scan.get("verdict") != "host-error"
        )
        peers = scan.get("peers") or []
        check(checks, "scan.peers", "info", f"{len(peers)} AirDrop peer(s) seen")
        if scan.get("notes"):
            check(checks, "scan.notes", "info", " | ".join(scan["notes"]))

    # --- phone evidence ----------------------------------------------------
    phone_ok = bool(phone and phone.get("ok"))
    tokens = [token for token in args.expect if token]
    if phone:
        name_info = phone.get("airdrop_name") or {}
        for token in name_info.get("candidates_for_mdns_match") or []:
            if token and token not in tokens:
                tokens.append(token)
    verdict["expected_tokens"] = tokens

    advertising_state = "unknown"
    counters_delta = None
    if phone_ok:
        awdl = phone.get("awdl") or {}
        native = phone.get("native_start") or {}
        startup = phone.get("startup") or {}
        supervisor = phone.get("supervisor") or {}
        wifi = phone.get("wifi") or {}
        logcat = phone.get("logcat") or {}

        check(
            checks,
            "phone.reachable",
            "pass",
            f"model={phone.get('device', {}).get('ro.product.model')} "
            f"build={phone.get('device', {}).get('ro.build.display.id')} "
            f"boot={phone.get('device', {}).get('boot_id')}",
        )
        check(
            checks,
            "phone.screen",
            "info",
            f"wakefulness={phone.get('screen', {}).get('wakefulness')} "
            f"locked_heuristic={phone.get('screen', {}).get('locked_heuristic')} "
            "(evidence collection does not require unlock)",
        )
        session_active = bool(awdl.get("session_active"))
        check(
            checks,
            "phone.awdl_session",
            "pass" if session_active else "warn",
            f"target_state={awdl.get('target_state_raw')}; "
            f"channel_state={awdl.get('channel_state_raw')}; "
            f"rx_mac_filter={awdl.get('rx_mac_filter_raw')}",
        )
        mosey0 = awdl.get("mosey0") or {}
        check(
            checks,
            "phone.mosey0",
            "pass" if mosey0.get("exists") else "warn",
            f"exists={mosey0.get('exists')} ifindex={mosey0.get('ifindex')} "
            f"tx_bytes={mosey0.get('tx_bytes')} rx_bytes={mosey0.get('rx_bytes')}",
        )
        check(
            checks,
            "phone.native_start",
            "pass" if native.get("field5_true") else "warn",
            "config-trace receipts: "
            + ", ".join(native.get("trace_lines") or [])
            + ("; wrapper invoked (field5_true)" if native.get("field5_true")
               else "; mosey_start wrapper resolved but never invoked"),
        )
        claims_advertising = bool(
            logcat.get("advertising_started_event")
            or "RECEIVE_ADVERTISING" in (logcat.get("startup_stages") or [])
            or any(
                stage.get("stage") == "RECEIVE_ADVERTISING"
                for stage in (logcat.get("startup_stages") or [])
            )
        )
        check(
            checks,
            "phone.advertising_cross_check",
            "warn" if claims_advertising and not session_active else "info",
            (
                "bridge/Java 层报告 advertising_started/RECEIVE_ADVERTISING，但 AWDL "
                "会话语义为空（vdev=255、无 mosey0）：广告没有到原生/驱动层"
                if claims_advertising and not session_active
                else "advertising claim and AWDL session state agree"
            ),
        )
        counters_delta = _counters_delta(counters_before, counters_after)
        if counters_delta:
            tx_delta = counters_delta["tx_bytes_delta"]
            rx_delta = counters_delta["rx_bytes_delta"]
            check(
                checks,
                "phone.awdl_data_path",
                "warn" if rx_delta > 0 and tx_delta < 1024 else "pass",
                f"scan window mosey0 delta: rx={rx_delta}B tx={tx_delta}B "
                f"(rx_pkts={counters_delta['rx_packets_delta']} "
                f"tx_pkts={counters_delta['tx_packets_delta']})"
                + (
                    "; phone receives Mac AWDL data but transmits almost nothing -> "
                    "its AirDrop advertisement is not going out over the air"
                    if rx_delta > 0 and tx_delta < 1024
                    else ""
                ),
            )
        check(
            checks,
            "phone.receive_gate",
            "pass" if startup.get("receive_gate_open") else "info",
            f"startup stages last={startup.get('last_stage')} "
            f"receive_gate_open={startup.get('receive_gate_open')} "
            f"receive_host_ready={startup.get('receive_host_ready')}",
        )
        check(
            checks,
            "phone.background_receive_host",
            "warn" if supervisor.get("background_receive_host_disabled") else "pass",
            "supervisor tail reports 'OShareServer host absent; background receive host "
            "disabled' "
            f"({supervisor.get('background_receive_host_disabled_count')} lines in tail)"
            if supervisor.get("background_receive_host_disabled")
            else "no 'background receive host disabled' line in supervisor tail",
        )
        check(
            checks,
            "phone.wifi_coex",
            "pass" if wifi.get("coex_same149_ok") else "warn",
            f"enabled={wifi.get('enabled')} connected={wifi.get('connected')} "
            f"station={wifi.get('ssid')} frequency={wifi.get('frequency_mhz')}MHz "
            f"required={wifi.get('coex_required_frequency_mhz')}MHz",
        )
        daemon = logcat.get("mosey_daemon") or {}
        if daemon.get("lines"):
            check(
                checks,
                "phone.mosey_daemon",
                "warn"
                if daemon.get("discovered_peer_macs") and not daemon.get("max_data_tx_frame_count")
                else "info",
                f"peers_seen={daemon.get('discovered_peer_macs')} "
                f"max_data_tx_frame_count={daemon.get('max_data_tx_frame_count')} "
                f"max_data_rx_frame_count={daemon.get('max_data_rx_frame_count')} "
                f"synthetic_mdns_empty_obs={daemon.get('synthetic_mdns_empty_observations')} "
                f"synthetic_mdns_nonempty={daemon.get('synthetic_mdns_nonempty_observations')}",
            )
        logcat_detail = (
            f"advertising_started_event={logcat.get('advertising_started_event')} "
            f"discovery_started_event={logcat.get('discovery_started_event')} "
            f"last_startup_stage={logcat.get('last_startup_stage')} "
            "(Java bridge event only; not proof of an on-air AWDL frame)"
        )
        if logcat.get("logcat_note"):
            logcat_detail += "; " + logcat["logcat_note"]
        check(checks, "phone.logcat_advertising", "info", logcat_detail)

        if session_active:
            advertising_state = "active"
        elif awdl.get("target_state_raw") or awdl.get("channel_state_raw"):
            advertising_state = "inactive"
        verdict["phone_advertising"] = {
            "state": advertising_state,
            "detail": (
                f"awdl session_active={session_active}; vdev={awdl.get('vdev')}; "
                f"mosey0={mosey0.get('exists')}; "
                f"native field5_true={native.get('field5_true')}"
            ),
        }
    else:
        check(checks, "phone.reachable", "warn", "no usable phone evidence bundle")

    # --- discovery verdict -------------------------------------------------
    peers = (scan or {}).get("peers") or []
    awdl_peers_all = peers_on_awdl(peers)
    self_peers = [peer for peer in awdl_peers_all if peer.get("self_advertisement")]
    awdl_peers = [peer for peer in awdl_peers_all if not peer.get("self_advertisement")]
    non_awdl_peers = [peer for peer in peers if peer not in awdl_peers_all]
    if peers:
        check(
            checks,
            "scan.self_advertisement",
            "info",
            f"{len(self_peers)} local-sharingd record(s) excluded from peer matching"
            + (
                " (loopback advertisement of this Mac, mac="
                + ", ".join(str(peer.get("eui64_mac")) for peer in self_peers)
                + ")"
                if self_peers
                else ""
            ),
        )
    phone_mac = None
    if phone_ok:
        phone_mac = ((phone.get("awdl") or {}).get("mosey0") or {}).get("mac")
    phone_mac = (phone_mac or "").lower()
    matched = [
        peer
        for peer in awdl_peers
        if peer_matches(peer, tokens)
        or (
            phone_mac
            and phone_mac in {
                str(peer.get("eui64_mac") or "").lower(),
                str(peer.get("neighbor_mac") or "").lower(),
            }
        )
    ]

    if not scan:
        discovery = {
            "verdict": "harness-error",
            "reason": "Mac-side scan output is missing",
            "matched_peers": [],
        }
    elif not host_ok:
        discovery = {
            "verdict": "harness-error",
            "reason": (
                "Mac-side AWDL DNS-SD path is not usable (see host.awdl0 / "
                "host.dnssd_selftest); discovery cannot be measured on this host"
            ),
            "matched_peers": [],
        }
    elif matched:
        match_notes = []
        if any(phone_mac and phone_mac in {str(peer.get("eui64_mac") or "").lower(),
                                           str(peer.get("neighbor_mac") or "").lower()}
               for peer in matched):
            match_notes.append(f"peer MAC == phone mosey0 MAC {phone_mac}")
        if any(peer_matches(peer, tokens) for peer in matched):
            match_notes.append(f"name token matched ({tokens})")
        discovery = {
            "verdict": "pass",
            "reason": (
                f"{len(matched)} AirDrop peer(s) matched the phone over awdl0: "
                + "; ".join(match_notes or ["matched"])
            ),
            "match_confidence": "high",
            "matched_peers": [describe_peer(peer) for peer in matched],
        }
    elif (
        awdl_peers
        and advertising_state == "active"
        and len(awdl_peers) == 1
        and (counters_delta or {}).get("tx_bytes_delta", 0) > 1024
    ):
        discovery = {
            "verdict": "pass",
            "reason": (
                "one AirDrop peer was seen over awdl0 while the phone-side AWDL "
                "session was active and no name token matched; accepted as the "
                "phone by unique co-occurrence"
            ),
            "match_confidence": "medium",
            "matched_peers": [describe_peer(awdl_peers[0])],
        }
    elif awdl_peers:
        discovery = {
            "verdict": "undetermined",
            "reason": (
                f"{len(awdl_peers)} AirDrop peer(s) seen over awdl0 but none could be "
                "tied to the phone; set --expect/--phone name or check the instance list"
            ),
            "match_confidence": "low",
            "matched_peers": [describe_peer(peer) for peer in awdl_peers],
        }
    elif non_awdl_peers:
        discovery = {
            "verdict": "undetermined",
            "reason": (
                f"{len(non_awdl_peers)} AirDrop peer(s) seen only off awdl0; "
                "that is not AirDrop-over-AWDL evidence"
            ),
            "match_confidence": "none",
            "matched_peers": [],
        }
    elif advertising_state == "active":
        discovery = {
            "verdict": "fail",
            "reason": (
                "phone-side evidence shows an active AWDL session "
                f"({verdict['phone_advertising']['detail']}) but no phone "
                "_airdrop._tcp advertisement was seen from the Mac during the scan "
                "window"
                + (
                    f"; only this Mac's own loopback advertisement was seen "
                    f"({len(self_peers)} record(s))"
                    if self_peers
                    else ""
                )
            ),
            "match_confidence": "none",
            "matched_peers": [],
        }
    elif advertising_state == "inactive":
        discovery = {
            "verdict": "undetermined",
            "reason": (
                "phone is not advertising over AWDL (no AWDL vdev/session), so "
                "Mac-side discovery cannot be measured yet; this is not a "
                "failure of the Mac tooling (its AWDL DNS-SD self-test passed)"
            ),
            "match_confidence": "none",
            "matched_peers": [],
        }
    else:
        discovery = {
            "verdict": "undetermined",
            "reason": "insufficient evidence to judge discovery",
            "match_confidence": "none",
            "matched_peers": [],
        }
    verdict["discovery"] = discovery
    verdict["awdl_data_path"] = counters_delta or {"available": False}

    # --- missing conditions -------------------------------------------------
    missing: list[str] = []
    if phone_ok:
        awdl = phone.get("awdl") or {}
        native = phone.get("native_start") or {}
        supervisor = phone.get("supervisor") or {}
        wifi = phone.get("wifi") or {}
        startup = phone.get("startup") or {}
        if not native.get("field5_true"):
            missing.append(
                "mosey 的发现/接收请求没有调用原生 mosey_start："
                "config-trace 只有 resolved_mosey_start_5、没有 field5_true "
                "(native/config.c: wrapper installed, never invoked)"
            )
        if not awdl.get("session_active"):
            missing.append(
                "手机侧 AWDL 会话未建立："
                f"opairshare_awdl_target_state={awdl.get('target_state_raw')}；"
                f"opairshare_channel_state={awdl.get('channel_state_raw')}；"
                "vdev=255 表示没有 AWDL vdev"
            )
        if not (awdl.get("mosey0") or {}).get("exists"):
            missing.append("mosey0 接口不存在（/sys/class/net/mosey0）")
        if counters_delta and counters_delta["rx_bytes_delta"] > 0 and counters_delta[
            "tx_bytes_delta"
        ] < 1024:
            missing.append(
                "扫描期间手机 mosey0 收到 "
                f"{counters_delta['rx_bytes_delta']} 字节，只发出 "
                f"{counters_delta['tx_bytes_delta']} 字节：mosey 在收 Mac 的 AWDL 数据，"
                "但 AirDrop 广播/响应没有从空口发出（Java advertising_started 未落到数据面）"
            )
        if self_peers and not awdl_peers:
            missing.append(
                "扫描窗口内只看到本机 sharingd 的 AirDrop 广告（awdl0 环回记录，MAC 与主机 "
                "awdl0 相同），没有看到手机的广播；该记录不能算作发现对端"
            )
        if supervisor.get("background_receive_host_disabled"):
            missing.append(
                "supervisor 仍在输出 'OShareServer host absent in com.oneplus.oshare; "
                "background receive host disabled'（若桥接收端已工作，该检查本身需要修正）"
            )
        if wifi.get("enabled") is False:
            missing.append(
                "Wi-Fi 在当前快照中不是 enabled 状态（cmd wifi status: disabled；"
                "若刚执行过 control.sh start 可能仍在 HAL 切换窗口内，需等稳定后重采）"
            )
        elif wifi.get("frequency_mhz") and not wifi.get("coex_same149_ok"):
            missing.append(
                f"STA 当前 {wifi.get('frequency_mhz')}MHz，"
                f"coex same149 需要 {wifi.get('coex_required_frequency_mhz')}MHz"
            )
        if not startup.get("receive_gate_open") and not startup.get("receive_host_ready"):
            missing.append("接收宿主未就绪（startup-trace 无 RECEIVE_HOST_READY/RECEIVE_GATE_OPEN）")
    elif not phone:
        missing.append("缺少手机侧证据包，无法区分“手机没广播”和“Mac 工具问题”")
    if not host_ok:
        missing.append("Mac 侧 AWDL DNS-SD 通路不可用（awdl0 或自检失败）")
    verdict["missing_conditions"] = missing

    # --- optional send result ----------------------------------------------
    if send:
        send_verdict = {
            "attempted": True,
            "target": send.get("target"),
            "success": bool(send.get("success")),
            "reason": send.get("reason") or "",
            "log": send.get("log"),
            "raw_output_tail": send.get("stdout_tail"),
        }
    else:
        send_verdict = {
            "attempted": False,
            "reason": "Mac->phone send not attempted in this run",
        }
    verdict["send"] = send_verdict

    # --- overall ------------------------------------------------------------
    if discovery["verdict"] == "harness-error":
        overall, exit_code = "harness-error", 3
    elif discovery["verdict"] == "pass" and (not send or send.get("success")):
        overall, exit_code = "pass", 0
    elif discovery["verdict"] == "pass":
        overall, exit_code = "undetermined", 2  # discovery passed, send not proven
    elif discovery["verdict"] == "fail":
        overall, exit_code = "fail", 1
    else:
        overall, exit_code = "undetermined", 2
    if send and send.get("success") and discovery["verdict"] == "pass":
        overall, exit_code = "pass", 0
    elif send and send.get("attempted") and not send.get("success") and discovery["verdict"] == "pass":
        overall, exit_code = "fail", 1
    verdict["overall"] = {
        "verdict": overall,
        "reason": discovery["reason"],
        "exit_code": exit_code,
    }
    verdict["next_steps"] = _next_steps(discovery, advertising_state, missing, host_ok)

    # --- emit ---------------------------------------------------------------
    text = json.dumps(verdict, indent=2, ensure_ascii=False)
    print(text)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    if args.markdown:
        md = render_markdown(verdict)
        os.makedirs(os.path.dirname(os.path.abspath(args.markdown)), exist_ok=True)
        with open(args.markdown, "w", encoding="utf-8") as handle:
            handle.write(md)
    return exit_code


def _counters_delta(before: dict | None, after: dict | None) -> dict | None:
    if not before or not after:
        return None
    if "tx_bytes" not in before or "tx_bytes" not in after:
        return None

    def delta(key: str) -> int:
        return int(after.get(key, 0) or 0) - int(before.get(key, 0) or 0)

    return {
        "available": True,
        "tx_bytes_delta": delta("tx_bytes"),
        "rx_bytes_delta": delta("rx_bytes"),
        "tx_packets_delta": delta("tx_packets"),
        "rx_packets_delta": delta("rx_packets"),
        "before": {k: before.get(k) for k in ("timestamp", "tx_bytes", "rx_bytes", "target", "channel")},
        "after": {k: after.get(k) for k in ("timestamp", "tx_bytes", "rx_bytes", "target", "channel")},
    }


def _next_steps(discovery, advertising_state, missing, host_ok) -> list[str]:
    steps = []
    if not host_ok:
        steps.append("先修复 Mac 侧：确认 awdl0 UP、Wi-Fi 开启，并让 self-test 通过")
    if advertising_state == "inactive":
        steps.append("按 missing_conditions 修复手机侧原生 mosey_start / AWDL 会话，再重跑本工具")
    if discovery.get("verdict") == "undetermined" and advertising_state == "unknown":
        steps.append("补采手机侧证据包（collect_phone_evidence.py）以便区分手机未广播与工具问题")
    if discovery.get("verdict") == "pass" and not missing:
        steps.append("发现已通过；下一步做 Mac->手机 发送：opendrop send（见 docs）")
    if discovery.get("verdict") == "pass":
        steps.append("发现已通过；可推进 Mac->手机 发送以验证 OShare 邀请/接收链路")
    return steps


def render_markdown(verdict: dict) -> str:
    lines = [
        "# AirDrop 端到端验证判定",
        "",
        f"- 生成时间：{verdict['generated_at']}",
        f"- 标签：{verdict.get('label') or '-'}",
        f"- **总体：{verdict['overall']['verdict'].upper()}**（exit {verdict['overall']['exit_code']}）",
        f"- 发现：{verdict['discovery']['verdict']} — {verdict['discovery']['reason']}",
        f"- 手机广播状态：{verdict['phone_advertising']['state']} — {verdict['phone_advertising']['detail']}",
        "",
        "## 检查项",
        "",
        "| 检查 | 状态 | 详情 |",
        "| --- | --- | --- |",
    ]
    for item in verdict["checks"]:
        detail = str(item["detail"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {item['id']} | {item['status']} | {detail} |")
    if verdict["missing_conditions"]:
        lines += ["", "## 缺条件（未满足则无法判定/无法通过）", ""]
        lines += [f"{i + 1}. {text}" for i, text in enumerate(verdict["missing_conditions"])]
    if verdict["next_steps"]:
        lines += ["", "## 下一步", ""]
        lines += [f"- {text}" for text in verdict["next_steps"]]
    if verdict["discovery"].get("matched_peers"):
        lines += ["", "## 匹配到的对端", ""]
        for peer in verdict["discovery"]["matched_peers"]:
            lines.append(
                f"- instance={peer.get('instance')} host={peer.get('host')} "
                f"port={peer.get('port')} addr={', '.join(peer.get('addresses') or [])} "
                f"if={peer.get('interface')} txt={peer.get('txt')}"
            )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
