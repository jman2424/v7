"""Comprehensive automated tests for post-quantum cryptography, agility, Argon2id, MFA and backups."""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import time

import bcrypt
import pytest
from werkzeug.security import generate_password_hash

from scripts import platform_backup
from service import crypto_agility as ca
from service.security import hash_password, password_needs_rehash, verify_password


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


# ---------------------------------------------------------------------------
# 1. Argon2id Password Hashing & Backwards Compatibility
# ---------------------------------------------------------------------------
def test_argon2id_hashing_verification_and_backwards_compatibility():
    pw = "CorrectHorseBatteryStaple!2026-" + ("x" * 100)
    hashed = hash_password(pw)
    assert hashed.startswith("$argon2id$v=19$")
    assert verify_password(pw, hashed) is True
    assert verify_password(pw + "!", hashed) is False
    assert password_needs_rehash(hashed) is False

    # Backwards-compatible legacy Werkzeug scrypt verification + upgrade detection
    legacy_scrypt = generate_password_hash(pw, method="scrypt")
    assert verify_password(pw, legacy_scrypt) is True
    assert verify_password("wrong", legacy_scrypt) is False
    assert password_needs_rehash(legacy_scrypt) is True

    # Backwards-compatible legacy bcrypt verification + upgrade detection
    legacy_bcrypt = bcrypt.hashpw(b"legacy-secret", bcrypt.gensalt(rounds=4)).decode("utf-8")
    assert verify_password("legacy-secret", legacy_bcrypt) is True
    assert verify_password("wrong", legacy_bcrypt) is False
    assert password_needs_rehash(legacy_bcrypt) is True

    # Plaintext or malformed hashes must fail closed
    assert verify_password("plaintext", "plaintext") is False
    assert verify_password("", hashed) is False


def test_argon2id_rfc9106_parameter_bounds_reject_weak_parameters():
    # Reject memory_cost below safe lower bound
    forged = "$argon2id$v=19$m=8,t=1,p=1$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    assert ca.verify_password_argon2id("password", forged) is False


# ---------------------------------------------------------------------------
# 2. Hybrid X25519 + ML-KEM-768 (FIPS 203) & ML-DSA-65 (FIPS 204)
# ---------------------------------------------------------------------------
def test_hybrid_x25519_mlkem768_roundtrip_and_context_binding():
    kp = ca.generate_hybrid_kem_keypair(kid="hyb-2026-q4")
    ss1, enc = ca.hybrid_kem_encapsulate(kp.public_bundle(), context=b"tenant:ALPHA:backup")
    ss2 = ca.hybrid_kem_decapsulate(kp.private_bundle(), enc, context=b"tenant:ALPHA:backup")
    assert len(ss1) == 32
    assert ss1 == ss2

    # Different context produces a distinct derived key (domain separation)
    ss_other = ca.hybrid_kem_decapsulate(kp.private_bundle(), enc, context=b"tenant:BETA:backup")
    assert ss_other != ss1

    # Wrong recipient key produces different shared secret (implicit rejection / mismatch)
    kp2 = ca.generate_hybrid_kem_keypair(kid="hyb-other")
    ss_wrong = ca.hybrid_kem_decapsulate(kp2.private_bundle(), enc, context=b"tenant:ALPHA:backup")
    assert ss_wrong != ss1


def test_mldsa65_signature_verification_and_tamper_rejection():
    ca.reset_crypto_monitoring()
    kp = ca.generate_mldsa65_keypair(kid="mldsa-2026-q4")
    payload = b'{"format":2,"files":{"databases/security.db":"abc"}}'
    sig = ca.sign_mldsa65(kp.private_bundle(), payload)
    assert sig["alg"] == ca.ALG_MLDSA65
    assert ca.verify_mldsa65(kp.public_bundle(), payload, sig) is True

    # Tampered message fails
    assert ca.verify_mldsa65(kp.public_bundle(), payload + b" ", sig) is False
    assert ca.crypto_monitoring_snapshot().get("crypto_invalid_signature", 0) >= 1

    # Wrong public key fails
    other = ca.generate_mldsa65_keypair(kid="mldsa-other")
    assert ca.verify_mldsa65(other.public_bundle(), payload, sig) is False

    # Algorithm downgrade in signature object is rejected
    with pytest.raises(ca.AlgorithmDowngradeError):
        ca.verify_mldsa65(kp.public_bundle(), payload, {**sig, "alg": "rsa-pkcs1v15"})


