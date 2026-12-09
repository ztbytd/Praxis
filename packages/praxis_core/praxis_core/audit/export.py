import base64
import binascii
import hashlib
import hmac
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit.service import AuditService
from praxis_core.config import get_settings
from praxis_core.errors import ConfigurationError, DomainValidationError
from praxis_core.models import AuditEvent

AUDIT_EXPORT_FORMAT = "praxis.audit-export.v1"
AUDIT_SIGNATURE_ALGORITHM = "Ed25519"


def canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _utc_iso(value: datetime) -> str:
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat(timespec="microseconds")


class AuditExportSigner:
    def __init__(
        self,
        private_key: str | bytes | None = None,
        *,
        key_id: str | None = None,
    ) -> None:
        settings = get_settings()
        configured_key = settings.audit_signing_private_key
        material = (
            private_key
            if private_key is not None
            else configured_key.get_secret_value()
            if configured_key is not None
            else None
        )
        self.key_id = key_id or settings.audit_signing_key_id
        if not self.key_id.strip():
            raise ConfigurationError("Audit signing key ID cannot be empty")
        if material is None or not material:
            raise ConfigurationError(
                "PRAXIS_AUDIT_SIGNING_PRIVATE_KEY is required for signed audit exports"
            )
        try:
            encoded = material.encode("ascii") if isinstance(material, str) else material
            raw_key = base64.b64decode(encoded, validate=True)
            self._private_key = Ed25519PrivateKey.from_private_bytes(raw_key)
        except (UnicodeError, binascii.Error, ValueError) as exc:
            raise ConfigurationError(
                "PRAXIS_AUDIT_SIGNING_PRIVATE_KEY must be a base64-encoded 32-byte Ed25519 key"
            ) from exc
        public_key = self._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_key = base64.b64encode(public_key).decode("ascii")
        self.public_key_sha256 = hashlib.sha256(public_key).hexdigest()

    def sign(self, payload: dict[str, Any]) -> dict[str, Any]:
        serialized = canonical_json(payload)
        return {
            "payload": payload,
            "payload_sha256": hashlib.sha256(serialized).hexdigest(),
            "signature": {
                "algorithm": AUDIT_SIGNATURE_ALGORITHM,
                "key_id": self.key_id,
                "public_key": self.public_key,
                "public_key_sha256": self.public_key_sha256,
                "value": base64.b64encode(self._private_key.sign(serialized)).decode("ascii"),
            },
        }

    @staticmethod
    def verify(
        envelope: dict[str, Any],
        *,
        trusted_public_key: str | bytes | None = None,
    ) -> bool:
        try:
            payload = envelope["payload"]
            payload_sha256 = envelope["payload_sha256"]
            signature = envelope["signature"]
            if not isinstance(payload, dict) or not isinstance(signature, dict):
                return False
            if signature.get("algorithm") != AUDIT_SIGNATURE_ALGORITHM:
                return False
            if "signing_key_id" in payload and payload["signing_key_id"] != signature.get(
                "key_id"
            ):
                return False
            serialized = canonical_json(payload)
            if not isinstance(payload_sha256, str) or not hmac.compare_digest(
                hashlib.sha256(serialized).hexdigest(), payload_sha256
            ):
                return False
            public_material = (
                signature.get("public_key")
                if trusted_public_key is None
                else trusted_public_key
            )
            if not isinstance(public_material, (str, bytes)):
                return False
            encoded_public = (
                public_material.encode("ascii")
                if isinstance(public_material, str)
                else public_material
            )
            public_bytes = base64.b64decode(encoded_public, validate=True)
            embedded_public = signature.get("public_key")
            if not isinstance(embedded_public, str) or not hmac.compare_digest(
                public_bytes,
                base64.b64decode(embedded_public.encode("ascii"), validate=True),
            ):
                return False
            public_fingerprint = signature.get("public_key_sha256")
            if not isinstance(public_fingerprint, str) or not hmac.compare_digest(
                hashlib.sha256(public_bytes).hexdigest(), public_fingerprint
            ):
                return False
            if "signing_public_key_sha256" in payload and payload[
                "signing_public_key_sha256"
            ] != public_fingerprint:
                return False
            signature_value = signature.get("value")
            if not isinstance(signature_value, str):
                return False
            Ed25519PublicKey.from_public_bytes(public_bytes).verify(
                base64.b64decode(signature_value.encode("ascii"), validate=True),
                serialized,
            )
        except (
            InvalidSignature,
            KeyError,
            TypeError,
            UnicodeError,
            binascii.Error,
            ValueError,
        ):
            return False
        return True


