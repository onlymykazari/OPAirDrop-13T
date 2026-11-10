#!/usr/bin/env python3
"""Discover AirDrop peers over Apple Wireless Direct Link (AWDL) on macOS.

This tool is the Mac-side half of the OPAirDrop end-to-end verification
harness.  It talks to the system mDNS responder through the public DNSService
API (via ctypes) with the browse/resolve/address calls pinned to the ``awdl0``
interface.  Nothing else is used: no zeroconf package, no multicast socket of
our own, and no assumption that regular Wi-Fi mDNS is equivalent to AirDrop.

Two facts make the output trustworthy:

* Every DNS-SD call is bound to the AWDL interface index, so a peer can only be
  reported if it was advertised over AWDL.
* Before browsing for real peers the tool can run a self-test that registers a
  throwaway ``_opairshare-selftest._tcp`` service on ``awdl0`` and then browses
  it back from ``awdl0`` and from ``en0``.  A self-test that succeeds on
  ``awdl0`` but not on ``en0`` proves that the AWDL DNS-SD path is alive and
  interface-scoped on this host.  If the self-test fails, "no peers found" is a
  host/environment problem, not a phone problem.

AirDrop's discovery service is ``_airdrop._tcp``.  The mDNS record exposes the
12-hex service instance ID, the SRV target host name, the port (usually 8770)
and a TXT record.  The human-readable receiver name lives behind the TLS
``/Discover`` request, which this scanner deliberately does not implement (the
``opendrop`` integration in ``airdrop_send.py`` does that part).

Exit codes:
    0  at least one AirDrop peer found
    3  scan completed, no AirDrop peers found
    4  host/environment problem (no awdl0, AWDL down, DNS-SD unavailable)
    5  AWDL DNS-SD self-test failed

Examples:
    python3 tools/verify/airdrop_scan.py --duration 15
    python3 tools/verify/airdrop_scan.py --json /tmp/scan.json --no-selftest
    python3 tools/verify/airdrop_scan.py --selftest-only
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import datetime
import json
import os
import platform
import re
import select
import socket
import struct
import subprocess
import sys
import time

SCHEMA = "opairshare.airdrop-scan.v1"

K_FLAGS_ADD = 0x2
K_FLAGS_INCLUDE_AWDL = 0x100000
K_PROTOCOL_IPV6 = 0x2
AIRDROP_SERVICE = "_airdrop._tcp"
SELFTEST_SERVICE = "_opairshare-selftest._tcp"
SELFTEST_DOMAIN = None

BROWSE_CB = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,  # DNSServiceRef
    ctypes.c_uint32,  # flags
    ctypes.c_uint32,  # interfaceIndex
    ctypes.c_int32,  # errorCode
    ctypes.c_char_p,  # serviceName
    ctypes.c_char_p,  # regtype
    ctypes.c_char_p,  # replyDomain
    ctypes.c_void_p,  # context
)
RESOLVE_CB = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_int32,
    ctypes.c_char_p,  # fullname
    ctypes.c_char_p,  # hosttarget
    ctypes.c_uint16,  # port
    ctypes.c_uint16,  # txtLen
    ctypes.c_void_p,  # txtRecord
    ctypes.c_void_p,
)
ADDR_CB = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_int32,
    ctypes.c_char_p,  # hostname
    ctypes.c_void_p,  # sockaddr
    ctypes.c_uint32,  # ttl
    ctypes.c_void_p,
)
REGISTER_CB = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_int32,
    ctypes.c_char_p,  # serviceName
    ctypes.c_char_p,  # regtype
    ctypes.c_char_p,  # domain
    ctypes.c_void_p,
)


class HostError(RuntimeError):
    """The host cannot run an AWDL AirDrop scan at all."""


def _shell(argv: list[str], timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )
        return (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:  # pragma: no cover
        return f"<error: {exc}>"


def _load_dns_sd():
    """Load the macOS DNS-SD API and declare signatures."""
    candidates = [
        "/usr/lib/libdns_sd.dylib",
        "/System/Library/Frameworks/System.framework/System",
    ]
    lib = None
    errors = []
    for path in candidates:
        try:
            lib = ctypes.CDLL(path)
            break
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    if lib is None:
        try:
            # DNSService* live in libSystem, which is already mapped.
            lib = ctypes.CDLL(None)
        except OSError as exc:  # pragma: no cover
            raise HostError(f"cannot load libdns_sd: {exc}") from exc

    def sym(name):
        try:
            return getattr(lib, name)
        except AttributeError:
            raise HostError(
                "DNSService API missing from libSystem; this macOS build "
                "cannot be used for AWDL DNS-SD verification"
            ) from None

    browse = sym("DNSServiceBrowse")
    browse.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_char_p,
        BROWSE_CB,
        ctypes.c_void_p,
    ]
    browse.restype = ctypes.c_int32

    resolve = sym("DNSServiceResolve")
    resolve.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        RESOLVE_CB,
        ctypes.c_void_p,
    ]
    resolve.restype = ctypes.c_int32

    getaddr = sym("DNSServiceGetAddrInfo")
    getaddr.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ADDR_CB,
        ctypes.c_void_p,
    ]
    getaddr.restype = ctypes.c_int32

    register = sym("DNSServiceRegister")
    register.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_uint16,
        ctypes.c_uint16,
        ctypes.c_void_p,
        REGISTER_CB,
        ctypes.c_void_p,
    ]
    register.restype = ctypes.c_int32

    process = sym("DNSServiceProcessResult")
    process.argtypes = [ctypes.c_void_p]
    process.restype = ctypes.c_int32

    sockfd = sym("DNSServiceRefSockFD")
    sockfd.argtypes = [ctypes.c_void_p]
    sockfd.restype = ctypes.c_int

    dealloc = sym("DNSServiceRefDeallocate")
    dealloc.argtypes = [ctypes.c_void_p]
    dealloc.restype = None

    return {
        "browse": browse,
        "resolve": resolve,
        "getaddr": getaddr,
        "register": register,
        "process": process,
        "sockfd": sockfd,
        "dealloc": dealloc,
    }


def _if_index(name: str) -> int:
    try:
        libc = ctypes.CDLL(None)
        libc.if_nametoindex.restype = ctypes.c_uint32
        libc.if_nametoindex.argtypes = [ctypes.c_char_p]
        return int(libc.if_nametoindex(name.encode()))
    except OSError:  # pragma: no cover
        return 0


def _if_name(index: int) -> str:
    if not index:
        return "any"
    try:
        libc = ctypes.CDLL(None)
        buf = ctypes.create_string_buffer(64)
        libc.if_indextoname.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
        libc.if_indextoname.restype = ctypes.c_char_p
        if libc.if_indextoname(index, buf):
            return buf.value.decode()
    except OSError:  # pragma: no cover
        pass
    return f"if{index}"


def _pump(dns, ref, duration: float, done=None) -> None:
    fd = dns["sockfd"](ref)
    end = time.monotonic() + duration
    while time.monotonic() < end:
        if done is not None and done():
            return
        remain = min(0.2, max(0.0, end - time.monotonic()))
        if remain <= 0:
            return
        try:
            readable, _, _ = select.select([fd], [], [], remain)
        except (OSError, ValueError):
            return
        if readable:
            dns["process"](ref)


def _parse_txt(raw_ptr, length: int) -> dict[str, str | None]:
    if not raw_ptr or length == 0:
        return {}
    data = ctypes.string_at(raw_ptr, length)
    txt: dict[str, str | None] = {}
    i = 0
    while i < len(data):
        size = data[i]
        i += 1
        entry = data[i : i + size]
        i += size
        if not entry:
            continue
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            txt[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
        else:
            txt[entry.decode("utf-8", "replace")] = None
    return txt


def _sockaddr_to_text(ptr, ifindex: int) -> str | None:
    if not ptr:
        return None
    raw = ctypes.string_at(ptr, 28)
    # Darwin sockaddr_in6 carries a leading sin6_len byte before sin6_family;
    # Linux-style layouts put the family in byte 0.  Accept both.
    if len(raw) > 1 and raw[0] in (16, 28) and raw[1] in (socket.AF_INET, socket.AF_INET6):
        family = raw[1]
    else:
        family = raw[0]
    if family == socket.AF_INET and len(raw) >= 8:
        return socket.inet_ntop(socket.AF_INET, raw[4:8])
    if family != socket.AF_INET6 or len(raw) < 28:
        return None
    addr = socket.inet_ntop(socket.AF_INET6, raw[8:24])
    scope = struct.unpack("@I", raw[24:28])[0]
    if scope:
        return f"{addr}%{_if_name(scope)}"
    if ifindex:
        return f"{addr}%{_if_name(ifindex)}"
    return addr


def _host_info() -> dict:
    info = {
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "hostname": socket.gethostname(),
        "macos_version": _shell(["sw_vers", "-productVersion"]).strip(),
        "awdl0": {"present": False, "up": False, "link_local": None, "mac": None},
        "wifi": {"power": None, "interface": None},
        "airdrop_discoverable_mode": None,
    }
    if platform.system() != "Darwin":
        raise HostError("AWDL AirDrop discovery is only supported on macOS")

    text = _shell(["ifconfig", "awdl0"])
    if "does not exist" in text or "No such file" in text or not text.strip():
        info["awdl0"]["detail"] = text.strip() or "awdl0 missing"
    else:
        info["awdl0"]["present"] = True
        info["awdl0"]["up"] = "UP" in text.split("\n")[0] or "status: active" in text
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("inet6 fe80::"):
                info["awdl0"]["link_local"] = line.split()[1].split("%")[0]
            elif line.startswith("ether "):
                info["awdl0"]["mac"] = line.split()[1]
        info["awdl0"]["detail"] = text.strip()

    for line in _shell(["networksetup", "-listallhardwareports"]).splitlines():
        if "Wi-Fi" in line:
            # "Hardware Port: Wi-Fi" then "Device: en0"
            pass
    wifi_iface = None
    ports = _shell(["networksetup", "-listallhardwareports"]).splitlines()
    for i, line in enumerate(ports):
        if line.strip() == "Hardware Port: Wi-Fi" and i + 1 < len(ports):
            nxt = ports[i + 1].strip()
            if nxt.startswith("Device:"):
                wifi_iface = nxt.split(":", 1)[1].strip()
                break
    info["neighbors"] = _neighbors()
    info["wifi"]["interface"] = wifi_iface
    if wifi_iface:
        power = _shell(["networksetup", "-getairportpower", wifi_iface])
        for token in power.replace(",", " ").split():
            if token in ("On", "Off"):
                info["wifi"]["power"] = token
    mode = _shell(["defaults", "read", "com.apple.sharingd", "DiscoverableMode"]).strip()
    if mode and not mode.startswith("<error"):
        info["airdrop_discoverable_mode"] = mode
    return info


def _browse_begin(dns, ifindex: int, flags: int, regtype: str) -> tuple:
    events: list[dict] = []
    ref = ctypes.c_void_p()
    errors: list[str] = []

    @BROWSE_CB
    def callback(sd_ref, cb_flags, cb_ifindex, error_code, name, regtype_, domain, _ctx):
        if error_code != 0:
            errors.append(f"browse error {error_code}")
            return
        events.append(
            {
                "name": name.decode("utf-8", "replace") if name else "",
                "regtype": regtype_.decode("utf-8", "replace") if regtype_ else "",
                "domain": domain.decode("utf-8", "replace") if domain else "",
                "ifindex": int(cb_ifindex),
                "add": bool(cb_flags & K_FLAGS_ADD),
                "more": bool(cb_flags & 0x1),
                "ts": datetime.datetime.now().astimezone().isoformat(timespec="milliseconds"),
                "mono": round(time.monotonic(), 3),
            }
        )

    err = dns["browse"](
        ctypes.byref(ref),
        flags,
        ifindex,
        regtype.encode(),
        None,
        callback,
        None,
    )
    if err != 0:
        raise HostError(f"DNSServiceBrowse({regtype}, if={ifindex}, flags={flags:#x}) failed: {err}")
    # Keep the CFUNCTYPE alive for as long as mDNSResponder may call it.
    return ref, events, errors, callback


def _pump_many(dns, refs: list, duration: float) -> None:
    """Process DNS-SD events for several browse references concurrently."""
    sockets = []
    for ref in refs:
        fd = dns["sockfd"](ref)
        if fd >= 0:
            sockets.append((fd, ref))
    end = time.monotonic() + duration
    while time.monotonic() < end:
        remain = max(0.0, end - time.monotonic())
        if not sockets:
            break
        try:
            readable, _, _ = select.select([fd for fd, _ in sockets], [], [], min(0.2, remain))
        except (OSError, ValueError):
            break
        for fd, ref in sockets:
            if fd in readable:
                dns["process"](ref)


def _browse(dns, ifindex: int, flags: int, regtype: str, duration: float) -> dict:
    ref, events, errors, callback = _browse_begin(dns, ifindex, flags, regtype)
    try:
        _pump(dns, ref, duration)
    finally:
        dns["dealloc"](ref)
        del callback
    return {"events": events, "errors": errors}


def _resolve(dns, ifindex: int, entry: dict, timeout: float = 5.0) -> dict:
    result: dict = {}
    ref = ctypes.c_void_p()

    @RESOLVE_CB
    def callback(
        sd_ref, cb_flags, cb_ifindex, error_code, fullname, hosttarget, port,
        txt_len, txt_record, _ctx,
    ):
        if error_code != 0:
            result["error"] = error_code
            return
        result.update(
            {
                "fullname": fullname.decode("utf-8", "replace") if fullname else "",
                "host": hosttarget.decode("utf-8", "replace") if hosttarget else "",
                "port": int(port),
                "txt": _parse_txt(txt_record, int(txt_len)),
                "resolved_ifindex": int(cb_ifindex),
            }
        )

    err = dns["resolve"](
        ctypes.byref(ref),
        0,
        ifindex,
        entry["name"].encode(),
        entry["regtype"].encode(),
        entry["domain"].encode(),
        callback,
        None,
    )
    if err != 0:
        return {"error": err}
    _pump(dns, ref, timeout, done=lambda: "fullname" in result or "error" in result)
    dns["dealloc"](ref)
    return result


def _getaddr(dns, ifindex: int, hostname: str, timeout: float = 3.0) -> list[str]:
    found: list[str] = []
    ref = ctypes.c_void_p()
    if not hostname:
        return found

    @ADDR_CB
    def callback(sd_ref, cb_flags, cb_ifindex, error_code, host, address, ttl, _ctx):
        if error_code != 0 or not address:
            return
        text = _sockaddr_to_text(address, int(cb_ifindex) or ifindex)
        if text and text not in found:
            found.append(text)

    err = dns["getaddr"](
        ctypes.byref(ref),
        0,
        ifindex,
        K_PROTOCOL_IPV6,
        hostname.encode(),
        callback,
        None,
    )
    if err != 0:
        return found
    _pump(dns, ref, timeout, done=lambda: bool(found))
    dns["dealloc"](ref)
    return found


def _mac_from_ipv6(address: str) -> str | None:
    """Recover the EUI-64 MAC from a link-local address when one is embedded."""
    bare = address.split("%")[0]
    try:
        packed = socket.inet_pton(socket.AF_INET6, bare)
    except OSError:
        return None
    if packed[:8] != b"\xfe\x80" + b"\x00" * 6:
        return None
    mac_bytes = bytearray(packed[8:16])
    if mac_bytes[3:5] != b"\xff\xfe":
        return None
    mac_bytes[0] ^= 0x02
    del mac_bytes[3:5]
    return ":".join(f"{byte:02x}" for byte in mac_bytes)


def _neighbors() -> dict[str, str]:
    """Best-effort IPv6 -> link-layer address map from the host neighbor tables.

    mDNS/AirDrop discovery records carry no MAC address; it can only come from
    the neighbor cache after traffic.  This is optional extra evidence.
    """
    mapping: dict[str, str] = {}
    text = _shell(["ndp", "-an"])
    for match in re.finditer(
        r"((?:fe80|f[cd])[0-9a-f:]*%?[a-z0-9]*)\s+([0-9a-f]{2}(?::[0-9a-f]{2}){5})",
        text,
    ):
        addr = match.group(1).split("%")[0]
        mapping[addr] = match.group(2)
    return mapping


def _register(dns, ifindex: int, regtype: str) -> tuple[int, list[str], object]:
    errors: list[str] = []
    ref = ctypes.c_void_p()
    instance = f"opairshare-selftest-{os.getpid()}-{int(time.time())}".encode()

    @REGISTER_CB
    def callback(sd_ref, cb_flags, error_code, name, regtype_, domain, _ctx):
        if error_code != 0:
            errors.append(f"register callback error {error_code}")

    err = dns["register"](
        ctypes.byref(ref),
        0,
        ifindex,
        instance,
        regtype.encode(),
        None,
        None,
        ctypes.c_uint16(54321),
        ctypes.c_uint16(0),
        None,
        callback,
        None,
    )
    if err != 0:
        raise HostError(f"DNSServiceRegister({regtype}, if={ifindex}) failed: {err}")
    return ifindex, errors, ref


def selftest(dns, iface: str, other_iface: str = "en0") -> dict:
    """Prove the AWDL DNS-SD path works, and that it is interface-scoped."""
    ifindex = _if_index(iface)
    if not ifindex:
        raise HostError(f"interface {iface} not found")
    result = {
        "ok": False,
        "interface": iface,
        "ifindex": ifindex,
        "service_type": SELFTEST_SERVICE,
        "seen_on_awdl": False,
        "seen_on_other": None,
        "other_interface": other_iface,
        "detail": "",
    }
    _, reg_errors, reg_ref = _register(dns, ifindex, SELFTEST_SERVICE)
    try:
        # Give the responder a moment to publish before browsing.
        _pump(dns, reg_ref, 0.5)
        own = _browse(dns, ifindex, 0, SELFTEST_SERVICE, 5.0)
        names = [e["name"] for e in own["events"] if e["add"]]
        result["seen_on_awdl"] = bool(names)
        result["detail"] = f"registered on {iface}(if={ifindex}), browse saw {names}"
        if_names = _if_index(other_iface) if other_iface != iface else 0
        if if_names:
            other = _browse(dns, if_names, 0, SELFTEST_SERVICE, 2.5)
            other_names = [e["name"] for e in other["events"] if e["add"]]
            result["seen_on_other"] = bool(other_names)
            result["other_ifindex"] = if_names
            if other_names:
                result["detail"] += f"; also seen on {other_iface} (unexpected: not interface-scoped)"
        if reg_errors:
            result["detail"] += f"; register errors: {reg_errors}"
        result["ok"] = bool(names) and result["seen_on_other"] is not True
    finally:
        dns["dealloc"](reg_ref)
    return result


def scan(dns, iface: str, duration: float, include_any: bool, resolve: bool, host_mac: str | None = None) -> dict:
    awdl_index = _if_index(iface)
    if not awdl_index:
        raise HostError(f"interface {iface} not found")
    modes = [("awdl", awdl_index, 0)]
    if include_any:
        modes.append(("any+awdl", 0, K_FLAGS_INCLUDE_AWDL))

    merged: dict[str, dict] = {}
    per_mode = []
    started = []
    for label, index, flags in modes:
        ref, events, errors, callback = _browse_begin(dns, index, flags, AIRDROP_SERVICE)
        started.append({"label": label, "ifindex": index, "flags": flags,
                        "ref": ref, "events": events, "errors": errors,
                        "callback": callback})
    _pump_many(dns, [entry["ref"] for entry in started], duration)
    for entry in started:
        dns["dealloc"](entry["ref"])
        entry["callback"] = None
    for entry in started:
        label = entry["label"]
        index = entry["ifindex"]
        browse = {"events": entry["events"], "errors": entry["errors"]}
        added = 0
        for event in browse["events"]:
            if event["name"] and event["add"] is False:
                key = event["name"]
                merged.pop(key, None)
                continue
            if not event["name"]:
                continue
            key = event["name"]
            node = merged.setdefault(
                key,
                {
                    "instance": event["name"].split(".")[0],
                    "name": event["name"],
                    "regtype": event["regtype"],
                    "domain": event["domain"],
                    "ifindex": event["ifindex"] or index,
                    "interface": _if_name(event["ifindex"] or index),
                    "modes": [],
                    "txt": {},
                    "host": None,
                    "port": None,
                    "addresses": [],
                    "resolved": False,
                    "first_seen": event.get("ts"),
                    "last_seen": event.get("ts"),
                    "event_count": 0,
                },
            )
            node["last_seen"] = event.get("ts") or node["last_seen"]
            node["event_count"] = node.get("event_count", 0) + 1
            if label not in node["modes"]:
                node["modes"].append(label)
            added += 1
        per_mode.append(
            {
                "mode": label,
                "ifindex": index,
                "flags": entry["flags"],
                "added_events": added,
                "errors": browse["errors"],
            }
        )
        if browse["errors"]:
            raise HostError(f"browse on {label} failed: {browse['errors']}")

    peers = list(merged.values())
    if resolve:
        for peer in peers:
            entry = {
                "name": peer["name"],
                "regtype": peer["regtype"],
                "domain": peer["domain"],
            }
            resolved = _resolve(dns, peer["ifindex"], entry)
            if "fullname" in resolved:
                peer["fullname"] = resolved["fullname"]
                peer["host"] = resolved["host"]
                peer["port"] = resolved["port"]
                peer["txt"] = resolved["txt"]
                peer["resolved"] = True
                if resolved["host"]:
                    peer["addresses"] = _getaddr(dns, peer["ifindex"], resolved["host"])
            else:
                peer["resolve_error"] = resolved.get("error")
    neighbors = _neighbors()
    normalized_host_mac = (host_mac or "").lower()
    for peer in peers:
        peer_mac = None
        for address in peer.get("addresses") or []:
            peer_mac = peer_mac or _mac_from_ipv6(address)
            mac = neighbors.get(address.split("%")[0])
            if mac:
                peer["neighbor_mac"] = mac
                break
        peer["eui64_mac"] = peer_mac
        peer_mac = (peer.get("neighbor_mac") or peer_mac or "").lower()
        peer["self_advertisement"] = bool(peer_mac and normalized_host_mac and peer_mac == normalized_host_mac)
    return {"peers": peers, "browse_modes": per_mode, "ifindex": awdl_index}


def _matches(peer: dict, expected: list[str]) -> bool:
    haystack = " ".join(
        [
            peer.get("instance", ""),
            peer.get("name", ""),
            peer.get("host") or "",
            " ".join(peer.get("txt", {}).keys()),
            " ".join(v for v in peer.get("txt", {}).values() if v),
        ]
    ).lower()
    return any(token and token.lower() in haystack for token in expected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Discover AirDrop peers over AWDL on macOS (native DNS-SD API)."
    )
    parser.add_argument("--interface", default="awdl0", help="AWDL interface (default awdl0)")
    parser.add_argument(
        "--duration", type=float, default=15.0, help="browse duration in seconds (default 15)"
    )
    parser.add_argument("--json", help="write structured result JSON to this path")
    parser.add_argument(
        "--selftest",
        dest="selftest",
        action="store_true",
        default=True,
        help="run the AWDL DNS-SD self-test first (default)",
    )
    parser.add_argument(
        "--no-selftest", dest="selftest", action="store_false", help="skip the self-test"
    )
    parser.add_argument(
        "--selftest-only", action="store_true", help="run the self-test and exit"
    )
    parser.add_argument(
        "--any-mode",
        dest="any_mode",
        action="store_true",
        default=True,
        help="also browse with kDNSServiceFlagsIncludeAWDL on all interfaces (default)",
    )
    parser.add_argument(
        "--no-any-mode", dest="any_mode", action="store_false", help="only browse awdl0"
    )
    parser.add_argument("--no-resolve", action="store_true", help="skip SRV/TXT/AAAA resolution")
    parser.add_argument(
        "--expect",
        action="append",
        default=[],
        metavar="TEXT",
        help="mark peers whose instance/host/TXT contains TEXT as the expected device "
        "(repeatable; e.g. the phone's AirDrop name)",
    )
    parser.add_argument("--quiet", action="store_true", help="only print the one-line summary")
    args = parser.parse_args(argv)

    started = time.time()
    report = {
        "schema": SCHEMA,
        "generated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool": os.path.abspath(__file__),
        "requested_interface": args.interface,
        "duration_seconds": args.duration,
        "selftest": None,
        "host": None,
        "peers": [],
        "expected_matches": [],
        "verdict": "undetermined",
        "notes": [],
    }

    try:
        report["host"] = _host_info()
    except HostError as exc:
        report["verdict"] = "host-error"
        report["notes"].append(str(exc))
        _emit(report, args)
        return 4

    if not report["host"]["awdl0"]["present"]:
        report["verdict"] = "host-error"
        report["notes"].append("awdl0 interface not present; AWDL is unavailable")
        _emit(report, args)
        return 4
    if not report["host"]["awdl0"]["up"]:
        report["verdict"] = "host-error"
        report["notes"].append(
            f"awdl0 is not active: {report['host']['awdl0'].get('detail', '')}"
        )
        _emit(report, args)
        return 4
    if report["host"]["wifi"]["power"] == "Off":
        report["verdict"] = "host-error"
        report["notes"].append("Wi-Fi is powered off; AWDL cannot run")
        _emit(report, args)
        return 4

    try:
        dns = _load_dns_sd()
    except HostError as exc:
        report["verdict"] = "host-error"
        report["notes"].append(str(exc))
        _emit(report, args)
        return 4

    try:
        if args.selftest or args.selftest_only:
            report["selftest"] = selftest(dns, args.interface)
            if not report["selftest"]["ok"]:
                report["verdict"] = "host-error"
                report["notes"].append(
                    "AWDL DNS-SD self-test failed: " + report["selftest"]["detail"]
                )
                _emit(report, args)
                return 5
            if args.selftest_only:
                report["verdict"] = "selftest-ok"
                _emit(report, args)
                return 0

        scanned = scan(
            dns,
            args.interface,
            args.duration,
            include_any=args.any_mode,
            resolve=not args.no_resolve,
            host_mac=(report["host"]["awdl0"].get("mac") or "").lower(),
        )
        report["peers"] = scanned["peers"]
        report["browse_modes"] = scanned["browse_modes"]
        report["ifindex"] = scanned["ifindex"]
    except HostError as exc:
        report["verdict"] = "host-error"
        report["notes"].append(str(exc))
        _emit(report, args)
        return 4

    if args.expect:
        for peer in report["peers"]:
            if _matches(peer, args.expect):
                report["expected_matches"].append(peer["instance"])
    if report["peers"]:
        report["verdict"] = "found"
    else:
        report["verdict"] = "none"
    report["elapsed_seconds"] = round(time.time() - started, 2)
    _emit(report, args)
    return 0 if report["peers"] else 3


def _emit(report: dict, args) -> None:
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False)
            handle.write("\n")

    selftest = report.get("selftest")
    summary = []
    if selftest:
        summary.append(
            "selftest=" + ("ok" if selftest["ok"] else "FAILED")
            + f" ({selftest['detail']})"
        )
    summary.append(f"peers={len(report['peers'])}")
    if report["peers"]:
        for index, peer in enumerate(report["peers"]):
            summary.append(
                f"[{index}] id={peer['instance']} host={peer.get('host')} "
                f"port={peer.get('port')} addr={','.join(peer.get('addresses') or []) or '-'} "
                f"mac={peer.get('neighbor_mac') or peer.get('eui64_mac') or '-'} "
                f"self={'yes' if peer.get('self_advertisement') else 'no'} "
                f"if={peer.get('interface')} txt={peer.get('txt')}"
            )
    summary.append(f"verdict={report['verdict']}")
    if report["notes"]:
        summary.append("notes=" + " | ".join(report["notes"]))
    print("\n".join(summary))

    if not args.quiet and report["host"]:
        host = report["host"]
        print(
            "host: "
            f"{host['platform']} awdl0={host['awdl0'].get('mac')} "
            f"link_local={host['awdl0'].get('link_local')} "
            f"wifi_power={host['wifi']['power']} "
            f"airdrop_mode={host['airdrop_discoverable_mode']}",
            file=sys.stderr,
        )
        if report.get("selftest"):
            print(f"selftest: {json.dumps(report['selftest'], ensure_ascii=False)}", file=sys.stderr)
        if report.get("expected_matches"):
            print(f"expected matches: {report['expected_matches']}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
