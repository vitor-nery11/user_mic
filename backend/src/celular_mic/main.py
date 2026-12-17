from __future__ import annotations

import argparse
import io
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import qrcode
import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from celular_mic.controllers.pc_api_controller import create_pc_api_router
from celular_mic.controllers.web_controller import create_web_router
from celular_mic.core.logging_config import setup_logging
from celular_mic.core.security import OriginValidator, RateLimiter, TokenService
from celular_mic.core.tls import LocalTlsCertificateProvider, detect_lan_ip
from celular_mic.repositories.audio_repository import create_audio_repository
from celular_mic.repositories.session_repository import SessionRepository
from celular_mic.services.mic_service import MicService
from celular_mic.services.webrtc_peer import WebRtcAudioReceiver


def _render_qr_ascii(url: str) -> str:
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    buf = io.StringIO()
    qr.print_ascii(out=buf, invert=True)
    return buf.getvalue()


def create_app(
    mic_service: MicService,
    frontend_dist_dir: Path | None = None,
    fallback_html_path: Path | None = None,
    lan_ip: str = "127.0.0.1",
    port: int = 8443,
    tls_fingerprint: str = "",
    manage_lifespan: bool = True,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if manage_lifespan:
            await mic_service.start()
        try:
            yield
        finally:
            if manage_lifespan:
                await mic_service.stop()

    app = FastAPI(
        title="Celular Mic",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' wss:; "
            "img-src 'self' data:; "
            "base-uri 'none'; "
            "frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    if frontend_dist_dir is not None and (frontend_dist_dir / "index.html").exists():
        html_path = frontend_dist_dir / "index.html"
    elif fallback_html_path is not None:
        html_path = fallback_html_path
    else:
        html_path = Path(__file__).resolve().parents[3] / "frontend" / "dist" / "index.html"

    app.include_router(create_web_router(mic_service=mic_service, html_path=html_path, port=port))
    app.include_router(
        create_pc_api_router(
            mic_service=mic_service,
            lan_ip=lan_ip,
            port=port,
            tls_fingerprint=tls_fingerprint,
        )
    )

    if frontend_dist_dir is not None and (frontend_dist_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=frontend_dist_dir / "assets"), name="assets")

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Celular Mic — FastAPI + WebRTC + PipeWire")
    parser.add_argument("--host", default="0.0.0.0", help="IP de bind (padrão: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8443, help="Porta HTTPS/WSS (padrão: 8443)")
    parser.add_argument("--debug", action="store_true", help="Ativa logs detalhados")
    args = parser.parse_args()

    log_file = setup_logging(debug=args.debug)
    logging.getLogger(__name__).info("Logs sendo salvos em: %s", log_file)

    lan_ip = detect_lan_ip() if args.host == "0.0.0.0" else args.host
    cert_paths = LocalTlsCertificateProvider().ensure_certificate(lan_ip)

    token_service = TokenService()
    rate_limiter = RateLimiter()
    origin_validator = OriginValidator(allowed_hosts={lan_ip, "127.0.0.1", "localhost"}, port=args.port)
    session_repo = SessionRepository()
    audio_repo = create_audio_repository()

    mic_service = MicService(
        token_service=token_service,
        rate_limiter=rate_limiter,
        origin_validator=origin_validator,
        session_repo=session_repo,
        audio_repo=audio_repo,
        peer_factory=lambda on_pcm, on_disconnect, read_speaker_pcm: WebRtcAudioReceiver(
            on_pcm=on_pcm,
            on_disconnect=on_disconnect,
            read_speaker_pcm=read_speaker_pcm,
        ),
    )

    frontend_dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    app = create_app(
        mic_service=mic_service,
        frontend_dist_dir=frontend_dist if frontend_dist.is_dir() else None,
        lan_ip=lan_ip,
        port=args.port,
        tls_fingerprint=cert_paths.fingerprint_sha256,
    )

    url = f"https://{lan_ip}:{args.port}/?token={token_service.token}"
    pc_url = f"https://127.0.0.1:{args.port}/pc"
    print("\n" + "=" * 60)
    print("🎙️  CELULAR MIC INICIADO (FastAPI + PipeWire + WebRTC + TLS)")
    print("=" * 60)
    print(f"Painel PC  : {pc_url}")
    print(f"URL Celular: {url}")
    print(f"SHA-256 TLS: {cert_paths.fingerprint_sha256}")
    print(f"Arquivo Log: {log_file}")
    print("\nEscaneie o QR Code no celular:")
    print(_render_qr_ascii(url))
    print("Dica Fedora: se o celular não carregar, libere a porta no firewalld:")
    print(f"  sudo firewall-cmd --add-port={args.port}/tcp")
    print("\nPressione Ctrl+C para encerrar e remover o microfone virtual.")
    print("=" * 60 + "\n")

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=cert_paths.cert_path,
        ssl_keyfile=cert_paths.key_path,
        log_level="debug" if args.debug else "info",
    )


if __name__ == "__main__":
    main()
