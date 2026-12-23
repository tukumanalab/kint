"""打刻端末サービスクラス。端末登録（デバイストークン生成）と検証を行う。"""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

from jose import JWTError, jwt

from kint.config import settings
from kint.exceptions import KintUnauthorizedError
from kint.schemas.punch_device import PunchDeviceTokenResponse, PunchDeviceVerifyResponse

_ALGORITHM = "HS256"
_PUNCH_USER_SELECTION_TOKEN_TYPE = "punch_user_selection"
_PUNCH_USER_SELECTION_EXPIRE_MINUTES = 10


class PunchDeviceService:
    """データベースを使わずにJWTトークンを用いた打刻端末の管理を提供するサービス。"""

    @staticmethod
    def create_device_token(name: str) -> PunchDeviceTokenResponse:
        """指定された端末名のデバイストークン(JWT)を生成して返す。"""
        payload = {
            "sub": "punch_device",
            "name": name,
            "type": "device_punch",
        }
        # 期限切れにならない長期トークンとして発行（expを含めない）
        token = jwt.encode(payload, settings.secret_key, algorithm=_ALGORITHM)
        return PunchDeviceTokenResponse(device_token=token, name=name)

    @staticmethod
    def verify_device_token(token: str) -> PunchDeviceVerifyResponse:
        """デバイストークンが有効か検証する。"""
        try:
            payload = jwt.decode(token, settings.secret_key, algorithms=[_ALGORITHM])
            if payload.get("sub") == "punch_device" and payload.get("type") == "device_punch":
                return PunchDeviceVerifyResponse(valid=True, name=payload.get("name"))
        except JWTError:
            pass
        return PunchDeviceVerifyResponse(valid=False, name=None)

    @staticmethod
    def opaque_user_ref(user_id: str) -> str:
        """user_id（メールアドレス等）から HMAC-SHA256 の不透明参照値を生成する。"""
        return hmac.new(
            settings.secret_key.encode(),
            f"punch-user-ref:{user_id}".encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def create_punch_user_selection_token(user_id: str) -> str:
        """カード忘れ打刻の候補選択用の短命トークン (JWT) を発行する。

        トークン内には生の user_id / メールアドレスを含めず、不透明参照値のみ埋め込む。
        """
        payload = {
            "ref": PunchDeviceService.opaque_user_ref(user_id),
            "type": _PUNCH_USER_SELECTION_TOKEN_TYPE,
            "exp": datetime.now(tz=UTC) + timedelta(minutes=_PUNCH_USER_SELECTION_EXPIRE_MINUTES),
        }
        return jwt.encode(payload, settings.secret_key, algorithm=_ALGORITHM)

    @staticmethod
    def verify_punch_user_selection_token(token: str) -> str:
        """カード忘れ打刻の候補選択トークンを検証し、不透明参照値を返す。"""
        try:
            payload = jwt.decode(token, settings.secret_key, algorithms=[_ALGORITHM])
            ref = payload.get("ref")
            if payload.get("type") == _PUNCH_USER_SELECTION_TOKEN_TYPE and isinstance(ref, str):
                return ref
        except JWTError:
            pass
        raise KintUnauthorizedError(
            code="INVALID_PUNCH_USER_TOKEN",
            message="選択されたユーザー情報が無効または期限切れです。もう一度検索してください",
        )
