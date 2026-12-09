import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import AuthenticatedUser, get_session, require_admin_key, require_user
from praxis_core.config import get_settings
from praxis_core.domain import AccountStatus
from praxis_core.errors import ConfigurationError, ForbiddenError, NotFoundError
from praxis_core.schemas.auth import (
    AccountLoginRequest,
    AccountRead,
    AccountRegisterRequest,
    AccountStatusUpdate,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    MessageResponse,
    RegistrationCodeRequest,
    ResetPasswordRequest,
    UserSessionResponse,
)
from praxis_core.security import issue_user_session_token
from praxis_core.services.accounts import AccountService

router = APIRouter(prefix="/v1", tags=["accounts"])
logger = logging.getLogger(__name__)
Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]


@router.post(
    "/auth/register",
    response_model=UserSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(data: AccountRegisterRequest, session: Session) -> UserSessionResponse:
    account = await AccountService(session).register(data)
    issued = issue_user_session_token(account.id, account.session_version)
    return UserSessionResponse(
        access_token=issued.token,
        expires_at=issued.expires_at,
        account=AccountRead.model_validate(account),
    )


@router.post("/auth/login", response_model=UserSessionResponse)
async def login(data: AccountLoginRequest, session: Session) -> UserSessionResponse:
    account = await AccountService(session).authenticate(data.identifier, data.password)
    issued = issue_user_session_token(account.id, account.session_version)
    return UserSessionResponse(
        access_token=issued.token,
        expires_at=issued.expires_at,
        account=AccountRead.model_validate(account),
    )


@router.get("/auth/me", response_model=AccountRead)
async def me(current: CurrentUser, session: Session) -> AccountRead:
    account = await AccountService(session).get_active(current.account_id)
    return AccountRead.model_validate(account)


@router.post("/auth/forgot-password", response_model=MessageResponse)
async def forgot_password(data: ForgotPasswordRequest, session: Session) -> MessageResponse:
    service = AccountService(session)
    account = await service.find_by_email(data.email)
    if account is None:
        raise NotFoundError("该邮箱未注册，请先注册账号")
    if account.status is not AccountStatus.ACTIVE:
        raise ForbiddenError("该账号已停用，无法重置密码")
    await _check_mail_service()
    reset = await service.create_password_reset(data.email)
    if reset is None:
        raise ForbiddenError("该账号已停用，无法重置密码")
    account, raw_token = reset
    try:
        await _send_reset_email(account.email, account.display_name, raw_token)
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning("Password reset email delivery failed: %s", type(exc).__name__)
        raise ConfigurationError("邮件发送失败，请稍后重试或联系管理员") from None
    return MessageResponse(message="重置链接已发送，请查收邮箱；未收到时请检查垃圾邮件或稍后重试。")


@router.post("/auth/register-code", response_model=MessageResponse)
async def register_code(data: RegistrationCodeRequest, session: Session) -> MessageResponse:
    await _check_mail_service()
    service = AccountService(session)
    issued = await service.create_registration_code(data.email)
    if issued is not None:
        code, challenge_id = issued
        try:
            await _send_registration_code(data.email, code)
        except (OSError, smtplib.SMTPException) as exc:
            await service.cancel_registration_code(challenge_id)
            logger.warning("Registration email delivery failed: %s", type(exc).__name__)
            raise ConfigurationError("邮件发送失败，请稍后重试或联系管理员") from None
    return MessageResponse(message="请求已受理。若邮箱可用于注册，请查收验证码；有效期 10 分钟。")


@router.post("/auth/reset-password", response_model=MessageResponse)
async def reset_password(data: ResetPasswordRequest, session: Session) -> MessageResponse:
    await AccountService(session).reset_password(data.token, data.new_password)
    return MessageResponse(message="密码已重置，请重新登录。")


@router.post("/auth/change-password", response_model=MessageResponse)
async def change_password(
    data: ChangePasswordRequest,
    current: CurrentUser,
    session: Session,
) -> MessageResponse:
    await AccountService(session).change_password(
        current.account_id, data.current_password, data.new_password
    )
    return MessageResponse(message="密码已修改，请重新登录。")


@router.get("/accounts", response_model=list[AccountRead])
async def list_accounts(
    current: CurrentUser,
    session: Session,
    query: Annotated[str | None, Query(max_length=160)] = None,
) -> list[AccountRead]:
    del current
    accounts = await AccountService(session).list_active(query)
    return [AccountRead.model_validate(account) for account in accounts]


@router.patch(
    "/admin/accounts/{account_id}",
    response_model=AccountRead,
    dependencies=[Depends(require_admin_key)],
)
async def update_account_status(
    account_id: UUID,
    data: AccountStatusUpdate,
    session: Session,
) -> AccountRead:
    account = await AccountService(session).update_status(account_id, data.status)
    return AccountRead.model_validate(account)


async def _send_reset_email(email: str, display_name: str, raw_token: str) -> None:
    settings = get_settings()
    reset_url = f"{settings.web_base_url.rstrip('/')}/?reset_token={raw_token}"
    message = EmailMessage()
    message["Subject"] = "重置 Praxis 密码"
    message["From"] = settings.smtp_from_email
    message["To"] = email
    message.set_content(
        f"{display_name}，您好：\n\n"
        f"请在有效期内打开以下链接重置密码：\n{reset_url}\n\n"
        "如果不是您发起的请求，请忽略本邮件。"
    )
    await asyncio.to_thread(_deliver_email, message)


async def _send_registration_code(email: str, code: str) -> None:
    message = EmailMessage()
    message["Subject"] = "Praxis 注册邮箱验证码"
    message["From"] = get_settings().smtp_from_email
    message["To"] = email
    message.set_content(
        f"您的 Praxis 注册验证码是：{code}\n\n有效期 10 分钟。若非本人操作，请忽略本邮件。"
    )
    await asyncio.to_thread(_deliver_email, message)


async def _check_mail_service() -> None:
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from_email:
        raise ConfigurationError("邮件服务尚未配置，请联系管理员")
    try:
        await asyncio.to_thread(_probe_mail)
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning("SMTP service unavailable: %s", type(exc).__name__)
        raise ConfigurationError("邮件服务暂不可用，请稍后重试或联系管理员") from None


def _probe_mail() -> None:
    with _open_authenticated_smtp() as client:
        code, _ = client.noop()
        if code != 250:
            raise smtplib.SMTPException("SMTP health probe failed")


def _deliver_email(message: EmailMessage) -> None:
    with _open_authenticated_smtp() as client:
        client.send_message(message)


def _open_authenticated_smtp() -> smtplib.SMTP:
    settings = get_settings()
    if not settings.smtp_host:
        raise ConfigurationError("邮件服务尚未配置")
    client: smtplib.SMTP | None = None
    try:
        if settings.smtp_port == 465:
            client = smtplib.SMTP_SSL(
                settings.smtp_host,
                settings.smtp_port,
                timeout=10,
                context=ssl.create_default_context(),
            )
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
            if settings.smtp_use_tls:
                client.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            password = settings.smtp_password.get_secret_value() if settings.smtp_password else ""
            client.login(settings.smtp_username, password)
        return client
    except Exception:
        if client is not None:
            client.close()
        raise
