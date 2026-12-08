"""Centralised cryptographic agility, PQC hybrid KEM, ML-DSA signatures and Argon2id hashing."""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import secrets
from collections import Counter
from dataclasses import dataclass
from threading import Lock
from typing import Any, Dict, Iterable, Optional, Tuple

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

logger = logging.getLogger("Crypto.Security")

# ---------------------------------------------------------------------------
# Algorithm registry & security policy levels
# ---------------------------------------------------------------------------
ENVELOPE_PREFIX = "v7enc:1:"
ENVELOPE_VERSION = 1

ALG_AES_256_GCM = "aes-256-gcm-v1"
ALG_HYBRID_X25519_MLKEM768 = "x25519-mlkem768-hkdf-sha256-v1"
ALG_MLKEM768 = "mlkem768-hkdf-sha256-v1"
ALG_MLDSA65 = "mldsa65-v1"
ALG_ARGON2ID = "argon2id-v1"

DEPRECATED_ALGORITHMS = frozenset({
    "none", "plain", "plaintext", "des", "3des", "rc4", "md5", "sha1",
    "aes-128-ecb", "aes-256-ecb", "aes-128-cbc", "rsa-pkcs1v15", "rsa-1024",
})

ALLOWED_AEAD_ALGORITHMS = frozenset({ALG_AES_256_GCM})
ALLOWED_KEM_ALGORITHMS = frozenset({ALG_HYBRID_X25519_MLKEM768, ALG_MLKEM768})
ALLOWED_SIGN_ALGORITHMS = frozenset({ALG_MLDSA65})

POLICY_ORDER = {"classical": 1, "hybrid": 2, "pqc": 3}
WRAP_POLICY_LEVEL = {
    ALG_AES_256_GCM: 1,
    ALG_HYBRID_X25519_MLKEM768: 2,
    ALG_MLKEM768: 3,
}

# OWASP Argon2id baseline (19 MiB, 2 iterations, 1 lane, 32-byte key, 16-byte salt)
ARGON2ID_MEMORY_KIB = 19456
ARGON2ID_ITERATIONS = 2
ARGON2ID_LANES = 1
ARGON2ID_LENGTH = 32
ARGON2ID_SALT_BYTES = 16


# ---------------------------------------------------------------------------
# Typed cryptographic exceptions (never carry secret material)
# ---------------------------------------------------------------------------
class CryptoError(Exception):
    """Base error for cryptographic operations without exposing secret data."""


class CryptoConfigError(CryptoError):
    """Invalid or unsafe cryptographic configuration."""


class AlgorithmDowngradeError(CryptoError):
    """Rejected attempt to use a weaker, deprecated, or unknown algorithm."""


class RevokedKeyError(CryptoError):
    """Rejected attempt to encrypt or decrypt using a revoked key ID."""


class IntegrityError(CryptoError):
    """Ciphertext, AAD, envelope header, or signature verification failed."""


# ---------------------------------------------------------------------------
# Sanitized security monitoring (zero secret leakage)
# ---------------------------------------------------------------------------
_monitor_lock = Lock()
_monitor_counts: Counter[str] = Counter()


def record_crypto_event(event: str, *, algorithm: str = "", kid: str = "", detail: str = "") -> None:
    """Record a secret-free security metric and structured log entry."""
    safe_event = "".join(ch for ch in str(event) if ch.isalnum() or ch in {"_", "-", "."})[:64] or "unknown"
    safe_alg = "".join(ch for ch in str(algorithm) if ch.isalnum() or ch in {"_", "-", "."})[:64]
    safe_kid = "".join(ch for ch in str(kid) if ch.isalnum() or ch in {"_", "-", "."})[:64]
    safe_detail = "".join(ch for ch in str(detail) if ch.isalnum() or ch in {"_", "-", ".", " "})[:80]
    with _monitor_lock:
        _monitor_counts[safe_event] += 1
    logger.warning(
        "CRYPTO_SECURITY event=%s alg=%s kid=%s detail=%s",
        safe_event,
        safe_alg or "-",
        safe_kid or "-",
        safe_detail or "-",
    )


