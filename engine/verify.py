"""Verify engine (native, cross-platform).

Runs DVR reachability checks directly from the panel process: TCP ports,
ONVIF POST, RTSP OPTIONS. These work everywhere (Windows demo + Linux device).

The WireGuard handshake and ping checks run only on Linux (where ``wg``/``ping``
exist). On other platforms they are reported as SKIP so the DVR checks still
produce a meaningful report during a Windows demo.
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Callable

from . import brands

LogFn = Callable[[str, str], None]

IS_LINUX = sys.platform.startswith("linux")
HANDSHAKE_MAX_AGE = 300


def _report(results: dict, log: LogFn, name: str, status: str, detail: str) -> None:
    results[name] = {"status": status, "detail": detail}
    if status == "PASS":
        log("ok", f"✓ {name}: {detail}")
    elif status == "SKIP":
        log("info", f"− {name}: SKIP ({detail})")
    else:
        log("error", f"✗ {name}: {detail}")


def _tcp(ip: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((ip, port))
        return True, "open"
    except Exception as exc:
        return False, str(exc)
    finally:
        s.close()


def _check_handshake(site: dict) -> tuple[str, str]:
    if not IS_LINUX:
        return "SKIP", "bukan Linux (wg tidak tersedia)"
    iface = site.get("vpn_interface", "wg0")
    try:
        out = subprocess.check_output(
            ["wg", "show", iface, "latest-handshakes"],
            stderr=subprocess.STDOUT, text=True, timeout=10)
    except Exception as exc:
        return "FAIL", f"wg show failed: {exc}"
    now = int(time.time())
    best = None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].isdigit():
            hs = int(parts[1])
            if hs > 0 and (best is None or now - hs < best):
                best = now - hs
    if best is None:
        return "FAIL", "belum ada handshake"
    if best <= HANDSHAKE_MAX_AGE:
        return "PASS", f"handshake {best}s lalu"
    return "FAIL", f"handshake stale {best}s lalu"


def _check_ping(site: dict) -> tuple[str, str]:
    if not IS_LINUX:
        return "SKIP", "bukan Linux (ping tidak dipakai sebagai gate)"
    try:
        r = subprocess.run(
            ["ping", "-c", "1", "-W", "2", site["ip_dvr"]],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6)
        return ("PASS" if r.returncode == 0 else "FAIL"), f"exit {r.returncode}"
    except Exception as exc:
        return "FAIL", str(exc)


def _check_ports(site: dict) -> dict[str, tuple[str, str]]:
    out = {}
    for p in (site.get("port_onvif"), site.get("port_rtsp"), site.get("port_sdk")):
        ok, d = _tcp(site["ip_dvr"], p)
        out[f"port_{p}"] = ("PASS" if ok else "FAIL", d)
    return out


def _check_onvif(site: dict) -> tuple[str, str]:
    ip = site["ip_dvr"]
    port = site.get("port_onvif", 80)
    url = f"http://{ip}:{port}/onvif/device_service"
    try:
        # ONVIF device_service only accepts SOAP POST (GET -> 405).
        req = urllib.request.Request(url, data=b"", method="POST")
        resp = urllib.request.urlopen(req, timeout=6)
        ok = resp.status in (200, 401, 405)
        return ("PASS" if ok else "FAIL"), f"http {resp.status}"
    except urllib.error.HTTPError as exc:
        ok = exc.code in (200, 401, 405)
        return ("PASS" if ok else "FAIL"), f"http {exc.code}"
    except Exception as exc:
        return "FAIL", str(exc)


def _check_rtsp(site: dict) -> tuple[str, str]:
    ip = site["ip_dvr"]
    port = site.get("port_rtsp", 554)
    ok, d = _tcp(ip, port)
    if not ok:
        return "FAIL", d
    brand = brands.get_brand(site)
    # Use the brand's real RTSP path so the probe is meaningful per vendor.
    path = brands.profile(brand)["rtsp_path"](1, 0)
    try:
        s = socket.socket()
        s.settimeout(5)
        s.connect((ip, port))
        req = (
            f"OPTIONS rtsp://{ip}:{port}{path} RTSP/1.0\r\n"
            "CSeq: 1\r\n\r\n"
        ).encode()
        s.sendall(req)
        data = s.recv(4096)
        s.close()
        status = data.split(b"\r\n")[0].decode(errors="replace") if data else ""
        ok2 = any(x in status for x in ("200", "401", "404"))
        return ("PASS" if ok2 else "FAIL"), (status or "no response")
    except Exception as exc:
        return "FAIL", str(exc)


def verify_site(site: dict, secrets: dict, log: LogFn) -> dict[str, dict[str, str]]:
    log("info", f"== Verify lokal {site.get('site_id')} ({site.get('nama_lokasi')}) ==")
    results: dict[str, dict[str, str]] = {}

    _report(results, log, "vpn_handshake", *_check_handshake(site))
    _report(results, log, "ping_dvr", *_check_ping(site))

    for name, (status, detail) in _check_ports(site).items():
        _report(results, log, name, status, detail)

    _report(results, log, "onvif", *_check_onvif(site))
    _report(results, log, "rtsp", *_check_rtsp(site))

    passed = sum(1 for r in results.values() if r["status"] == "PASS")
    failed = sum(1 for r in results.values() if r["status"] == "FAIL")
    skipped = sum(1 for r in results.values() if r["status"] == "SKIP")
    log("ok" if failed == 0 else "error",
        f"Verify selesai: {passed} pass, {failed} fail, {skipped} skip.")
    return results
