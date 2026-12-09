import base64
from copy import deepcopy

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from praxis_core.audit import AuditExportSigner
from praxis_core.errors import ConfigurationError


def _private_key_material() -> str:
    private_key = Ed25519PrivateKey.generate()
    raw_key = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(raw_key).decode("ascii")


def test_audit_export_signature_round_trip_and_tamper_detection() -> None:
    signer = AuditExportSigner(_private_key_material(), key_id="audit-test-v1")
    envelope = signer.sign({"format": "praxis.audit-export.v1", "event_count": 1})

    public_key = envelope["signature"]["public_key"]
    assert isinstance(public_key, str)
    assert AuditExportSigner.verify(envelope, trusted_public_key=public_key)

    tampered = deepcopy(envelope)
    tampered["payload"]["event_count"] = 2
    assert not AuditExportSigner.verify(tampered, trusted_public_key=public_key)

    replaced_embedded_key = deepcopy(envelope)
    replacement = AuditExportSigner(_private_key_material(), key_id="replacement")
    replaced_embedded_key["signature"]["public_key"] = replacement.public_key
    assert not AuditExportSigner.verify(
        replaced_embedded_key,
        trusted_public_key=public_key,
    )

    other_signer = AuditExportSigner(_private_key_material(), key_id="audit-test-v2")
    other_public_key = other_signer.sign({})["signature"]["public_key"]
    assert isinstance(other_public_key, str)
    assert not AuditExportSigner.verify(envelope, trusted_public_key=other_public_key)


def test_audit_export_signer_rejects_missing_or_invalid_key() -> None:
    with pytest.raises(ConfigurationError, match="base64-encoded 32-byte"):
        AuditExportSigner("not-a-key", key_id="audit-test-v1")
