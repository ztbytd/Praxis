import pytest
from cryptography.fernet import Fernet

from praxis_core.errors import ConfigurationError, DomainValidationError
from praxis_core.security import PayloadCipher


def test_payload_cipher_round_trip() -> None:
    cipher = PayloadCipher(key_id="approval-v1", keys={"approval-v1": Fernet.generate_key()})
    payload = {"city": "Shenzhen", "token": "secret"}

    encrypted = cipher.encrypt(payload)

    assert "secret" not in encrypted
    assert cipher.decrypt(encrypted, "approval-v1") == payload


def test_payload_cipher_rejects_invalid_key_and_token() -> None:
    with pytest.raises(ConfigurationError):
        PayloadCipher(key_id="approval-v1", keys={"approval-v1": "not-a-fernet-key"})

    cipher = PayloadCipher(key_id="approval-v1", keys={"approval-v1": Fernet.generate_key()})
    with pytest.raises(DomainValidationError):
        cipher.decrypt("not-a-valid-token", "approval-v1")


def test_payload_cipher_requires_recorded_key_id() -> None:
    cipher = PayloadCipher(key_id="approval-v1", keys={"approval-v1": Fernet.generate_key()})

    with pytest.raises(ConfigurationError, match="key ID is required"):
        cipher.decrypt("unused", "")


def test_payload_cipher_keyring_decrypts_historical_payload_after_rotation() -> None:
    old_key = Fernet.generate_key()
    new_key = Fernet.generate_key()
    old_cipher = PayloadCipher(key_id="approval-v1", keys={"approval-v1": old_key})
    encrypted_before_rotation = old_cipher.encrypt({"token": "historical"})

    rotated = PayloadCipher(
        key_id="approval-v2",
        keys={"approval-v1": old_key, "approval-v2": new_key},
    )

    assert rotated.active_key_id == "approval-v2"
    assert rotated.decrypt(encrypted_before_rotation, "approval-v1") == {
        "token": "historical"
    }
    assert rotated.decrypt(rotated.encrypt({"token": "current"}), "approval-v2") == {
        "token": "current"
    }


def test_payload_cipher_rejects_unavailable_historical_key() -> None:
    cipher = PayloadCipher(key_id="approval-v2", keys={"approval-v2": Fernet.generate_key()})

    with pytest.raises(ConfigurationError, match="approval-v1"):
        cipher.decrypt("unused", "approval-v1")

def test_payload_cipher_requires_active_key_in_nonempty_keyring() -> None:
    with pytest.raises(ConfigurationError, match="active payload encryption key ID"):
        PayloadCipher(
            key_id="approval-v2",
            keys={"approval-v1": Fernet.generate_key()},
        )
