"""打刻・勤怠サービス。BE-01〜BE-04 のビジネスロジックを実装する。"""

import calendar
import csv
import hmac
import io
import logging
import math
import re
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from kint.config import settings as env_settings
from kint.exceptions import (
    KintBadRequestError,
    KintConflictError,
    KintForbiddenError,
    KintNotFoundError,
)
from kint.models.attendance import (
    Attendance,
    AttendanceAlertAcknowledgment,
    AttendanceChangeLog,
    AttendanceCorrectionRequest,
    AttendanceLock,
)
from kint.models.card import Card
from kint.models.shift import Shift
from kint.models.user import User
from kint.schemas.attendance import (
    AlertResult,
    AttendanceBreakUpdateRequest,
    AttendanceCorrectionRequestCreate,
    AttendanceCreateRequest,
    AttendanceHistoryEntry,
    AttendanceHistoryResponse,
    AttendanceHistorySnapshot,
    AttendanceImportResponse,
    AttendanceImportRowError,
    AttendanceImportUnmatchedRow,
    AttendanceListResponse,
    AttendanceMonthlyDetailResponse,
    AttendanceMonthlySummary,
    AttendancePatchRequest,
    AttendanceRecord,
    DailyAttendanceDetail,
    MonthlyAttendanceHistoryItem,
    MonthlyAttendanceHistoryResponse,
    PunchPeriod,
    ShiftPeriod,
)
from kint.schemas.punch import FacePunchKind, PunchRequest, PunchResponse
from kint.schemas.working_hours_report import (
    WorkingHoursReportAccounting,
    WorkingHoursReportDayItem,
    WorkingHoursReportResponse,
    WorkingHoursReportUserInfo,
)
from kint.services.calendar_sync import CalendarSyncService
from kint.services.settings import SettingsService
from kint.services.withholding_tax import (
    TaxCategory,
    calculate_gross_pay,
    calculate_net_pay,
    calculate_withholding_tax,
)

# ユーザーごとの最終打刻完了時刻（取り消しを含む）を一時キャッシュするメモリ辞書。
# 直後の連続打刻による不適切な出勤（直前に取り消し済みの状態）を防止するために使用される。
_LAST_PUNCH_TIME: dict[str, datetime] = {}


def format_to_h_mm(hours: float | None) -> str:
    """勤務時間 (hours: float) を [h]:mm 形式の文字列に変換する。"""
    if hours is None:
        return ""
    total_minutes = round(hours * 60)
    is_negative = total_minutes < 0
    abs_minutes = abs(total_minutes)
    h = abs_minutes // 60
    m = abs_minutes % 60
    prefix = "-" if is_negative else ""
    return f"{prefix}{h}:{m:02d}"


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def calculate_working_time(
    check_in: datetime | None,
    check_out: datetime | None,
    shift_start: datetime | None,
    shift_end: datetime | None,
    overtime_reason: str | None = None,
) -> tuple[datetime | None, datetime | None]:
    """打刻時刻から勤務時間の出勤/退勤時刻を計算する。"""
    calc_in = None
    calc_out = None

    if check_in is not None:
        # 打刻時刻の秒は切り捨て、分単位に正規化したうえで丸める
        dt_in = check_in.replace(second=0, microsecond=0)
        if shift_start is not None and dt_in <= shift_start:
            # シフト開始前の打刻はシフト開始時刻とする
            calc_in = shift_start
        else:
            # シフト開始後、またはシフトなしの打刻は5分区切りで切り捨て
            base = dt_in.replace(hour=0, minute=0, second=0)
            delta_seconds = int((dt_in - base).total_seconds())
            remainder = delta_seconds % 300
            calc_in = dt_in - timedelta(seconds=remainder)

    if check_out is not None:
        # 打刻時刻の秒は切り捨て、分単位に正規化したうえで丸める
        dt_out = check_out.replace(second=0, microsecond=0)
        if shift_end is not None and dt_out >= shift_end and not overtime_reason:
            # シフト終了後の打刻はシフト終了時刻とする
            calc_out = shift_end
        else:
            # シフト終了前、またはシフトなしの打刻（または超過理由ありの打刻）は5分区切りで切り上げ
            base = dt_out.replace(hour=0, minute=0, second=0)
            delta_seconds = int((dt_out - base).total_seconds())
            remainder = delta_seconds % 300
            if remainder > 0:
                calc_out = dt_out + timedelta(seconds=(300 - remainder))
            else:
                calc_out = dt_out

    return calc_in, calc_out


