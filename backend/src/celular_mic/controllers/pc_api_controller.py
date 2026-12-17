from __future__ import annotations

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, PlainTextResponse

from celular_mic.core.logging_config import read_recent_logs
from celular_mic.models.session import MuteRequest
from celular_mic.services.mic_service import MicService


def create_pc_api_router(
    mic_service: MicService,
    lan_ip: str,
    port: int,
    tls_fingerprint: str,
) -> APIRouter:
    router = APIRouter(prefix="/api/pc", tags=["PC Dashboard"])

    def _auth_pc(request: Request, require_origin: bool):
        remote_ip = request.client.host if request.client else None
        return mic_service.authorize_pc_local(
            remote_ip=remote_ip,
            host_header=request.headers.get("host"),
            origin_header=request.headers.get("origin"),
            require_origin=require_origin,
            port=port,
        )

    @router.get("/status")
    async def get_status(request: Request):
        auth = _auth_pc(request, require_origin=False)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
        return JSONResponse(snapshot.model_dump())

    @router.get("/logs")
    async def get_logs(request: Request, lines: int = 100):
        auth = _auth_pc(request, require_origin=False)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        log_file, log_lines = read_recent_logs(limit=lines)
        return JSONResponse({"logFile": str(log_file), "lines": log_lines})

    @router.post("/mute")
    async def post_mute(request: Request, body: MuteRequest):
        auth = _auth_pc(request, require_origin=True)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        await mic_service.set_muted_by_pc(body.muted)
        snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
        return JSONResponse(snapshot.model_dump())

    @router.post("/speaker-mute")
    async def post_speaker_mute(request: Request, body: MuteRequest):
        auth = _auth_pc(request, require_origin=True)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        await mic_service.set_speaker_muted_by_pc(body.muted)
        snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
        return JSONResponse(snapshot.model_dump())

    @router.post("/disconnect")
    async def post_disconnect(request: Request):
        auth = _auth_pc(request, require_origin=True)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        await mic_service.disconnect_client()
        snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
        return JSONResponse(snapshot.model_dump())

    @router.post("/rotate-token")
    async def post_rotate_token(request: Request):
        auth = _auth_pc(request, require_origin=True)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        await mic_service.rotate_token_and_disconnect()
        snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
        return JSONResponse(snapshot.model_dump())

    @router.websocket("/ws")
    async def pc_ws(websocket: WebSocket):
        remote_ip = websocket.client.host if websocket.client else None
        auth = mic_service.authorize_pc_local(
            remote_ip=remote_ip,
            host_header=websocket.headers.get("host"),
            origin_header=websocket.headers.get("origin"),
            require_origin=True,
            port=port,
        )
        if not auth.allowed:
            await websocket.close(code=1008, reason=auth.reason)
            return

        await websocket.accept()

        async def push_snapshot() -> None:
            snapshot = mic_service.get_pc_snapshot(lan_ip, port, tls_fingerprint)
            await websocket.send_json(snapshot.model_dump())

        mic_service.subscribe(push_snapshot)
        try:
            await push_snapshot()
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            mic_service.unsubscribe(push_snapshot)

    return router
