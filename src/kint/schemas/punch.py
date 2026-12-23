"""打刻リクエスト・レスポンススキーマ。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, model_validator

FacePunchKind = Literal["check_in", "check_out", "check_out_update", "ignored"]


class PunchRequest(BaseModel):
    """打刻リクエスト。

    card_idm、face_match_token、user_selection_token+reason、または user_id+reason が必須。
    """

    device_id: str
    occurred_at: datetime
    confirm: bool = False
    card_idm: str | None = None
    user_id: str | None = None
    user_selection_token: str | None = None
    reason: str | None = None
    overtime_reason: str | None = None
    confirm_no_overtime: bool = False
    face_match_token: str | None = None
    face_force_check_in: bool = False

    @model_validator(mode="after")
    def validate_punch_method(self) -> "PunchRequest":
        """card_idm / face_match_token / user_selection_token+reason / user_id+reason を検証。"""
        if self.card_idm is not None:
            return self
        if self.face_match_token is not None:
            return self
        if self.user_selection_token is not None:
            if not self.reason or not self.reason.strip():
                raise ValueError("user_selection_token 打刻時は reason が必須です")
            return self
        if self.user_id is not None:
            if not self.reason or not self.reason.strip():
                raise ValueError("user_id 打刻時は reason が必須です")
            return self
        raise ValueError(
            "card_idm、face_match_token、user_selection_token、または "
            "user_id のいずれかを指定してください"
        )


class PunchResponse(BaseModel):
    """打刻レスポンス。"""

    status: Literal["completed", "requires_confirmation", "requires_overtime_reason"] = "completed"
    attendance_id: str | None = None
    user_id: str
    user_name: str
    action: Literal["check_in", "check_out", "cancelled"] | None = None
    occurred_at: datetime
    method: Literal["card_idm", "user_id", "face"]
    message: str
    calculated_time: datetime | None = None
    current_working_hours: float | None = None
    daily_working_hours_total: float | None = None
    has_unread_notifications: bool = False


class PunchUserCandidate(BaseModel):
    """カード忘れ打刻用のユーザー候補（氏名と短命の選択トークンのみ返す）。"""

    selection_token: str
    full_name: str


class PunchUserCandidateListResponse(BaseModel):
    """カード忘れ打刻用の公開ユーザー候補一覧。"""

    users: list[PunchUserCandidate]
