"""Idempotent LOCAL deploy engine (runs ON the Armbian device itself).

Self-service model: the panel IS the device. No SSH/paramiko — configs are
written directly to the local filesystem and applied with ``systemctl`` /
``iptables`` / ``sysctl`` via subprocess. Safe to run repeatedly: existing
files are backed up to ``*.sppg.bak`` and systemd units are ``enable``/
``restart`` (no-ops when already running).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

from . import render

LogFn = Callable[[str, str], None]

WIREGUARD_CONF = Path("/etc/wireguard/wg0.conf")
FIREWALL_SCRIPT = Path("/usr/local/sbin/sppg-firewall.sh")
SYSCTL_CONF = Path("/etc/sysctl.d/99-sppg-ipforward.conf")
OPENVPN_CONF = Path("/etc/openvpn/client/sppg.conf")

IS_LINUX = sys.platform.startswith("linux")


def _run(cmd, log: LogFn, check: bool = True) -> int:
    display = cmd if isinstance(cmd, str) else " ".join(cmd)
    log("cmd", "$ " + display)
    proc = subprocess.Popen(
        cmd,
        shell=isinstance(cmd, str),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        if line:
            log("out", line)
    code = proc.wait()
    if check and code != 0:
        raise RuntimeError(f"command exit {code}: {display}")
    return code


def _write_file(path: Path, content: str, mode: str, log: LogFn) -> None:
    payload = content.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() == payload:
            log("info", f"tidak berubah: {path}")
            return
        backup = str(path) + ".sppg.bak"
        shutil.copy2(path, backup)
        log("info", f"backup: {path} -> {backup}")
    path.write_bytes(payload)
    os.chmod(path, int(mode, 8))
    log("ok", f"write: {path}")


def _deploy_wireguard(site, secrets, log) -> None:
    conf = render.render_wg0_conf(site, secrets)
    _write_file(WIREGUARD_CONF, conf, "0600", log)
    _run(["systemctl", "enable", "wg-quick@wg0"], log)
    _run(["systemctl", "restart", "wg-quick@wg0"], log)
    log("ok", "WireGuard wg0 aktif (systemctl).")


def _deploy_openvpn(site, secrets, log) -> None:
    conf = render.render_openvpn_conf(site, secrets)
    if not conf.strip():
        raise ValueError("openvpn_config kosong — paste file .ovpn dulu di wizard.")
    _write_file(OPENVPN_CONF, conf, "0600", log)
    _run(["systemctl", "enable", "openvpn-client@sppg"], log)
    _run(["systemctl", "restart", "openvpn-client@sppg"], log)
    log("ok", "OpenVPN client sppg aktif (systemctl).")


def _deploy_firewall(site, log) -> None:
    script = render.render_firewall(site)
    _write_file(FIREWALL_SCRIPT, script, "0755", log)
    _run([str(FIREWALL_SCRIPT)], log)
    log("ok", "Firewall iptables diterapkan (DNAT + whitelist DVR).")


def _persist_ipforward(log) -> None:
    content = render.render_sysctl_ipforward()
    _write_file(SYSCTL_CONF, content, "0644", log)
    _run(["sysctl", "-p", str(SYSCTL_CONF)], log)
    log("ok", "net.ipv4.ip_forward=1 persisten.")


def _simulate_deploy(site: dict, secrets: dict, log: LogFn) -> None:
    """Dry-run for non-Linux (Windows demo): show what WOULD be written/run."""
    log("warn", "[SIMULASI] Berjalan di non-Linux — menampilkan konfigurasi tanpa menerapkannya.")
    vpn_type = site.get("vpn_type", "wireguard")
    if vpn_type == "wireguard":
        log("cmd", "write: " + str(WIREGUARD_CONF))
        log("out", render.render_wg0_conf(site, secrets))
        log("cmd", "systemctl enable wg-quick@wg0 && systemctl restart wg-quick@wg0")
    elif vpn_type == "openvpn":
        log("cmd", "write: " + str(OPENVPN_CONF))
        log("out", render.render_openvpn_conf(site, secrets))
        log("cmd", "systemctl enable openvpn-client@sppg && systemctl restart openvpn-client@sppg")
    log("cmd", "write: " + str(FIREWALL_SCRIPT))
    log("out", render.render_firewall(site))
    log("cmd", "sh " + str(FIREWALL_SCRIPT))
    log("cmd", "write: " + str(SYSCTL_CONF))
    log("out", render.render_sysctl_ipforward())
    log("cmd", "sysctl -p " + str(SYSCTL_CONF))
    log("info", "Konfigurasi di atas AKAN diterapkan saat panel berjalan di Armbian.")


def deploy_site(site: dict, secrets: dict, log: LogFn) -> None:
    log("info", f"== Deploy lokal {site.get('site_id')} ({site.get('nama_lokasi')}) ==")
    if not IS_LINUX:
        _simulate_deploy(site, secrets, log)
        log("ok", "Deploy (simulasi) selesai.")
        return
    vpn_type = site.get("vpn_type", "wireguard")
    if vpn_type == "wireguard":
        _deploy_wireguard(site, secrets, log)
    elif vpn_type == "openvpn":
        _deploy_openvpn(site, secrets, log)
    else:
        raise ValueError(f"vpn_type tidak dikenal: {vpn_type}")
    _deploy_firewall(site, log)
    _persist_ipforward(log)
    log("ok", f"Deploy selesai untuk {site.get('site_id')}.")


def reset_device(log: LogFn) -> None:
    """Total reset: stop/disable VPN, remove firewall + config files.

    Idempotent and safe to run when nothing is deployed. On non-Linux it only
    logs a simulation note (nothing to remove).
    """
    log("info", "== Reset total (matikan VPN + hapus file konfigurasi) ==")
    if not IS_LINUX:
        log("warn", "[SIMULASI] Reset DB saja — file VPN tidak ada di Windows.")
        return

    for unit in ("wg-quick@wg0", "openvpn-client@sppg"):
        _run(["systemctl", "stop", unit], log, check=False)
        _run(["systemctl", "disable", unit], log, check=False)

    if FIREWALL_SCRIPT.exists():
        _run(["sh", str(FIREWALL_SCRIPT), "down"], log, check=False)

    for path in (WIREGUARD_CONF, FIREWALL_SCRIPT, SYSCTL_CONF, OPENVPN_CONF):
        try:
            path.unlink()
            log("ok", f"hapus: {path}")
        except FileNotFoundError:
            pass

    log("ok", "Reset total selesai.")
