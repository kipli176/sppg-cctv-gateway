"""Template rendering.

Turns a site row + its secrets into the concrete files uploaded to the device:

* ``/etc/wireguard/wg0.conf``   (WireGuard client config)
* ``/etc/openvpn/client/sppg.conf`` (OpenVPN client config, passthrough)
* ``/usr/local/sbin/sppg-firewall.sh`` (iptables whitelist + MASQUERADE)
* ``/tmp/sppg-verify.py``        (self-contained remote verify script)

All templates are populated from the committed ``templates/`` directory so the
configs are real and reviewable, not empty placeholders.
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    undefined=StrictUndefined,
    autoescape=False,
    keep_trailing_newline=True,
)


def _ctx(site: dict, secrets: dict) -> dict:
    return {
        "site_id": site.get("site_id", ""),
        "nama_lokasi": site.get("nama_lokasi", ""),
        "ip_dvr": site.get("ip_dvr", ""),
        "subnet_lan": site.get("subnet_lan", ""),
        "lan_interface": site.get("lan_interface", "eth0"),
        "vpn_interface": site.get("vpn_interface", "wg0"),
        "port_onvif": site.get("port_onvif", 80),
        "port_rtsp": site.get("port_rtsp", 554),
        "port_sdk": site.get("port_sdk", 8000),
    }


def render_wg0_conf(site: dict, secrets: dict) -> str:
    ctx = _ctx(site, secrets)
    ctx.update(
        private_key=secrets.get("wg_private_key", ""),
        wg_address=site.get("wg_address", ""),
        server_public_key=site.get("wg_server_public_key", ""),
        server_endpoint=site.get("wg_server_endpoint", ""),
        allowed_ips=site.get("wg_allowed_ips", "0.0.0.0/0"),
        keepalive=site.get("wg_persistent_keepalive", 25),
    )
    return _env.get_template("wg0.conf.j2").render(**ctx)


def render_firewall(site: dict, secrets: dict | None = None) -> str:
    return _env.get_template("firewall.sh.j2").render(**_ctx(site, secrets or {}))


def render_verify_remote(site: dict, secrets: dict | None = None) -> str:
    ctx = _ctx(site, secrets or {})
    ctx["handshake_max_age"] = 300
    return _env.get_template("verify_remote.py.j2").render(**ctx)


def render_openvpn_conf(site: dict, secrets: dict) -> str:
    """OpenVPN is a passthrough: the operator pastes a working ``.ovpn``.

    Returns the stored config directly (a real file, not a template) so we
    don't guess at central server parameters we don't know.
    """
    return secrets.get("openvpn_config", "")


def render_sysctl_ipforward() -> str:
    return (TEMPLATES_DIR / "99-ipforward.conf").read_text(encoding="utf-8")
