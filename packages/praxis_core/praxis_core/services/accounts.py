import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.config import get_settings
from praxis_core.domain import AccountStatus
from praxis_core.errors import (
    ConfigurationError,
    ConflictError,
    DomainValidationError,
    UnauthorizedError,
)
from praxis_core.models import PasswordResetToken, RegistrationCode, UserAccount
from praxis_core.schemas.auth import AccountRegisterRequest
from praxis_core.security import hash_password, verify_password


class AccountService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def register(self, data: AccountRegisterRequest) -> UserAccount:
        settings = get_settings()
        challenge: RegistrationCode | None = None
        normalized_email = data.email.strip().lower()
        if settings.auth_email_verification_required:
            if data.verification_code is None:
                raise DomainValidationError("请先获取并填写邮箱验证码")
            challenge = await self.session.scalar(
                select(RegistrationCode)
                .where(
                    RegistrationCode.email == normalized_email,
                    RegistrationCode.used_at.is_(None),
                )
                .order_by(RegistrationCode.created_at.desc())
                .limit(1)
            )
            now = datetime.now(UTC)
            if (
                challenge is None
                or self._as_utc(challenge.expires_at) <= now
                or challenge.attempts_remaining <= 0
            ):
                raise UnauthorizedError("邮箱验证码无效或已过期")
            if not hmac.compare_digest(
                challenge.code_hash,
                self._registration_code_hash(normalized_email, data.verification_code),
            ):
                challenge.attempts_remaining -= 1
                await self.session.commit()
                raise UnauthorizedError("邮箱验证码无效或已过期")
            challenge.used_at = now
        account = UserAccount(
            username=data.username.strip().lower(),
            display_name=data.display_name.strip(),
            email=normalized_email,
            password_hash=hash_password(data.password),
            status=AccountStatus.ACTIVE,
            session_version=1,
            email_verified=settings.auth_email_verification_required,
        )
        self.session.add(account)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("用户名或邮箱已被注册") from exc
        await self.session.refresh(account)
        return account

    async def create_registration_code(self, email: str) -> tuple[str, UUID] | None:
        normalized = email.strip().lower()
        existing = await self.session.scalar(
            select(UserAccount.id).where(UserAccount.email == normalized)
        )
        if existing is not None:
            return None
        now = datetime.now(UTC)
        latest = await self.session.scalar(
            select(RegistrationCode)
            .where(RegistrationCode.email == normalized)
            .order_by(RegistrationCode.created_at.desc())
            .limit(1)
        )
        if latest is not None and (now - self._as_utc(latest.created_at)).total_seconds() < 60:
            return None
        if latest is not None and latest.used_at is None:
            latest.used_at = now
        code = f"{secrets.randbelow(1_000_000):06d}"
        challenge = RegistrationCode(
            email=normalized,
            code_hash=self._registration_code_hash(normalized, code),
            expires_at=now + timedelta(minutes=10),
            attempts_remaining=5,
        )
        self.session.add(challenge)
        await self.session.commit()
        return code, challenge.id

    async def cancel_registration_code(self, challenge_id: UUID) -> None:
        challenge = await self.session.get(RegistrationCode, challenge_id)
        if challenge is not None and challenge.used_at is None:
            challenge.used_at = datetime.now(UTC)
            await self.session.commit()

    async def authenticate(self, identifier: str, password: str) -> UserAccount:
        normalized = identifier.strip().lower()
        account = await self.session.scalar(
            select(UserAccount).where(
                or_(UserAccount.username == normalized, UserAccount.email == normalized)
            )
        )
        if (
            account is None
            or account.status is not AccountStatus.ACTIVE
            or not verify_password(password, account.password_hash)
        ):
            raise UnauthorizedError("用户名、邮箱或密码不正确")
        return account

    async def get_active(self, account_id: UUID) -> UserAccount:
        account = await self.session.scalar(
            select(UserAccount).where(
                UserAccount.id == account_id,
                UserAccount.status == AccountStatus.ACTIVE,
            )
        )
        if account is None:
            raise UnauthorizedError("该账号已停用或不可用")
        return account

    async def list_active(self, query: str | None = None) -> list[UserAccount]:
        statement = select(UserAccount).where(UserAccount.status == AccountStatus.ACTIVE)
        if query:
            pattern = f"%{query.strip()}%"
            statement = statement.where(
                or_(
                    UserAccount.username.ilike(pattern),
                    UserAccount.email.ilike(pattern),
                    UserAccount.display_name.ilike(pattern),
                )
            )
        return list(await self.session.scalars(statement.order_by(UserAccount.display_name)))

    async def create_password_reset(self, email: str) -> tuple[UserAccount, str] | None:
        account = await self.find_by_email(email)
        if account is None or account.status is not AccountStatus.ACTIVE:
            return None
        raw_token = secrets.token_urlsafe(48)
        token = PasswordResetToken(
            account_id=account.id,
            token_hash=self._token_hash(raw_token),
            expires_at=datetime.now(UTC)
            + timedelta(seconds=get_settings().password_reset_ttl_seconds),
        )
        self.session.add(token)
        await self.session.commit()
        return account, raw_token

    async def find_by_email(self, email: str) -> UserAccount | None:
        account: UserAccount | None = await self.session.scalar(
            select(UserAccount).where(UserAccount.email == email.strip().lower())
        )
        return account

    async def reset_password(self, raw_token: str, new_password: str) -> UserAccount:
        token = await self.session.scalar(
            select(PasswordResetToken).where(
                PasswordResetToken.token_hash == self._token_hash(raw_token),
                PasswordResetToken.used_at.is_(None),
            )
        )
        now = datetime.now(UTC)
        if token is None or self._as_utc(token.expires_at) <= now:
            raise UnauthorizedError("密码重置链接无效或已过期")
        account = await self.get_active(token.account_id)
        account.password_hash = hash_password(new_password)
        account.session_version += 1
        account.email_verified = True
        token.used_at = now
        await self.session.commit()
        await self.session.refresh(account)
        return account

    async def change_password(
        self, account_id: UUID, current_password: str, new_password: str
    ) -> UserAccount:
        account = await self.get_active(account_id)
        if not verify_password(current_password, account.password_hash):
            raise UnauthorizedError("当前密码不正确")
        account.password_hash = hash_password(new_password)
        account.session_version += 1
        await self.session.commit()
        await self.session.refresh(account)
        return account

    async def update_status(self, account_id: UUID, status: AccountStatus) -> UserAccount:
        account = await self.session.get(UserAccount, account_id)
        if account is None:
            raise UnauthorizedError("用户账号不可用")
        if account.status is not status:
            account.status = status
            account.session_version += 1
            await self.session.commit()
            await self.session.refresh(account)
        return account

    @staticmethod
    def _token_hash(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @staticmethod
    def _registration_code_hash(email: str, code: str) -> str:
        secret = get_settings().auth_jwt_secret
        if secret is None:
            raise ConfigurationError("未配置邮箱验证码签名密钥")
        return hmac.new(
            secret.get_secret_value().encode("utf-8"),
            f"registration:{email}:{code}".encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
