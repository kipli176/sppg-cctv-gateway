"""SPPG CCTV Gateway — web backend (self-service, ON-DEVICE).

The panel runs ON the Armbian device being sold. One device = one site, so the
API is single-site: the device configures itself (no SSH to remote boxes).

Secrets are stored in a separate table and are NEVER serialized back to the
frontend. The API exposes only ``secrets_present`` boolean flags.
"""
from __future__ import annotations

import asyncio
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import database
from engine import camera as camera_engine
from engine import deploy as deploy_engine
from engine import keys, verify as verify_engine

BASE_DIR = Path(__file__).resolve().parent
LOCAL_SITE_ID = "local"


# --------------------------------------------------------------------------- #
# Live log fan-out
# --------------------------------------------------------------------------- #

class LogManager:
    def __init__(self) -> None:
        self.conns: dict[str, set[WebSocket]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    def register(self, site_id: str, ws: WebSocket) -> None:
        self.conns.setdefault(site_id, set()).add(ws)

    def unregister(self, site_id: str, ws: WebSocket) -> None:
        bucket = self.conns.get(site_id)
        if bucket:
            bucket.discard(ws)
            if not bucket:
                self.conns.pop(site_id, None)

    def broadcast(self, site_id: str, payload: dict) -> None:
        if self.loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._send(site_id, payload), self.loop)

    async def _send(self, site_id: str, payload: dict) -> None:
        for ws in list(self.conns.get(site_id, ())):
            try:
                await ws.send_json(payload)
            except Exception:
                pass


log_manager = LogManager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database.init_db()
    log_manager.loop = asyncio.get_running_loop()
    yield


