"""FastAPI 依存関数。DB セッションおよび認証ユーザー取得に使用する。"""

from fastapi import Depends, Header
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kint.config import settings
from kint.db import get_db
from kint.exceptions import KintUnauthorizedError
from kint.models.user import User

_ALGORITHM = "HS256"


async def get_current_user(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db),
) -> User:
    """Bearer トークンからログインユーザーを返す。未認証なら KintUnauthorizedError。"""
    if authorization is None or not authorization.startswith("Bearer "):
        raise KintUnauthorizedError(code="UNAUTHORIZED", message="認証が必要です")

    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[_ALGORITHM])
        user_id: str | None = payload.get("sub")
        token_version: int | None = payload.get("tv")
        if user_id is None:
            raise KintUnauthorizedError(code="INVALID_TOKEN", message="トークンが無効です")
    except JWTError:
        raise KintUnauthorizedError(code="INVALID_TOKEN", message="トークンが無効です")

    result = await session.execute(select(User).where(User.id == user_id, User.is_active == 1))
    user = result.scalar_one_or_none()
    if user is None:
        raise KintUnauthorizedError(code="USER_NOT_FOUND", message="ユーザーが見つかりません")

    # token_version が一致しない場合はトークンを無効とする（パスワード/メール変更後）
    if token_version is not None and user.token_version != token_version:
        raise KintUnauthorizedError(
            code="TOKEN_INVALIDATED",
            message="トークンが無効化されています。再ログインしてください",
        )

    return user


def require_punch_device(
    x_punch_device_token: str | None = Header(default=None, alias="X-Punch-Device-Token"),
) -> str | None:
    """打刻端末トークンを検証し、端末名を返す。未指定・無効なら KintUnauthorizedError。"""
    from kint.services.punch_device import PunchDeviceService

    if not x_punch_device_token:
        raise KintUnauthorizedError(
            code="DEVICE_TOKEN_REQUIRED",
            message="打刻端末トークンが必要です",
        )
    result = PunchDeviceService.verify_device_token(x_punch_device_token)
    if not result.valid:
        raise KintUnauthorizedError(
            code="DEVICE_TOKEN_INVALID",
            message="打刻端末トークンが無効です",
        )
    return result.name