class AuditExportService:
    def __init__(self, session: AsyncSession, signer: AuditExportSigner | None = None) -> None:
        self.session = session
        self.signer = signer or AuditExportSigner()

    async def export(
        self,
        *,
        workspace_id: UUID,
        occurred_from: datetime | None,
        occurred_to: datetime,
    ) -> dict[str, Any]:
        normalized_from = (
            None
            if occurred_from is None
            else occurred_from.replace(tzinfo=UTC)
            if occurred_from.tzinfo is None
            else occurred_from.astimezone(UTC)
        )
        normalized_to = (
            occurred_to.replace(tzinfo=UTC)
            if occurred_to.tzinfo is None
            else occurred_to.astimezone(UTC)
        )
        if normalized_from is not None and normalized_from > normalized_to:
            raise DomainValidationError("occurred_from cannot be later than occurred_to")

        maximum = get_settings().audit_export_max_events
        query = select(AuditEvent).where(
            AuditEvent.workspace_id == workspace_id,
            AuditEvent.occurred_at <= normalized_to,
        )
        if normalized_from is not None:
            query = query.where(AuditEvent.occurred_at >= normalized_from)
        rows = list(
            await self.session.scalars(
                query.order_by(AuditEvent.aggregate_id, AuditEvent.sequence).limit(maximum + 1)
            )
        )
        if len(rows) > maximum:
            raise DomainValidationError(
                "Audit export exceeds the configured event limit",
                details={
                    "maximum": maximum,
                    "hint": "Export a smaller occurred_from/occurred_to window",
                },
            )

        events = [self._serialize_event(event) for event in rows]
        chains = self._describe_chains(rows)
        payload: dict[str, Any] = {
            "format": AUDIT_EXPORT_FORMAT,
            "workspace_id": str(workspace_id),
            "signing_key_id": self.signer.key_id,
            "signing_public_key_sha256": self.signer.public_key_sha256,
            "generated_at": _utc_iso(datetime.now(UTC)),
            "window": {
                "occurred_from": (
                    None if normalized_from is None else _utc_iso(normalized_from)
                ),
                "occurred_to": _utc_iso(normalized_to),
            },
            "event_count": len(events),
            "all_segments_valid": all(chain["segment_valid"] for chain in chains),
            "chains": chains,
            "events": events,
        }
        return self.signer.sign(payload)

    @staticmethod
    def _serialize_event(event: AuditEvent) -> dict[str, Any]:
        return {
            "id": str(event.id),
            "workspace_id": str(event.workspace_id),
            "aggregate_id": str(event.aggregate_id),
            "sequence": event.sequence,
            "event_type": event.event_type,
            "actor_principal_id": (
                None if event.actor_principal_id is None else str(event.actor_principal_id)
            ),
            "payload": event.payload,
            "previous_hash": event.previous_hash,
            "event_hash": event.event_hash,
            "occurred_at": _utc_iso(event.occurred_at),
            "source": event.source,
        }

    @staticmethod
    def _describe_chains(events: list[AuditEvent]) -> list[dict[str, Any]]:
        grouped: dict[UUID, list[AuditEvent]] = defaultdict(list)
        for event in events:
            grouped[event.aggregate_id].append(event)

        descriptions: list[dict[str, Any]] = []
        for aggregate_id in sorted(grouped, key=str):
            chain = grouped[aggregate_id]
            previous: AuditEvent | None = None
            segment_valid = True
            for event in chain:
                expected = AuditService.calculate_hash(
                    aggregate_id=event.aggregate_id,
                    sequence=event.sequence,
                    event_type=event.event_type,
                    payload=event.payload,
                    occurred_at=event.occurred_at,
                    previous_hash=event.previous_hash,
                )
                if expected != event.event_hash:
                    segment_valid = False
                if previous is not None and (
                    event.sequence != previous.sequence + 1
                    or event.previous_hash != previous.event_hash
                ):
                    segment_valid = False
                previous = event

            first = chain[0]
            last = chain[-1]
            descriptions.append(
                {
                    "aggregate_id": str(aggregate_id),
                    "first_sequence": first.sequence,
                    "last_sequence": last.sequence,
                    "event_count": len(chain),
                    "start_previous_hash": first.previous_hash,
                    "head_hash": last.event_hash,
                    "complete_from_chain_start": (
                        first.sequence == 1 and first.previous_hash is None
                    ),
                    "segment_valid": segment_valid,
                }
            )
        return descriptions