def crypto_monitoring_snapshot() -> Dict[str, int]:
    """Return a copy of bounded cryptographic security event counters."""
    with _monitor_lock:
        return dict(_monitor_counts)


def reset_crypto_monitoring() -> None:
    """Reset in-memory security event counters (for tests)."""
    with _monitor_lock:
        _monitor_counts.clear()


# ---------------------------------------------------------------------------
# Base64url helpers
# ---------------------------------------------------------------------------
def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise IntegrityError("invalid_base64")
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + padding)
    except Exception as exc:
        raise IntegrityError("invalid_base64") from exc


def _canonical_aad(*, version: int, alg: str, wrap_alg: str, kid: str, tenant: str, purpose: str) -> bytes:
    payload = {
        "v": version,
        "alg": alg,
        "wrap_alg": wrap_alg,
        "kid": kid,
        "tenant": tenant,
        "purpose": purpose,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _check_algorithm_policy(alg: str, *, allowed: frozenset[str], min_policy: str = "classical") -> None:
    if not isinstance(alg, str) or alg.lower() in DEPRECATED_ALGORITHMS:
        record_crypto_event("crypto_deprecated_algorithm", algorithm=str(alg))
        raise AlgorithmDowngradeError("deprecated_algorithm_rejected")
    if alg not in allowed:
        record_crypto_event("crypto_downgrade_blocked", algorithm=alg, detail="unsupported_algorithm")
        raise AlgorithmDowngradeError("unsupported_algorithm")
    required = POLICY_ORDER.get(min_policy, 1)
    level = WRAP_POLICY_LEVEL.get(alg, 1)
    if level < required:
        record_crypto_event("crypto_downgrade_blocked", algorithm=alg, detail=f"below_{min_policy}")
        raise AlgorithmDowngradeError("algorithm_below_minimum_policy")


# ---------------------------------------------------------------------------
# Argon2id Password Hashing (RFC 9106)
# ---------------------------------------------------------------------------
def hash_password_argon2id(
    password: str,
    *,
    memory_cost: int = ARGON2ID_MEMORY_KIB,
    iterations: int = ARGON2ID_ITERATIONS,
    lanes: int = ARGON2ID_LANES,
) -> str:
    """Hash a password with Argon2id (RFC 9106) in standard PHC string format."""
    if not isinstance(password, str):
        raise ValueError("password_must_be_string")
    salt = os.urandom(ARGON2ID_SALT_BYTES)
    kdf = Argon2id(
        salt=salt,
        length=ARGON2ID_LENGTH,
        iterations=iterations,
        lanes=lanes,
        memory_cost=memory_cost,
    )
    digest = kdf.derive(password.encode("utf-8"))
    salt_b64 = base64.b64encode(salt).rstrip(b"=").decode("ascii")
    hash_b64 = base64.b64encode(digest).rstrip(b"=").decode("ascii")
    return f"$argon2id$v=19$m={memory_cost},t={iterations},p={lanes}${salt_b64}${hash_b64}"


def verify_password_argon2id(password: str, encoded: str) -> bool:
    """Verify a password against a PHC-formatted Argon2id hash in constant time."""
    if not isinstance(password, str) or not isinstance(encoded, str) or not encoded.startswith("$argon2id$"):
        return False
    parts = encoded.split("$")
    if len(parts) != 6 or parts[1] != "argon2id" or parts[2] != "v=19":
        return False
    try:
        params = dict(item.split("=", 1) for item in parts[3].split(","))
        memory_cost = int(params["m"])
        iterations = int(params["t"])
        lanes = int(params["p"])
        if not (1024 <= memory_cost <= 1048576 and 1 <= iterations <= 32 and 1 <= lanes <= 16):
            return False
        salt = base64.b64decode(parts[4] + "=" * (-len(parts[4]) % 4))
        expected = base64.b64decode(parts[5] + "=" * (-len(parts[5]) % 4))
        if len(salt) < 8 or len(expected) < 16:
            return False
        kdf = Argon2id(
            salt=salt,
            length=len(expected),
            iterations=iterations,
            lanes=lanes,
            memory_cost=memory_cost,
        )
        derived = kdf.derive(password.encode("utf-8"))
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def password_hash_needs_upgrade(encoded: str) -> bool:
    """Return True when a stored password hash uses a legacy algorithm or weaker parameters."""
    if not isinstance(encoded, str) or not encoded.startswith("$argon2id$v=19$"):
        return True
    parts = encoded.split("$")
    if len(parts) != 6:
        return True
    try:
        params = dict(item.split("=", 1) for item in parts[3].split(","))
        return (
            int(params["m"]) < ARGON2ID_MEMORY_KIB
            or int(params["t"]) < ARGON2ID_ITERATIONS
            or int(params["p"]) < ARGON2ID_LANES
        )
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Hybrid X25519 + ML-KEM-768 Key Establishment (RFC 7748 + NIST FIPS 203)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class HybridKEMKeyPair:
    """Container for a hybrid X25519 + ML-KEM-768 key pair."""
    kid: str
    x25519_private: bytes
    x25519_public: bytes
    mlkem_private: bytes
    mlkem_public: bytes

    def public_bundle(self) -> Dict[str, str]:
        return {
            "alg": ALG_HYBRID_X25519_MLKEM768,
            "kid": self.kid,
            "x25519_pub": _b64e(self.x25519_public),
            "mlkem768_pub": _b64e(self.mlkem_public),
        }

    def private_bundle(self) -> Dict[str, str]:
        return {
            **self.public_bundle(),
            "x25519_priv": _b64e(self.x25519_private),
            "mlkem768_priv": _b64e(self.mlkem_private),
        }


def generate_hybrid_kem_keypair(kid: Optional[str] = None) -> HybridKEMKeyPair:
    """Generate a fresh Hybrid X25519 + ML-KEM-768 (FIPS 203) keypair."""
    key_id = kid or f"hyb-{secrets.token_hex(6)}"
    x_sk = x25519.X25519PrivateKey.generate()
    x_pk = x_sk.public_key()
    m_sk = mlkem.MLKEM768PrivateKey.generate()
    m_pk = m_sk.public_key()
    return HybridKEMKeyPair(
        kid=key_id,
        x25519_private=x_sk.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        ),
        x25519_public=x_pk.public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        ),
        mlkem_private=m_sk.private_bytes_raw(),
        mlkem_public=m_pk.public_bytes_raw(),
    )


