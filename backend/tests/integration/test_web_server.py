from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from celular_mic.core.security import OriginValidator, RateLimiter, TokenService
from celular_mic.main import create_app
from celular_mic.repositories.session_repository import SessionRepository
from celular_mic.services.mic_service import MicService


class FakeAudioRepo:
    async def start(self) -> None:
        pass

    async def write_pcm(self, pcm_bytes: bytes) -> None:
        pass

    async def stop(self) -> None:
        pass


class FakePeer:
    async def handle_offer(self, sdp: str, sdp_type: str) -> tuple[str, str]:
        return "v=0\r\nanswer-sdp", "answer"

    async def add_ice_candidate(self, candidate: dict) -> None:
        pass

    async def close(self) -> None:
        pass


def _build_app(tmp_path: Path):
    html_file = tmp_path / "index.html"
    html_file.write_text("<html><body>Celular Mic</body></html>", encoding="utf-8")

    token_svc = TokenService(initial_token="valid-token")
    mic_service = MicService(
        token_service=token_svc,
        rate_limiter=RateLimiter(max_attempts=5),
        origin_validator=OriginValidator(allowed_hosts={"127.0.0.1", "localhost"}, port=8443),
        session_repo=SessionRepository(),
        audio_repo=FakeAudioRepo(),
        peer_factory=lambda on_pcm, on_disconnect, read_speaker_pcm: FakePeer(),
    )
    app = create_app(
        mic_service=mic_service,
        fallback_html_path=html_file,
        lan_ip="192.168.10.16",
        port=8443,
        tls_fingerprint="AA:BB:CC",
        manage_lifespan=False,
    )
    return app, token_svc


def test_http_auth_and_security_headers(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        resp = client.get("/", headers={"Host": "127.0.0.1:8443"})
        assert resp.status_code == 401
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert "default-src 'self'" in resp.headers.get("Content-Security-Policy", "")

        resp_bad_host = client.get("/?token=valid-token", headers={"Host": "evil.com:8443"})
        assert resp_bad_host.status_code == 403

        resp_ok = client.get("/?token=valid-token", headers={"Host": "127.0.0.1:8443"})
        assert resp_ok.status_code == 200
        assert "Celular Mic" in resp_ok.text


def test_websocket_origin_signaling_and_single_client_lock(tmp_path: Path) -> None:
    app, _ = _build_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws?token=valid-token", headers={"Host": "127.0.0.1:8443"}):
                pass

        with client.websocket_connect(
            "/ws?token=valid-token",
            headers={"Host": "127.0.0.1:8443", "Origin": "https://127.0.0.1:8443"},
        ) as ws:
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(
                    "/ws?token=valid-token",
                    headers={"Host": "127.0.0.1:8443", "Origin": "https://127.0.0.1:8443"},
                ):
                    pass

            ws.send_json({"type": "offer", "sdp": "v=0\r\noffer", "sdpType": "offer"})
            assert ws.receive_json() == {"type": "answer", "sdp": "v=0\r\nanswer-sdp", "sdpType": "answer"}

            ws.send_json({"type": "mute", "muted": True})
            assert ws.receive_json() == {"type": "status", "status": "muted"}

            ws.send_text("{invalid-json")
            assert ws.receive_json()["type"] == "error"


def test_pc_dashboard_loopback_security_and_controls(tmp_path: Path) -> None:
    app, token_svc = _build_app(tmp_path)

    # Cliente remoto na LAN tentando acessar painel PC -> 403
    with TestClient(app, client=("192.168.10.99", 50000)) as lan_client:
        assert lan_client.get("/pc", headers={"Host": "127.0.0.1:8443"}).status_code == 403
        assert lan_client.get("/api/pc/status", headers={"Host": "127.0.0.1:8443"}).status_code == 403
        assert lan_client.get("/api/pc/logs", headers={"Host": "127.0.0.1:8443"}).status_code == 403

    # Cliente local loopback -> permitido
    with TestClient(app, client=("127.0.0.1", 50000)) as local_client:
        assert local_client.get("/pc", headers={"Host": "192.168.10.16:8443"}).status_code == 403
        assert local_client.get("/pc", headers={"Host": "127.0.0.1:8443"}).status_code == 200

        logs_resp = local_client.get("/api/pc/logs?lines=20", headers={"Host": "127.0.0.1:8443"})
        assert logs_resp.status_code == 200
        assert "lines" in logs_resp.json()

        status_resp = local_client.get("/api/pc/status", headers={"Host": "127.0.0.1:8443"})
        assert status_resp.status_code == 200
        data = status_resp.json()
        assert data["status"] == "waiting"
        assert data["tlsFingerprint"] == "AA:BB:CC"
        assert "valid-token" in data["mobileUrl"]

        csrf_resp = local_client.post(
            "/api/pc/mute",
            headers={"Host": "127.0.0.1:8443", "Origin": "https://evil.com"},
            json={"muted": True},
        )
        assert csrf_resp.status_code == 403

        mute_resp = local_client.post(
            "/api/pc/mute",
            headers={"Host": "127.0.0.1:8443", "Origin": "https://127.0.0.1:8443"},
            json={"muted": True},
        )
        assert mute_resp.status_code == 200
        assert mute_resp.json()["muted"] is True

        rot_resp = local_client.post(
            "/api/pc/rotate-token",
            headers={"Host": "127.0.0.1:8443", "Origin": "https://127.0.0.1:8443"},
        )
        assert rot_resp.status_code == 200
        rotated = rot_resp.json()
        assert token_svc.token in rotated["mobileUrl"]
        assert "valid-token" not in rotated["mobileUrl"]