# ---------------------------------------------------------------------------
# 3. Envelope Encryption, Tamper Rejection, Tenant Isolation, Rotation & Revocation
# ---------------------------------------------------------------------------
def test_envelope_encryption_tenant_isolation_and_tamper_rejection():
    ca.reset_crypto_monitoring()
    ring = ca.KeyRing({"v1": os.urandom(32)}, active_kid="v1")
    token = ring.encrypt_text("JBSWY3DPEHPK3PXP", tenant="TENANT_A", purpose="mfa_totp_secret")
    assert token.startswith(ca.ENVELOPE_PREFIX)
    assert "JBSWY3DPEHPK3PXP" not in token

    assert ring.decrypt_text(token, tenant="TENANT_A", purpose="mfa_totp_secret") == "JBSWY3DPEHPK3PXP"

    # Cross-tenant replay MUST fail (AAD binds tenant)
    with pytest.raises(ca.IntegrityError):
        ring.decrypt_text(token, tenant="TENANT_B", purpose="mfa_totp_secret")

    # Cross-purpose replay MUST fail (AAD binds purpose)
    with pytest.raises(ca.IntegrityError):
        ring.decrypt_text(token, tenant="TENANT_A", purpose="other_secret")

    # Bit-flip tamper on ciphertext MUST fail
    raw = json.loads(ca._b64d(token[len(ca.ENVELOPE_PREFIX):]).decode("utf-8"))
    ct = bytearray(ca._b64d(raw["ct"]))
    ct[0] ^= 0xFF
    raw["ct"] = ca._b64e(bytes(ct))
    tampered = ca.ENVELOPE_PREFIX + ca._b64e(json.dumps(raw).encode("utf-8"))
    with pytest.raises(ca.IntegrityError):
        ring.decrypt_text(tampered, tenant="TENANT_A", purpose="mfa_totp_secret")

    assert ca.crypto_monitoring_snapshot().get("crypto_decrypt_failure", 0) >= 3


def test_key_rotation_revocation_and_algorithm_downgrade_prevention():
    ca.reset_crypto_monitoring()
    k1, k2 = os.urandom(32), os.urandom(32)
    ring_v1 = ca.KeyRing({"v1": k1}, active_kid="v1")
    old_ct = ring_v1.encrypt_text("sensitive-payload", tenant="ALPHA", purpose="secret")

    # Rotate to v2: old v1 ciphertext still decrypts, and reencrypt upgrades it to v2
    ring_v2 = ca.KeyRing({"v1": k1, "v2": k2}, active_kid="v2")
    assert ring_v2.decrypt_text(old_ct, tenant="ALPHA", purpose="secret") == "sensitive-payload"
    new_ct = ring_v2.reencrypt_bytes(old_ct, tenant="ALPHA", purpose="secret")
    assert ring_v2.decrypt_text(new_ct, tenant="ALPHA", purpose="secret") == "sensitive-payload"
    assert ca.crypto_monitoring_snapshot().get("crypto_key_rotation", 0) == 1

    # Revoke v1: old v1 ciphertext is rejected; rotated v2 ciphertext still decrypts
    ring_revoked = ca.KeyRing({"v1": k1, "v2": k2}, active_kid="v2", revoked_kids={"v1"})
    with pytest.raises(ca.RevokedKeyError):
        ring_revoked.decrypt_text(old_ct, tenant="ALPHA", purpose="secret")
    assert ring_revoked.decrypt_text(new_ct, tenant="ALPHA", purpose="secret") == "sensitive-payload"
    assert ca.crypto_monitoring_snapshot().get("crypto_revoked_key_access", 0) == 1

    # Policy enforcement: hybrid policy rejects classical-only symmetric wrap
    ring_hybrid = ca.KeyRing({"v2": k2}, active_kid="v2", min_policy="hybrid")
    with pytest.raises(ca.AlgorithmDowngradeError):
        ring_hybrid.encrypt_text("secret", tenant="ALPHA", purpose="secret")
    with pytest.raises(ca.AlgorithmDowngradeError):
        ring_hybrid.decrypt_text(new_ct, tenant="ALPHA", purpose="secret")

    # Hybrid X25519 + ML-KEM-768 envelope satisfies hybrid policy
    hyb_kp = ca.generate_hybrid_kem_keypair(kid="hyb-1")
    hyb_ct = ring_hybrid.encrypt_text("quantum-safe-secret", tenant="ALPHA", purpose="secret", hybrid_public_bundle=hyb_kp.public_bundle())
    assert ring_hybrid.decrypt_text(hyb_ct, tenant="ALPHA", purpose="secret", hybrid_private_bundle=hyb_kp.private_bundle()) == "quantum-safe-secret"


