"""Encryption, self-signed TLS certificate generation, PIN pairing, and session tokens."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import ipaddress
import logging
import secrets
import time
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from .config import (
    MAX_PIN_ATTEMPTS,
    PIN_LENGTH,
    PIN_LOCKOUT_SECONDS,
    SESSION_TTL_SECONDS,
)

logger = logging.getLogger("couchstream.security")

# Reuse an existing self-signed certificate only while it stays valid for at least this long.
CERT_MIN_REMAINING_VALIDITY = datetime.timedelta(days=7)


def _cert_not_after_utc(cert) -> datetime.datetime:
    """Return a certificate's not-after timestamp as a timezone-aware UTC datetime."""
    try:
        return cert.not_valid_after_utc  # cryptography >= 42
    except AttributeError:  # older cryptography
        return cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)


def ensure_tls_certificate(
    cert_dir: Path,
    extra_ips: Iterable[str] = (),
    hostname: str = "couchstream.local",
) -> Tuple[Path, Path, str]:
    """Generate (or reuse) a self-signed TLS certificate and return (cert_path, key_path, sha256_fingerprint)."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "host_cert.pem"
    key_path = cert_dir / "host_key.pem"

    if cert_path.exists() and key_path.exists():
        try:
            existing_cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
            if _cert_not_after_utc(existing_cert) > (
                datetime.datetime.now(datetime.timezone.utc) + CERT_MIN_REMAINING_VALIDITY
            ):
                fp = existing_cert.fingerprint(hashes.SHA256()).hex().upper()
                fp_formatted = ":".join(fp[i : i + 2] for i in range(0, len(fp), 2))
                return cert_path, key_path, fp_formatted
            logger.info("Existing TLS certificate is expired or expiring soon — regenerating.")
        except Exception as exc:
            logger.warning("Could not read existing TLS certificate (%s) — regenerating.", exc)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "CouchStream Host"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CouchStream Local"),
        ]
    )

    san_entries = [
        x509.DNSName("localhost"),
        x509.DNSName(hostname),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    seen_ips = {"127.0.0.1"}
    for ip_str in extra_ips:
        if ip_str and ip_str not in seen_ips:
            try:
                san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))
                seen_ips.add(ip_str)
            except ValueError:
                pass

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    try:
        key_path.chmod(0o600)
    except OSError:
        pass

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    fp = cert.fingerprint(hashes.SHA256()).hex().upper()
    fp_formatted = ":".join(fp[i : i + 2] for i in range(0, len(fp), 2))
    return cert_path, key_path, fp_formatted


class PairingManager:
    """Manages 6-digit PIN pairing, per-IP brute-force protection, and HMAC-SHA256 session tokens."""

    def __init__(
        self,
        pin: Optional[str] = None,
        max_attempts: int = MAX_PIN_ATTEMPTS,
        lockout_seconds: int = PIN_LOCKOUT_SECONDS,
        session_ttl: int = SESSION_TTL_SECONDS,
    ):
        self.pin: str = pin if pin is not None else self._generate_pin()
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self.session_ttl = session_ttl
        self._secret = secrets.token_bytes(32)
        self._failures: Dict[str, Tuple[int, float]] = {}  # ip -> (count, lockout_until)
        self._active_sessions: Dict[str, dict] = {}  # token -> metadata

    @staticmethod
    def _generate_pin() -> str:
        return f"{secrets.randbelow(10 ** PIN_LENGTH):0{PIN_LENGTH}d}"

    def rotate_pin(self) -> str:
        self.pin = self._generate_pin()
        return self.pin

    def is_locked_out(self, client_ip: str) -> Tuple[bool, int]:
        count, until = self._failures.get(client_ip, (0, 0.0))
        now = time.time()
        if until > now:
            return True, int(until - now)
        if until and until <= now:
            self._failures.pop(client_ip, None)
        return False, 0

    def verify_pin_and_issue_token(
        self, submitted_pin: str, client_ip: str, player_name: str = "Player"
    ) -> Tuple[bool, Optional[str], str]:
        """Verify 6-digit PIN in constant time and issue a signed session token."""
        locked, remaining = self.is_locked_out(client_ip)
        if locked:
            return False, None, f"Too many failed attempts. Try again in {remaining}s."

        cleaned = "".join(ch for ch in str(submitted_pin) if ch.isdigit())
        if not hmac.compare_digest(cleaned.encode("utf-8"), self.pin.encode("utf-8")):
            count, _ = self._failures.get(client_ip, (0, 0.0))
            count += 1
            lockout_until = (
                time.time() + self.lockout_seconds if count >= self.max_attempts else 0.0
            )
            self._failures[client_ip] = (count, lockout_until)
            left = max(0, self.max_attempts - count)
            if left == 0:
                return False, None, "Too many failed attempts. IP temporarily locked."
            return False, None, f"Invalid PIN. {left} attempt(s) remaining."

        # Valid PIN — clear failure count and mint HMAC-signed token
        self._failures.pop(client_ip, None)
        nonce = secrets.token_hex(16)
        issued_at = int(time.time())
        expires_at = issued_at + self.session_ttl
        payload = f"{nonce}.{issued_at}.{expires_at}"
        sig = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        token = f"{payload}.{sig}"

        self._active_sessions[token] = {
            "client_ip": client_ip,
            "player_name": player_name[:32] or "Player",
            "issued_at": issued_at,
            "expires_at": expires_at,
        }
        return True, token, "Paired successfully."

    def validate_token(self, token: Optional[str]) -> Optional[dict]:
        """Verify HMAC signature, expiry, and active session membership."""
        if not token or token not in self._active_sessions:
            return None
        parts = token.split(".")
        if len(parts) != 4:
            return None
        nonce, issued_s, expires_s, sig = parts
        payload = f"{nonce}.{issued_s}.{expires_s}"
        expected = hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        if int(time.time()) > int(expires_s):
            self._active_sessions.pop(token, None)
            return None
        return self._active_sessions[token]

    def revoke_token(self, token: str) -> None:
        self._active_sessions.pop(token, None)
