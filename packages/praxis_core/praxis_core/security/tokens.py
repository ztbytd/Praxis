from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from jwt import InvalidTokenError

from praxis_core.config import get_settings
from praxis_core.errors import ConfigurationError, UnauthorizedError


@dataclass(frozen=True)
class TokenIdentity:
    principal_id: UUID
    workspace_id: UUID
    roles: frozenset[str]


@dataclass(frozen=True)
class UserSessionIdentity:
    account_id: UUID
    session_version: int


@dataclass(frozen=True)
class IssuedAccessToken:
    token: str
    expires_at: datetime
    jti: UUID


def issue_access_token(
    principal_id: UUID,
    workspace_id: UUID,
    roles: list[str],
    *,
    expires_in_seconds: int | None = None,
) -> IssuedAccessToken:
    settings = get_settings()
    secret = settings.auth_jwt_secret
    if secret is None or not secret.get_secret_value():
        raise ConfigurationError("PRAXIS_AUTH_JWT_SECRET is required to issue access tokens")

    now = datetime.now(UTC)
    ttl = expires_in_seconds or settings.auth_access_token_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)
    jti = uuid4()
    token = jwt.encode(
        {
            "sub": str(principal_id),
            "typ": "agent",
            "workspace_id": str(workspace_id),
            "roles": sorted(set(roles)),
            "iss": settings.auth_jwt_issuer,
            "aud": settings.auth_jwt_audience,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": str(jti),
        },
        secret.get_secret_value(),
        algorithm="HS256",
    )
    return IssuedAccessToken(token=token, expires_at=expires_at, jti=jti)


def decode_access_token(token: str) -> TokenIdentity:
    settings = get_settings()
    secret = settings.auth_jwt_secret
    if secret is None or not secret.get_secret_value():
        raise ConfigurationError("PRAXIS_AUTH_JWT_SECRET is required for execution APIs")

    try:
        payload = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=["HS256"],
            audience=settings.auth_jwt_audience,
            issuer=settings.auth_jwt_issuer,
            options={"require": ["sub", "workspace_id", "iss", "aud", "iat", "exp", "jti"]},
        )
        if payload.get("typ") not in (None, "agent"):
            raise ValueError("token is not an agent access token")
        principal_id = UUID(str(payload["sub"]))
        workspace_id = UUID(str(payload["workspace_id"]))
        raw_roles = payload.get("roles", [])
        if not isinstance(raw_roles, list) or not all(isinstance(role, str) for role in raw_roles):
            raise ValueError("roles must be a list of strings")
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise UnauthorizedError("A valid, unexpired Praxis access token is required") from exc

    return TokenIdentity(
        principal_id=principal_id,
        workspace_id=workspace_id,
        roles=frozenset(raw_roles),
    )


def issue_user_session_token(
    account_id: UUID,
    session_version: int,
    *,
    expires_in_seconds: int | None = None,
) -> IssuedAccessToken:
    settings = get_settings()
    secret = settings.auth_jwt_secret
    if secret is None or not secret.get_secret_value():
        raise ConfigurationError("PRAXIS_AUTH_JWT_SECRET is required to issue user sessions")

    now = datetime.now(UTC)
    ttl = expires_in_seconds or settings.auth_user_session_ttl_seconds
    expires_at = now + timedelta(seconds=ttl)
    jti = uuid4()
    token = jwt.encode(
        {
            "sub": str(account_id),
            "typ": "user",
            "session_version": session_version,
            "iss": settings.auth_jwt_issuer,
            "aud": settings.auth_jwt_audience,
            "iat": int(now.timestamp()),
            "exp": int(expires_at.timestamp()),
            "jti": str(jti),
        },
        secret.get_secret_value(),
        algorithm="HS256",
    )
    return IssuedAccessToken(token=token, expires_at=expires_at, jti=jti)


def decode_user_session_token(token: str) -> UserSessionIdentity:
    settings = get_settings()
    secret = settings.auth_jwt_secret
    if secret is None or not secret.get_secret_value():
        raise ConfigurationError("PRAXIS_AUTH_JWT_SECRET is required for user sessions")
    try:
        payload = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=["HS256"],
            audience=settings.auth_jwt_audience,
            issuer=settings.auth_jwt_issuer,
            options={
                "require": [
                    "sub",
                    "typ",
                    "session_version",
                    "iss",
                    "aud",
                    "iat",
                    "exp",
                    "jti",
                ]
            },
        )
        if payload["typ"] != "user":
            raise ValueError("token is not a user session")
        account_id = UUID(str(payload["sub"]))
        session_version = int(payload["session_version"])
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise UnauthorizedError("A valid, unexpired Praxis user session is required") from exc
    return UserSessionIdentity(account_id=account_id, session_version=session_version)
