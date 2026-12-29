from __future__ import annotations

import ipaddress
import os
import stat
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from celular_mic.core.tls import LocalTlsCertificateProvider


def test_tls_certificate_generation_and_permissions(tmp_path: Path) -> None:
    provider = LocalTlsCertificateProvider(cert_dir=tmp_path / "certs", validity_days=7)
    paths = provider.ensure_certificate("192.168.15.42")

    cert_file = Path(paths.cert_path)
    key_file = Path(paths.key_path)
    assert cert_file.exists()
    assert key_file.exists()

    if os.name != "nt":
        key_mode = stat.S_IMODE(os.stat(key_file).st_mode)
        assert key_mode == 0o600
    else:
        key_bytes = key_file.read_bytes()
        assert key_bytes.startswith(b"-----BEGIN PRIVATE KEY-----")
        loaded_key = serialization.load_pem_private_key(key_bytes, password=None)
        assert loaded_key is not None

    cert = x509.load_pem_x509_certificate(cert_file.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    ips = san.get_values_for_type(x509.IPAddress)
    dns = san.get_values_for_type(x509.DNSName)

    assert ipaddress.ip_address("192.168.15.42") in ips
    assert ipaddress.ip_address("127.0.0.1") in ips
    assert "localhost" in dns

    paths_2 = provider.ensure_certificate("192.168.15.42")
    assert paths_2.fingerprint_sha256 == paths.fingerprint_sha256