def _combine_hybrid_secrets(
    *,
    mlkem_ss: bytes,
    x25519_ss: bytes,
    ephemeral_x25519_pub: bytes,
    recipient_x25519_pub: bytes,
    context: bytes,
) -> bytes:
    """Combine ML-KEM-768 and X25519 shared secrets via HKDF-SHA256 with transcript binding."""
    ikm = mlkem_ss + x25519_ss + ephemeral_x25519_pub + recipient_x25519_pub
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"v7-hybrid-x25519-mlkem768-v1",
        info=b"v7-hybrid-kem-combiner:" + context,
    ).derive(ikm)


def hybrid_kem_encapsulate(public_bundle: Dict[str, str], *, context: bytes = b"default") -> Tuple[bytes, Dict[str, str]]:
    """Encapsulate a 32-byte hybrid post-quantum shared secret to a recipient public bundle."""
    alg = public_bundle.get("alg", "")
    _check_algorithm_policy(alg, allowed=frozenset({ALG_HYBRID_X25519_MLKEM768}), min_policy="hybrid")
    recipient_x_pub_bytes = _b64d(public_bundle["x25519_pub"])
    recipient_m_pub_bytes = _b64d(public_bundle["mlkem768_pub"])

    recipient_x_pub = x25519.X25519PublicKey.from_public_bytes(recipient_x_pub_bytes)
    eph_x_sk = x25519.X25519PrivateKey.generate()
    eph_x_pub_bytes = eph_x_sk.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    x_ss = eph_x_sk.exchange(recipient_x_pub)

    recipient_m_pub = mlkem.MLKEM768PublicKey.from_public_bytes(recipient_m_pub_bytes)
    m_ss, m_ct = recipient_m_pub.encapsulate()

    shared_secret = _combine_hybrid_secrets(
        mlkem_ss=m_ss,
        x25519_ss=x_ss,
        ephemeral_x25519_pub=eph_x_pub_bytes,
        recipient_x25519_pub=recipient_x_pub_bytes,
        context=context,
    )
    encapsulation = {
        "alg": ALG_HYBRID_X25519_MLKEM768,
        "kid": str(public_bundle.get("kid") or ""),
        "x25519_epk": _b64e(eph_x_pub_bytes),
        "mlkem768_ct": _b64e(m_ct),
    }
    return shared_secret, encapsulation