class PunchService:
    """打刻サービス。card_idm / user_id の両経路を処理する。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._shifts_refreshed = False

    async def _refresh_shifts(self) -> bool:
        """当日のシフト変更を反映するため iCal を再同期する（1 リクエスト 1 回まで）。

        最終同期から間もない場合や URL 未設定・取得失敗時は何もしない。同期したら True。
        """
        if self._shifts_refreshed:
            return False
        self._shifts_refreshed = True
        return await CalendarSyncService(self.session).refresh_if_stale()

    # ------------------------------------------------------------------
    # BE-02: 利用者解決メソッド
    # ------------------------------------------------------------------

    async def _get_user_by_card_idm(self, card_idm: str) -> User:
        """card_idm からアクティブなカード経由でユーザーを返す。未登録なら KintNotFoundError。"""
        result = await self.session.execute(
            select(Card).where(Card.card_idm == card_idm, Card.is_active == 1)
        )
        card = result.scalar_one_or_none()
        if card is None:
            raise KintNotFoundError(
                code="CARD_NOT_FOUND",
                message=f"カード IDm '{card_idm}' は登録されていません",
                detail={"card_idm": card_idm},
            )
        result_user = await self.session.execute(
            select(User).where(User.id == card.user_id, User.is_active == 1)
        )
        user = result_user.scalar_one_or_none()
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message="カードに紐付くユーザーが見つかりません",
                detail={"card_idm": card_idm},
            )
        return user

    async def _get_user_by_user_id(self, user_id: str) -> User:
        """user_id からユーザーを返す。未登録なら KintNotFoundError。"""
        result = await self.session.execute(
            select(User).where(User.id == user_id, User.is_active == 1)
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー ID '{user_id}' は登録されていません",
                detail={"user_id": user_id},
            )
        return user

    async def _get_user_by_selection_token(self, token: str) -> User:
        """カード忘れ打刻の候補選択トークンからユーザーを返す。"""
        from kint.services.punch_device import PunchDeviceService

        target_ref = PunchDeviceService.verify_punch_user_selection_token(token)
        result = await self.session.execute(
            select(User).where(User.is_active == 1, User.role == "employee")
        )
        for user in result.scalars().all():
            if hmac.compare_digest(PunchDeviceService.opaque_user_ref(user.id), target_ref):
                return user
        raise KintNotFoundError(
            code="USER_NOT_FOUND",
            message="ユーザーが見つかりません",
        )

    async def _get_attendance_for_date(self, user_id: str, work_date: date) -> Attendance | None:
        """指定日の最新勤怠レコードを返す。存在しない場合は None。"""
        result = await self.session.execute(
            select(Attendance)
            .where(
                Attendance.user_id == user_id,
                Attendance.work_date == work_date,
            )
            .order_by(Attendance.check_in.desc(), Attendance.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _get_open_attendance(self, user_id: str) -> Attendance | None:
        """未退勤の最新勤怠レコードを返す。存在しない場合は None。"""
        result = await self.session.execute(
            select(Attendance)
            .where(Attendance.user_id == user_id, Attendance.check_out.is_(None))
            .order_by(Attendance.check_in.desc(), Attendance.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _get_latest_attendance(self, user_id: str) -> Attendance | None:
        """ユーザーの最新打刻を持つ勤怠レコードを返す。"""
        result = await self.session.execute(
            select(Attendance)
            .where(Attendance.user_id == user_id)
            .order_by(
                func.coalesce(Attendance.check_out, Attendance.check_in).desc(),
                Attendance.created_at.desc(),
            )
            .limit(1)
        )
        return result.scalar_one_or_none()

    @staticmethod
    def _as_utc(dt: datetime) -> datetime:
        """日時を UTC 基準に正規化して返す。"""
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)

    async def _get_cooldown_diff(self, user_id: str, occurred_at: datetime) -> float | None:
        """直近打刻からの経過秒数を計算する。打刻がない場合は None を返す。"""
        latest = await self._get_latest_attendance(user_id)
        latest_punched_at = None
        if latest is not None:
            latest_punched_at = latest.check_out or latest.check_in

        # メモリキャッシュ上の最終打刻時刻（取り消しを含む）と比較し、新しい方を採用
        mem_latest = _LAST_PUNCH_TIME.get(user_id)
        if mem_latest is not None:
            if latest_punched_at is None or self._as_utc(mem_latest) > self._as_utc(
                latest_punched_at
            ):
                latest_punched_at = mem_latest

        if latest_punched_at is None:
            return None

        return (self._as_utc(occurred_at) - self._as_utc(latest_punched_at)).total_seconds()

    async def _find_check_in_shift(self, user_id: str, occurred_at: datetime) -> Shift | None:
        """時刻がシフト範囲（開始前許容を含む）に入るシフトを返す。なければ None。"""
        occurred_date = occurred_at.date()
        result = await self.session.execute(
            select(Shift)
            .where(
                Shift.user_id == user_id,
                Shift.shift_date >= occurred_date - timedelta(days=1),
                Shift.shift_date <= occurred_date + timedelta(days=1),
            )
            .order_by(Shift.start_time.asc())
        )
        shifts = result.scalars().all()

        svc = SettingsService(self.session)
        early_window = timedelta(minutes=await svc.get_int("shift_checkin_early_minutes"))
        occurred_utc = self._as_utc(occurred_at)
        for shift in shifts:
            start = self._as_utc(shift.start_time) - early_window
            end = self._as_utc(shift.end_time)
            if start <= occurred_utc <= end:
                return shift
        return None

    async def _has_shift_for_check_in(self, user_id: str, occurred_at: datetime) -> bool:
        """時刻がシフト範囲（開始前許容を含む）に入るかを判定する。"""
        return await self._find_check_in_shift(user_id, occurred_at) is not None

    async def resolve_face_punch_kind(
        self, user_id: str, occurred_at: datetime
    ) -> tuple[FacePunchKind, Attendance | None]:
        """顔認証打刻の種別と対象レコードを判定する（取消は行わない）。

        未退勤あり: 出勤から5分以内は ignored、それ以外は check_out。
        当日退勤済み: 退勤後に始まる当日シフトにかかれば check_in（再出勤）、
        それ以外は check_out_update（退勤時刻の上書き）。該当なしは check_in。
        """
        open_att = await self._get_open_attendance(user_id)
        if open_att is not None and open_att.check_in is not None:
            elapsed = (self._as_utc(occurred_at) - self._as_utc(open_att.check_in)).total_seconds()
            if elapsed <= 24 * 3600:
                return ("ignored" if elapsed <= 300 else "check_out"), open_att

        latest = await self._get_attendance_for_date(user_id, occurred_at.date())
        if latest is not None and latest.check_out is not None:
            shift = await self._find_check_in_shift(user_id, occurred_at)
            if shift is not None and self._as_utc(shift.start_time) > self._as_utc(
                latest.check_out
            ):
                return "check_in", None
            return "check_out_update", latest
        return "check_in", None

    async def _find_active_shift(self, user_id: str, occurred_at: datetime) -> Shift | None:
        """打刻時刻に対応するシフトを検索する。"""
        occurred_date = occurred_at.date()
        result = await self.session.execute(
            select(Shift)
            .where(
                Shift.user_id == user_id,
                Shift.shift_date >= occurred_date - timedelta(days=1),
                Shift.shift_date <= occurred_date + timedelta(days=1),
            )
            .order_by(Shift.start_time.asc())
        )
        shifts = result.scalars().all()

        svc = SettingsService(self.session)
        early_window = timedelta(minutes=await svc.get_int("shift_checkin_early_minutes"))
        occurred_utc = self._as_utc(occurred_at)
        for shift in shifts:
            start = self._as_utc(shift.start_time) - early_window
            end = self._as_utc(shift.end_time)
            # 退勤はシフト終了後少し遅くなることがあるため、終了後4時間までカバーする
            if start <= occurred_utc <= (end + timedelta(hours=4)):
                return shift

        # 被るシフトが見つからない場合は、打刻日当日のシフトをデフォルトとする
        for shift in shifts:
            if shift.shift_date == occurred_date:
                return shift
        return None

    # ------------------------------------------------------------------
    # BE-01 / BE-02 / BE-03 / BE-04: 打刻コア処理
    # ------------------------------------------------------------------

    async def punch(self, request: PunchRequest, device_name: str | None = None) -> PunchResponse:
        """打刻を処理する。check_in / check_out を自動判定する。"""
        # BE-02: 利用者解決
        face_distance: float | None = None
        if request.card_idm is not None:
            user = await self._get_user_by_card_idm(request.card_idm)
            source = "webusb_nfc"
            method = "card_idm"
        elif request.face_match_token is not None:
            from kint.services.face import FaceService

            face_user_id, face_distance = FaceService.verify_face_match_token_with_distance(
                request.face_match_token
            )
            user = await self._get_user_by_user_id(face_user_id)
            source = "webcam_face"
            method = "face"
        elif request.user_selection_token is not None:
            user = await self._get_user_by_selection_token(request.user_selection_token)
            source = "web_user_id"
            method = "user_id"
        else:
            # user_id は model_validator で None でないことが保証される
            user = await self._get_user_by_user_id(request.user_id)  # type: ignore[arg-type]
            source = "web_user_id"
            method = "user_id"

        if user.role == "admin":
            raise KintForbiddenError(
                code="ADMIN_ATTENDANCE_NOT_ALLOWED",
                message="管理者は打刻できません",
            )

        diff_seconds = await self._get_cooldown_diff(user.id, request.occurred_at)
        if diff_seconds is not None:
            if diff_seconds < 10.0:
                # 10秒以内の連続打刻は無視する
                from kint.services.notification import NotificationService

                notif_svc = NotificationService(self.session)
                has_unread = await notif_svc.has_unread_notifications(user.id)

                return PunchResponse(
                    status="completed",
                    attendance_id=None,
                    user_id=user.id,
                    user_name=user.name,
                    action=None,
                    occurred_at=request.occurred_at,
                    method=method,  # type: ignore[arg-type]
                    message="連続打刻のため無視されました（10秒以内）",
                    has_unread_notifications=has_unread,
                )

            svc = SettingsService(self.session)
            cooldown_seconds = await svc.get_int("punch_cooldown_seconds")
            if diff_seconds < cooldown_seconds:
                remaining_seconds = max(1, int(cooldown_seconds - diff_seconds))
                raise KintConflictError(
                    code="PUNCH_COOLDOWN_ACTIVE",
                    message=(
                        "直前に打刻したばかりです。"
                        f"あと {remaining_seconds} 秒ほど待ってから再度打刻してください。"
                    ),
                    detail={
                        "user_id": user.id,
                        "cooldown_seconds": cooldown_seconds,
                        "remaining_seconds": remaining_seconds,
                    },
                )

        is_check_out_update = False
        if method == "face":
            # 顔認証は取消を行わず、専用ルールで種別を判定する
            face_kind, attendance = await self.resolve_face_punch_kind(user.id, request.occurred_at)
            if face_kind == "ignored":
                from kint.services.notification import NotificationService

                notif_svc = NotificationService(self.session)
                has_unread = await notif_svc.has_unread_notifications(user.id)
                return PunchResponse(
                    status="completed",
                    attendance_id=None,
                    user_id=user.id,
                    user_name=user.name,
                    action=None,
                    occurred_at=request.occurred_at,
                    method=method,  # type: ignore[arg-type]
                    message="出勤直後のため顔認証打刻は無視されました（5分以内）",
                    has_unread_notifications=has_unread,
                )
            if face_kind == "check_out_update":
                if request.face_force_check_in:
                    attendance = None
                else:
                    is_check_out_update = True
        else:
            attendance = await self._get_open_attendance(user.id)
            if attendance is not None and attendance.check_in is not None:
                # 24時間超放置の未退勤レコードは退勤対象とせず新規出勤として扱う
                elapsed_seconds = (
                    self._as_utc(request.occurred_at) - self._as_utc(attendance.check_in)
                ).total_seconds()
                if elapsed_seconds > 24 * 3600:
                    attendance = None

        # 5分以内の退勤打刻の場合、出勤記録を取り消す（削除する）
        is_cancelled = False
        if method != "face" and attendance is not None and attendance.check_in is not None:
            diff_seconds = (
                self._as_utc(request.occurred_at) - self._as_utc(attendance.check_in)
            ).total_seconds()
            if diff_seconds <= 300:
                is_cancelled = True

        if is_cancelled and attendance is not None:
            # 締め（ロック）チェック
            att_svc = AttendanceService(self.session)
            if await att_svc.is_date_locked(attendance.work_date):
                raise KintBadRequestError(
                    code="ATTENDANCE_LOCKED",
                    message="対象年月の勤怠は締め処理が完了しているため、打刻取り消しは行えません。",
                )
            # 関連するチェンジログを削除
            await self.session.execute(
                delete(AttendanceChangeLog).where(
                    AttendanceChangeLog.attendance_id == attendance.id
                )
            )
            # 勤怠レコードを削除
            await self.session.delete(attendance)
            _LAST_PUNCH_TIME[user.id] = request.occurred_at
            await self.session.commit()

            from kint.services.notification import NotificationService

            notif_svc = NotificationService(self.session)
            has_unread = await notif_svc.has_unread_notifications(user.id)

            return PunchResponse(
                status="completed",
                attendance_id=None,
                user_id=user.id,
                user_name=user.name,
                action="cancelled",
                occurred_at=request.occurred_at,
                method=method,  # type: ignore[arg-type]
                message="出勤打刻を取り消しました（5分以内の退勤）",
                has_unread_notifications=has_unread,
            )

        if attendance is not None:
            # 締め（ロック）チェック
            att_svc = AttendanceService(self.session)
            if await att_svc.is_date_locked(attendance.work_date):
                raise KintBadRequestError(
                    code="ATTENDANCE_LOCKED",
                    message="対象年月の勤怠は締め処理が完了しているため、退勤打刻は行えません。",
                )

            # 超過勤務チェック
            settings_svc = SettingsService(self.session)
            overtime_allowance = await settings_svc.get_int("overtime_allowance_minutes")
            occurred_utc = self._as_utc(request.occurred_at)

            async def _overtime_shift_end() -> datetime | None:
                """超過許容を超えている場合、そのシフト終了時刻を返す。"""
                shift = await self._find_active_shift(user.id, request.occurred_at)
                if shift is None:
                    return None
                end_utc = self._as_utc(shift.end_time)
                if occurred_utc > end_utc + timedelta(minutes=overtime_allowance):
                    return end_utc
                return None

            shift_end = await _overtime_shift_end()
            # 当日にシフトが延長されている可能性があるため、超過と判定されたら取り直して再判定
            if shift_end is not None and await self._refresh_shifts():
                shift_end = await _overtime_shift_end()
            if shift_end is not None:
                if (
                    not request.confirm_no_overtime
                    and not attendance.overtime_reason
                    and (not request.overtime_reason or not request.overtime_reason.strip())
                ):
                    from kint.services.notification import NotificationService

                    notif_svc = NotificationService(self.session)
                    has_unread = await notif_svc.has_unread_notifications(user.id)
                    return PunchResponse(
                        status="requires_overtime_reason",
                        attendance_id=attendance.id,
                        user_id=user.id,
                        user_name=user.name,
                        action="check_out",
                        occurred_at=request.occurred_at,
                        method=method,  # type: ignore[arg-type]
                        message=(
                            f"シフト終了時刻を {overtime_allowance} 分以上超過しています。"
                            "許可済みの超過勤務の場合は、理由を入力して申請してください。"
                        ),
                        has_unread_notifications=has_unread,
                    )

            await self._do_check_out(
                attendance=attendance,
                occurred_at=request.occurred_at,
                method=method,
                reason=request.reason,
                overtime_reason=request.overtime_reason,
                actor_user=user,
            )
            if method == "face":
                attendance.check_out_face_distance = face_distance
            action = "check_out"
        else:
            # 締め（ロック）チェック
            work_date = request.occurred_at.date()
            att_svc = AttendanceService(self.session)
            if await att_svc.is_date_locked(work_date):
                raise KintBadRequestError(
                    code="ATTENDANCE_LOCKED",
                    message="対象年月の勤怠は締め処理が完了しているため、出勤打刻は行えません。",
                )

            check_in_shift = await self._find_check_in_shift(user.id, request.occurred_at)
            # 当日のシフト追加・前倒しを反映するため、シフトなし、またはシフト開始前の出勤
            # （シフト開始時刻に丸められる）ときは iCal を取り直して再判定する
            if (
                check_in_shift is None
                or self._as_utc(request.occurred_at) < self._as_utc(check_in_shift.start_time)
            ) and await self._refresh_shifts():
                check_in_shift = await self._find_check_in_shift(user.id, request.occurred_at)
            has_shift = check_in_shift is not None
            if not has_shift and not request.confirm:
                settings_svc = SettingsService(self.session)
                ical_url = await settings_svc.get_str("shift_ical_url")
                sync_hint = "シフト同期設定あり" if ical_url else "SHIFT_ICAL_URL 未設定"
                from kint.services.notification import NotificationService

                notif_svc = NotificationService(self.session)
                has_unread = await notif_svc.has_unread_notifications(user.id)

                return PunchResponse(
                    status="requires_confirmation",
                    attendance_id=None,
                    user_id=user.id,
                    user_name=user.name,
                    action=None,
                    occurred_at=request.occurred_at,
                    method=method,  # type: ignore[arg-type]
                    message=(
                        "現在シフトが入っていません。"
                        f"（{sync_hint}）"
                        "出勤として打刻する場合は確認してください。"
                    ),
                    has_unread_notifications=has_unread,
                )

            work_date = request.occurred_at.date()
            attendance = await self._do_check_in(
                user=user,
                work_date=work_date,
                occurred_at=request.occurred_at,
                card_idm=request.card_idm,
                source=source,
                method=method,
                reason=request.reason,
                device_name=device_name,
            )
            if method == "face":
                attendance.check_in_face_distance = face_distance
            action = "check_in"

        # 丸め処理後の勤務出勤/退勤時刻および労働時間の計算
        calculated_time = None
        current_working_hours = None
        daily_working_hours_total = None

        active_shift = await self._find_active_shift(user.id, request.occurred_at)
        shift_start = active_shift.start_time if active_shift else None
        shift_end = active_shift.end_time if active_shift else None

        if action == "check_in":
            calc_in, _ = calculate_working_time(
                self._as_utc(request.occurred_at),
                None,
                _ensure_utc(shift_start),
                _ensure_utc(shift_end),
            )
            calculated_time = calc_in
        elif action == "check_out":
            calc_in, calc_out = calculate_working_time(
                self._as_utc(attendance.check_in),
                self._as_utc(request.occurred_at),
                _ensure_utc(shift_start),
                _ensure_utc(shift_end),
                request.overtime_reason or attendance.overtime_reason,
            )
            calculated_time = calc_out
            if calc_in and calc_out:
                current_working_hours = round((calc_out - calc_in).total_seconds() / 3600.0, 2)

            # その日の勤務時間合計を計算する（今回のレコードも含めて）
            stmt = select(Attendance).where(
                Attendance.user_id == user.id, Attendance.work_date == attendance.work_date
            )
            result = await self.session.execute(stmt)
            day_atts = result.scalars().all()

            daily_working_hours_total = 0.0
            shift_start_utc = _ensure_utc(shift_start)
            shift_end_utc = _ensure_utc(shift_end)
            for a in day_atts:
                a_cin = _ensure_utc(a.check_in)
                a_cout = _ensure_utc(a.check_out)
                c_in, c_out = calculate_working_time(
                    a_cin, a_cout, shift_start_utc, shift_end_utc, a.overtime_reason
                )
                if c_in and c_out:
                    daily_working_hours_total += (c_out - c_in).total_seconds() / 3600.0
                if getattr(a, "break_minutes", 0) > 0:
                    daily_working_hours_total -= a.break_minutes / 60.0

            if daily_working_hours_total < 0:
                daily_working_hours_total = 0.0
            daily_working_hours_total = round(daily_working_hours_total, 2)

        _LAST_PUNCH_TIME[user.id] = request.occurred_at
        await self.session.commit()

        if method == "face":
            # 誤認識の事後調査のため、顔認証打刻は照合距離とともに必ずログに残す
            logger.info(
                "顔認証打刻: user=%s action=%s%s attendance=%s dist=%s device=%s",
                user.id,
                action,
                "(update)" if is_check_out_update else "",
                attendance.id,
                f"{face_distance:.4f}" if face_distance is not None else "-",
                device_name or "-",
            )

        from kint.services.notification import NotificationService

        notif_svc = NotificationService(self.session)
        has_unread = await notif_svc.has_unread_notifications(user.id)

        action_label = "出勤" if action == "check_in" else "退勤"
        if action == "check_out" and is_check_out_update:
            message = "退勤時刻を更新しました"
        else:
            message = f"{action_label}を記録しました"
        return PunchResponse(
            status="completed",
            attendance_id=attendance.id,
            user_id=user.id,
            user_name=user.name,
            action=action,  # type: ignore[arg-type]
            occurred_at=request.occurred_at,
            method=method,  # type: ignore[arg-type]
            message=message,
            calculated_time=calculated_time,
            current_working_hours=current_working_hours,
            daily_working_hours_total=daily_working_hours_total,
            has_unread_notifications=has_unread,
        )

    async def _do_check_in(
        self,
        *,
        user: User,
        work_date: date,
        occurred_at: datetime,
        card_idm: str | None,
        source: str,
        method: str,
        reason: str | None,
        device_name: str | None = None,
    ) -> Attendance:
        """チェックイン処理。新規 Attendance レコードを作成する。"""
        now = datetime.now(tz=UTC)
        attendance = Attendance(
            id=str(uuid.uuid4()),
            user_id=user.id,
            card_idm=card_idm,
            work_date=work_date,
            check_in=occurred_at,
            check_out=None,
            source=source,
            # BE-04: user_id 打刻時は updated_reason / last_updated_* を記録する
            updated_reason=reason if method == "user_id" else None,
            last_updated_by_user_id=user.id if method == "user_id" else None,
            last_updated_at=now if method == "user_id" else None,
            device_name=device_name,
        )
        self.session.add(attendance)
        await self.session.flush()

        # BE-04: user_id 打刻時は監査ログを追記する
        if method == "user_id" and reason is not None:
            log = AttendanceChangeLog(
                id=str(uuid.uuid4()),
                attendance_id=attendance.id,
                actor_user_id=user.id,
                actor_role=user.role,
                before_check_in=None,
                before_check_out=None,
                after_check_in=occurred_at,
                after_check_out=None,
                reason=reason,
                changed_at=now,
            )
            self.session.add(log)

        return attendance

    async def _do_check_out(
        self,
        *,
        attendance: Attendance,
        occurred_at: datetime,
        method: str,
        reason: str | None,
        overtime_reason: str | None = None,
        actor_user: User,
    ) -> None:
        """チェックアウト処理。既存 Attendance レコードを更新する。"""
        now = datetime.now(tz=UTC)
        before_check_in = attendance.check_in

        attendance.check_out = occurred_at
        if overtime_reason is not None:
            attendance.overtime_reason = overtime_reason

        # BE-04: user_id 打刻時は updated_reason / last_updated_* を更新する
        if method == "user_id" and reason is not None:
            attendance.updated_reason = reason
            attendance.last_updated_by_user_id = actor_user.id
            attendance.last_updated_at = now

        await self.session.flush()

        # BE-04: user_id 打刻時は監査ログを追記する（同一トランザクション）
        if method == "user_id" and reason is not None:
            log = AttendanceChangeLog(
                id=str(uuid.uuid4()),
                attendance_id=attendance.id,
                actor_user_id=actor_user.id,
                actor_role=actor_user.role,
                before_check_in=before_check_in,
                before_check_out=None,
                after_check_in=before_check_in,
                after_check_out=occurred_at,
                reason=reason,
                changed_at=now,
            )
            self.session.add(log)


class AttendanceService:
    """勤怠管理サービス。一覧取得・修正・履歴取得を処理する。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _check_overlap(
        self,
        user_id: str,
        attendance_id: str | None,
        check_in: datetime | None,
        check_out: datetime | None,
    ) -> None:
        """指定したユーザーの他の勤怠記録と重複していないか検証する。"""
        if check_in is None:
            return

        # 同一ユーザーの他の（正常な出勤または手動勤務情報のある）勤怠記録を取得
        from sqlalchemy import or_

        stmt = select(Attendance).where(
            Attendance.user_id == user_id,
            or_(Attendance.check_in.isnot(None), Attendance.work_start.isnot(None)),
        )
        if attendance_id is not None:
            stmt = stmt.where(Attendance.id != attendance_id)

        result = await self.session.execute(stmt)
        other_attendances = result.scalars().all()

        req_in = _ensure_utc(check_in)
        req_out = _ensure_utc(check_out)

        # Type narrowing for Pylance:
        if req_in is None:
            return

        # req_in と req_out が不整合の場合 (退勤が出勤より前)
        if req_out is not None and req_out <= req_in:
            raise KintBadRequestError(
                code="INVALID_DATETIME_RANGE",
                message="退勤時刻は出勤時刻よりも後の時刻を指定してください。",
            )

        if req_out is not None and (req_out - req_in).total_seconds() > 7 * 24 * 3600:
            raise KintBadRequestError(
                code="ATTENDANCE_RANGE_TOO_LARGE",
                message="出勤日時から退勤日時までの期間が長すぎます（最大7日間）。退勤日付をご確認ください。",
            )

        for other in other_attendances:
            # 手動設定レコードの場合は手動勤務時間、自動の場合は打刻時間を対象とする
            other_in = _ensure_utc(
                other.work_start if other.is_manual_work_time else other.check_in
            )
            other_out = _ensure_utc(
                other.work_end if other.is_manual_work_time else other.check_out
            )

            # other_in も念のため None の場合はスキップ
            if other_in is None:
                continue

            # 重複判定ロジック
            overlap = False
            if req_out is not None and other_out is not None:
                if req_in < other_out and other_in < req_out:
                    overlap = True
            elif req_out is not None and other_out is None:
                if other_in < req_out:
                    overlap = True
            elif req_out is None and other_out is not None:
                if req_in < other_out:
                    overlap = True
            else:
                # 両方とも open-ended
                overlap = True

            if overlap:
                # ユーザーフレンドリーなエラーメッセージ（ローカル時刻 JST +09:00 に変換）
                from datetime import timedelta, timezone

                JST = timezone(timedelta(hours=9))
                local_in = other_in.astimezone(JST)
                local_out = other_out.astimezone(JST) if other_out else None

                in_str = local_in.strftime("%Y-%m-%d %H:%M:%S")
                if local_out is None:
                    out_str = "未退勤"
                elif local_out.date() == local_in.date():
                    out_str = local_out.strftime("%H:%M:%S")
                else:
                    out_str = local_out.strftime("%Y-%m-%d %H:%M:%S")

                raise KintBadRequestError(
                    code="ATTENDANCE_OVERLAP",
                    message=(
                        f"指定された時間帯は、別の勤怠記録 ({in_str} 〜 {out_str}) "
                        "と重複しています。"
                    ),
                )

    async def list_attendances(
        self,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        user_id: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> AttendanceListResponse:
        """条件で絞り込んだ勤怠一覧を返す。"""
        query = select(Attendance)
        if from_date is not None:
            query = query.where(Attendance.work_date >= from_date)
        if to_date is not None:
            query = query.where(Attendance.work_date <= to_date)
        if user_id is not None:
            query = query.where(Attendance.user_id == user_id)

        count_result = await self.session.execute(
            select(func.count()).select_from(query.subquery())
        )
        total = count_result.scalar_one()

        query = (
            query.order_by(Attendance.work_date.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self.session.execute(query)
        rows = result.scalars().all()

        return AttendanceListResponse(
            items=[AttendanceRecord.model_validate(r) for r in rows],
            page=page,
            page_size=page_size,
            total=total,
        )

    async def patch_attendance(
        self,
        attendance_id: str,
        patch: AttendancePatchRequest,
        actor: User,
    ) -> AttendanceRecord:
        """勤怠記録を修正し、変更履歴を同一トランザクションで保存する。"""
        result = await self.session.execute(
            select(Attendance).where(Attendance.id == attendance_id)
        )
        attendance = result.scalar_one_or_none()
        if attendance is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND",
                message=f"勤怠記録 '{attendance_id}' が見つかりません",
            )

        # 締め（ロック）チェック
        if await self.is_date_locked(attendance.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、変更できません。",
            )

        now = datetime.now(tz=UTC)
        before_check_in = attendance.check_in
        before_check_out = attendance.check_out
        before_work_start = attendance.work_start
        before_work_end = attendance.work_end

        if patch.edit_mode == "auto" or patch.reset_to_auto:
            attendance.is_manual_work_time = False
            attendance.work_start = None
            attendance.work_end = None
        elif patch.edit_mode == "punch":
            attendance.check_in = patch.check_in
            attendance.check_out = patch.check_out
            attendance.is_manual_work_time = False
            attendance.work_start = None
            attendance.work_end = None
        else:  # "work"
            attendance.work_start = patch.work_start
            attendance.work_end = patch.work_end
            # check_in/check_out にも同じ値をセットする（CSV出力等で打刻時刻が必要なため）
            attendance.check_in = patch.work_start
            attendance.check_out = patch.work_end
            attendance.is_manual_work_time = True

        # 重複勤務時間のチェック
        check_in_for_overlap = (
            attendance.work_start if attendance.is_manual_work_time else attendance.check_in
        )
        check_out_for_overlap = (
            attendance.work_end if attendance.is_manual_work_time else attendance.check_out
        )
        await self._check_overlap(
            user_id=attendance.user_id,
            attendance_id=attendance.id,
            check_in=check_in_for_overlap,
            check_out=check_out_for_overlap,
        )

        attendance.updated_reason = patch.reason
        if "remarks" in patch.model_fields_set:
            attendance.remarks = patch.remarks
        attendance.last_updated_by_user_id = actor.id
        attendance.last_updated_at = now

        await self.session.flush()

        # BE-04: 修正時も監査ログを同一トランザクションで保存する
        log = AttendanceChangeLog(
            id=str(uuid.uuid4()),
            attendance_id=attendance.id,
            actor_user_id=actor.id,
            actor_role=actor.role,
            before_check_in=before_check_in,
            before_check_out=before_check_out,
            after_check_in=attendance.check_in,
            after_check_out=attendance.check_out,
            before_work_start=before_work_start,
            before_work_end=before_work_end,
            after_work_start=attendance.work_start,
            after_work_end=attendance.work_end,
            reason=patch.reason,
            changed_at=now,
        )
        self.session.add(log)
        await self.session.commit()

        return AttendanceRecord.model_validate(attendance)

    async def update_break_minutes(
        self,
        attendance_id: str,
        patch: AttendanceBreakUpdateRequest,
        actor: User,
    ) -> AttendanceRecord:
        """休憩時間を追加・更新し、変更履歴を保存する。"""
        result = await self.session.execute(
            select(Attendance).where(Attendance.id == attendance_id)
        )
        attendance = result.scalar_one_or_none()
        if attendance is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND",
                message=f"勤怠記録 '{attendance_id}' が見つかりません",
            )

        # 締め（ロック）チェック
        if await self.is_date_locked(attendance.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、変更できません。",
            )

        if actor.role != "admin" and attendance.user_id != actor.id:
            raise KintForbiddenError(
                code="FORBIDDEN",
                message="他人の勤怠の休憩時間は変更できません。",
            )

        now = datetime.now(tz=UTC)
        attendance.break_minutes = patch.break_minutes
        attendance.updated_reason = patch.reason
        attendance.last_updated_by_user_id = actor.id
        attendance.last_updated_at = now

        await self.session.flush()

        # 監査ログを記録
        log = AttendanceChangeLog(
            id=str(uuid.uuid4()),
            attendance_id=attendance.id,
            actor_user_id=actor.id,
            actor_role=actor.role,
            before_check_in=attendance.check_in,
            before_check_out=attendance.check_out,
            after_check_in=attendance.check_in,
            after_check_out=attendance.check_out,
            before_work_start=attendance.work_start,
            before_work_end=attendance.work_end,
            after_work_start=attendance.work_start,
            after_work_end=attendance.work_end,
            reason=patch.reason,
            changed_at=now,
        )
        self.session.add(log)
        await self.session.commit()

        return AttendanceRecord.model_validate(attendance)

    async def get_history(self, attendance_id: str) -> AttendanceHistoryResponse:
        """指定勤怠の変更履歴一覧を返す。"""
        # 勤怠レコードの存在確認
        exists_result = await self.session.execute(
            select(Attendance.id).where(Attendance.id == attendance_id)
        )
        if exists_result.scalar_one_or_none() is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND",
                message=f"勤怠記録 '{attendance_id}' が見つかりません",
            )

        result = await self.session.execute(
            select(AttendanceChangeLog)
            .where(AttendanceChangeLog.attendance_id == attendance_id)
            .order_by(AttendanceChangeLog.changed_at.asc())
        )
        logs = result.scalars().all()

        def _ensure_utc(dt: datetime | None) -> datetime | None:
            if dt is None:
                return None
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt

        items = [
            AttendanceHistoryEntry(
                id=log.id,
                attendance_id=log.attendance_id,
                actor_user_id=log.actor_user_id,
                actor_role=log.actor_role,  # type: ignore[arg-type]
                changed_at=_ensure_utc(log.changed_at),  # type: ignore[arg-type]
                before=AttendanceHistorySnapshot(
                    check_in=_ensure_utc(log.before_check_in),
                    check_out=_ensure_utc(log.before_check_out),
                    work_start=_ensure_utc(log.before_work_start),
                    work_end=_ensure_utc(log.before_work_end),
                ),
                after=AttendanceHistorySnapshot(
                    check_in=_ensure_utc(log.after_check_in),
                    check_out=_ensure_utc(log.after_check_out),
                    work_start=_ensure_utc(log.after_work_start),
                    work_end=_ensure_utc(log.after_work_end),
                ),
                reason=log.reason,
            )
            for log in logs
        ]
        return AttendanceHistoryResponse(items=items, total=len(items))

    async def get_monthly_history(
        self, year_month: str, user_id: str | None = None
    ) -> MonthlyAttendanceHistoryResponse:
        """指定した年月の勤怠変更履歴一覧を返します（changed_at 降順）。

        user_id が指定されている場合は対象ユーザーのみ、None の場合は対象月全体の全ユーザーが対象。
        """
        try:
            year, month = map(int, year_month.split("-"))
            last_day = calendar.monthrange(year, month)[1]
            start_date = date(year, month, 1)
            end_date = date(year, month, last_day)
        except Exception as e:
            raise KintBadRequestError(
                code="INVALID_YEAR_MONTH",
                message=f"無効な年月フォーマットです: {year_month} (YYYY-MM)",
            ) from e

        from sqlalchemy.orm import aliased

        ActorUser = aliased(User, name="actor_user")
        TargetUser = aliased(User, name="target_user")

        stmt = (
            select(
                AttendanceChangeLog,
                Attendance.work_date,
                TargetUser.id.label("target_user_id"),
                TargetUser.name.label("target_user_name"),
                TargetUser.full_name.label("target_user_full_name"),
                ActorUser.name.label("actor_name"),
                ActorUser.full_name.label("actor_full_name"),
            )
            .join(Attendance, AttendanceChangeLog.attendance_id == Attendance.id)
            .join(TargetUser, Attendance.user_id == TargetUser.id)
            .outerjoin(ActorUser, AttendanceChangeLog.actor_user_id == ActorUser.id)
            .where(
                Attendance.work_date >= start_date,
                Attendance.work_date <= end_date,
            )
        )

        if user_id:
            stmt = stmt.where(Attendance.user_id == user_id)

        stmt = stmt.order_by(AttendanceChangeLog.changed_at.desc())

        result = await self.session.execute(stmt)
        rows = result.all()

        def _ensure_utc(dt: datetime | None) -> datetime | None:
            if dt is None:
                return None
            return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt

        items = []
        for log, work_date, t_id, t_name, t_full_name, a_name, a_full_name in rows:
            actor_name_str = a_name if a_name else (log.actor_user_id or "system")
            items.append(
                MonthlyAttendanceHistoryItem(
                    id=log.id,
                    attendance_id=log.attendance_id,
                    work_date=work_date,
                    target_user_id=t_id,
                    target_user_name=t_name or "",
                    target_user_full_name=t_full_name,
                    actor_user_id=log.actor_user_id,
                    actor_name=actor_name_str,
                    actor_full_name=a_full_name,
                    actor_role=log.actor_role,  # type: ignore[arg-type]
                    changed_at=_ensure_utc(log.changed_at),  # type: ignore[arg-type]
                    before=AttendanceHistorySnapshot(
                        check_in=_ensure_utc(log.before_check_in),
                        check_out=_ensure_utc(log.before_check_out),
                        work_start=_ensure_utc(log.before_work_start),
                        work_end=_ensure_utc(log.before_work_end),
                    ),
                    after=AttendanceHistorySnapshot(
                        check_in=_ensure_utc(log.after_check_in),
                        check_out=_ensure_utc(log.after_check_out),
                        work_start=_ensure_utc(log.after_work_start),
                        work_end=_ensure_utc(log.after_work_end),
                    ),
                    reason=log.reason,
                )
            )

        return MonthlyAttendanceHistoryResponse(items=items, total=len(items))

    async def _calculate_period_data(
        self, from_date: date, to_date: date, user_id: str | None = None
    ) -> tuple[
        list[tuple[User, AttendanceMonthlySummary, list[DailyAttendanceDetail]]],
        dict[tuple[str, date], list[Attendance]],
    ]:
        """指定した期間の、対象ユーザー（または全員）のサマリーと日次明細を計算する。"""
        # JSTにおける今日の日付を取得（未来のシフトを「出勤予定」とする判定用）
        from datetime import timedelta, timezone

        JST = timezone(timedelta(hours=9))
        today = datetime.now(JST).date()

        # アラート設定の取得
        settings = await SettingsService(self.session).get_all()
        alert_rules = settings.attendance_alert_rules

        def _evaluate_rule(val, op: str, threshold) -> bool:
            if op == "<":
                return val < threshold
            elif op == "<=":
                return val <= threshold
            elif op == ">":
                return val > threshold
            elif op == ">=":
                return val >= threshold
            return False

        # 1. ユーザーの取得 (アクティブなユーザーのみ)
        user_query = select(User).where(User.is_active == 1, User.role == "employee")
        if user_id is not None:
            user_query = user_query.where(User.id == user_id)
        user_result = await self.session.execute(user_query)
        users = user_result.scalars().all()

        # 2. 勤怠レコードの一括取得
        att_query = select(Attendance).where(
            Attendance.work_date >= from_date,
            Attendance.work_date <= to_date,
        )
        if user_id is not None:
            att_query = att_query.where(Attendance.user_id == user_id)
        att_result = await self.session.execute(att_query)
        attendances = att_result.scalars().all()

        # 3. シフトの一括取得
        shift_query = select(Shift).where(
            Shift.shift_date >= from_date,
            Shift.shift_date <= to_date,
        )
        if user_id is not None:
            shift_query = shift_query.where(Shift.user_id == user_id)
        shift_result = await self.session.execute(shift_query)
        shifts = shift_result.scalars().all()

        # 3.5. アラート確認済履歴の一括取得
        ack_query = select(AttendanceAlertAcknowledgment).where(
            AttendanceAlertAcknowledgment.date >= from_date,
            AttendanceAlertAcknowledgment.date <= to_date,
        )
        if user_id is not None:
            ack_query = ack_query.where(AttendanceAlertAcknowledgment.user_id == user_id)
        ack_result = await self.session.execute(ack_query)
        acknowledgments = ack_result.scalars().all()

        # 4. ユーザーごとにマージ（1日に複数回打刻をサポートするためにリストで保持）
        att_map: dict[tuple[str, date], list[Attendance]] = {}
        for att in attendances:
            key = (att.user_id, att.work_date)
            if key not in att_map:
                att_map[key] = []
            att_map[key].append(att)

        shift_map = {}
        for shift in shifts:
            key = (shift.user_id, shift.shift_date)
            if key not in shift_map:
                shift_map[key] = []
            shift_map[key].append(shift)

        ack_map: set[tuple[str, date, str]] = set()
        for ack in acknowledgments:
            ack_map.add((ack.user_id, ack.date, ack.rule_id))

        results = []
        for user in users:
            daily_details = []
            prescribed_days = 0
            working_days = 0
            total_requested_hours = 0.0
            total_working_hours = 0.0
            total_overtime_hours = 0.0
            late_count = 0
            early_leave_count = 0
            absence_days = 0
            incomplete_days = 0
            alert_count = 0
            unacknowledged_alert_count = 0
            weekly_working_days = 0
            weekly_working_minutes = 0

            # from_date から to_date まで走査
            curr_date = from_date
            while curr_date <= to_date:
                day_atts = att_map.get((user.id, curr_date), [])
                day_shifts = shift_map.get((user.id, curr_date), [])
                day_shifts = sorted(day_shifts, key=lambda s: s.start_time)

                has_shift = len(day_shifts) > 0
                is_holiday = not has_shift and len(day_atts) == 0

                shift_start = day_shifts[0].start_time if day_shifts else None
                shift_end = day_shifts[-1].end_time if day_shifts else None

                # 全打刻中の最初出勤と最終退勤を抽出
                check_ins = [a.check_in for a in day_atts if a.check_in is not None]
                check_outs = [a.check_out for a in day_atts if a.check_out is not None]

                check_in = min(check_ins) if check_ins else None
                check_out = max(check_outs) if check_outs else None

                def ensure_utc(dt: datetime | None) -> datetime | None:
                    if dt is None:
                        return None
                    if dt.tzinfo is None:
                        return dt.replace(tzinfo=UTC)
                    return dt.astimezone(UTC)

                # 全てを UTC に正規化
                check_in_utc = ensure_utc(check_in)
                check_out_utc = ensure_utc(check_out)
                shift_start_utc = ensure_utc(shift_start)
                shift_end_utc = ensure_utc(shift_end)

                # 勤務時間（丸め後の出退勤時刻、または手動設定の時刻）を計算
                calculated_ins = []
                calculated_outs = []
                for a in day_atts:
                    if a.is_manual_work_time:
                        if a.work_start is not None:
                            calculated_ins.append(ensure_utc(a.work_start))
                        if a.work_end is not None:
                            calculated_outs.append(ensure_utc(a.work_end))
                    else:
                        c_in, c_out = calculate_working_time(
                            ensure_utc(a.check_in),
                            ensure_utc(a.check_out),
                            shift_start_utc,
                            shift_end_utc,
                            a.overtime_reason,
                        )
                        if c_in is not None:
                            calculated_ins.append(c_in)
                        if c_out is not None:
                            calculated_outs.append(c_out)

                calc_check_in = min(calculated_ins) if calculated_ins else None
                calc_check_out = max(calculated_outs) if calculated_outs else None

                working_hours = 0.0
                overtime_hours = 0.0

                # 実労働時間の計算（全ての打刻セグメントの勤務時間を合算）
                for a in day_atts:
                    if a.is_manual_work_time:
                        if a.work_start and a.work_end:
                            working_hours += (
                                ensure_utc(a.work_end) - ensure_utc(a.work_start)
                            ).total_seconds() / 3600.0
                    else:
                        if a.check_in and a.check_out:
                            a_cin_utc = ensure_utc(a.check_in)
                            a_cout_utc = ensure_utc(a.check_out)
                            c_in, c_out = calculate_working_time(
                                a_cin_utc,
                                a_cout_utc,
                                shift_start_utc,
                                shift_end_utc,
                                a.overtime_reason,
                            )
                            if c_in and c_out:
                                working_hours += (c_out - c_in).total_seconds() / 3600.0

                    if a.break_minutes > 0:
                        working_hours -= a.break_minutes / 60.0

                if working_hours < 0:
                    working_hours = 0.0
                daily_working_minutes = round(working_hours * 60)

                # 時間外労働時間の算出
                if has_shift and shift_end_utc and calc_check_out:
                    if calc_check_out > shift_end_utc:
                        overtime_hours = (calc_check_out - shift_end_utc).total_seconds() / 3600.0
                elif not has_shift and calc_check_in and calc_check_out:
                    if working_hours > 8.0:
                        overtime_hours = working_hours - 8.0

                # 遅刻／早退の判定（勤務時間の出退勤時刻に基づく）
                is_late = False
                is_early = False

                if has_shift and shift_start_utc and calc_check_in:
                    if calc_check_in > shift_start_utc:
                        is_late = True

                if has_shift and shift_end_utc and calc_check_out:
                    if calc_check_out < shift_end_utc:
                        is_early = True

                # ステータスの決定（未退勤の打刻が1つでもあれば不整合。ただし手動で勤務時間が設定されている場合はそちらのNULL/非NULL状態に基づく）
                has_incomplete_punch = False
                if len(day_atts) > 0:
                    # 全て手動設定レコードなら、手動の開始/終了のいずれかがNULLの場合に不整合とみなす
                    # 一つでも自動設定レコードが含まれるなら、従来通りcheck_outがNULLのものを不整合とする
                    has_manual = any(a.is_manual_work_time for a in day_atts)
                    if has_manual:
                        # 手動設定されている場合で、work_startがありwork_endがない、またはその逆がある場合
                        has_incomplete_punch = any(
                            (a.work_start is not None and a.work_end is None)
                            or (
                                a.check_in is not None
                                and a.check_out is None
                                and not a.is_manual_work_time
                            )
                            for a in day_atts
                        )
                    else:
                        has_incomplete_punch = any(
                            a.check_in is not None and a.check_out is None for a in day_atts
                        )

                if len(day_atts) > 0 and has_incomplete_punch:
                    if curr_date == today:
                        status = "working"
                    else:
                        status = "incomplete"
                elif has_shift and len(day_atts) == 0:
                    status = "absence" if curr_date <= today else "scheduled"
                elif has_shift and is_late and is_early:
                    status = "late_and_early"
                elif has_shift and is_late:
                    status = "late"
                elif has_shift and is_early:
                    status = "early_leave"
                elif len(day_atts) > 0:
                    status = "normal"
                else:
                    status = "off_duty"

                # サマリー集計用の加算
                if has_shift:
                    prescribed_days += 1
                if len(day_atts) > 0:
                    # 勤務時間の削除（work_start/work_endがNULLかつ手動設定）された日は、出勤日数から除外する
                    is_deleted_work = any(
                        a.is_manual_work_time and a.work_start is None and a.work_end is None
                        for a in day_atts
                    )
                    if not is_deleted_work:
                        working_days += 1
                total_working_hours += working_hours
                total_overtime_hours += overtime_hours

                if status == "incomplete":
                    incomplete_days += 1
                elif status == "absence":
                    absence_days += 1
                elif status == "late_and_early":
                    late_count += 1
                    early_leave_count += 1
                elif status == "late":
                    late_count += 1
                elif status == "early_leave":
                    early_leave_count += 1

                # ユニークな打刻ソースの結合
                sources = sorted(list(set(a.source for a in day_atts if a.source)))
                source = ", ".join(sources) if sources else None

                is_valid_work = len(day_atts) > 0 and not has_incomplete_punch

                daily_alerts = []
                for rule in alert_rules:
                    if rule.target == "check_in_time" and calc_check_in:
                        cin_jst = calc_check_in.astimezone(JST).strftime("%H:%M")
                        if _evaluate_rule(cin_jst, rule.operator, str(rule.threshold_value)):
                            is_ack = (user.id, curr_date, rule.id) in ack_map
                            daily_alerts.append(
                                AlertResult(
                                    rule_id=rule.id, message=rule.message, is_acknowledged=is_ack
                                )
                            )
                            alert_count += 1
                            if not is_ack:
                                unacknowledged_alert_count += 1
                    elif rule.target == "check_out_time" and calc_check_out:
                        cout_jst = calc_check_out.astimezone(JST).strftime("%H:%M")
                        if _evaluate_rule(cout_jst, rule.operator, str(rule.threshold_value)):
                            is_ack = (user.id, curr_date, rule.id) in ack_map
                            daily_alerts.append(
                                AlertResult(
                                    rule_id=rule.id, message=rule.message, is_acknowledged=is_ack
                                )
                            )
                            alert_count += 1
                            if not is_ack:
                                unacknowledged_alert_count += 1
                    elif rule.target == "daily_working_hours" and is_valid_work:
                        if _evaluate_rule(
                            daily_working_minutes,
                            rule.operator,
                            round(float(rule.threshold_value) * 60, 6),
                        ):
                            is_ack = (user.id, curr_date, rule.id) in ack_map
                            daily_alerts.append(
                                AlertResult(
                                    rule_id=rule.id, message=rule.message, is_acknowledged=is_ack
                                )
                            )
                            alert_count += 1
                            if not is_ack:
                                unacknowledged_alert_count += 1

                if is_valid_work or (has_shift and len(day_atts) > 0 and not is_deleted_work):
                    # is_deleted_work は line 1125 付近で計算されている。
                    # ここでは is_valid_work であれば確実に勤務日
                    pass

                # 週間集計
                if len(day_atts) > 0 and not is_deleted_work:
                    weekly_working_days += 1
                weekly_working_minutes += daily_working_minutes

                weekly_alerts = []
                is_sunday = curr_date.weekday() == 6
                is_last_day = curr_date == to_date

                if is_sunday or is_last_day:
                    for rule in alert_rules:
                        if rule.target == "weekly_working_days":
                            if _evaluate_rule(
                                weekly_working_days, rule.operator, float(rule.threshold_value)
                            ):
                                is_ack = (user.id, curr_date, rule.id) in ack_map
                                weekly_alerts.append(
                                    AlertResult(
                                        rule_id=rule.id,
                                        message=rule.message,
                                        is_acknowledged=is_ack,
                                    )
                                )
                                alert_count += 1
                                if not is_ack:
                                    unacknowledged_alert_count += 1
                        elif rule.target == "weekly_working_hours":
                            if _evaluate_rule(
                                weekly_working_minutes,
                                rule.operator,
                                round(float(rule.threshold_value) * 60, 6),
                            ):
                                is_ack = (user.id, curr_date, rule.id) in ack_map
                                weekly_alerts.append(
                                    AlertResult(
                                        rule_id=rule.id,
                                        message=rule.message,
                                        is_acknowledged=is_ack,
                                    )
                                )
                                alert_count += 1
                                if not is_ack:
                                    unacknowledged_alert_count += 1
                    weekly_working_days = 0
                    weekly_working_minutes = 0

                # 1日の中のすべての打刻ペアを時系列順（check_in昇順）に整理して格納
                sorted_atts = sorted(
                    day_atts,
                    key=lambda a: (
                        a.check_in
                        if a.check_in
                        else (a.work_start if a.work_start else datetime.max.replace(tzinfo=UTC))
                    ),
                )
                punches = []
                for a in sorted_atts:
                    p_cin = ensure_utc(a.check_in)
                    p_cout = ensure_utc(a.check_out)
                    if a.is_manual_work_time:
                        p_calc_in = ensure_utc(a.work_start)
                        p_calc_out = ensure_utc(a.work_end)
                    else:
                        p_calc_in, p_calc_out = calculate_working_time(
                            p_cin, p_cout, shift_start_utc, shift_end_utc, a.overtime_reason
                        )
                    punches.append(
                        PunchPeriod(
                            attendance_id=a.id,
                            check_in=p_cin,
                            check_out=p_cout,
                            calculated_check_in=p_calc_in,
                            calculated_check_out=p_calc_out,
                            source=a.source,
                            overtime_reason=a.overtime_reason,
                            remarks=a.remarks,
                            device_name=a.device_name,
                            is_manual_work_time=a.is_manual_work_time,
                            break_minutes=a.break_minutes,
                        )
                    )

                # attendance_id: その日の最初の打刻レコードのIDを使用（修正申請用）
                attendance_id = sorted_atts[0].id if sorted_atts else None
                is_auto_completed = any(a.is_auto_completed for a in day_atts)
                is_manual_day = any(a.is_manual_work_time for a in day_atts)

                detail = DailyAttendanceDetail(
                    work_date=curr_date,
                    attendance_id=attendance_id,
                    has_shift=has_shift,
                    is_holiday=is_holiday,
                    shift_start=shift_start_utc,
                    shift_end=shift_end_utc,
                    check_in=check_in_utc,
                    check_out=check_out_utc,
                    calculated_check_in=calc_check_in,
                    calculated_check_out=calc_check_out,
                    working_hours=round(working_hours, 2) if is_valid_work else None,
                    overtime_hours=round(overtime_hours, 2) if overtime_hours > 0 else 0.0,
                    status=status,
                    source=source,
                    device_name=sorted_atts[0].device_name if sorted_atts else None,
                    remarks=sorted_atts[0].remarks if sorted_atts else None,
                    break_minutes=sum(a.break_minutes for a in day_atts) if day_atts else 0,
                    is_auto_completed=is_auto_completed,
                    is_manual_work_time=is_manual_day,
                    punches=punches,
                    shifts=[
                        ShiftPeriod(
                            start_time=ensure_utc(s.start_time),  # type: ignore[arg-type]
                            end_time=ensure_utc(s.end_time),  # type: ignore[arg-type]
                        )
                        for s in day_shifts
                    ],
                    daily_alerts=daily_alerts,
                    weekly_alerts=weekly_alerts,
                )
                daily_details.append(detail)
                curr_date += timedelta(days=1)

            # サマリーを作成（申請勤務時間は総勤務時間(単純合計)を30分切り上げ計上）
            total_working_hours = round(total_working_hours, 2)
            total_requested_hours = math.ceil(round(total_working_hours * 60, 4) / 30.0) * 0.5
            total_requested_hours = round(total_requested_hours, 2)

            summary = AttendanceMonthlySummary(
                user_id=user.id,
                user_name=user.name,
                full_name=user.full_name,
                worker_id=user.worker_id,
                email=user.email,
                prescribed_days=prescribed_days,
                working_days=working_days,
                total_working_hours=total_working_hours,
                total_requested_hours=total_requested_hours,
                total_overtime_hours=round(total_overtime_hours, 2),
                late_count=late_count,
                early_leave_count=early_leave_count,
                absence_days=absence_days,
                incomplete_days=incomplete_days,
                alert_count=alert_count,
                unacknowledged_alert_count=unacknowledged_alert_count,
                yearly_working_hours=0.0,
            )

            results.append((user, summary, daily_details))

        return results, att_map

    async def _calculate_monthly_data(
        self, year_month: str, user_id: str | None = None
    ) -> tuple[
        list[tuple[User, AttendanceMonthlySummary, list[DailyAttendanceDetail]]],
        dict[tuple[str, date], list[Attendance]],
    ]:
        """指定した年月の、対象ユーザー（または全員）のサマリーと日次明細を計算する。"""
        try:
            year, month = map(int, year_month.split("-"))
            _, last_day = calendar.monthrange(year, month)
        except ValueError:
            raise ValueError("年月は YYYY-MM 形式で指定してください。")

        from_date = date(year, month, 1)
        to_date = date(year, month, last_day)

        data, att_map = await self._calculate_period_data(from_date, to_date, user_id=user_id)

        # 4月からの累計勤務時間の計算 (日本の一般的な年度開始月)
        if month >= 4:
            start_of_fiscal_year = date(year, 4, 1)
        else:
            start_of_fiscal_year = date(year - 1, 4, 1)
        yearly_data, _ = await self._calculate_period_data(
            start_of_fiscal_year, to_date, user_id=user_id
        )
        yearly_hours_map = {
            summary.user_id: summary.total_requested_hours for _, summary, _ in yearly_data
        }

        # 累計勤務時間を当月のサマリーにマージ
        for _, summary, _ in data:
            summary.yearly_working_hours = yearly_hours_map.get(summary.user_id, 0.0)

        return data, att_map

    async def send_monthly_attendance_reports(
        self,
        target_date: date | None = None,
        year_month: str | None = None,
        user_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """月次通知メール送信処理（自動バッチおよび手動送信兼用）。

        管理者（role == 'admin'）は送信対象外。
        user_ids が指定されている場合は指定ユーザーのみ、未指定/空の場合は全員（admin除く）を対象とする。
        """
        import calendar
        import logging
        from datetime import timedelta, timezone

        from kint.services.mailer import MailAdapter

        logger = logging.getLogger(__name__)

        if year_month:
            year, month = map(int, year_month.split("-"))
        elif target_date:
            year = target_date.year
            month = target_date.month
        else:
            JST = timezone(timedelta(hours=9))
            now = datetime.now(JST)
            year = now.year
            month = now.month

        _, last_day = calendar.monthrange(year, month)

        # 対象月の期間
        start_of_month = date(year, month, 1)
        end_of_month = date(year, month, last_day)

        # 4月からの累計期間 (日本の一般的な年度開始月)
        if month >= 4:
            start_of_fiscal_year = date(year, 4, 1)
        else:
            start_of_fiscal_year = date(year - 1, 4, 1)

        # 1. 対象月（当月）のサマリー計算
        monthly_data, _ = await self._calculate_period_data(start_of_month, end_of_month)

        # 2. 4月からの累計サマリー計算
        yearly_data, _ = await self._calculate_period_data(start_of_fiscal_year, end_of_month)

        # ユーザーIDごとの累計勤務時間をマップにする（申請勤務時間の合計・切り上げ後）
        yearly_hours_map = {
            summary.user_id: summary.total_requested_hours for _, summary, _ in yearly_data
        }

        mailer = MailAdapter()

        # システム設定からサイト名・レポートメールテンプレートを取得
        settings_service = SettingsService(self.session)
        current_settings = await settings_service.get_all()
        site_name = current_settings.site_name
        subject_template = current_settings.monthly_report_subject
        body_template = current_settings.monthly_report_body

        sent_count = 0
        failed_count = 0
        skipped_count = 0
        total_target = 0
        failed_users: list[dict[str, Any]] = []

        user_id_set = set(user_ids) if user_ids else None

        # 3. 各従業員へのメール送信
        for user, summary, _ in monthly_data:
            # 管理者 (admin) は除外する
            if user.role == "admin":
                logger.debug(
                    "ユーザー %s (%s) は管理者のため、月次レポート通知から除外します。",
                    user.name,
                    user.id,
                )
                continue

            if user_id_set is not None and user.id not in user_id_set:
                continue

            total_target += 1

            if not user.email:
                logger.warning(
                    "ユーザー %s (%s) のメールアドレスが未登録のため、"
                    "月次レポートを送信できませんでした。",
                    user.name,
                    user.id,
                )
                skipped_count += 1
                failed_users.append(
                    {
                        "user_id": user.id,
                        "name": user.name,
                        "full_name": user.full_name,
                        "email": user.email,
                        "reason": "メールアドレス未設定のためスキップされました",
                    }
                )
                continue

            yearly_hours = yearly_hours_map.get(user.id, 0.0)
            user_display_name = user.full_name or user.name

            replacements = {
                "{user_name}": user_display_name,
                "{user_full_name}": user_display_name,
                "{site_name}": site_name,
                "{year}": str(year),
                "{month}": str(month),
                "{last_day}": str(last_day),
                "{working_days}": str(summary.working_days),
                "{total_requested_hours}": format_to_h_mm(summary.total_requested_hours),
                "{total_working_hours}": format_to_h_mm(summary.total_working_hours),
                "{yearly_hours}": format_to_h_mm(yearly_hours),
                "{app_base_url}": env_settings.app_base_url,
                "{site_url}": env_settings.app_base_url,
            }

            subject = subject_template
            for k, v in replacements.items():
                subject = subject.replace(k, v)

            body = body_template
            for k, v in replacements.items():
                body = body.replace(k, v)

            try:
                mailer.send_email(user.email, subject, body, sender_name=site_name)
                logger.info(
                    "ユーザー %s (%s) への月次レポート送信が完了しました。",
                    user.name,
                    user.email,
                )
                sent_count += 1
            except Exception as e:
                logger.error(
                    "ユーザー %s (%s) への月次レポート送信に失敗しました: %s",
                    user.name,
                    user.email,
                    e,
                )
                failed_count += 1
                failed_users.append(
                    {
                        "user_id": user.id,
                        "name": user.name,
                        "full_name": user.full_name,
                        "email": user.email,
                        "reason": f"送信エラー: {e}",
                    }
                )

        formatted_ym = f"{year:04d}-{month:02d}"
        return {
            "sent_count": sent_count,
            "failed_count": failed_count,
            "skipped_count": skipped_count,
            "total_target": total_target,
            "year_month": formatted_ym,
            "failed_users": failed_users,
        }

    async def get_monthly_summaries(
        self, year_month: str, user_id: str | None = None
    ) -> list[AttendanceMonthlySummary]:
        """指定した年月の、対象ユーザー（または全員）の月次サマリー一覧を返す。"""
        data, _ = await self._calculate_monthly_data(year_month, user_id=user_id)
        return [summary for _, summary, _ in data]

    async def get_monthly_detail(
        self, year_month: str, user_id: str
    ) -> AttendanceMonthlyDetailResponse:
        """指定した年月の、特定ユーザーの日別詳細とサマリーを返す。"""
        data, _ = await self._calculate_monthly_data(year_month, user_id=user_id)
        if not data:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザーID '{user_id}' が見つかりません、またはアクティブではありません",
            )
        _, summary, daily_details = data[0]
        is_locked = await self.is_month_locked(year_month)
        return AttendanceMonthlyDetailResponse(
            user_id=user_id,
            year_month=year_month,
            summary=summary,
            days=daily_details,
            is_locked=is_locked,
        )

    async def export_csv(self, year_month: str, scope: str = "detailed") -> bytes:
        """指定した年月の勤怠データをCSVフォーマットでエクスポートする。文字コードはBOM付きUTF-8(utf-8-sig)。"""
        data, att_map = await self._calculate_monthly_data(year_month)

        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")

        if scope == "summary":
            writer.writerow(
                [
                    "対象月",
                    "ユーザーID",
                    "表示名",
                    "氏名",
                    "所定労働日数",
                    "実出勤日数",
                    "申請勤務時間",
                    "実勤務時間",
                    "総勤務時間(4月〜)",
                    "時間外労働時間",
                    "遅刻回数",
                    "早退回数",
                    "欠勤日数",
                    "打刻エラー日数",
                ]
            )
            for _, summary, _ in data:
                writer.writerow(
                    [
                        year_month,
                        summary.user_id,
                        summary.user_name,
                        summary.full_name,
                        summary.prescribed_days,
                        summary.working_days,
                        format_to_h_mm(summary.total_requested_hours),
                        format_to_h_mm(summary.total_working_hours),
                        format_to_h_mm(summary.yearly_working_hours or 0.0),
                        format_to_h_mm(summary.total_overtime_hours),
                        summary.late_count,
                        summary.early_leave_count,
                        summary.absence_days,
                        summary.incomplete_days,
                    ]
                )
        else:
            writer.writerow(
                [
                    "日付",
                    "表示名",
                    "氏名",
                    "シフト開始時刻",
                    "シフト終了時刻",
                    "出勤打刻",
                    "退勤打刻",
                    "出勤",
                    "退勤",
                    "勤務時間",
                    "休憩時間(分)",
                    "勤怠ステータス",
                    "打刻ソース",
                    "修正理由",
                    "超過理由",
                ]
            )

            def ensure_utc(dt: datetime | None) -> datetime | None:
                if dt is None:
                    return None
                if dt.tzinfo is None:
                    return dt.replace(tzinfo=UTC)
                return dt.astimezone(UTC)

            def fmt_dt(dt: datetime | None) -> str:
                if dt is None:
                    return ""
                dt_utc = ensure_utc(dt)
                if dt_utc is None:
                    return ""
                jst_dt = dt_utc + timedelta(hours=9)
                return jst_dt.strftime("%Y-%m-%d %H:%M:%S")

            for user, _, daily_details in data:
                for day in daily_details:
                    shift_start_str = fmt_dt(day.shift_start)
                    shift_end_str = fmt_dt(day.shift_end)

                    status_labels = {
                        "normal": "正常",
                        "late": "遅刻",
                        "early_leave": "早退",
                        "late_and_early": "遅刻・早退",
                        "absence": "欠勤",
                        "incomplete": "打刻漏れ",
                        "off_duty": "休日",
                        "scheduled": "出勤予定",
                        "working": "勤務中",
                    }
                    status_label = status_labels.get(day.status, day.status)

                    day_atts = att_map.get((user.id, day.work_date), [])
                    max_dt = datetime.max.replace(tzinfo=UTC)
                    sorted_atts = sorted(day_atts, key=lambda a: ensure_utc(a.check_in) or max_dt)

                    if sorted_atts:
                        # 打刻がある場合：各打刻レコード(エントリー)毎に1行ずつ出力する
                        for idx, att in enumerate(sorted_atts):
                            check_in_str = fmt_dt(att.check_in)
                            check_out_str = fmt_dt(att.check_out)

                            # 勤務時間（丸め後の出退勤時刻）を計算
                            att_cin_utc = ensure_utc(att.check_in)
                            att_cout_utc = ensure_utc(att.check_out)
                            day_shift_start_utc = ensure_utc(day.shift_start)
                            day_shift_end_utc = ensure_utc(day.shift_end)

                            if att.is_manual_work_time:
                                calc_cin = ensure_utc(att.work_start)
                                calc_cout = ensure_utc(att.work_end)
                            else:
                                calc_cin, calc_cout = calculate_working_time(
                                    att_cin_utc,
                                    att_cout_utc,
                                    day_shift_start_utc,
                                    day_shift_end_utc,
                                    att.overtime_reason,
                                )

                            # 実労働時間（このエントリー単体、丸め後ベース）
                            working_hours = 0.0
                            if calc_cin and calc_cout:
                                duration = (calc_cout - calc_cin).total_seconds()
                                working_hours = duration / 3600.0

                            if att.break_minutes > 0:
                                working_hours -= att.break_minutes / 60.0

                            if working_hours < 0:
                                working_hours = 0.0

                            # エントリーに特化したステータス
                            # もし att 自体が unfinished (check_out が NULL) なら "打刻漏れ"
                            entry_status_label = status_label
                            if att.check_in and not att.check_out:
                                entry_status_label = "打刻漏れ"

                            writer.writerow(
                                [
                                    day.work_date.strftime("%Y-%m-%d"),
                                    user.name,
                                    user.full_name,
                                    shift_start_str,
                                    shift_end_str,
                                    check_in_str,
                                    check_out_str,
                                    fmt_dt(calc_cin),
                                    fmt_dt(calc_cout),
                                    format_to_h_mm(working_hours),
                                    att.break_minutes if att.break_minutes > 0 else "",
                                    entry_status_label,
                                    att.source if att.source else "",
                                    att.updated_reason if att.updated_reason else "",
                                    att.overtime_reason if att.overtime_reason else "",
                                ]
                            )

        # BOM (\xef\xbb\xbf) を付与して保存
        csv_str = output.getvalue()
        csv_bytes = csv_str.encode("utf-8")
        bom = b"\xef\xbb\xbf"
        return bom + csv_bytes

    async def is_month_locked(self, year_month: str) -> bool:
        """指定した年月（YYYY-MM）が締め（ロック）されているか判定する。"""
        stmt = select(AttendanceLock).where(AttendanceLock.year_month == year_month)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def is_date_locked(self, target_date: date) -> bool:
        """指定した日付が属する年月が締め（ロック）されているか判定する。"""
        year_month = target_date.strftime("%Y-%m")
        return await self.is_month_locked(year_month)

    async def lock_month(self, year_month: str, actor_id: str) -> AttendanceLock:
        """指定した年月を締め（ロック）する。"""
        import re

        if not re.match(r"^\d{4}-\d{2}$", year_month):
            raise KintBadRequestError(
                code="INVALID_YEAR_MONTH", message="年月は YYYY-MM 形式で指定してください。"
            )

        if await self.is_month_locked(year_month):
            raise KintBadRequestError(
                code="ALREADY_LOCKED", message="この年月はすでに締め処理が完了しています。"
            )

        year, month = map(int, year_month.split("-"))
        _, last_day = calendar.monthrange(year, month)
        from_date = date(year, month, 1)
        to_date = date(year, month, last_day)

        # 対象年月の pending 申請を自動的に却下する
        stmt = (
            select(AttendanceCorrectionRequest)
            .join(Attendance)
            .where(
                Attendance.work_date >= from_date,
                Attendance.work_date <= to_date,
                AttendanceCorrectionRequest.status == "pending",
            )
        )
        res = await self.session.execute(stmt)
        pending_requests = res.scalars().all()

        now = datetime.now(tz=UTC)
        for req in pending_requests:
            req.status = "rejected"
            req.approved_by_user_id = actor_id
            req.approval_comment = (
                "当月の締め処理が完了したため、システムにより自動的に却下されました。"
            )
            req.updated_at = now

        lock = AttendanceLock(year_month=year_month, locked_by_user_id=actor_id, locked_at=now)
        self.session.add(lock)
        await self.session.commit()
        return lock

    async def unlock_month(self, year_month: str) -> None:
        """指定した年月の締め（ロック）を解除する。"""
        stmt = select(AttendanceLock).where(AttendanceLock.year_month == year_month)
        result = await self.session.execute(stmt)
        lock = result.scalar_one_or_none()
        if lock is None:
            raise KintNotFoundError(
                code="LOCK_NOT_FOUND", message="指定された年月の締め履歴はありません。"
            )

        await self.session.delete(lock)
        await self.session.commit()

    async def list_locks(self) -> list[AttendanceLock]:
        """締め（ロック）されている年月の一覧を返す。"""
        stmt = select(AttendanceLock).order_by(AttendanceLock.year_month.desc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    # 勤怠修正申請（AttendanceCorrectionRequest）関連メソッド
    # ------------------------------------------------------------------

    async def create_correction_request(
        self, author_id: str, creator_role: str, body: AttendanceCorrectionRequestCreate
    ) -> AttendanceCorrectionRequest:
        """新規の修正申請を作成する。"""
        # 勤怠レコードの存在確認
        stmt = select(Attendance).where(Attendance.id == body.attendance_id)
        result = await self.session.execute(stmt)
        attendance = result.scalar_one_or_none()
        if attendance is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND",
                message=f"勤怠記録 '{body.attendance_id}' が見つかりません",
            )

        # 従業員ロールの場合は本人確認
        if creator_role == "employee" and attendance.user_id != author_id:
            raise KintForbiddenError(
                code="FORBIDDEN", message="自分以外の勤怠記録に対して申請することはできません。"
            )

        # ロック（締め）チェック
        if await self.is_date_locked(attendance.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、申請は行えません。",
            )

        # 重複する pending 申請のチェック
        stmt_dup = select(AttendanceCorrectionRequest).where(
            AttendanceCorrectionRequest.attendance_id == body.attendance_id,
            AttendanceCorrectionRequest.status == "pending",
        )
        res_dup = await self.session.execute(stmt_dup)
        if res_dup.scalar_one_or_none() is not None:
            raise KintBadRequestError(
                code="PENDING_REQUEST_EXISTS", message="すでに承認待ちの申請が存在します。"
            )

        # 重複勤務時間のチェック
        await self._check_overlap(
            user_id=attendance.user_id,
            attendance_id=body.attendance_id,
            check_in=body.requested_check_in,
            check_out=body.requested_check_out,
        )

        # 5分以内チェック
        if body.requested_check_in is not None and body.requested_check_out is not None:
            req_in = _ensure_utc(body.requested_check_in)
            req_out = _ensure_utc(body.requested_check_out)
            if req_in is not None and req_out is not None:
                diff = (req_out - req_in).total_seconds()
                if 0 <= diff <= 300:
                    raise KintBadRequestError(
                        code="INVALID_DATETIME_RANGE",
                        message="出勤時刻から5分以内の退勤時刻への修正申請は受け付けられません。",
                    )

        # 理由のトリムと必須チェック
        reason = body.reason.strip()
        if not reason:
            raise KintBadRequestError(code="INVALID_REASON", message="修正理由は必須です。")

        # 申請作成
        now = datetime.now(tz=UTC)
        request = AttendanceCorrectionRequest(
            id=str(uuid.uuid4()),
            attendance_id=body.attendance_id,
            user_id=attendance.user_id,
            requested_check_in=body.requested_check_in,
            requested_check_out=body.requested_check_out,
            reason=reason,
            status="pending",
            created_at=now,
            updated_at=now,
        )
        self.session.add(request)
        await self.session.commit()

        # 関連オブジェクトを明示的にロードした上で返却
        stmt_ref = (
            select(AttendanceCorrectionRequest)
            .where(AttendanceCorrectionRequest.id == request.id)
            .options(
                joinedload(AttendanceCorrectionRequest.user),
                joinedload(AttendanceCorrectionRequest.approved_by),
                joinedload(AttendanceCorrectionRequest.attendance),
            )
        )
        res_ref = await self.session.execute(stmt_ref)
        return res_ref.scalar_one()

    async def list_correction_requests(
        self, status: str | None = None, user_id: str | None = None
    ) -> list[AttendanceCorrectionRequest]:
        """修正申請一覧を返す。関係オブジェクトをロードして人名や対象日を読み出せるようにする。"""
        stmt = (
            select(AttendanceCorrectionRequest)
            .join(Attendance, AttendanceCorrectionRequest.attendance_id == Attendance.id)
            .options(
                joinedload(AttendanceCorrectionRequest.user),
                joinedload(AttendanceCorrectionRequest.approved_by),
                joinedload(AttendanceCorrectionRequest.attendance),
            )
        )

        if status is not None:
            stmt = stmt.where(AttendanceCorrectionRequest.status == status)
        if user_id is not None:
            stmt = stmt.where(AttendanceCorrectionRequest.user_id == user_id)

        stmt = stmt.order_by(
            Attendance.work_date.desc(), AttendanceCorrectionRequest.created_at.desc()
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def approve_correction_request(
        self, request_id: str, actor: User, comment: str | None
    ) -> AttendanceCorrectionRequest:
        """申請を承認し、同一トランザクション内で勤怠レコードを上書き更新、監査ログを出力する。"""
        stmt = select(AttendanceCorrectionRequest).where(
            AttendanceCorrectionRequest.id == request_id
        )
        result = await self.session.execute(stmt)
        request = result.scalars().first()
        if request is None:
            raise KintNotFoundError(
                code="REQUEST_NOT_FOUND", message=f"申請ID '{request_id}' が見つかりません。"
            )

        if request.status != "pending":
            raise KintBadRequestError(
                code="INVALID_REQUEST_STATUS", message="承認待ちではない申請は処理できません。"
            )

        # 勤怠を取得
        stmt_att = select(Attendance).where(Attendance.id == request.attendance_id)
        res_att = await self.session.execute(stmt_att)
        attendance = res_att.scalar_one_or_none()
        if attendance is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND", message="対象の勤怠記録が見つかりません。"
            )

        # ロック（締め）チェック
        if await self.is_date_locked(attendance.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、承認できません。",
            )

        now = datetime.now(tz=UTC)
        before_check_in = attendance.check_in
        before_check_out = attendance.check_out
        before_work_start = attendance.work_start
        before_work_end = attendance.work_end

        # 勤怠更新（打刻修正申請承認時は、手動勤務設定を解除して自動計算に戻します）
        attendance.check_in = request.requested_check_in
        attendance.check_out = request.requested_check_out
        attendance.work_start = None
        attendance.work_end = None
        attendance.is_manual_work_time = False
        attendance.updated_reason = request.reason
        attendance.last_updated_by_user_id = actor.id
        attendance.last_updated_at = now

        # 重複勤務時間のチェック
        await self._check_overlap(
            user_id=attendance.user_id,
            attendance_id=attendance.id,
            check_in=attendance.check_in,
            check_out=attendance.check_out,
        )

        # 監査ログの追加
        log_reason = request.reason
        if comment:
            log_reason += f" (承認時コメント: {comment})"

        log = AttendanceChangeLog(
            id=str(uuid.uuid4()),
            attendance_id=attendance.id,
            actor_user_id=actor.id,
            actor_role=actor.role,
            before_check_in=before_check_in,
            before_check_out=before_check_out,
            after_check_in=request.requested_check_in,
            after_check_out=request.requested_check_out,
            before_work_start=before_work_start,
            before_work_end=before_work_end,
            after_work_start=None,
            after_work_end=None,
            reason=log_reason,
            changed_at=now,
        )
        self.session.add(log)

        # 申請ステータス変更
        request.status = "approved"
        request.approved_by_user_id = actor.id
        request.approval_comment = comment
        request.updated_at = now

        await self.session.commit()

        # 関連オブジェクトを明示的にロードした上で返却
        stmt_ref = (
            select(AttendanceCorrectionRequest)
            .where(AttendanceCorrectionRequest.id == request.id)
            .options(
                joinedload(AttendanceCorrectionRequest.user),
                joinedload(AttendanceCorrectionRequest.approved_by),
                joinedload(AttendanceCorrectionRequest.attendance),
            )
        )
        res_ref = await self.session.execute(stmt_ref)
        return res_ref.scalar_one()

    async def reject_correction_request(
        self, request_id: str, actor: User, comment: str
    ) -> AttendanceCorrectionRequest:
        """申請を却下する（勤怠レコードは変更しない）。"""
        stmt = select(AttendanceCorrectionRequest).where(
            AttendanceCorrectionRequest.id == request_id
        )
        result = await self.session.execute(stmt)
        request = result.scalars().first()
        if request is None:
            raise KintNotFoundError(
                code="REQUEST_NOT_FOUND", message=f"申請ID '{request_id}' が見つかりません。"
            )

        if request.status != "pending":
            raise KintBadRequestError(
                code="INVALID_REQUEST_STATUS", message="承認待ちではない申請は処理できません。"
            )

        # 勤怠を取得してロック状態のチェック
        stmt_att = select(Attendance).where(Attendance.id == request.attendance_id)
        res_att = await self.session.execute(stmt_att)
        attendance = res_att.scalar_one_or_none()
        if attendance is not None:
            if await self.is_date_locked(attendance.work_date):
                raise KintBadRequestError(
                    code="ATTENDANCE_LOCKED",
                    message="対象年月の勤怠は締め処理が完了しているため、却下できません。",
                )

        now = datetime.now(tz=UTC)
        request.status = "rejected"
        request.approved_by_user_id = actor.id
        request.approval_comment = comment
        request.updated_at = now

        # 却下お知らせ（通知）の作成
        from kint.services.notification import NotificationService

        notif_svc = NotificationService(self.session)
        work_date_str = (
            attendance.work_date.strftime("%Y-%m-%d")
            if attendance
            else request.created_at.strftime("%Y-%m-%d")
        )
        reason_comment = comment.strip() if (comment and comment.strip()) else "（理由未記入）"
        message = f"{work_date_str} の打刻修正申請が却下されました。理由: {reason_comment}"
        await notif_svc.create_notification(
            user_id=request.user_id,
            message=message,
            category="correction_rejected",
            reference_id=request.id,
        )

        await self.session.commit()

        # 関連オブジェクトを明示的にロードした上で返却
        stmt_ref = (
            select(AttendanceCorrectionRequest)
            .where(AttendanceCorrectionRequest.id == request.id)
            .options(
                joinedload(AttendanceCorrectionRequest.user),
                joinedload(AttendanceCorrectionRequest.approved_by),
                joinedload(AttendanceCorrectionRequest.attendance),
            )
        )
        res_ref = await self.session.execute(stmt_ref)
        return res_ref.scalar_one()

    async def cancel_correction_request(self, request_id: str, user_id: str, role: str) -> None:
        """申請をキャンセル（削除）する。"""
        stmt = select(AttendanceCorrectionRequest).where(
            AttendanceCorrectionRequest.id == request_id
        )
        result = await self.session.execute(stmt)
        request = result.scalars().first()
        if request is None:
            raise KintNotFoundError(
                code="REQUEST_NOT_FOUND", message=f"申請ID '{request_id}' が見つかりません。"
            )

        if request.status != "pending":
            raise KintBadRequestError(
                code="INVALID_REQUEST_STATUS",
                message="承認待ちではない申請はキャンセルできません。",
            )

        # 一般従業員なら申請者本人チェック
        if role == "employee" and request.user_id != user_id:
            raise KintForbiddenError(
                code="FORBIDDEN", message="他人の申請をキャンセルすることはできません。"
            )

        # 勤怠を取得してロックチェック
        stmt_att = select(Attendance).where(Attendance.id == request.attendance_id)
        res_att = await self.session.execute(stmt_att)
        attendance = res_att.scalar_one_or_none()
        if attendance is not None:
            if await self.is_date_locked(attendance.work_date):
                raise KintBadRequestError(
                    code="ATTENDANCE_LOCKED",
                    message="対象年月の勤怠は締め処理が完了しているため、キャンセルできません。",
                )

        await self.session.delete(request)
        await self.session.commit()

    async def auto_complete_missing_checkouts(self) -> dict[str, int]:
        """前日以前の未退勤レコード（check_inあり、check_outがNULL）を自動補完する。

        シフトが存在する場合は、シフト終了予定時刻を退勤時間とし、is_auto_completed=True に設定。
        監査ログ（AttendanceChangeLog）を actor_user_id='system' で保存する。
        シフトが存在しない場合は、補完を行わず incomplete 状態のままとする。

        Returns:
            dict[str, int]: { "processed": 補完成功件数, "skipped": 補完対象外件数 }
        """
        import uuid
        from datetime import UTC, date, datetime

        today = date.today()
        # 前日以前の未退勤レコードを抽出
        stmt = select(Attendance).where(
            Attendance.work_date < today,
            Attendance.check_in.isnot(None),
            Attendance.check_out.is_(None),
        )
        result = await self.session.execute(stmt)
        attendances = result.scalars().all()

        processed = 0
        skipped = 0

        # system ユーザーが存在することを確認する
        result_system = await self.session.execute(select(User).where(User.id == "system"))
        system_user = result_system.scalar_one_or_none()
        if system_user is None:
            system_user = User(
                id="system",
                name="system",
                full_name="System Automatic Processor",
                email="system@kint.local",
                role="admin",
                is_active=1,
            )
            self.session.add(system_user)
            await self.session.flush()

        now = datetime.now(tz=UTC)

        for att in attendances:
            # 該当日の該当ユーザーのシフトを取得
            stmt_shift = select(Shift).where(
                Shift.user_id == att.user_id, Shift.shift_date == att.work_date
            )
            result_shift = await self.session.execute(stmt_shift)
            shift = result_shift.scalar_one_or_none()

            if shift is not None and shift.end_time is not None:
                before_check_in = att.check_in
                # シフトの終了時刻で補完
                proposed_check_out = (
                    shift.end_time.replace(tzinfo=UTC)
                    if shift.end_time.tzinfo is None
                    else shift.end_time.astimezone(UTC)
                )

                check_in_utc = (
                    att.check_in.replace(tzinfo=UTC)
                    if att.check_in.tzinfo is None
                    else att.check_in.astimezone(UTC)
                )

                if proposed_check_out <= check_in_utc:
                    # シフト予約終了以降に打刻している場合、退勤打刻時刻を当日の 23:59 (JST) にして日跨ぎ勤務を回避する
                    from datetime import time, timedelta, timezone

                    JST = timezone(timedelta(hours=9))
                    # 当日の JST 23:59:00
                    eod_jst = datetime.combine(att.work_date, time(23, 59, 0), tzinfo=JST)
                    eod_utc = eod_jst.astimezone(UTC)

                    # 万一 check_in が 23:59:00 JST 以降の場合の安全策
                    if check_in_utc >= eod_utc:
                        eod_utc = check_in_utc + timedelta(seconds=1)

                    proposed_check_out = eod_utc
                    completion_reason = (
                        "シフト終了後の打刻かつ退勤忘れのため当日の23:59でシステム自動補完"
                    )
                else:
                    completion_reason = "退勤忘れのためシフト終了時刻でシステム自動補完"

                att.check_out = proposed_check_out
                att.is_auto_completed = True
                att.auto_completed_at = now
                att.updated_reason = completion_reason
                att.last_updated_by_user_id = "system"
                att.last_updated_at = now

                # 監査ログを追加
                log = AttendanceChangeLog(
                    id=str(uuid.uuid4()),
                    attendance_id=att.id,
                    actor_user_id="system",
                    actor_role="admin",
                    before_check_in=before_check_in,
                    before_check_out=None,
                    after_check_in=before_check_in,
                    after_check_out=att.check_out,
                    reason=completion_reason,
                    changed_at=now,
                )
                self.session.add(log)
                processed += 1
            else:
                skipped += 1

        if processed > 0:
            await self.session.commit()

        return {"processed": processed, "skipped": skipped}

    async def create_attendance_manually(
        self,
        request: AttendanceCreateRequest,
        actor: User,
    ) -> AttendanceRecord:
        """管理者が手動で従業員の勤怠記録を追加する。"""
        # ロックチェック
        if await self.is_date_locked(request.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、追加できません。",
            )

        if request.edit_mode == "punch":
            # 打刻追加モード
            check_in = request.check_in if request.check_in is not None else request.work_start
            check_out = request.check_out if request.check_out is not None else request.work_end
            work_start = None
            work_end = None
            is_manual = False
        else:
            # 勤務時間追加モード (従来通り)
            work_start = request.work_start if request.work_start is not None else request.check_in
            work_end = request.work_end if request.work_end is not None else request.check_out
            # check_in/check_out にも同じ値をセットする（CSV出力等で打刻時刻が必要なため）
            check_in = work_start
            check_out = work_end
            is_manual = True

        # 重複チェック
        await self._check_overlap(
            user_id=request.user_id,
            attendance_id=None,
            check_in=check_in if not is_manual else work_start,
            check_out=check_out if not is_manual else work_end,
        )

        now = datetime.now(tz=UTC)
        attendance = Attendance(
            id=str(uuid.uuid4()),
            user_id=request.user_id,
            work_date=request.work_date,
            check_in=check_in,
            check_out=check_out,
            work_start=work_start,
            work_end=work_end,
            is_manual_work_time=is_manual,
            source="admin_manual",
            updated_reason=request.reason,
            remarks=request.remarks,
            last_updated_by_user_id=actor.id,
            last_updated_at=now,
        )
        self.session.add(attendance)
        await self.session.flush()

        # 監査ログを記録
        log = AttendanceChangeLog(
            id=str(uuid.uuid4()),
            attendance_id=attendance.id,
            actor_user_id=actor.id,
            actor_role=actor.role,
            before_check_in=None,
            before_check_out=None,
            after_check_in=check_in,
            after_check_out=check_out,
            before_work_start=None,
            before_work_end=None,
            after_work_start=work_start,
            after_work_end=work_end,
            reason=request.reason,
            changed_at=now,
        )
        self.session.add(log)
        await self.session.commit()

        return AttendanceRecord.model_validate(attendance)

    async def delete_attendance(
        self,
        attendance_id: str,
        actor: User,
    ) -> None:
        """管理者が勤怠記録を削除する。"""
        result = await self.session.execute(
            select(Attendance).where(Attendance.id == attendance_id)
        )
        attendance = result.scalar_one_or_none()
        if attendance is None:
            raise KintNotFoundError(
                code="ATTENDANCE_NOT_FOUND",
                message=f"勤怠記録 '{attendance_id}' が見つかりません",
            )

        # ロックチェック
        if await self.is_date_locked(attendance.work_date):
            raise KintBadRequestError(
                code="ATTENDANCE_LOCKED",
                message="対象年月の勤怠は締め処理が完了しているため、削除できません。",
            )

        now = datetime.now(tz=UTC)

        # NFC打刻やWebUSB等の実打刻レコードは物理削除せず、勤務時間のみクリアして手動上書きとする
        # 管理者手動追加レコード (source == "admin_manual") は物理削除する
        if attendance.source != "admin_manual":
            before_work_start = attendance.work_start
            before_work_end = attendance.work_end

            attendance.is_manual_work_time = True
            attendance.work_start = None
            attendance.work_end = None
            attendance.updated_reason = "管理者による勤務時間の削除"
            attendance.last_updated_by_user_id = actor.id
            attendance.last_updated_at = now

            # 監査ログを記録
            log = AttendanceChangeLog(
                id=str(uuid.uuid4()),
                attendance_id=attendance.id,
                actor_user_id=actor.id,
                actor_role=actor.role,
                before_check_in=attendance.check_in,
                before_check_out=attendance.check_out,
                after_check_in=attendance.check_in,
                after_check_out=attendance.check_out,
                before_work_start=before_work_start,
                before_work_end=before_work_end,
                after_work_start=None,
                after_work_end=None,
                reason="管理者による勤務時間の削除",
                changed_at=now,
            )
            self.session.add(log)
            await self.session.commit()
        else:
            # 管理者手動追加されたレコードは物理削除する
            # 関連するチェンジログを削除
            await self.session.execute(
                delete(AttendanceChangeLog).where(
                    AttendanceChangeLog.attendance_id == attendance.id
                )
            )
            # 勤怠レコードを削除
            await self.session.delete(attendance)
            await self.session.commit()

    async def import_csv_report(self, file_bytes: bytes, actor: User) -> AttendanceImportResponse:
        """勤務時間報告書 CSV をパースし、勤怠記録を一括登録・更新 (Upsert) する。"""
        if actor.role != "admin":
            raise KintForbiddenError(
                code="FORBIDDEN",
                message="CSVインポートは管理者のみ許可されています",
            )

        # 文字コードの判定とデコード
        content_str = ""
        for encoding in ["utf-8-sig", "utf-8", "cp932", "shift_jis"]:
            try:
                content_str = file_bytes.decode(encoding)
                break
            except UnicodeDecodeError:
                continue

        if not content_str:
            raise KintBadRequestError(
                code="INVALID_CSV_ENCODING",
                message="CSVファイルのエンコーディングを判定できませんでした。UTF-8またはShift_JIS形式で保存してください。",
            )

        # 全ユーザーのマップを作成（User.full_nameの空白除外）
        result = await self.session.execute(select(User))
        all_users = result.scalars().all()
        user_map: dict[str, User] = {}
        for u in all_users:
            if u.full_name:
                norm_fn = re.sub(r"\s+", "", u.full_name)
                if norm_fn:
                    user_map[norm_fn] = u

        try:
            reader = csv.reader(io.StringIO(content_str))
            rows = list(reader)
        except csv.Error as e:
            raise KintBadRequestError(
                code="INVALID_CSV_FORMAT",
                message=f"CSVファイルの形式が不正です: {e}",
            )

        if not rows:
            return AttendanceImportResponse(
                total_rows=0,
                imported_count=0,
                created_count=0,
                updated_count=0,
                unmatched_names=[],
                unmatched_rows=[],
                errors=[],
            )

        # ヘッダー解析
        header = [c.strip() for c in rows[0]]
        name_col_idx = -1
        start_col_idx = -1
        end_col_idx = -1

        for idx, col in enumerate(header):
            col_clean = re.sub(r"\s+", "", col)
            if col_clean == "氏名":
                name_col_idx = idx
            elif col_clean in ("勤務開始日時", "出勤日時", "出勤打刻"):
                start_col_idx = idx
            elif col_clean in ("勤務終了日時", "退勤日時", "退勤打刻"):
                end_col_idx = idx

        if name_col_idx == -1 or start_col_idx == -1 or end_col_idx == -1:
            raise KintBadRequestError(
                code="INVALID_CSV_HEADER",
                message="CSVファイルのヘッダーに「氏名」「勤務開始日時」「勤務終了日時」が含まれていません",
            )

        total_rows = 0
        created_count = 0
        updated_count = 0
        unmatched_rows: list[AttendanceImportUnmatchedRow] = []
        unmatched_names_set: set[str] = set()
        errors: list[AttendanceImportRowError] = []

        existing_atts_cache: dict[tuple[str, date], list[Attendance]] = {}
        processed_counts: dict[tuple[str, date], int] = {}

        jst = timezone(timedelta(hours=9))

        date_formats = [
            "%Y/%m/%d %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%Y-%m-%d %H:%M",
        ]

        def parse_datetime(val_str: str) -> tuple[datetime | None, date | None]:
            """日時文字列をローカル時刻(JST)としてパースし、(UTC datetime, JST date) のタプルを返す。"""
            v = val_str.strip()
            if not v:
                return None, None
            for fmt in date_formats:
                try:
                    dt_naive = datetime.strptime(v, fmt)
                    dt_jst = dt_naive.replace(tzinfo=jst)
                    dt_utc = dt_jst.astimezone(UTC)
                    return dt_utc, dt_jst.date()
                except ValueError:
                    continue
            return None, None

        for line_idx, row in enumerate(rows[1:], start=2):
            if not row or not any(field.strip() for field in row):
                continue

            total_rows += 1

            raw_name = row[name_col_idx].strip() if name_col_idx < len(row) else ""
            raw_start = row[start_col_idx].strip() if start_col_idx < len(row) else ""
            raw_end = row[end_col_idx].strip() if end_col_idx < len(row) else ""

            if not raw_name:
                errors.append(
                    AttendanceImportRowError(
                        line=line_idx,
                        raw_name=None,
                        message="氏名が空です",
                    )
                )
                continue

            norm_raw_name = re.sub(r"\s+", "", raw_name)
            target_user = user_map.get(norm_raw_name)

            # 日時パース (ローカル時刻 JST から UTC へ変換)
            check_in_dt, w_date_in = parse_datetime(raw_start)
            check_out_dt, _ = parse_datetime(raw_end)

            work_date_str = w_date_in.strftime("%Y-%m-%d") if w_date_in else None

            if not target_user:
                unmatched_names_set.add(raw_name)
                unmatched_rows.append(
                    AttendanceImportUnmatchedRow(
                        line=line_idx,
                        raw_name=raw_name,
                        normalized_name=norm_raw_name,
                        work_date=work_date_str,
                    )
                )
                continue

            if not check_in_dt or not check_out_dt or not w_date_in:
                errors.append(
                    AttendanceImportRowError(
                        line=line_idx,
                        raw_name=raw_name,
                        message=f"日時のフォーマットを解釈できませんでした (開始: '{raw_start}', 終了: '{raw_end}')",
                    )
                )
                continue

            if check_out_dt <= check_in_dt:
                errors.append(
                    AttendanceImportRowError(
                        line=line_idx,
                        raw_name=raw_name,
                        message=f"退勤日時 ({raw_end}) は出勤日時 ({raw_start}) より後である必要があります",
                    )
                )
                continue

            w_date = w_date_in
            key = (target_user.id, w_date)

            # キャッシュになければ DB からその日の全レコードを取得
            if key not in existing_atts_cache:
                att_res = await self.session.execute(
                    select(Attendance)
                    .where(
                        Attendance.user_id == target_user.id,
                        Attendance.work_date == w_date,
                    )
                    .order_by(Attendance.created_at.asc())
                )
                existing_atts_cache[key] = list(att_res.scalars().all())
                processed_counts[key] = 0

            # 既存レコードから今回の更新対象を特定
            existing_list = existing_atts_cache[key]
            idx = processed_counts[key]
            processed_counts[key] += 1

            # CSVで報告された勤務開始・終了日時をそのまま出退勤および勤務時間として設定する
            work_start_dt = check_in_dt
            work_end_dt = check_out_dt

            now_dt = datetime.now(tz=UTC)

            if idx < len(existing_list):
                # 既存レコードの上書き
                existing_att = existing_list[idx]
                existing_att.check_in = check_in_dt
                existing_att.check_out = check_out_dt
                existing_att.work_start = work_start_dt
                existing_att.work_end = work_end_dt
                existing_att.is_manual_work_time = True
                existing_att.source = "admin_manual"
                existing_att.last_updated_by_user_id = actor.id
                existing_att.updated_at = now_dt
                updated_count += 1
            else:
                # 新規作成
                new_att = Attendance(
                    id=str(uuid.uuid4()),
                    user_id=target_user.id,
                    work_date=w_date,
                    check_in=check_in_dt,
                    check_out=check_out_dt,
                    work_start=work_start_dt,
                    work_end=work_end_dt,
                    is_manual_work_time=True,
                    source="admin_manual",
                    last_updated_by_user_id=actor.id,
                    created_at=now_dt,
                    updated_at=now_dt,
                )
                self.session.add(new_att)
                created_count += 1

        # 余剰となった既存レコードのクリーンアップ
        for key, existing_list in existing_atts_cache.items():
            processed_num = processed_counts.get(key, 0)
            if processed_num < len(existing_list):
                excess_atts = existing_list[processed_num:]
                for att in excess_atts:
                    if att.source == "admin_manual":
                        # 管理者手動追加レコードは物理削除
                        await self.session.execute(
                            delete(AttendanceChangeLog).where(
                                AttendanceChangeLog.attendance_id == att.id
                            )
                        )
                        await self.session.delete(att)
                    else:
                        # 実打刻レコードは勤務時間のみクリアして残す
                        before_work_start = att.work_start
                        before_work_end = att.work_end
                        att.is_manual_work_time = True
                        att.work_start = None
                        att.work_end = None
                        att.updated_reason = "CSVインポート時の余剰データクリア"
                        att.last_updated_by_user_id = actor.id
                        att.last_updated_at = datetime.now(tz=UTC)

                        log = AttendanceChangeLog(
                            id=str(uuid.uuid4()),
                            attendance_id=att.id,
                            actor_user_id=actor.id,
                            actor_role=actor.role,
                            before_check_in=att.check_in,
                            before_check_out=att.check_out,
                            after_check_in=att.check_in,
                            after_check_out=att.check_out,
                            before_work_start=before_work_start,
                            before_work_end=before_work_end,
                            after_work_start=None,
                            after_work_end=None,
                            reason="CSVインポート時の余剰データクリア",
                            changed_at=datetime.now(tz=UTC),
                        )
                        self.session.add(log)

        await self.session.commit()

        imported_count = created_count + updated_count
        return AttendanceImportResponse(
            total_rows=total_rows,
            imported_count=imported_count,
            created_count=created_count,
            updated_count=updated_count,
            unmatched_names=sorted(list(unmatched_names_set)),
            unmatched_rows=unmatched_rows,
            errors=errors,
        )

    async def acknowledge_alert(
        self, user_id: str, alert_date: date, rule_id: str, admin_user_id: str
    ) -> None:
        """指定したアラートを確認済としてマークする。"""
        # 既に存在するかチェック
        query = select(AttendanceAlertAcknowledgment).where(
            AttendanceAlertAcknowledgment.user_id == user_id,
            AttendanceAlertAcknowledgment.date == alert_date,
            AttendanceAlertAcknowledgment.rule_id == rule_id,
        )
        result = await self.session.execute(query)
        existing = result.scalar_one_or_none()

        if not existing:
            ack_id = str(uuid.uuid4())
            new_ack = AttendanceAlertAcknowledgment(
                id=ack_id,
                user_id=user_id,
                date=alert_date,
                rule_id=rule_id,
                acknowledged_by_user_id=admin_user_id,
            )
            self.session.add(new_ack)
            await self.session.commit()

    async def unacknowledge_alert(self, user_id: str, alert_date: date, rule_id: str) -> None:
        """指定したアラートの確認済マークを解除する。"""
        stmt = delete(AttendanceAlertAcknowledgment).where(
            AttendanceAlertAcknowledgment.user_id == user_id,
            AttendanceAlertAcknowledgment.date == alert_date,
            AttendanceAlertAcknowledgment.rule_id == rule_id,
        )
        await self.session.execute(stmt)
        await self.session.commit()

    async def get_working_hours_report_data(
        self, year_month: str, user_id: str
    ) -> WorkingHoursReportResponse:
        """指定年月・ユーザーの勤務時間報告書データを取得・構築する。"""
        user = await self.session.get(User, user_id)
        if not user:
            raise KintNotFoundError(f"ユーザー ID '{user_id}' は存在しません")

        try:
            year, month = map(int, year_month.split("-"))
        except ValueError:
            raise KintBadRequestError("year_month は YYYY-MM 形式で指定してください")

        _, last_day = calendar.monthrange(year, month)
        start_date = date(year, month, 1)
        end_date = date(year, month, last_day)

        period_data, _ = await self._calculate_period_data(
            from_date=start_date, to_date=end_date, user_id=user_id
        )
        if not period_data:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message="対象のユーザーが見つかりません。",
            )

        _, summary, daily_details = period_data[0]
        detail_map = {d.work_date: d for d in daily_details}

        settings_svc = SettingsService(self.session)
        default_content = await settings_svc.get_str("working_report_default_content")
        if not default_content:
            default_content = "青学つくまなラボ 利用者対応"
        default_hourly_wage = await settings_svc.get_int("working_report_default_hourly_wage")
        hourly_wage = user.hourly_wage if user.hourly_wage is not None else default_hourly_wage
        raw_tax_category = user.tax_category or "monthly_ko"
        tax_category: TaxCategory = (
            raw_tax_category
            if raw_tax_category in ("monthly_ko", "monthly_otsu", "daily_hei")
            else "monthly_ko"
        )  # type: ignore[assignment]

        day_items: list[WorkingHoursReportDayItem] = []
        overtime_warning_dates: list[str] = []
        daily_gross_amounts: list[int] = []
        weekdays_jp = ["月", "火", "水", "木", "金", "土", "日"]

        JST = timezone(timedelta(hours=9))

        def format_local_time(dt: datetime | None) -> str | None:
            if dt is None:
                return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(JST).strftime("%H:%M")

        for day in range(1, last_day + 1):
            cur_date = date(year, month, day)
            dow_str = weekdays_jp[cur_date.weekday()]
            day_label = f"{day}({dow_str})"
            is_weekend = cur_date.weekday() in (5, 6)

            detail = detail_map.get(cur_date)
            punches = detail.punches if detail else []

            # 確定された勤務時間 (calculated_check_in かつ calculated_check_out) を持つセグメントのみ抽出
            valid_punches = [
                p
                for p in punches
                if p.calculated_check_in is not None and p.calculated_check_out is not None
            ]

            if not valid_punches:
                day_items.append(
                    WorkingHoursReportDayItem(
                        date=cur_date,
                        day_of_week_label=day_label,
                        is_weekend=is_weekend,
                        start_time=None,
                        end_time=None,
                        break_time_str=None,
                        actual_work_time_str=None,
                        requested_work_hours=0.0,
                        work_content=None,
                        remarks=None,
                    )
                )
            else:
                day_total_mins = 0
                for p in valid_punches:
                    start_str = format_local_time(p.calculated_check_in)
                    end_str = format_local_time(p.calculated_check_out)

                    break_str = None
                    if p.break_minutes > 0:
                        b_h = p.break_minutes // 60
                        b_m = p.break_minutes % 60
                        break_str = f"{b_h}:{b_m:02d}"

                    diff_sec = (p.calculated_check_out - p.calculated_check_in).total_seconds()
                    req_mins = max(0, int(diff_sec // 60) - p.break_minutes)
                    day_total_mins += req_mins
                    act_h = req_mins // 60
                    act_m = req_mins % 60
                    actual_str = f"{act_h}:{act_m:02d}"
                    req_hours = round(req_mins / 60.0, 2)

                    day_items.append(
                        WorkingHoursReportDayItem(
                            date=cur_date,
                            day_of_week_label=day_label,
                            is_weekend=is_weekend,
                            start_time=start_str,
                            end_time=end_str,
                            break_time_str=break_str,
                            actual_work_time_str=actual_str,
                            requested_work_hours=req_hours,
                            work_content=default_content,
                            remarks=p.remarks,
                        )
                    )
                if day_total_mins > 420:
                    overtime_warning_dates.append(
                        f"{day_label} ({day_total_mins // 60}:{day_total_mins % 60:02d})"
                    )
                if day_total_mins > 0:
                    daily_gross_amounts.append(
                        calculate_gross_pay(hourly_wage, round(day_total_mins / 60.0, 4))
                    )

        # Web画面の月次勤務サマリーと完全一致させるため、共通サマリー集計値を使用
        tot_act_mins = int(round(summary.total_working_hours * 60.0))
        tot_act_h = tot_act_mins // 60
        tot_act_m = tot_act_mins % 60
        total_actual_work_time_str = f"({tot_act_h}:{tot_act_m:02d})"
        total_requested_work_hours = summary.total_requested_hours

        gross_pay = calculate_gross_pay(hourly_wage, total_requested_work_hours)
        withholding_tax = calculate_withholding_tax(
            gross_pay, tax_category, daily_gross_amounts=daily_gross_amounts
        )
        net_pay = calculate_net_pay(gross_pay, withholding_tax)
        commuting_allowance = user.commuting_allowance if user.commuting_allowance is not None else 0
        working_days = summary.working_days
        commuting_allowance_total = commuting_allowance * working_days
        accounting = WorkingHoursReportAccounting(
            hourly_wage=hourly_wage,
            hours=total_requested_work_hours,
            gross_pay=gross_pay,
            tax_category=tax_category,
            withholding_tax=withholding_tax,
            net_pay=net_pay,
            commuting_allowance=commuting_allowance,
            working_days=working_days,
            commuting_allowance_total=commuting_allowance_total,
            overtime_warning_dates=overtime_warning_dates,
        )

        user_info = WorkingHoursReportUserInfo(
            user_id=user.id,
            full_name=user.full_name,
            name_kana=user.name_kana,
            department=user.department,
            worker_id=user.worker_id,
        )

        title = f"{year}年 {month}月分 教学系予算パートタイム職員等勤務時間報告書"

        return WorkingHoursReportResponse(
            year=year,
            month=month,
            year_month=year_month,
            title=title,
            user=user_info,
            days=day_items,
            total_actual_work_time_str=total_actual_work_time_str,
            total_requested_work_hours=total_requested_work_hours,
            accounting=accounting,
        )