# ---------------------------------------------------------------------------
# 4. MFA TOTP Secret Protection at Rest (Backwards-Compatible + Fail-Closed)
# ---------------------------------------------------------------------------
def test_mfa_totp_secret_encrypted_at_rest_and_backwards_compatible(monkeypatch):
    from service import account_mfa

    account = '["u1","owner@example.com","EXAMPLE"]'
    seed = "JBSWY3DPEHPK3PXP"

    # Without master key: legacy plaintext passthrough works
    monkeypatch.delenv("V7_CRYPTO_MASTER_KEY", raising=False)
    monkeypatch.delenv("V7_CRYPTO_MASTER_KEYS_JSON", raising=False)
    assert account_mfa._protect_secret(account, seed) == seed
    assert account_mfa._unprotect_secret(account, seed) == seed

    # With master key: encrypted at rest, plaintext legacy still readable
    monkeypatch.setenv("V7_CRYPTO_MASTER_KEY", _b64(os.urandom(32)))
    protected = account_mfa._protect_secret(account, seed)
    assert ca.is_encrypted_envelope(protected)
    assert seed not in protected
    assert account_mfa._unprotect_secret(account, protected) == seed
    assert account_mfa._unprotect_secret(account, seed) == seed

    # Cross-account decryption fails closed
    other_account = '["u2","other@example.com","OTHER"]'
    with pytest.raises(ValueError, match="account_unavailable"):
        account_mfa._unprotect_secret(other_account, protected)


# ---------------------------------------------------------------------------
# 5. Hybrid Post-Quantum Encrypted & ML-DSA-65 Signed Backups
# ---------------------------------------------------------------------------
def _seed_backup_fixture(root):
    biz = root / "business" / "EXAMPLE"
    biz.mkdir(parents=True)
    (biz / "store_info.json").write_text('{"name":"Example Shop"}', encoding="utf-8")
    logs = root / "logs"
    logs.mkdir(parents=True)
    for name in ("analytics.db", "security.db"):
        con = sqlite3.connect(logs / name)
        con.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, val TEXT)")
        con.execute("INSERT INTO demo VALUES (1, 'ok')")
        con.commit()
        con.close()