def hybrid_kem_decapsulate(private_bundle: Dict[str, str], encapsulation: Dict[str, str], *, context: bytes = b"default") -> bytes:
    """Decapsulate a 32-byte hybrid post-quantum shared secret using the recipient private bundle."""
    alg = encapsulation.get("alg", "")
    _check_algorithm_policy(alg, allowed=frozenset({ALG_HYBRID_X25519_MLKEM768}), min_policy="hybrid")
    try:
        x_sk = x25519.X25519PrivateKey.from_private_bytes(_b64d(private_bundle["x25519_priv"]))
        recipient_x_pub_bytes = x_sk.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )
        eph_x_pub_bytes = _b64d(encapsulation["x25519_epk"])
        eph_x_pub = x25519.X25519PublicKey.from_public_bytes(eph_x_pub_bytes)
        x_ss = x_sk.exchange(eph_x_pub)

        m_sk = mlkem.MLKEM768PrivateKey.from_seed_bytes(_b64d(private_bundle["mlkem768_priv"]))
        m_ss = m_sk.decapsulate(_b64d(encapsulation["mlkem768_ct"]))
    except Exception as exc:
        record_crypto_event("crypto_decrypt_failure", algorithm=alg, kid=str(encapsulation.get("kid") or ""), detail="hybrid_kem_failed")
        raise IntegrityError("hybrid_kem_decapsulation_failed") from exc

    return _combine_hybrid_secrets(
        mlkem_ss=m_ss,
        x25519_ss=x_ss,
        ephemeral_x25519_pub=eph_x_pub_bytes,
        recipient_x25519_pub=recipient_x_pub_bytes,
        context=context,
    )


# ---------------------------------------------------------------------------
# ML-DSA-65 Post-Quantum Digital Signatures (NIST FIPS 204)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MLDSAKeyPair:
    """Container for an ML-DSA-65 (FIPS 204) signing keypair."""
    kid: str
    private_bytes: bytes
    public_bytes: bytes

    def public_bundle(self) -> Dict[str, str]:
        return {"alg": ALG_MLDSA65, "kid": self.kid, "public_key": _b64e(self.public_bytes)}

    def private_bundle(self) -> Dict[str, str]:
        return {**self.public_bundle(), "private_key": _b64e(self.private_bytes)}


def generate_mldsa65_keypair(kid: Optional[str] = None) -> MLDSAKeyPair:
    """Generate a fresh ML-DSA-65 (NIST FIPS 204) signing keypair."""
    key_id = kid or f"mldsa-{secrets.token_hex(6)}"
    sk = mldsa.MLDSA65PrivateKey.generate()
    pk = sk.public_key()
    return MLDSAKeyPair(
        kid=key_id,
        private_bytes=sk.private_bytes_raw(),
        public_bytes=pk.public_bytes_raw(),
    )


def sign_mldsa65(private_bundle: Dict[str, str], message: bytes) -> Dict[str, str]:
    """Sign a message using ML-DSA-65 (NIST FIPS 204)."""
    alg = private_bundle.get("alg", ALG_MLDSA65)
    _check_algorithm_policy(alg, allowed=ALLOWED_SIGN_ALGORITHMS, min_policy="classical")
    sk = mldsa.MLDSA65PrivateKey.from_seed_bytes(_b64d(private_bundle["private_key"]))
    sig = sk.sign(message)
    return {
        "alg": ALG_MLDSA65,
        "kid": str(private_bundle.get("kid") or ""),
        "sig": _b64e(sig),
    }


