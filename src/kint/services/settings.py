"""システム設定サービス。DB オーバーライドパターンで設定値を管理する。"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kint.config import settings as env_settings
from kint.models.system_setting import SystemSetting
from kint.schemas.settings import (
    AlertRule,
    SettingsExportFile,
    SettingsImportChange,
    SettingsImportRequest,
    SettingsImportResult,
    SettingsPatchRequest,
    SettingsResponse,
)

ALLOWED_SETTING_KEYS = {
    "punch_cooldown_seconds",
    "shift_checkin_early_minutes",
    "shift_ical_url",
    "shift_sync_time",
    "shift_sync_interval_minutes",
    "site_name",
    "site_subtitle",
    "punch_result_display_seconds",
    "monthly_report_time",
    "monthly_report_subject",
    "monthly_report_body",
    "login_token_expire_hours",
    "enable_google_signup",
    "overtime_allowance_minutes",
    "attendance_alert_rules",
    "working_report_default_content",
    "working_report_default_hourly_wage",
    "face_punch_enabled",
    "face_match_threshold",
    "face_match_threshold_no_shift",
    "face_punch_countdown_seconds",
}

_KNOWN_VERSION = "1"


class SettingsService:
    """システム設定の取得・更新・エクスポート・インポートを担う。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _load_db_map(self) -> dict[str, str]:
        """DB から全設定値を {key: value} として返す。"""
        result = await self.session.execute(select(SystemSetting))
        rows = result.scalars().all()
        return {row.key: row.value for row in rows}

    def _build_response(self, db_map: dict[str, str]) -> SettingsResponse:
        """DB 値を環境変数・デフォルト値で補完して SettingsResponse を返す。"""
        cooldown_raw = db_map.get("punch_cooldown_seconds")
        early_raw = db_map.get("shift_checkin_early_minutes")
        ical_raw = db_map.get("shift_ical_url")
        sync_time_raw = db_map.get("shift_sync_time")
        sync_interval_raw = db_map.get("shift_sync_interval_minutes")
        site_name_raw = db_map.get("site_name")
        site_subtitle_raw = db_map.get("site_subtitle")
        display_seconds_raw = db_map.get("punch_result_display_seconds")
        monthly_report_time_raw = db_map.get("monthly_report_time")
        monthly_report_subject_raw = db_map.get("monthly_report_subject")
        monthly_report_body_raw = db_map.get("monthly_report_body")
        login_token_expire_hours_raw = db_map.get("login_token_expire_hours")
        enable_google_signup_raw = db_map.get("enable_google_signup")
        overtime_allowance_minutes_raw = db_map.get("overtime_allowance_minutes")
        attendance_alert_rules_raw = db_map.get("attendance_alert_rules")
        working_report_default_content_raw = db_map.get("working_report_default_content")
        working_report_default_hourly_wage_raw = db_map.get("working_report_default_hourly_wage")
        face_punch_enabled_raw = db_map.get("face_punch_enabled")
        face_match_threshold_raw = db_map.get("face_match_threshold")
        face_match_threshold_no_shift_raw = db_map.get("face_match_threshold_no_shift")
        face_punch_countdown_seconds_raw = db_map.get("face_punch_countdown_seconds")

        cooldown = (
            int(cooldown_raw) if cooldown_raw is not None else env_settings.punch_cooldown_seconds
        )
        early = (
            int(early_raw) if early_raw is not None else env_settings.shift_checkin_early_minutes
        )
        ical = ical_raw if ical_raw is not None else env_settings.shift_ical_url
        # 空文字列は null 扱い
        if ical == "":
            ical = None
        sync_time = sync_time_raw if sync_time_raw else None
        sync_interval = (
            int(sync_interval_raw)
            if sync_interval_raw
            else env_settings.shift_sync_interval_minutes
        )
        site_name = site_name_raw if site_name_raw is not None else env_settings.site_name
        site_subtitle = (
            site_subtitle_raw if site_subtitle_raw is not None else env_settings.site_subtitle
        )
        display_seconds = (
            int(display_seconds_raw)
            if display_seconds_raw is not None
            else env_settings.punch_result_display_seconds
        )
        monthly_report_time = (
            monthly_report_time_raw
            if monthly_report_time_raw is not None
            else env_settings.monthly_report_time
        )
        if monthly_report_time == "":
            monthly_report_time = None

        monthly_report_subject = (
            monthly_report_subject_raw
            if monthly_report_subject_raw is not None
            else env_settings.monthly_report_subject
        )
        monthly_report_body = (
            monthly_report_body_raw
            if monthly_report_body_raw is not None
            else env_settings.monthly_report_body
        )

        login_token_expire_hours = (
            int(login_token_expire_hours_raw)
            if login_token_expire_hours_raw is not None
            else env_settings.login_token_expire_hours
        )

        enable_google_signup = (
            enable_google_signup_raw == "1"
            if enable_google_signup_raw is not None
            else env_settings.enable_google_signup
        )

        overtime_allowance_minutes = (
            int(overtime_allowance_minutes_raw)
            if overtime_allowance_minutes_raw is not None
            else env_settings.overtime_allowance_minutes
        )

        import json

        attendance_alert_rules_str = (
            attendance_alert_rules_raw
            if attendance_alert_rules_raw is not None
            else env_settings.attendance_alert_rules
        )
        try:
            parsed_rules = json.loads(attendance_alert_rules_str)
            attendance_alert_rules = [AlertRule(**rule) for rule in parsed_rules]
        except (json.JSONDecodeError, TypeError, ValueError):
            attendance_alert_rules = []

        working_report_default_content = (
            working_report_default_content_raw
            if working_report_default_content_raw is not None
            else env_settings.working_report_default_content
        )
        working_report_default_hourly_wage = (
            int(working_report_default_hourly_wage_raw)
            if working_report_default_hourly_wage_raw is not None
            else env_settings.working_report_default_hourly_wage
        )

        face_punch_enabled = (
            face_punch_enabled_raw == "1"
            if face_punch_enabled_raw is not None
            else env_settings.face_punch_enabled
        )
        face_match_threshold = (
            float(face_match_threshold_raw)
            if face_match_threshold_raw is not None
            else env_settings.face_match_threshold
        )
        face_match_threshold_no_shift = (
            float(face_match_threshold_no_shift_raw)
            if face_match_threshold_no_shift_raw is not None
            else env_settings.face_match_threshold_no_shift
        )
        face_punch_countdown_seconds = (
            int(face_punch_countdown_seconds_raw)
            if face_punch_countdown_seconds_raw is not None
            else env_settings.face_punch_countdown_seconds
        )

        return SettingsResponse(
            punch_cooldown_seconds=cooldown,
            shift_checkin_early_minutes=early,
            shift_ical_url=ical,
            shift_sync_time=sync_time,
            shift_sync_interval_minutes=sync_interval,
            site_name=site_name,
            site_subtitle=site_subtitle,
            punch_result_display_seconds=display_seconds,
            monthly_report_time=monthly_report_time,
            monthly_report_subject=monthly_report_subject,
            monthly_report_body=monthly_report_body,
            login_token_expire_hours=login_token_expire_hours,
            enable_google_signup=enable_google_signup,
            overtime_allowance_minutes=overtime_allowance_minutes,
            attendance_alert_rules=attendance_alert_rules,
            working_report_default_content=working_report_default_content,
            working_report_default_hourly_wage=working_report_default_hourly_wage,
            face_punch_enabled=face_punch_enabled,
            face_match_threshold=face_match_threshold,
            face_match_threshold_no_shift=face_match_threshold_no_shift,
            face_punch_countdown_seconds=face_punch_countdown_seconds,
        )

    async def get_all(self) -> SettingsResponse:
        """全設定値を取得する（DB + env フォールバック）。"""
        db_map = await self._load_db_map()
        return self._build_response(db_map)

    async def get_int(self, key: str) -> int:
        """指定キーの設定値を int で返す。"""
        result = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if row is not None:
            return int(row.value)
        # env フォールバック
        return int(getattr(env_settings, key))

    async def get_str(self, key: str) -> str | None:
        """指定キーの設定値を str または None で返す。"""
        result = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if row is not None:
            v = row.value
            return v if v != "" else None
        return getattr(env_settings, key, None)

    async def get_float(self, key: str) -> float:
        """指定キーの設定値を float で返す。"""
        result = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if row is not None:
            return float(row.value)
        return float(getattr(env_settings, key))

    async def get_bool(self, key: str) -> bool:
        """指定キーの設定値を bool で返す（DB は '1'/'0' 文字列で保持）。"""
        result = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        row = result.scalar_one_or_none()
        if row is not None:
            return row.value == "1"
        return bool(getattr(env_settings, key))

    async def upsert(self, updates: SettingsPatchRequest, actor_id: str) -> SettingsResponse:
        """指定フィールドを upsert し、更新後の全設定値を返す。"""
        now = datetime.now(tz=UTC).replace(tzinfo=None)
        fields: dict[str, str] = {}
        if updates.punch_cooldown_seconds is not None:
            fields["punch_cooldown_seconds"] = str(updates.punch_cooldown_seconds)
        if updates.shift_checkin_early_minutes is not None:
            fields["shift_checkin_early_minutes"] = str(updates.shift_checkin_early_minutes)
        if updates.shift_ical_url is not None:
            # null / 空文字は空文字として格納（null 扱い）
            fields["shift_ical_url"] = updates.shift_ical_url or ""
        elif "shift_ical_url" in updates.model_fields_set:
            # 明示的に null が送られた場合
            fields["shift_ical_url"] = ""
        if updates.shift_sync_interval_minutes is not None:
            fields["shift_sync_interval_minutes"] = str(updates.shift_sync_interval_minutes)
        if updates.shift_sync_time is not None:
            fields["shift_sync_time"] = updates.shift_sync_time
        elif "shift_sync_time" in updates.model_fields_set:
            fields["shift_sync_time"] = ""
        if updates.site_name is not None:
            fields["site_name"] = updates.site_name
        if updates.site_subtitle is not None:
            fields["site_subtitle"] = updates.site_subtitle
        if updates.punch_result_display_seconds is not None:
            fields["punch_result_display_seconds"] = str(updates.punch_result_display_seconds)
        if updates.monthly_report_time is not None:
            fields["monthly_report_time"] = updates.monthly_report_time
        elif "monthly_report_time" in updates.model_fields_set:
            fields["monthly_report_time"] = ""
        if updates.monthly_report_subject is not None:
            fields["monthly_report_subject"] = updates.monthly_report_subject
        if updates.monthly_report_body is not None:
            fields["monthly_report_body"] = updates.monthly_report_body
        if updates.login_token_expire_hours is not None:
            fields["login_token_expire_hours"] = str(updates.login_token_expire_hours)
        if updates.enable_google_signup is not None:
            fields["enable_google_signup"] = "1" if updates.enable_google_signup else "0"
        if updates.overtime_allowance_minutes is not None:
            fields["overtime_allowance_minutes"] = str(updates.overtime_allowance_minutes)
        if updates.attendance_alert_rules is not None:
            import json

            rules_dicts = [rule.model_dump() for rule in updates.attendance_alert_rules]
            fields["attendance_alert_rules"] = json.dumps(rules_dicts)
        if updates.working_report_default_content is not None:
            fields["working_report_default_content"] = updates.working_report_default_content
        if updates.working_report_default_hourly_wage is not None:
            fields["working_report_default_hourly_wage"] = str(
                updates.working_report_default_hourly_wage
            )
        if updates.face_punch_enabled is not None:
            fields["face_punch_enabled"] = "1" if updates.face_punch_enabled else "0"
        if updates.face_match_threshold is not None:
            fields["face_match_threshold"] = str(updates.face_match_threshold)
        if updates.face_match_threshold_no_shift is not None:
            fields["face_match_threshold_no_shift"] = str(updates.face_match_threshold_no_shift)
        if updates.face_punch_countdown_seconds is not None:
            fields["face_punch_countdown_seconds"] = str(updates.face_punch_countdown_seconds)

        for key, value in fields.items():
            result = await self.session.execute(
                select(SystemSetting).where(SystemSetting.key == key)
            )
            row = result.scalar_one_or_none()
            if row is None:
                row = SystemSetting(
                    key=key,
                    value=value,
                    updated_by_user_id=actor_id,
                    updated_at=now,
                )
                self.session.add(row)
            else:
                row.value = value
                row.updated_by_user_id = actor_id
                row.updated_at = now

        await self.session.commit()
        result_settings = await self.get_all()
        if "shift_sync_time" in fields:
            from kint.scheduler import reschedule_calendar_sync

            reschedule_calendar_sync(result_settings.shift_sync_time)
        if "shift_sync_interval_minutes" in fields:
            from kint.scheduler import reschedule_calendar_sync_interval

            reschedule_calendar_sync_interval(result_settings.shift_sync_interval_minutes)
        if "monthly_report_time" in fields:
            from kint.scheduler import reschedule_monthly_report

            reschedule_monthly_report(result_settings.monthly_report_time)
        return result_settings

    async def export(self, actor_email: str) -> SettingsExportFile:
        """メタデータ付きエクスポートオブジェクトを返す。"""
        current = await self.get_all()
        return SettingsExportFile(
            version=_KNOWN_VERSION,
            exported_at=datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            exported_by=actor_email,
            settings=current,
        )

    async def import_preview(self, payload: SettingsImportRequest) -> SettingsImportResult:
        """ドライラン: 差分を返す（DB 書き込みなし）。"""
        return await self._compute_import(payload, actor_id=None, apply=False)

    async def import_apply(
        self, payload: SettingsImportRequest, actor_id: str
    ) -> SettingsImportResult:
        """インポート適用: upsert 後に差分+結果を返す。"""
        return await self._compute_import(payload, actor_id=actor_id, apply=True)

    async def _compute_import(
        self,
        payload: SettingsImportRequest,
        actor_id: str | None,
        apply: bool,
    ) -> SettingsImportResult:
        """インポート差分計算（apply=True のとき DB 書き込みも行う）。"""
        warnings: list[str] = []
        if payload.version != _KNOWN_VERSION:
            warnings.append(
                f"未知のバージョン '{payload.version}' です。互換性を確認してください。"
            )

        current = await self.get_all()
        current_map: dict[str, int | str | None] = {
            "punch_cooldown_seconds": current.punch_cooldown_seconds,
            "shift_checkin_early_minutes": current.shift_checkin_early_minutes,
            "shift_ical_url": current.shift_ical_url,
            "shift_sync_time": current.shift_sync_time,
            "shift_sync_interval_minutes": current.shift_sync_interval_minutes,
            "site_name": current.site_name,
            "site_subtitle": current.site_subtitle,
            "punch_result_display_seconds": current.punch_result_display_seconds,
            "monthly_report_time": current.monthly_report_time,
            "monthly_report_subject": current.monthly_report_subject,
            "monthly_report_body": current.monthly_report_body,
            "login_token_expire_hours": current.login_token_expire_hours,
            "enable_google_signup": current.enable_google_signup,
            "overtime_allowance_minutes": current.overtime_allowance_minutes,
            "attendance_alert_rules": current.attendance_alert_rules,
            "working_report_default_content": current.working_report_default_content,
            "working_report_default_hourly_wage": current.working_report_default_hourly_wage,
            "face_punch_enabled": current.face_punch_enabled,
            "face_match_threshold": current.face_match_threshold,
            "face_match_threshold_no_shift": current.face_match_threshold_no_shift,
            "face_punch_countdown_seconds": current.face_punch_countdown_seconds,
        }

        changes: list[SettingsImportChange] = []
        ignored_keys: list[str] = []
        valid_updates: dict[str, str] = {}

        for key, raw_value in payload.settings.items():
            if key not in ALLOWED_SETTING_KEYS:
                ignored_keys.append(key)
                continue

            # 値の正規化
            if key in {
                "shift_ical_url",
                "shift_sync_time",
                "site_name",
                "site_subtitle",
                "monthly_report_time",
                "monthly_report_subject",
                "monthly_report_body",
                "working_report_default_content",
            }:
                new_value: int | str | bool | None = raw_value if raw_value else None
            elif key in {"enable_google_signup", "face_punch_enabled"}:
                if isinstance(raw_value, bool):
                    new_value = raw_value
                else:
                    new_value = str(raw_value) == "1" or str(raw_value).lower() == "true"
            elif key in {"face_match_threshold", "face_match_threshold_no_shift"}:
                new_value = float(raw_value)
            elif key == "attendance_alert_rules":
                if isinstance(raw_value, list):
                    new_value = [AlertRule(**rule) for rule in raw_value]
                elif isinstance(raw_value, str):
                    import json

                    try:
                        new_value = [AlertRule(**rule) for rule in json.loads(raw_value)]
                    except Exception:
                        new_value = []
                else:
                    new_value = []
            else:
                new_value = int(raw_value)

            before = current_map.get(key)
            if key == "attendance_alert_rules":
                # Compare lists of models
                before_dicts = [r.model_dump() for r in before] if before else []
                new_dicts = (
                    [r.model_dump() for r in new_value] if isinstance(new_value, list) else []
                )
                if before_dicts == new_dicts:
                    ignored_keys.append(key)
                    continue
            else:
                if before == new_value:
                    ignored_keys.append(key)
                    continue

            # SettingsImportChange expects simple types for before/after, so serialize rules to dict if it's rules
            change_before = (
                [r.model_dump() for r in before]
                if key == "attendance_alert_rules" and before
                else before
            )
            change_after = (
                [r.model_dump() for r in new_value]
                if key == "attendance_alert_rules" and isinstance(new_value, list)
                else new_value
            )
            # We can serialize complex objects as string for the API response, or the API might handle dicts. SettingsImportChange has `before: int | str | None`, so let's convert to str.
            if key == "attendance_alert_rules":
                import json

                change_before = (
                    json.dumps(change_before, ensure_ascii=False) if change_before else "[]"
                )
                change_after = (
                    json.dumps(change_after, ensure_ascii=False) if change_after else "[]"
                )

            changes.append(SettingsImportChange(key=key, before=change_before, after=change_after))

            if key == "attendance_alert_rules":
                import json

                valid_updates[key] = json.dumps(
                    [r.model_dump() for r in new_value] if isinstance(new_value, list) else []
                )
            else:
                valid_updates[key] = str(raw_value) if raw_value is not None else ""

        applied: SettingsResponse | None = None
        if apply and valid_updates:
            now = datetime.now(tz=UTC).replace(tzinfo=None)
            for key, value in valid_updates.items():
                result = await self.session.execute(
                    select(SystemSetting).where(SystemSetting.key == key)
                )
                row = result.scalar_one_or_none()
                if row is None:
                    row = SystemSetting(
                        key=key,
                        value=value,
                        updated_by_user_id=actor_id,
                        updated_at=now,
                    )
                    self.session.add(row)
                else:
                    row.value = value
                    row.updated_by_user_id = actor_id
                    row.updated_at = now
            await self.session.commit()
            applied = await self.get_all()
            if "shift_sync_interval_minutes" in valid_updates:
                from kint.scheduler import reschedule_calendar_sync_interval

                reschedule_calendar_sync_interval(applied.shift_sync_interval_minutes)
        elif apply:
            applied = current

        return SettingsImportResult(
            dry_run=not apply,
            changes=changes,
            ignored_keys=ignored_keys,
            warnings=warnings,
            applied=applied,
        )
