"""Camera live-view helpers.

Without a VPN (control machine reaches the DVR directly), the panel fetches
HiLook/Hikvision ISAPI snapshots server-side (Digest auth, credentials stay on
the server) and streams them to the browser as MJPEG via ``multipart/x-mixed-replace``.

Also exposes channel discovery and the RTSP/ONVIF URLs for external players.
"""
from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from typing import Iterator

import requests
from requests.auth import HTTPDigestAuth

NS = "{http://www.hikvision.com/ver20/XMLSchema}"


def _auth(secrets: dict) -> HTTPDigestAuth:
    user = secrets.get("dvr_admin_username", "admin") or "admin"
    pw = secrets.get("dvr_admin_password", "")
    return HTTPDigestAuth(user, pw)


def fetch_snapshot(site: dict, secrets: dict, channel: str) -> bytes:
    """Return a JPEG frame for a streaming channel (e.g. ``101``)."""
    ip = site["ip_dvr"]
    url = f"http://{ip}/ISAPI/Streaming/channels/{channel}/picture"
    r = requests.get(url, auth=_auth(secrets), timeout=10)
    if r.status_code != 200 or r.content[:2] != b"\xff\xd8":
        raise RuntimeError(f"snapshot channel {channel} gagal (HTTP {r.status_code})")
    return r.content


def list_channels(site: dict, secrets: dict) -> list[dict]:
    """Return streaming channels with human-readable names.

    Cross-references ``/ISAPI/Streaming/channels`` (channel ids like 101) with
    ``/ISAPI/System/Video/inputs/channels`` (names like "Camera 01").
    """
    ip = site["ip_dvr"]
    auth = _auth(secrets)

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
            if not cid:
                continue
            vid_el = ch.find(".//" + NS + "videoInputChannelID")
            vid = vid_el.text if vid_el is not None and vid_el.text else ""
            channels.append({"id": cid, "name": names.get(vid, f"Channel {cid}")})
    except Exception:
        pass

    return channels or [{"id": "101", "name": "Channel 101"}]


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

    urls = {
        "onvif": f"http://{ip}:{onvif_port}/onvif/device_service",
        "rtsp": f"rtsp://{user}:{pw}@{ip}:{rtsp_port}/Streaming/Channels/101",
        "rtsp_noauth": f"rtsp://{ip}:{rtsp_port}/Streaming/Channels/101",
        "snapshot": f"http://{ip}/ISAPI/Streaming/channels/101/picture",
        "stream_api": f"/api/sites/{site_id}/camera/stream.mjpg?channel=101",
        "snapshot_api": f"/api/sites/{site_id}/camera/snapshot?channel=101",
    }

    # Model B: when a tunnel IP is configured, also expose "via VPN" URLs that
    # BGN pusat will use (one tunnel IP per site, DNAT'd by the firewall).
    if tunnel_ip:
        urls.update({
            "vpn_tunnel_ip": tunnel_ip,
            "onvif_vpn": f"http://{tunnel_ip}:{onvif_port}/onvif/device_service",
            "rtsp_vpn": f"rtsp://{user}:{pw}@{tunnel_ip}:{rtsp_port}/Streaming/Channels/101",
            "rtsp_vpn_noauth": f"rtsp://{tunnel_ip}:{rtsp_port}/Streaming/Channels/101",
        })

    return urls


def mjpeg_stream(
    site: dict, secrets: dict, channel: str, fps: float
) -> Iterator[bytes]:
    """Yield a multipart/x-mixed-replace MJPEG stream of ISAPI snapshots."""
    interval = max(1.0 / max(float(fps), 0.2), 0.25)
    session = requests.Session()
    session.auth = _auth(secrets)
    ip = site["ip_dvr"]
    url = f"http://{ip}/ISAPI/Streaming/channels/{channel}/picture"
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