def verify_mldsa65(public_bundle: Dict[str, str], message: bytes, signature_obj: Dict[str, str]) -> bool:
    """Verify an ML-DSA-65 (NIST FIPS 204) signature; raises AlgorithmDowngradeError on bad alg."""
    alg = signature_obj.get("alg", "")
    _check_algorithm_policy(alg, allowed=ALLOWED_SIGN_ALGORITHMS, min_policy="classical")
    try:
        pk = mldsa.MLDSA65PublicKey.from_public_bytes(_b64d(public_bundle["public_key"]))
        pk.verify(_b64d(signature_obj["sig"]), message)
        return True
    except (InvalidSignature, IntegrityError, KeyError, ValueError):
        record_crypto_event("crypto_invalid_signature", algorithm=alg, kid=str(signature_obj.get("kid") or ""))
        return False


# ---------------------------------------------------------------------------
# Versioned Envelope Encryption + Key Rotation + Revocation
# ---------------------------------------------------------------------------
class KeyRing:
    """Versioned symmetric KEK keyring with key rotation, revocation, and downgrade guards."""

    def __init__(
        self,
        keys: Dict[str, bytes],
        *,
        active_kid: str,
        revoked_kids: Iterable[str] = (),
        min_policy: str = "classical",
    ) -> None:
        if not keys or active_kid not in keys:
            raise CryptoConfigError("active_kid_missing_from_keyring")
        if min_policy not in POLICY_ORDER:
            record_crypto_event("crypto_config_change_rejected", detail="invalid_min_policy")
            raise CryptoConfigError("invalid_min_policy")
        self._keys: Dict[str, bytes] = {}
        for kid, raw in keys.items():
            if not isinstance(kid, str) or not kid.strip() or not isinstance(raw, bytes) or len(raw) < 32:
                raise CryptoConfigError("invalid_key_material")
            self._keys[kid] = raw[:32] if len(raw) == 32 else HKDF(
                algorithm=hashes.SHA256(),
                length=32,
                salt=b"v7-kek-normalise-v1",
                info=kid.encode("utf-8"),
            ).derive(raw)
        self.active_kid = active_kid
        self.revoked_kids = frozenset(revoked_kids)
        if self.active_kid in self.revoked_kids:
            raise CryptoConfigError("active_kid_is_revoked")
        self.min_policy = min_policy

    @classmethod
    def from_env(cls) -> Optional["KeyRing"]:
        """Load keyring from V7_CRYPTO_MASTER_KEYS_JSON or V7_CRYPTO_MASTER_KEY."""
        min_policy = (os.getenv("V7_CRYPTO_MIN_POLICY") or "classical").strip().lower()
        revoked = {
            item.strip()
            for item in (os.getenv("V7_CRYPTO_REVOKED_KIDS") or "").split(",")
            if item.strip()
        }
        raw_json = (os.getenv("V7_CRYPTO_MASTER_KEYS_JSON") or "").strip()
        if raw_json:
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError as exc:
                record_crypto_event("crypto_config_change_rejected", detail="malformed_keyring_json")
                raise CryptoConfigError("invalid_master_keys_json") from exc
            if not isinstance(parsed, dict) or not isinstance(parsed.get("keys"), dict):
                raise CryptoConfigError("invalid_master_keys_json")
            decoded = {kid: _b64d(val) for kid, val in parsed["keys"].items()}
            active = str(parsed.get("active") or "")
            return cls(decoded, active_kid=active, revoked_kids=revoked, min_policy=min_policy)

        single = (os.getenv("V7_CRYPTO_MASTER_KEY") or "").strip()
        if not single:
            return None
        key_bytes = _b64d(single)
        if len(key_bytes) < 32:
            raise CryptoConfigError("master_key_too_short")
        kid = (os.getenv("V7_CRYPTO_ACTIVE_KID") or "v1").strip() or "v1"
        return cls({kid: key_bytes}, active_kid=kid, revoked_kids=revoked, min_policy=min_policy)

    def encrypt_bytes(
        self,
        plaintext: bytes,
        *,
        tenant: str,
        purpose: str,
        hybrid_public_bundle: Optional[Dict[str, str]] = None,
    ) -> str:
        """Encrypt bytes using per-record 256-bit DEK + AES-256-GCM and KEK/Hybrid KEM wrap."""
        if not isinstance(plaintext, (bytes, bytearray)):
            raise ValueError("plaintext_must_be_bytes")
        if not tenant or not purpose:
            raise ValueError("tenant_and_purpose_required")
        if self.active_kid in self.revoked_kids:
            record_crypto_event("crypto_revoked_key_access", kid=self.active_kid)
            raise RevokedKeyError("active_key_revoked")

        dek = secrets.token_bytes(32)
        data_nonce = os.urandom(12)

        if hybrid_public_bundle is not None:
            wrap_alg = ALG_HYBRID_X25519_MLKEM768
            kid = str(hybrid_public_bundle.get("kid") or self.active_kid)
            _check_algorithm_policy(wrap_alg, allowed=ALLOWED_KEM_ALGORITHMS, min_policy=self.min_policy)
            aad = _canonical_aad(
                version=ENVELOPE_VERSION,
                alg=ALG_AES_256_GCM,
                wrap_alg=wrap_alg,
                kid=kid,
                tenant=tenant,
                purpose=purpose,
            )
            kem_ss, kem_enc = hybrid_kem_encapsulate(hybrid_public_bundle, context=aad)
            wrap_nonce = os.urandom(12)
            wrapped_dek = AESGCM(kem_ss).encrypt(wrap_nonce, dek, aad)
            wrap_meta: Dict[str, Any] = {
                "kem": kem_enc,
                "wrap_nonce": _b64e(wrap_nonce),
                "wrapped_dek": _b64e(wrapped_dek),
            }
        else:
            wrap_alg = ALG_AES_256_GCM
            kid = self.active_kid
            _check_algorithm_policy(wrap_alg, allowed=ALLOWED_AEAD_ALGORITHMS, min_policy=self.min_policy)
            aad = _canonical_aad(
                version=ENVELOPE_VERSION,
                alg=ALG_AES_256_GCM,
                wrap_alg=wrap_alg,
                kid=kid,
                tenant=tenant,
                purpose=purpose,
            )
            wrap_nonce = os.urandom(12)
            wrapped_dek = AESGCM(self._keys[kid]).encrypt(wrap_nonce, dek, aad)
            wrap_meta = {
                "wrap_nonce": _b64e(wrap_nonce),
                "wrapped_dek": _b64e(wrapped_dek),
            }

        ciphertext = AESGCM(dek).encrypt(data_nonce, bytes(plaintext), aad)
        envelope = {
            "v": ENVELOPE_VERSION,
            "alg": ALG_AES_256_GCM,
            "wrap_alg": wrap_alg,
            "kid": kid,
            "nonce": _b64e(data_nonce),
            "ct": _b64e(ciphertext),
            **wrap_meta,
        }
        encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return ENVELOPE_PREFIX + _b64e(encoded)

    def decrypt_bytes(
        self,
        token: str,
        *,
        tenant: str,
        purpose: str,
        hybrid_private_bundle: Optional[Dict[str, str]] = None,
    ) -> bytes:
        """Decrypt and authenticate a versioned envelope, enforcing tenant AAD, policy and revocation."""
        if not isinstance(token, str) or not token.startswith(ENVELOPE_PREFIX):
            raise IntegrityError("invalid_envelope_prefix")
        try:
            envelope = json.loads(_b64d(token[len(ENVELOPE_PREFIX):]).decode("utf-8"))
        except Exception as exc:
            record_crypto_event("crypto_decrypt_failure", detail="malformed_envelope")
            raise IntegrityError("malformed_envelope") from exc
        if not isinstance(envelope, dict) or envelope.get("v") != ENVELOPE_VERSION:
            record_crypto_event("crypto_decrypt_failure", detail="unsupported_version")
            raise IntegrityError("unsupported_envelope_version")

        alg = str(envelope.get("alg") or "")
        wrap_alg = str(envelope.get("wrap_alg") or "")
        kid = str(envelope.get("kid") or "")

        _check_algorithm_policy(alg, allowed=ALLOWED_AEAD_ALGORITHMS, min_policy="classical")
        if wrap_alg == ALG_HYBRID_X25519_MLKEM768:
            _check_algorithm_policy(wrap_alg, allowed=ALLOWED_KEM_ALGORITHMS, min_policy=self.min_policy)
        else:
            _check_algorithm_policy(wrap_alg, allowed=ALLOWED_AEAD_ALGORITHMS, min_policy=self.min_policy)

        if kid in self.revoked_kids:
            record_crypto_event("crypto_revoked_key_access", algorithm=wrap_alg, kid=kid)
            raise RevokedKeyError("key_revoked")

        aad = _canonical_aad(
            version=ENVELOPE_VERSION,
            alg=alg,
            wrap_alg=wrap_alg,
            kid=kid,
            tenant=tenant,
            purpose=purpose,
        )

        try:
            if wrap_alg == ALG_HYBRID_X25519_MLKEM768:
                if hybrid_private_bundle is None:
                    raise CryptoConfigError("hybrid_private_key_required")
                kem_ss = hybrid_kem_decapsulate(hybrid_private_bundle, envelope["kem"], context=aad)
                dek = AESGCM(kem_ss).decrypt(_b64d(envelope["wrap_nonce"]), _b64d(envelope["wrapped_dek"]), aad)
            else:
                kek = self._keys.get(kid)
                if kek is None:
                    record_crypto_event("crypto_decrypt_failure", algorithm=wrap_alg, kid=kid, detail="unknown_kid")
                    raise IntegrityError("unknown_key_id")
                dek = AESGCM(kek).decrypt(_b64d(envelope["wrap_nonce"]), _b64d(envelope["wrapped_dek"]), aad)

            return AESGCM(dek).decrypt(_b64d(envelope["nonce"]), _b64d(envelope["ct"]), aad)
        except (InvalidTag, KeyError, ValueError) as exc:
            record_crypto_event("crypto_decrypt_failure", algorithm=alg, kid=kid, detail="authentication_failed")
            raise IntegrityError("ciphertext_authentication_failed") from exc

    def encrypt_text(self, plaintext: str, *, tenant: str, purpose: str, hybrid_public_bundle: Optional[Dict[str, str]] = None) -> str:
        return self.encrypt_bytes(plaintext.encode("utf-8"), tenant=tenant, purpose=purpose, hybrid_public_bundle=hybrid_public_bundle)

    def decrypt_text(self, token: str, *, tenant: str, purpose: str, hybrid_private_bundle: Optional[Dict[str, str]] = None) -> str:
        return self.decrypt_bytes(token, tenant=tenant, purpose=purpose, hybrid_private_bundle=hybrid_private_bundle).decode("utf-8")

    def reencrypt_bytes(
        self,
        token: str,
        *,
        tenant: str,
        purpose: str,
        hybrid_private_bundle: Optional[Dict[str, str]] = None,
        hybrid_public_bundle: Optional[Dict[str, str]] = None,
    ) -> str:
        """Rotate ciphertext from an older non-revoked key to the active key/policy."""
        plaintext = self.decrypt_bytes(token, tenant=tenant, purpose=purpose, hybrid_private_bundle=hybrid_private_bundle)
        rotated = self.encrypt_bytes(plaintext, tenant=tenant, purpose=purpose, hybrid_public_bundle=hybrid_public_bundle)
        record_crypto_event("crypto_key_rotation", algorithm=ALG_HYBRID_X25519_MLKEM768 if hybrid_public_bundle else ALG_AES_256_GCM, kid=self.active_kid)
        return rotated


def active_keyring() -> Optional[KeyRing]:
    """Return the configured keyring if master key env vars are set, else None."""
    return KeyRing.from_env()


def is_encrypted_envelope(value: Any) -> bool:
    """Return True if value is a V7 versioned encrypted envelope string."""
    return isinstance(value, str) and value.startswith(ENVELOPE_PREFIX)
