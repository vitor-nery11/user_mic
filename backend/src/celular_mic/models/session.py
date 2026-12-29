from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class SessionStatus(str, Enum):
    WAITING = "waiting"
    CONNECTED = "connected"
    MUTED = "muted"


class ClientInfo(BaseModel):
    client_id: str
    remote_ip: str
    user_agent: str
    connected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuthResult(BaseModel):
    allowed: bool
    reason: str
    status_code: int = 200


class TlsCertificatePaths(BaseModel):
    cert_path: str
    key_path: str
    fingerprint_sha256: str


class MuteRequest(BaseModel):
    muted: bool = False


class NoiseReductionRequest(BaseModel):
    enabled: bool = True


class ClientSnapshot(BaseModel):
    remoteIp: str
    userAgent: str
    connectedAt: str


class PcSnapshot(BaseModel):
    status: SessionStatus
    muted: bool
    speakerMuted: bool = False
    noiseReduction: bool = True
    micLevel: float = 0.0
    speakerLevel: float = 0.0
    inputDeviceName: str = "Celular_Mic"
    outputDeviceName: str = "Celular_Speaker"
    mobileUrl: str
    tlsFingerprint: str
    client: ClientSnapshot | None = None
