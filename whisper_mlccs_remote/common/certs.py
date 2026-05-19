from __future__ import annotations

import hashlib
import socket
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse


def sha256_fingerprint_from_der(der_bytes: bytes) -> str:
    digest = hashlib.sha256(der_bytes).hexdigest().upper()
    return ":".join(digest[index:index + 2] for index in range(0, len(digest), 2))


def pem_to_der(pem_text: str) -> bytes:
    return ssl.PEM_cert_to_DER_cert(pem_text)


def cert_fingerprint(path: str | Path) -> str:
    pem_text = Path(path).read_text(encoding="ascii")
    return sha256_fingerprint_from_der(pem_to_der(pem_text))


def fetch_server_certificate(url: str, timeout: float = 8.0) -> tuple[str, str]:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = parsed.hostname
    if not host:
        raise ValueError("Server URL does not include a host.")
    port = parsed.port or 443
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    pem = ssl.DER_cert_to_PEM_cert(der)
    return pem, sha256_fingerprint_from_der(der)


def ensure_self_signed_cert(cert_dir: str | Path, common_name: str = "Whisper-MLCCS-Remote") -> tuple[Path, Path]:
    cert_path = Path(cert_dir) / "server.crt"
    key_path = Path(cert_dir) / "server.key"
    if cert_path.exists() and key_path.exists():
        return cert_path, key_path

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError as exc:
        raise RuntimeError(
            "cryptography is required to generate self-signed HTTPS certificates. "
            "Install requirements.txt or provide cert/server.crt and cert/server.key."
        ) from exc

    cert_path.parent.mkdir(parents=True, exist_ok=True)
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MLCCS"),
    ])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName("localhost"),
                x509.DNSName(common_name),
                x509.IPAddress(__import__("ipaddress").ip_address("127.0.0.1")),
            ]),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    key_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path

