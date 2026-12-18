"""システム設定スキーマ。"""

import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AlertTarget(StrEnum):
    check_in_time = "check_in_time"
    check_out_time = "check_out_time"
    daily_working_hours = "daily_working_hours"
    weekly_working_days = "weekly_working_days"
    weekly_working_hours = "weekly_working_hours"


class AlertOperator(StrEnum):
    LT = "<"
    LTE = "<="
    GT = ">"
    GTE = ">="


class AlertRule(BaseModel):
    id: str
    target: AlertTarget
    operator: AlertOperator
    threshold_value: str | float
    message: str


class SettingsResponse(BaseModel):
    """設定値レスポンス。"""

    punch_cooldown_seconds: int
    shift_checkin_early_minutes: int
    shift_ical_url: str | None
    shift_sync_time: str | None
    shift_sync_interval_minutes: int
    site_name: str
    site_subtitle: str
    punch_result_display_seconds: int
    monthly_report_time: str | None
    monthly_report_subject: str
    monthly_report_body: str
    login_token_expire_hours: int
    enable_google_signup: bool
    overtime_allowance_minutes: int
    attendance_alert_rules: list[AlertRule]
    working_report_default_content: str
    working_report_default_hourly_wage: int
    face_punch_enabled: bool
    face_match_threshold: float
    face_match_threshold_no_shift: float
    face_punch_countdown_seconds: int


class SettingsPatchRequest(BaseModel):
    """設定値更新リクエスト（部分更新）。"""

    punch_cooldown_seconds: int | None = Field(default=None, ge=0, le=3600)
    shift_checkin_early_minutes: int | None = Field(default=None, ge=0, le=120)
    shift_ical_url: str | None = None
    shift_sync_time: str | None = None
    shift_sync_interval_minutes: int | None = Field(default=None, ge=0, le=1440)
    site_name: str | None = Field(default=None, min_length=1, max_length=50)
    site_subtitle: str | None = Field(default=None, min_length=1, max_length=100)
    punch_result_display_seconds: int | None = Field(default=None, ge=1, le=300)
    monthly_report_time: str | None = None
    monthly_report_subject: str | None = Field(default=None, min_length=1, max_length=200)
    monthly_report_body: str | None = Field(default=None, min_length=1, max_length=4000)
    login_token_expire_hours: int | None = Field(default=None, ge=1, le=8760)
    enable_google_signup: bool | None = None
    overtime_allowance_minutes: int | None = Field(default=None, ge=0, le=120)
    attendance_alert_rules: list[AlertRule] | None = None
    working_report_default_content: str | None = Field(default=None, min_length=1, max_length=200)
    working_report_default_hourly_wage: int | None = Field(default=None, ge=0, le=100000)
    face_punch_enabled: bool | None = None
    face_match_threshold: float | None = Field(default=None, ge=0.2, le=0.8)
    face_match_threshold_no_shift: float | None = Field(default=None, ge=0.2, le=0.8)
    face_punch_countdown_seconds: int | None = Field(default=None, ge=0, le=30)

    @field_validator("shift_sync_time", mode="before")
    @classmethod
    def validate_shift_sync_time(cls, v: object) -> object:
        """HH:MM 形式（24 時間）または null のみ許可する。"""
        if v is None or v == "":
            return v
        if not isinstance(v, str) or not _TIME_RE.match(v):
            raise ValueError("shift_sync_time は HH:MM 形式（例: 03:00）で指定してください")
        return v

    @field_validator("monthly_report_time", mode="before")
    @classmethod
    def validate_monthly_report_time(cls, v: object) -> object:
        """HH:MM 形式（24 時間）または null のみ許可する。"""
        if v is None or v == "":
            return v
        if not isinstance(v, str) or not _TIME_RE.match(v):
            raise ValueError("monthly_report_time は HH:MM 形式（例: 20:00）で指定してください")
        return v

    @model_validator(mode="after")
    def at_least_one_field(self) -> "SettingsPatchRequest":
        """少なくとも 1 フィールドが設定されていることを検証する。"""
        if (
            self.punch_cooldown_seconds is None
            and self.shift_checkin_early_minutes is None
            and self.shift_ical_url is None
            and self.shift_sync_time is None
            and self.shift_sync_interval_minutes is None
            and self.site_name is None
            and self.site_subtitle is None
            and self.punch_result_display_seconds is None
            and self.monthly_report_time is None
            and self.monthly_report_subject is None
            and self.monthly_report_body is None
            and self.login_token_expire_hours is None
            and self.enable_google_signup is None
            and self.overtime_allowance_minutes is None
            and self.attendance_alert_rules is None
            and self.working_report_default_content is None
            and self.working_report_default_hourly_wage is None
            and self.face_punch_enabled is None
            and self.face_match_threshold is None
            and self.face_match_threshold_no_shift is None
            and self.face_punch_countdown_seconds is None
            and "shift_sync_time" not in self.model_fields_set
            and "monthly_report_time" not in self.model_fields_set
        ):
            raise ValueError("少なくとも 1 つのフィールドを指定してください")
        return self


class SettingsExportFile(BaseModel):
    """設定エクスポートファイル形式。"""

    version: str
    exported_at: str  # ISO 8601
    exported_by: str  # メールアドレス
    settings: SettingsResponse


class SettingsImportChange(BaseModel):
    """設定インポート時の変更差分。"""

    key: str
    before: int | str | None
    after: int | str | None


class SettingsImportRequest(BaseModel):
    """設定インポートリクエスト。"""

    version: str
    settings: dict[str, Any]

    # exported_at / exported_by は任意（エクスポートファイルの互換性）
    exported_at: str | None = None
    exported_by: str | None = None


class SettingsImportResult(BaseModel):
    """設定インポート結果。"""

    dry_run: bool
    changes: list[SettingsImportChange]
    ignored_keys: list[str]
    warnings: list[str]
    applied: SettingsResponse | None = None


class PublicSettingsResponse(BaseModel):
    """認証不要の公開用設定レスポンス。"""

    site_name: str
    site_subtitle: str
    punch_result_display_seconds: int
    enable_google_signup: bool
