"""DVR brand profiles.

The VPN bridge + firewall are brand-agnostic (they just forward TCP ports), but
the *live-view preview* (snapshot/MJPEG) and the *RTSP URL* differ per vendor.
This module maps each supported brand to its RTSP path, HTTP snapshot path, and
default SDK port.

Channel model (brand-neutral) used across the camera engine and frontend:
``{id, name, ch, sub}`` where ``ch`` = 1-based channel number and ``sub`` =
0 (main stream) or 1 (sub stream).
"""
from __future__ import annotations


def _hk_stream_id(ch: int, sub: int) -> str:
    # Hikvision: channel 1 main = "101", sub = "102", channel 2 main = "201".
    return f"{ch}0{1 if sub == 0 else 2}"


def _unv_video_index(ch: int, sub: int) -> int:
    # UNV: ch1 main = video1, ch1 sub = video2, ch2 main = video3, ...
    return (ch - 1) * 2 + (1 if sub == 0 else 2)


BRANDS: dict[str, dict] = {
    "hikvision": {
        "label": "Hikvision / HiLook",
        "sdk_port": 8000,
        "rtsp_path": lambda ch, sub: f"/Streaming/Channels/{_hk_stream_id(ch, sub)}",
        "snapshot_path": lambda ch, sub: f"/ISAPI/Streaming/channels/{_hk_stream_id(ch, sub)}/picture",
        "display_id": lambda ch, sub: _hk_stream_id(ch, sub),
    },
    "dahua": {
        "label": "Dahua / Imou",
        "sdk_port": 37777,
        "rtsp_path": lambda ch, sub: f"/cam/realmonitor?channel={ch}&subtype={sub}",
        "snapshot_path": lambda ch, sub: f"/cgi-bin/snapshot.cgi?channel={ch}&subtype={sub}",
        "display_id": lambda ch, sub: str(ch),
    },
    "unv": {
        "label": "UNV / Uniview",
        "sdk_port": 34567,
        "rtsp_path": lambda ch, sub: f"/media/video{_unv_video_index(ch, sub)}",
        "snapshot_path": lambda ch, sub: f"/cgi-bin/snapshot.cgi?channel={ch}",
        "display_id": lambda ch, sub: str(ch),
    },
}


def get_brand(site: dict) -> str:
    brand = site.get("dvr_brand", "hikvision") or "hikvision"
    return brand if brand in BRANDS else "hikvision"


def profile(brand: str) -> dict:
    return BRANDS.get(brand, BRANDS["hikvision"])


def brand_label(brand: str) -> str:
    return profile(brand)["label"]


def default_sdk_port(brand: str) -> int:
    return profile(brand)["sdk_port"]


def rtsp_url(brand: str, ip: str, rtsp_port: int, user: str, pw: str, ch: int, sub: int) -> str:
    path = profile(brand)["rtsp_path"](ch, sub)
    return f"rtsp://{user}:{pw}@{ip}:{rtsp_port}{path}"


def rtsp_url_noauth(brand: str, ip: str, rtsp_port: int, ch: int, sub: int) -> str:
    path = profile(brand)["rtsp_path"](ch, sub)
    return f"rtsp://{ip}:{rtsp_port}{path}"


def snapshot_url(brand: str, ip: str, ch: int, sub: int) -> str:
    path = profile(brand)["snapshot_path"](ch, sub)
    return f"http://{ip}{path}"


def default_channels(brand: str, count: int = 4) -> list[dict]:
    """Fallback channel list when the device cannot be auto-discovered."""
    prof = profile(brand)
    channels: list[dict] = []
    for ch in range(1, count + 1):
        for sub in (0, 1):
            suffix = "" if sub == 0 else " (sub)"
            channels.append({
                "id": prof["display_id"](ch, sub),
                "name": f"Camera {ch:02d}{suffix}",
                "ch": ch,
                "sub": sub,
            })
    return channels
