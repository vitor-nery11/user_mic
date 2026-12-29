from __future__ import annotations

import ipaddress
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from celular_mic.models.session import TlsCertificatePaths


def detect_lan_ip() -> str:
    """Detecta o IPv4 da interface de rede local sem enviar pacotes externos."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return "127.0.0.1"


def get_default_cert_dir() -> Path:
    env_dir = os.environ.get("CELULAR_MIC_CERT_DIR")
    if env_dir:
        return Path(env_dir)
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "celular-mic" / "certs"
    return Path.home() / ".local" / "share" / "celular-mic" / "certs"


class LocalTlsCertificateProvider:
    """Gera certificado TLS autoassinado local com SAN para o IP da LAN e permissões restritas."""

    def __init__(self, cert_dir: Path | None = None, validity_days: int = 30) -> None:
        self._cert_dir = cert_dir or get_default_cert_dir()
        self._validity_days = validity_days

    def ensure_certificate(self, lan_ip: str) -> TlsCertificatePaths:
        self._cert_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self._cert_dir, 0o700)

        cert_path = self._cert_dir / f"cert-{lan_ip}.pem"
        key_path = self._cert_dir / f"key-{lan_ip}.pem"

        if cert_path.exists() and key_path.exists():
            try:
                existing = x509.load_pem_x509_certificate(cert_path.read_bytes())
                if existing.not_valid_after_utc > datetime.now(timezone.utc) + timedelta(days=1):
                    fingerprint = existing.fingerprint(hashes.SHA256()).hex(":").upper()
                    return TlsCertificatePaths(
                        cert_path=str(cert_path),
                        key_path=str(key_path),
                        fingerprint_sha256=fingerprint,
                    )
            except Exception:
                pass

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        subject = issuer = x509.Name(
            [
                x509.NameAttribute(NameOID.COMMON_NAME, f"Celular Mic ({lan_ip})"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Celular Mic Local"),
            ]
        )

        san_entries: list[x509.GeneralName] = [
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        ]
        parsed_ip = ipaddress.ip_address(lan_ip)
        if str(parsed_ip) != "127.0.0.1":
            san_entries.append(x509.IPAddress(parsed_ip))

        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(private_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=self._validity_days))
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(private_key, hashes.SHA256())
        )

        key_bytes = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        cert_bytes = cert.public_bytes(serialization.Encoding.PEM)

        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key_bytes)
        if os.name != "nt":
            os.chmod(key_path, 0o600)

        cert_path.write_bytes(cert_bytes)
        if os.name != "nt":
            os.chmod(cert_path, 0o644)

        fingerprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
        return TlsCertificatePaths(
            cert_path=str(cert_path),
            key_path=str(key_path),
            fingerprint_sha256=fingerprint,
        )