app = FastAPI(title="SPPG CCTV Gateway", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

class SiteIn(BaseModel):
    nama_lokasi: str = "Lokasi SPPG"
    ip_dvr: str
    dvr_brand: str = "hikvision"             # "hikvision" | "dahua" | "unv"
    port_onvif: int = 80
    port_rtsp: int = 554
    port_sdk: int = 8000
    subnet_lan: str = ""
    lan_interface: str = "eth0"
    vpn_type: str = "wireguard"              # "wireguard" | "openvpn"
    vpn_interface: str = "wg0"
    wg_address: str = ""
    wg_server_endpoint: str = ""
    wg_server_public_key: str = ""
    wg_allowed_ips: str = "0.0.0.0/0"
    wg_persistent_keepalive: int = 25
    secrets: dict[str, str] = {}


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #

@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Sites CRUD
# --------------------------------------------------------------------------- #

@app.get("/api/sites")
def api_list_sites() -> Response:
    # Single-site: always the local device (or empty before first config).
    site = database.get_site(LOCAL_SITE_ID)
    return JSONResponse(content=[site] if site else [], headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def api_status() -> dict:
    return database.summary()


@app.get("/api/local")
def api_local() -> Response:
    site = database.get_site(LOCAL_SITE_ID)
    payload = {
        "configured": bool(site and site.get("ip_dvr")),
        "site": site,
        "status": database.summary(),
    }
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


@app.get("/api/sites/{site_id}")
def api_get_site(site_id: str) -> dict:
    site = database.get_site(site_id)
    if not site:
        raise HTTPException(404, "situs tidak ditemukan")
    return site


@app.post("/api/local/config")
def api_local_config(body: SiteIn) -> dict:
    """Upsert the local (on-device) site config + its secrets."""
    data = body.model_dump(exclude={"secrets"}, exclude_none=True)
    secrets = body.secrets or {}
    if database.get_site(LOCAL_SITE_ID):
        database.update_site(LOCAL_SITE_ID, data)
    else:
        data["site_id"] = LOCAL_SITE_ID
        database.create_site(data)
    database.set_secrets(LOCAL_SITE_ID, secrets)
    return database.get_site(LOCAL_SITE_ID)


@app.post("/api/local/reset")
def api_local_reset() -> dict:
    """Factory reset: remove VPN + firewall files, then wipe the site DB."""
    log = _job_log(LOCAL_SITE_ID)
    try:
        deploy_engine.reset_device(log)
    except Exception as exc:
        log("warn", f"reset VPN gagal (lanjut hapus DB): {exc}")
    database.delete_site(LOCAL_SITE_ID)
    return {"reset": True}


@app.put("/api/sites/{site_id}")
def api_update_site(site_id: str, body: dict) -> dict:
    if not database.get_site(site_id):
        raise HTTPException(404, "situs tidak ditemukan")
    secrets = body.pop("secrets", None)
    database.update_site(site_id, body)
    if secrets:
        database.set_secrets(site_id, secrets)
    return database.get_site(site_id)


@app.delete("/api/sites/{site_id}")
def api_delete_site(site_id: str) -> dict:
    if not database.get_site(site_id):
        raise HTTPException(404, "situs tidak ditemukan")
    database.delete_site(site_id)
    return {"deleted": site_id}


# --------------------------------------------------------------------------- #
# Secrets / keypair
# --------------------------------------------------------------------------- #

@app.post("/api/sites/{site_id}/generate-wg-keypair")
def api_generate_wg_keypair(site_id: str) -> dict:
    if not database.get_site(site_id):
        raise HTTPException(404, "situs tidak ditemukan")
    private_key, public_key = keys.generate_wg_keypair()
    database.set_secret(site_id, "wg_private_key", private_key)
    # NOTE: only the public key is returned; the private key stays server-side.
    return {"public_key": public_key}


@app.delete("/api/sites/{site_id}/secrets/{key}")
def api_delete_secret(site_id: str, key: str) -> dict:
    database.delete_secret(site_id, key)
    return {"deleted": key}


# --------------------------------------------------------------------------- #
# Logs
# --------------------------------------------------------------------------- #

@app.get("/api/sites/{site_id}/logs")
def api_get_logs(site_id: str, limit: int = 500) -> list[dict]:
    return database.get_logs(site_id, limit=min(limit, 2000))


# --------------------------------------------------------------------------- #
# Background jobs
# --------------------------------------------------------------------------- #

def _job_log(site_id: str):
    def log(stream: str, line: str) -> None:
        database.append_log(site_id, stream, line)
        log_manager.broadcast(site_id, {"stream": stream, "line": line})
    return log


def _deploy_job(site_id: str) -> None:
    site = database.get_site(site_id)
    secrets = database.get_all_secrets(site_id)
    log = _job_log(site_id)
    log("info", f"Deploy dimulai untuk {site_id} ({site.get('nama_lokasi')})…")
    try:
        deploy_engine.deploy_site(site, secrets, log)
        database.update_site(site_id, {
            "last_deploy": database.now(),
            "status_tunnel": "deployed",
        })
        log("ok", "Deploy selesai. Silakan jalankan Verify.")
    except Exception as exc:
        database.update_site(site_id, {
            "last_deploy": database.now(),
            "status_tunnel": "error",
        })
        log("error", f"Deploy GAGAL: {exc}")


def _verify_job(site_id: str) -> None:
    site = database.get_site(site_id)
    secrets = database.get_all_secrets(site_id)
    log = _job_log(site_id)
    log("info", f"Verify dimulai untuk {site_id}…")
    try:
        results = verify_engine.verify_site(site, secrets, log)
        tunnel = "up" if results.get("vpn_handshake", {}).get("status") == "PASS" else "down"
        ports_ok = all(
            results.get(f"port_{p}", {}).get("status") == "PASS"
            for p in (site.get("port_onvif"), site.get("port_rtsp"), site.get("port_sdk"))
        )
        # DVR reachability = the forwarded ports are open. Ping/ICMP is often
        # blocked on HiLook/Hikvision DVRs, so do NOT use it as a hard gate.
        dvr = "up" if ports_ok else "down"
        database.set_verify_results(site_id, [
            {"name": k, "status": v.get("status"), "detail": v.get("detail")}
            for k, v in results.items()
        ])
        database.update_site(site_id, {
            "last_verify": database.now(),
            "status_tunnel": tunnel,
            "status_dvr": dvr,
        })
        log("info", f"Status ter-update: tunnel={tunnel}, dvr={dvr}.")
    except Exception as exc:
        database.update_site(site_id, {
            "last_verify": database.now(),
            "status_tunnel": "down",
            "status_dvr": "down",
        })
        log("error", f"Verify GAGAL: {exc}")


def _start_thread(target, site_id: str) -> None:
    threading.Thread(target=target, args=(site_id,), daemon=True).start()


@app.post("/api/sites/{site_id}/deploy", status_code=202)
def api_deploy(site_id: str) -> dict:
    if not database.get_site(site_id):
        raise HTTPException(404, "situs tidak ditemukan")
    database.clear_logs(site_id)
    _start_thread(_deploy_job, site_id)
    return {"status": "started", "action": "deploy", "site_id": site_id}


@app.post("/api/sites/{site_id}/verify", status_code=202)
def api_verify(site_id: str) -> dict:
    if not database.get_site(site_id):
        raise HTTPException(404, "situs tidak ditemukan")
    _start_thread(_verify_job, site_id)
    return {"status": "started", "action": "verify", "site_id": site_id}


# --------------------------------------------------------------------------- #
# Camera live view (direct to DVR, no VPN required)
# --------------------------------------------------------------------------- #

def _camera_site(site_id: str) -> tuple[dict, dict]:
    site = database.get_site(site_id)
    if not site:
        raise HTTPException(404, "situs tidak ditemukan")
    secrets = database.get_all_secrets(site_id)
    return site, secrets


@app.get("/api/sites/{site_id}/camera/channels")
def api_camera_channels(site_id: str) -> list[dict]:
    site, secrets = _camera_site(site_id)
    return camera_engine.list_channels(site, secrets)


@app.get("/api/sites/{site_id}/camera/urls")
def api_camera_urls(site_id: str) -> dict:
    site, secrets = _camera_site(site_id)
    return camera_engine.build_urls(site, secrets)


@app.get("/api/sites/{site_id}/camera/rtsp")
def api_camera_rtsp(site_id: str, ch: int = Query(1), sub: int = Query(0)) -> dict:
    site, secrets = _camera_site(site_id)
    return {"url": camera_engine.rtsp_for_channel(site, secrets, ch, sub)}


@app.get("/api/sites/{site_id}/camera/snapshot")
def api_camera_snapshot(site_id: str, ch: int = Query(1), sub: int = Query(0)) -> Response:
    site, secrets = _camera_site(site_id)
    try:
        frame = camera_engine.fetch_snapshot(site, secrets, ch, sub)
    except Exception as exc:
        raise HTTPException(502, f"gagal ambil snapshot: {exc}") from exc
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/sites/{site_id}/camera/stream.mjpg")
def api_camera_stream(
    site_id: str, ch: int = Query(1), sub: int = Query(0), fps: float = Query(2.0)
) -> StreamingResponse:
    site, secrets = _camera_site(site_id)
    return StreamingResponse(
        camera_engine.mjpeg_stream(site, secrets, ch, sub, fps),
        media_type='multipart/x-mixed-replace; boundary="sppg-frame"',
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


# --------------------------------------------------------------------------- #
# WebSocket live logs
# --------------------------------------------------------------------------- #

@app.websocket("/ws/logs/{site_id}")
async def ws_logs(ws: WebSocket, site_id: str) -> None:
    await ws.accept()
    log_manager.register(site_id, ws)
    try:
        for row in database.get_logs(site_id, 200):
            await ws.send_json({"stream": row["stream"], "line": row["line"]})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        log_manager.unregister(site_id, ws)
