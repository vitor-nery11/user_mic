from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse

from celular_mic.services.mic_service import MicService

logger = logging.getLogger(__name__)
MAX_WS_MESSAGE_BYTES = 65_536
WS_AUTH_TIMEOUT_SECONDS = 5.0


def create_web_router(
    mic_service: MicService,
    html_path: Path,
    port: int,
) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    async def get_mobile_page(request: Request):
        auth = mic_service.authorize_http_host(request.headers.get("host"))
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
    async def mobile_ws(websocket: WebSocket):
        remote_ip = websocket.client.host if websocket.client else "unknown"
        auth = mic_service.authorize_websocket_connection(
            remote_ip=remote_ip,
            host_header=websocket.headers.get("host"),
            origin_header=websocket.headers.get("origin"),
        )
        if not auth.allowed:
            await websocket.close(code=1008, reason=auth.reason)
            return

        await websocket.accept()

        # Exige autenticação no primeiro frame JSON (evita token na query string/logs).
        try:
            raw_auth = await asyncio.wait_for(
                websocket.receive_text(),
                timeout=WS_AUTH_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            await websocket.close(code=1008, reason="Timeout de autenticação")
            return
        except WebSocketDisconnect:
            return

        if len(raw_auth.encode("utf-8")) > MAX_WS_MESSAGE_BYTES:
            await websocket.close(code=1008, reason="Mensagem de autenticação inválida")
            return

        try:
            auth_payload = json.loads(raw_auth)
        except json.JSONDecodeError:
            await websocket.close(code=1008, reason="JSON de autenticação inválido")
            return

        if not isinstance(auth_payload, dict) or auth_payload.get("type") != "auth":
            await websocket.close(code=1008, reason="Autenticação obrigatória")
            return

        token_check = mic_service.verify_ws_auth_token(remote_ip, auth_payload.get("token"))
        if not token_check.allowed:
            await websocket.close(code=1008, reason=token_check.reason)
            return

        user_agent = websocket.headers.get("user-agent", "unknown")
        client = await mic_service.register_client(remote_ip, user_agent)
        if client is None:
            await websocket.close(code=1008, reason="Já existe um dispositivo conectado")
            return

        mic_service.attach_mobile_ws(client.client_id, websocket.send_json, websocket.close)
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
            mic_service.detach_mobile_ws(client.client_id)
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
        try:
            answer_sdp, answer_type = await mic_service.handle_sdp_offer(client_id, sdp, sdp_type)
            await ws.send_json({"type": "answer", "sdp": answer_sdp, "sdpType": answer_type})
        except Exception as exc:
            logger.warning("Erro ao processar oferta SDP: %s", exc)
            await ws.send_json({"type": "error", "message": "Falha ao processar oferta WebRTC"})

    elif msg_type == "ice":
        candidate = payload.get("candidate")
        if isinstance(candidate, dict):
            try:
                await mic_service.handle_ice_candidate(client_id, candidate)
            except Exception as exc:
                logger.warning("Erro ao adicionar candidato ICE: %s", exc)
                await ws.send_json({"type": "error", "message": "Candidato ICE inválido"})

    elif msg_type == "mute":
        muted = bool(payload.get("muted", False))
        status = await mic_service.set_muted(client_id, muted)
        await ws.send_json({"type": "status", "status": status.value})

    elif msg_type == "disconnect":
        return True

    else:
        await ws.send_json({"type": "error", "message": "Tipo de mensagem desconhecido"})

    return False