def test_pqc_encrypted_and_mldsa65_signed_backup_and_restore(tmp_path, monkeypatch):
    monkeypatch.setenv("V7_STORAGE_BACKEND", "sqlite")
    monkeypatch.delenv("ADMIN_USERS_FILE", raising=False)
    monkeypatch.delenv("V7_CRYPTO_MASTER_KEY", raising=False)
    monkeypatch.delenv("V7_CRYPTO_MASTER_KEYS_JSON", raising=False)

    root = tmp_path / "app"
    _seed_backup_fixture(root)
    snap = tmp_path / "backup_pqc"

    kem_kp = ca.generate_hybrid_kem_keypair(kid="bkp-kem-1")
    dsa_kp = ca.generate_mldsa65_keypair(kid="bkp-dsa-1")

    platform_backup.create_backup(
        root,
        snap,
        encrypt=True,
        hybrid_public_key=kem_kp.public_bundle(),
        signing_key=dsa_kp.private_bundle(),
    )

    manifest = json.loads((snap / "manifest.json").read_text("utf-8"))
    assert manifest["format"] == 2
    assert manifest["encryption"] == ca.ALG_HYBRID_X25519_MLKEM768
    assert manifest["signature"]["alg"] == ca.ALG_MLDSA65

    # Stored business file on disk MUST be encrypted ciphertext, not plaintext
    raw_disk = (snap / "business" / "EXAMPLE" / "store_info.json").read_text("utf-8")
    assert raw_disk.startswith(ca.ENVELOPE_PREFIX)
    assert "Example Shop" not in raw_disk

    # Verified decryption succeeds with matching private + verifying keys
    verified = platform_backup.verify_backup(
        snap,
        hybrid_private_key=kem_kp.private_bundle(),
        verifying_key=dsa_kp.public_bundle(),
    )
    assert json.loads(verified["business/EXAMPLE/store_info.json"].decode("utf-8")) == {"name": "Example Shop"}

    # Tampering manifest breaks ML-DSA-65 signature check
    bad_manifest = dict(manifest)
    bad_manifest["created"] = "2099-01-01T00:00:00+00:00"
    (snap / "manifest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="signature verification failed"):
        platform_backup.verify_backup(
            snap,
            hybrid_private_key=kem_kp.private_bundle(),
            verifying_key=dsa_kp.public_bundle(),
        )
    # Restore valid manifest and test full restore
    (snap / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "business" / "EXAMPLE" / "store_info.json").write_text('{"name":"Corrupted"}', encoding="utf-8")
    platform_backup.restore_backup(
        root,
        snap,
        service_stopped=True,
        hybrid_private_key=kem_kp.private_bundle(),
        verifying_key=dsa_kp.public_bundle(),
    )
    assert json.loads((root / "business" / "EXAMPLE" / "store_info.json").read_text("utf-8")) == {"name": "Example Shop"}


# ---------------------------------------------------------------------------
# 6. Performance Sanity Check
# ---------------------------------------------------------------------------
def test_pqc_crypto_operations_performance_budget():
    ring = ca.KeyRing({"v1": os.urandom(32)}, active_kid="v1")
    kem_kp = ca.generate_hybrid_kem_keypair(kid="perf-kem")
    dsa_kp = ca.generate_mldsa65_keypair(kid="perf-dsa")

    t0 = time.perf_counter()
    for _ in range(100):
        ct = ring.encrypt_text("secret-value", tenant="EXAMPLE", purpose="perf")
        assert ring.decrypt_text(ct, tenant="EXAMPLE", purpose="perf") == "secret-value"
    aes_ms = (time.perf_counter() - t0) * 1000 / 100
    assert aes_ms < 5.0  # < 5ms per AES-256-GCM envelope roundtrip

    t1 = time.perf_counter()
    for _ in range(10):
        ct = ring.encrypt_text("pqc-payload", tenant="EXAMPLE", purpose="perf", hybrid_public_bundle=kem_kp.public_bundle())
        assert ring.decrypt_text(ct, tenant="EXAMPLE", purpose="perf", hybrid_private_bundle=kem_kp.private_bundle()) == "pqc-payload"
    hyb_ms = (time.perf_counter() - t1) * 1000 / 10
    assert hyb_ms < 50.0  # < 50ms per Hybrid X25519+ML-KEM-768 roundtrip

    t2 = time.perf_counter()
    for _ in range(10):
        sig = ca.sign_mldsa65(dsa_kp.private_bundle(), b"manifest-payload")
        assert ca.verify_mldsa65(dsa_kp.public_bundle(), b"manifest-payload", sig) is True
    dsa_ms = (time.perf_counter() - t2) * 1000 / 10
    assert dsa_ms < 50.0  # < 50ms per ML-DSA-65 sign+verify
