"""Camera live-view helpers (brand-aware).

The panel fetches DVR snapshots server-side (Digest auth, credentials stay on
the server) and streams them to the browser as MJPEG. RTSP/snapshot paths are
brand-specific — see ``engine/brands.py``.

Channel model (brand-neutral): ``{id, name, ch, sub}`` where ``ch`` = 1-based
channel number and ``sub`` = 0 (main) / 1 (sub).
"""
from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from typing import Iterator

import requests
from requests.auth import HTTPDigestAuth

from . import brands

NS = "{http://www.hikvision.com/ver20/XMLSchema}"


def _auth(secrets: dict) -> HTTPDigestAuth:
    user = secrets.get("dvr_admin_username", "admin") or "admin"
    pw = secrets.get("dvr_admin_password", "")
    return HTTPDigestAuth(user, pw)


def fetch_snapshot(site: dict, secrets: dict, ch: int, sub: int) -> bytes:
    """Return a JPEG frame for a channel (``ch``=channel number, ``sub``=0/1)."""
    ip = site["ip_dvr"]
    brand = brands.get_brand(site)
    url = brands.snapshot_url(brand, ip, ch, sub)
    r = requests.get(url, auth=_auth(secrets), timeout=10)
    if r.status_code != 200 or r.content[:2] != b"\xff\xd8":
        raise RuntimeError(f"snapshot channel {ch}/{sub} gagal (HTTP {r.status_code})")
    return r.content


def _list_hikvision(ip: str, auth: HTTPDigestAuth) -> list[dict]:
    """Discover Hikvision/HiLook channels via ISAPI."""
    names: dict[str, str] = {}
    try:
        r = requests.get(
            f"http://{ip}/ISAPI/System/Video/inputs/channels", auth=auth, timeout=10
        )
        root = ET.fromstring(r.text)
        for ch in root.iter(NS + "VideoInputChannel"):
            vid = ch.findtext(NS + "id")
            name = ch.findtext(NS + "name")
            if vid:
                names[vid] = name or f"Camera {vid}"
    except Exception:
        pass

    channels: list[dict] = []
    try:
        r = requests.get(f"http://{ip}/ISAPI/Streaming/channels", auth=auth, timeout=10)
        root = ET.fromstring(r.text)
        for ch in root.iter(NS + "StreamingChannel"):
            cid = ch.findtext(NS + "id")
            if not cid or len(cid) < 3:
                continue
            # id like "101" -> ch=1, sub=0 (last digit 1=main, 2=sub)
            sub = 0 if cid.endswith("1") else 1
            channel_num = int(cid[:-2]) if len(cid) >= 3 else 1
            vid_el = ch.find(".//" + NS + "videoInputChannelID")
            vid = vid_el.text if vid_el is not None and vid_el.text else str(channel_num)
            channels.append({
                "id": cid,
                "name": names.get(vid, f"Channel {cid}"),
                "ch": channel_num,
                "sub": sub,
            })
    except Exception:
        pass

    return channels


def list_channels(site: dict, secrets: dict) -> list[dict]:
    """Return the channel list for this site (auto-detect or brand fallback)."""
    brand = brands.get_brand(site)
    ip = site["ip_dvr"]
    auth = _auth(secrets)

    channels: list[dict] = []
    if brand == "hikvision":
        channels = _list_hikvision(ip, auth)

    if not channels:
        # Dahua/UNV discovery is vendor-specific; fall back to a sane default
        # (main + sub streams for channels 1..4). Real names are not critical.
        channels = brands.default_channels(brand, count=4)

    return channels


def _tunnel_ip(site: dict) -> str:
    """Extract the site's tunnel IP from ``wg_address`` (e.g. '10.9.0.2/32' -> '10.9.0.2')."""
    addr = site.get("wg_address", "") or ""
    return addr.split("/", 1)[0].strip()


def build_urls(site: dict, secrets: dict) -> dict:
    ip = site["ip_dvr"]
    tunnel_ip = _tunnel_ip(site)
    user = secrets.get("dvr_admin_username", "admin") or "admin"
    pw = secrets.get("dvr_admin_password", "")
    onvif_port = site.get("port_onvif", 80)
    rtsp_port = site.get("port_rtsp", 554)
    site_id = site.get("site_id", "")
    brand = brands.get_brand(site)

    # Channel 1 main stream as the representative example.
    rtsp = brands.rtsp_url(brand, ip, rtsp_port, user, pw, 1, 0)
    rtsp_noauth = brands.rtsp_url_noauth(brand, ip, rtsp_port, 1, 0)
    snap = brands.snapshot_url(brand, ip, 1, 0)

    urls = {
        "brand": brand,
        "brand_label": brands.brand_label(brand),
        "onvif": f"http://{ip}:{onvif_port}/onvif/device_service",
        "rtsp": rtsp,
        "rtsp_noauth": rtsp_noauth,
        "snapshot": snap,
        "stream_api": f"/api/sites/{site_id}/camera/stream.mjpg?ch=1&sub=0",
        "snapshot_api": f"/api/sites/{site_id}/camera/snapshot?ch=1&sub=0",
    }

    # Model B: when a tunnel IP is configured, also expose "via VPN" URLs.
    if tunnel_ip:
        urls.update({
            "vpn_tunnel_ip": tunnel_ip,
            "onvif_vpn": f"http://{tunnel_ip}:{onvif_port}/onvif/device_service",
            "rtsp_vpn": brands.rtsp_url(brand, tunnel_ip, rtsp_port, user, pw, 1, 0),
            "rtsp_vpn_noauth": brands.rtsp_url_noauth(brand, tunnel_ip, rtsp_port, 1, 0),
        })

    return urls


def rtsp_for_channel(site: dict, secrets: dict, ch: int, sub: int) -> str:
    """Return the RTSP URL for a specific channel (used by 'Copy RTSP')."""
    brand = brands.get_brand(site)
    ip = site["ip_dvr"]
    rtsp_port = site.get("port_rtsp", 554)
    user = secrets.get("dvr_admin_username", "admin") or "admin"
    pw = secrets.get("dvr_admin_password", "")
    tunnel_ip = _tunnel_ip(site)
    # Prefer tunnel IP (Model B) when configured.
    target = tunnel_ip or ip
    return brands.rtsp_url(brand, target, rtsp_port, user, pw, ch, sub)


def mjpeg_stream(
    site: dict, secrets: dict, ch: int, sub: int, fps: float
) -> Iterator[bytes]:
    """Yield a multipart/x-mixed-replace MJPEG stream of snapshots."""
    interval = max(1.0 / max(float(fps), 0.2), 0.25)
    session = requests.Session()
    session.auth = _auth(secrets)
    ip = site["ip_dvr"]
    brand = brands.get_brand(site)
    url = brands.snapshot_url(brand, ip, ch, sub)
    boundary = b"sppg-frame"
    last_frame: bytes | None = None

    try:
        while True:
            frame: bytes | None = None
            try:
                r = session.get(url, timeout=10)
                if r.status_code == 200 and r.content[:2] == b"\xff\xd8":
                    frame = r.content
            except Exception:
                frame = None

            if frame is not None:
                last_frame = frame
            elif last_frame is None:
                # No frame yet — wait briefly and retry instead of erroring.
                time.sleep(interval)
                continue

            payload = frame if frame is not None else last_frame
            yield (
                b"--" + boundary + b"\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(payload)).encode() + b"\r\n"
                b"\r\n"
                + payload
                + b"\r\n"
            )
            time.sleep(interval)
    except GeneratorExit:
        session.close()
        raise
