import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from praxis_core.config import get_settings
from praxis_core.errors import ConfigurationError, DomainValidationError


class PayloadCipher:
    def __init__(
        self,
        *,
        key_id: str | None = None,
        keys: dict[str, str | bytes] | None = None,
    ) -> None:
        settings = get_settings()
        self.active_key_id = key_id or settings.payload_encryption_key_id
        materials: dict[str, str | bytes] = {}

        if keys is None:
            materials.update(
                {
                    item_key_id: secret.get_secret_value()
                    for item_key_id, secret in settings.payload_encryption_keys.items()
                }
            )
        else:
            materials.update(keys)

        if not self.active_key_id.strip():
            raise ConfigurationError("Payload encryption key ID cannot be empty")
        if self.active_key_id not in materials:
            raise ConfigurationError(
                "The active payload encryption key ID is not present in the configured keyring"
            )

        self._fernets: dict[str, Fernet] = {}
        for item_key_id, material in materials.items():
            if not item_key_id.strip():
                raise ConfigurationError("Payload encryption key IDs cannot be empty")
            try:
                encoded = material.encode() if isinstance(material, str) else material
                self._fernets[item_key_id] = Fernet(encoded)
            except (TypeError, ValueError) as exc:
                raise ConfigurationError(
                    f"Payload encryption key {item_key_id!r} is not a valid Fernet key"
                ) from exc

    def encrypt(self, payload: dict[str, Any]) -> str:
        serialized = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return self._fernets[self.active_key_id].encrypt(serialized).decode("ascii")

    def decrypt(self, token: str, key_id: str) -> dict[str, Any]:
        if not key_id.strip():
            raise ConfigurationError("Encrypted payload key ID is required")
        fernet = self._fernets.get(key_id)
        if fernet is None:
            raise ConfigurationError(f"Payload encryption key {key_id!r} is unavailable")
        try:
            decoded = fernet.decrypt(token.encode("ascii"))
            payload = json.loads(decoded)
        except (InvalidToken, UnicodeError, json.JSONDecodeError) as exc:
            raise DomainValidationError("Encrypted tool arguments cannot be decrypted") from exc
        if not isinstance(payload, dict):
            raise DomainValidationError("Encrypted tool arguments are not an object")
        return payload
