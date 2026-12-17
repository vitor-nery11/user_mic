from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse

from celular_mic.services.mic_service import MicService

logger = logging.getLogger(__name__)
MAX_WS_MESSAGE_BYTES = 65_536


def create_web_router(
    mic_service: MicService,
    html_path: Path,
    port: int,
) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    async def get_mobile_page(request: Request, token: str | None = None):
        remote_ip = request.client.host if request.client else "unknown"
        auth = mic_service.authorize_http(remote_ip, request.headers.get("host"), token)
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @router.get("/pc", response_class=HTMLResponse)
    async def get_pc_page(request: Request):
        remote_ip = request.client.host if request.client else None
        auth = mic_service.authorize_pc_local(
            remote_ip=remote_ip,
            host_header=request.headers.get("host"),
            require_origin=False,
            port=port,
        )
        if not auth.allowed:
            return PlainTextResponse(auth.reason, status_code=auth.status_code)
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @router.websocket("/ws")
    async def mobile_ws(websocket: WebSocket, token: str | None = None):
        remote_ip = websocket.client.host if websocket.client else "unknown"
        auth = mic_service.authorize_websocket(
            remote_ip=remote_ip,
            host_header=websocket.headers.get("host"),
            origin_header=websocket.headers.get("origin"),
            token=token,
        )
        if not auth.allowed:
            await websocket.close(code=1008, reason=auth.reason)
            return

        user_agent = websocket.headers.get("user-agent", "unknown")
        client = await mic_service.register_client(remote_ip, user_agent)
        if client is None:
            await websocket.close(code=1008, reason="Já existe um dispositivo conectado")
            return

        await websocket.accept()
        try:
            while True:
                raw_data = await websocket.receive_text()
                if len(raw_data.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
                    await websocket.send_json({"type": "error", "message": "Mensagem muito grande"})
                    continue
                should_close = await _dispatch_ws_message(websocket, mic_service, client.client_id, raw_data)
                if should_close:
                    await websocket.close()
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await mic_service.disconnect_client(client.client_id)

    return router


async def _dispatch_ws_message(
    ws: WebSocket,
    mic_service: MicService,
    client_id: str,
    raw_data: str,
) -> bool:
    try:
        payload: dict[str, Any] = json.loads(raw_data)
    except json.JSONDecodeError:
        await ws.send_json({"type": "error", "message": "JSON inválido"})
        return False

    if not isinstance(payload, dict):
        await ws.send_json({"type": "error", "message": "Payload inválido"})
        return False

    msg_type = payload.get("type")

    if msg_type == "offer":
        sdp = payload.get("sdp")
        sdp_type = payload.get("sdpType", "offer")
        if not isinstance(sdp, str) or not sdp or sdp_type != "offer":
            await ws.send_json({"type": "error", "message": "SDP inválido"})
            return False
        answer_sdp, answer_type = await mic_service.handle_sdp_offer(client_id, sdp, sdp_type)
        await ws.send_json({"type": "answer", "sdp": answer_sdp, "sdpType": answer_type})

    elif msg_type == "ice":
        candidate = payload.get("candidate")
        if isinstance(candidate, dict):
            await mic_service.handle_ice_candidate(client_id, candidate)

    elif msg_type == "mute":
        muted = bool(payload.get("muted", False))
        status = await mic_service.set_muted(client_id, muted)
        await ws.send_json({"type": "status", "status": status.value})

    elif msg_type == "disconnect":
        return True

    else:
        await ws.send_json({"type": "error", "message": "Tipo de mensagem desconhecido"})

    return False
