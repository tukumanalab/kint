import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from kint.config import settings
from kint.exceptions import (
    KintBadGatewayError,
    KintBadRequestError,
    KintConflictError,
    KintNotFoundError,
)
from kint.models.card import Card
from kint.models.email_verification import EmailVerificationRequest
from kint.models.user import User
from kint.models.user_profile_change_log import UserProfileChangeLog
from kint.schemas.punch import PunchUserCandidate, PunchUserCandidateListResponse
from kint.schemas.user import (
    EmailChangeAcceptedResponse,
    EmailChangeRequestCreate,
    EmailVerificationConfirmResponse,
    MeCardListItem,
    MeCardPatchRequest,
    MeCardRegistrationRequest,
    MeCardRegistrationResponse,
    MeProfileUpdateRequest,
    UserCreateRequest,
    UserPatchRequest,
    UserResponse,
    UsersListResponse,
)
from kint.schemas.user_backup import CardBackupSchema, ImportErrorItem, UserBackupSchema
from kint.services.mailer import MailAdapter
from kint.services.punch_device import PunchDeviceService

_MIN_ACTIVE_ADMINS = 1


async def _count_active_admins(session: AsyncSession, exclude_user_id: str | None = None) -> int:
    """有効な admin の件数を返す。exclude_user_id を指定するとその1件を除外する。"""
    query = select(func.count()).where(User.role == "admin", User.is_active == 1)
    if exclude_user_id is not None:
        query = query.where(User.id != exclude_user_id)
    result = await session.execute(query)
    return result.scalar_one()


class UserService:
    """ユーザー管理サービス。登録・修正・論理削除を処理する。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_users(self) -> UsersListResponse:
        """ユーザー一覧を返す。"""
        from kint.services.face import FaceService

        result = await self.session.execute(select(User).order_by(User.created_at))
        users = result.scalars().all()
        face_svc = FaceService(self.session)
        has_face_map = await face_svc.has_face_data_map([u.id for u in users])

        responses: list[UserResponse] = []
        for u in users:
            resp = UserResponse.model_validate(u)
            resp.has_face_data = has_face_map.get(u.id, False)
            responses.append(resp)
        return UsersListResponse(users=responses)

    async def search_punch_candidates(
        self, query: str, limit: int = 10
    ) -> PunchUserCandidateListResponse:
        """カード忘れ打刻で使うユーザー候補（氏名と短命の選択トークンのみ）を返す。"""
        normalized = query.strip()
        if not normalized:
            return PunchUserCandidateListResponse(users=[])

        escaped = normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        result = await self.session.execute(
            select(User)
            .where(
                User.is_active == 1,
                User.role == "employee",
                or_(
                    User.full_name.ilike(pattern, escape="\\"),
                    User.name_kana.ilike(pattern, escape="\\"),
                    User.name.ilike(pattern, escape="\\"),
                ),
            )
            .order_by(User.full_name, User.name, User.id)
            .limit(limit)
        )
        users = result.scalars().all()
        return PunchUserCandidateListResponse(
            users=[
                PunchUserCandidate(
                    selection_token=PunchDeviceService.create_punch_user_selection_token(user.id),
                    full_name=user.full_name,
                )
                for user in users
            ]
        )

    async def create_user(self, data: UserCreateRequest) -> UserResponse:
        """ユーザーを新規作成する。アカウントID・メール重複時は KintConflictError。"""
        id_existing = await self.session.execute(select(User.id).where(User.id == data.id))
        if id_existing.scalar_one_or_none() is not None:
            raise KintConflictError(
                code="ACCOUNT_ID_CONFLICT",
                message=f"アカウントID '{data.id}' はすでに使用されています",
                detail={"id": data.id},
            )

        existing = await self.session.execute(select(User.id).where(User.email == data.email))
        if existing.scalar_one_or_none() is not None:
            raise KintConflictError(
                code="EMAIL_CONFLICT",
                message=f"メールアドレス '{data.email}' はすでに使用されています",
                detail={"email": data.email},
            )

        user = User(
            id=data.id,
            name=data.name,
            full_name=data.full_name,
            name_kana=data.name_kana,
            department=data.department,
            worker_id=data.worker_id,
            hourly_wage=data.hourly_wage,
            commuting_allowance=data.commuting_allowance,
            tax_category=data.tax_category,
            email=data.email,
            role=data.role,
            is_active=1,
        )
        self.session.add(user)
        await self.session.commit()
        await self.session.refresh(user)
        return UserResponse.model_validate(user)

    async def patch_user(self, user_id: str, data: UserPatchRequest) -> UserResponse:
        """ユーザー情報を更新する。メール重複・最後のadmin無効化は KintConflictError。"""
        result = await self.session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )

        # email 重複チェック
        if data.email is not None and data.email != user.email:
            dup = await self.session.execute(
                select(User.id).where(User.email == data.email, User.id != user_id)
            )
            if dup.scalar_one_or_none() is not None:
                raise KintConflictError(
                    code="EMAIL_CONFLICT",
                    message=f"メールアドレス '{data.email}' はすでに使用されています",
                    detail={"email": data.email},
                )

        # 最後の有効な admin を無効化しようとした場合はエラー
        deactivating = data.is_active is False and user.is_active == 1
        demoting = data.role is not None and data.role != "admin" and user.role == "admin"
        if (deactivating or demoting) and user.role == "admin":
            remaining = await _count_active_admins(self.session, exclude_user_id=user_id)
            if remaining < _MIN_ACTIVE_ADMINS:
                raise KintConflictError(
                    code="LAST_ADMIN",
                    message="最後の有効な管理者を無効化またはロール変更することはできません",
                )

        if data.name is not None:
            user.name = data.name
        if data.full_name is not None:
            user.full_name = data.full_name
        if data.name_kana is not None:
            user.name_kana = data.name_kana
        if data.department is not None:
            user.department = data.department
        if data.worker_id is not None:
            user.worker_id = data.worker_id
        if "hourly_wage" in data.model_fields_set:
            user.hourly_wage = data.hourly_wage
        if "commuting_allowance" in data.model_fields_set:
            user.commuting_allowance = data.commuting_allowance
        if data.tax_category is not None:
            user.tax_category = data.tax_category
        if data.email is not None:
            user.email = data.email
        if data.role is not None:
            user.role = data.role
        if data.is_active is not None:
            user.is_active = 1 if data.is_active else 0

        await self.session.commit()
        await self.session.refresh(user)
        return UserResponse.model_validate(user)

    async def delete_user(self, user_id: str) -> bool:
        """ユーザーを論理削除する。既に無効なら冪等に True を返す。
        最後の有効な admin の削除は KintConflictError。
        存在しないユーザーは KintNotFoundError。
        戻り値は「既に無効だったか否か」にかかわらず True（204 用）。"""
        result = await self.session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )

        # 既に無効 → 冪等
        if user.is_active == 0:
            return True

        # 最後の有効な admin は削除不可
        if user.role == "admin":
            remaining = await _count_active_admins(self.session, exclude_user_id=user_id)
            if remaining < _MIN_ACTIVE_ADMINS:
                raise KintConflictError(
                    code="LAST_ADMIN",
                    message="最後の有効な管理者を削除することはできません",
                )

        user.is_active = 0
        await self.session.commit()
        return True

    async def hard_delete_user(self, user_id: str) -> bool:
        """ユーザーとそれに関連するすべてのデータ（出退勤履歴、カード、ログなど）をDBから完全に物理削除する。
        最後の有効な admin の削除は KintConflictError。
        存在しないユーザーは KintNotFoundError。
        """
        result = await self.session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )

        # 最後の有効な admin は削除不可
        if user.role == "admin" and user.is_active == 1:
            remaining = await _count_active_admins(self.session, exclude_user_id=user_id)
            if remaining < _MIN_ACTIVE_ADMINS:
                raise KintConflictError(
                    code="LAST_ADMIN",
                    message="最後の有効な管理者を削除することはできません",
                )

        from sqlalchemy import delete, update

        from kint.models.attendance import (
            Attendance,
            AttendanceChangeLog,
            AttendanceCorrectionRequest,
            AttendanceLock,
        )
        from kint.models.card import Card
        from kint.models.email_verification import EmailVerificationRequest
        from kint.models.monthly_comment import AttendanceMonthlyComment
        from kint.models.notification import Notification
        from kint.models.shift import Shift
        from kint.models.user_profile_change_log import UserProfileChangeLog

        # 1. ユーザーの勤怠レコードIDを収集
        att_stmt = select(Attendance.id).where(Attendance.user_id == user_id)
        att_result = await self.session.execute(att_stmt)
        attendance_ids = att_result.scalars().all()

        if attendance_ids:
            # 2. 収集した勤怠レコードに紐づく変更ログを削除 (attendance_id が RESTRICT なので先に消す)
            await self.session.execute(
                delete(AttendanceChangeLog).where(
                    AttendanceChangeLog.attendance_id.in_(attendance_ids)
                )
            )
            # 3. 収集した勤怠レコードに紐づく修正申請を削除
            await self.session.execute(
                delete(AttendanceCorrectionRequest).where(
                    AttendanceCorrectionRequest.attendance_id.in_(attendance_ids)
                )
            )

        # 4. ユーザーが actor (変更実行者) である勤怠変更ログを削除 (actor_user_id が RESTRICT なので先に消す)
        await self.session.execute(
            delete(AttendanceChangeLog).where(AttendanceChangeLog.actor_user_id == user_id)
        )

        # 5. ユーザーが作成した/承認した勤怠修正申請のクリーンアップ
        # ユーザー本人の申請を削除 (user_id が RESTRICT)
        await self.session.execute(
            delete(AttendanceCorrectionRequest).where(
                AttendanceCorrectionRequest.user_id == user_id
            )
        )
        # ユーザーが承認した申請を NULL クリア
        await self.session.execute(
            update(AttendanceCorrectionRequest)
            .where(AttendanceCorrectionRequest.approved_by_user_id == user_id)
            .values(approved_by_user_id=None)
        )

        # 6. ユーザー本人の勤怠を削除 (user_id が RESTRICT)
        if attendance_ids:
            await self.session.execute(delete(Attendance).where(Attendance.id.in_(attendance_ids)))

        # 7. ユーザー（管理者）が実行した締め処理（ロック）の削除 (locked_by_user_id が RESTRICT)
        await self.session.execute(
            delete(AttendanceLock).where(AttendanceLock.locked_by_user_id == user_id)
        )

        # 8. プロフィール変更ログの削除 (user_id / actor_user_id が RESTRICT)
        await self.session.execute(
            delete(UserProfileChangeLog).where(
                (UserProfileChangeLog.user_id == user_id)
                | (UserProfileChangeLog.actor_user_id == user_id)
            )
        )

        # 9. メール確認トークンの requested_by_user_id を NULL にする、またはユーザーのトークンを削除
        await self.session.execute(
            delete(EmailVerificationRequest).where(EmailVerificationRequest.user_id == user_id)
        )
        await self.session.execute(
            update(EmailVerificationRequest)
            .where(EmailVerificationRequest.requested_by_user_id == user_id)
            .values(requested_by_user_id=None)
        )

        # 10. カードとお知らせ、シフト情報を物理削除（CASCADE 定義されているが明示的に実行）
        await self.session.execute(delete(Card).where(Card.user_id == user_id))
        await self.session.execute(delete(Notification).where(Notification.user_id == user_id))
        await self.session.execute(delete(Shift).where(Shift.user_id == user_id))

        # 10.4. 月次勤務サマリーコメントの最終更新者を NULL にする（本文は残す）
        await self.session.execute(
            update(AttendanceMonthlyComment)
            .where(AttendanceMonthlyComment.updated_by_user_id == user_id)
            .values(updated_by_user_id=None)
        )

        # 10.5. システム設定の更新者を system ユーザーに変更（updated_by_user_id が RESTRICT のため）
        from kint.models.system_setting import SystemSetting

        system_user_exists = (
            await self.session.execute(select(User.id).where(User.id == "system"))
        ).scalar_one_or_none() is not None
        if not system_user_exists:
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

        await self.session.execute(
            update(SystemSetting)
            .where(SystemSetting.updated_by_user_id == user_id)
            .values(updated_by_user_id="system")
        )

        # 11. 最後にユーザーを物理削除
        await self.session.delete(user)

        await self.session.commit()
        return True

    # ------------------------------------------------------------------
    # BE-09: マイページ API (本人プロフィール編集)
    # ------------------------------------------------------------------

    async def update_my_profile(
        self,
        current_user: User,
        data: MeProfileUpdateRequest,
    ) -> User:
        """本人の name / full_name を更新し、監査ログを保存する。"""
        before_name = current_user.name
        before_full_name = current_user.full_name

        if data.name is not None:
            current_user.name = data.name
        if data.full_name is not None:
            current_user.full_name = data.full_name
        if data.name_kana is not None:
            current_user.name_kana = data.name_kana
        if data.department is not None:
            current_user.department = data.department
        if data.worker_id is not None:
            current_user.worker_id = data.worker_id

        log = UserProfileChangeLog(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            event_type="profile",
            before_name=before_name,
            after_name=current_user.name,
            before_full_name=before_full_name,
            after_full_name=current_user.full_name,
            reason="本人によるプロフィール更新",
        )
        self.session.add(log)
        await self.session.commit()
        await self.session.refresh(current_user)
        return current_user

    async def get_my_cards(
        self,
        current_user: User,
    ) -> list[MeCardListItem]:
        """本人に紐付く NFC カード一覧を返す。"""
        result = await self.session.execute(
            select(Card).where(Card.user_id == current_user.id).order_by(Card.created_at)
        )
        cards = result.scalars().all()
        return [
            MeCardListItem(
                card_id=card.id,
                card_idm=card.card_idm,
                name=card.name,
                is_active=bool(card.is_active),
                created_at=card.created_at,
            )
            for card in cards
        ]

    async def rename_my_card(
        self,
        current_user: User,
        card_id: str,
        data: MeCardPatchRequest,
    ) -> MeCardListItem:
        """カード名を変更する。他ユーザーまたは存在しない場合は KintNotFoundError。"""
        result = await self.session.execute(
            select(Card).where(Card.id == card_id, Card.user_id == current_user.id)
        )
        card = result.scalar_one_or_none()
        if card is None:
            raise KintNotFoundError(
                code="CARD_NOT_FOUND",
                message=f"カード '{card_id}' が見つかりません",
            )
        card.name = data.name
        await self.session.commit()
        await self.session.refresh(card)
        return MeCardListItem(
            card_id=card.id,
            card_idm=card.card_idm,
            name=card.name,
            is_active=bool(card.is_active),
            created_at=card.created_at,
        )

    async def delete_my_card(
        self,
        current_user: User,
        card_id: str,
    ) -> None:
        """本人の NFC カードを削除する。他ユーザーのカードまたは存在しない場合は
        KintNotFoundError。"""
        result = await self.session.execute(
            select(Card).where(Card.id == card_id, Card.user_id == current_user.id)
        )
        card = result.scalar_one_or_none()
        if card is None:
            raise KintNotFoundError(
                code="CARD_NOT_FOUND",
                message=f"カード '{card_id}' が見つかりません",
            )
        await self.session.delete(card)
        await self.session.commit()

    async def register_my_card(
        self,
        current_user: User,
        data: MeCardRegistrationRequest,
    ) -> MeCardRegistrationResponse:
        """本人の NFC カード (card_idm) を登録する。IDm 重複時は KintConflictError。"""
        dup = await self.session.execute(select(Card).where(Card.card_idm == data.card_idm))
        if dup.scalar_one_or_none() is not None:
            raise KintConflictError(
                code="CARD_IDM_CONFLICT",
                message=f"カード IDm '{data.card_idm}' はすでに登録されています",
                detail={"card_idm": data.card_idm},
            )

        card = Card(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            card_idm=data.card_idm,
            name=data.name,
            is_active=1,
        )
        self.session.add(card)
        await self.session.commit()
        await self.session.refresh(card)
        return MeCardRegistrationResponse(
            card_id=card.id,
            card_idm=card.card_idm,
            name=card.name,
            is_active=bool(card.is_active),
        )

    async def get_user_cards(self, user_id: str) -> list[MeCardListItem]:
        """指定ユーザーに紐付く NFC カード一覧を返す。ユーザーが存在しない場合は KintNotFoundError。"""
        user = await self.session.get(User, user_id)
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )
        result = await self.session.execute(
            select(Card).where(Card.user_id == user_id).order_by(Card.created_at)
        )
        cards = result.scalars().all()
        return [
            MeCardListItem(
                card_id=card.id,
                card_idm=card.card_idm,
                name=card.name,
                is_active=bool(card.is_active),
                created_at=card.created_at,
            )
            for card in cards
        ]

    async def register_user_card(
        self, user_id: str, data: MeCardRegistrationRequest
    ) -> MeCardRegistrationResponse:
        """指定ユーザーの NFC カード (card_idm) を登録する。ユーザーが存在しない場合は KintNotFoundError、IDm 重複時は KintConflictError。"""
        user = await self.session.get(User, user_id)
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )
        dup = await self.session.execute(select(Card).where(Card.card_idm == data.card_idm))
        if dup.scalar_one_or_none() is not None:
            raise KintConflictError(
                code="CARD_IDM_CONFLICT",
                message=f"カード IDm '{data.card_idm}' はすでに登録されています",
                detail={"card_idm": data.card_idm},
            )

        card = Card(
            id=str(uuid.uuid4()),
            user_id=user_id,
            card_idm=data.card_idm,
            name=data.name,
            is_active=1,
        )
        self.session.add(card)
        await self.session.commit()
        await self.session.refresh(card)
        return MeCardRegistrationResponse(
            card_id=card.id,
            card_idm=card.card_idm,
            name=card.name,
            is_active=bool(card.is_active),
        )

    async def rename_user_card(
        self, user_id: str, card_id: str, data: MeCardPatchRequest
    ) -> MeCardListItem:
        """指定ユーザーのカード名を変更する。ユーザーまたはカードが存在しない場合は KintNotFoundError。"""
        user = await self.session.get(User, user_id)
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )
        result = await self.session.execute(
            select(Card).where(Card.id == card_id, Card.user_id == user_id)
        )
        card = result.scalar_one_or_none()
        if card is None:
            raise KintNotFoundError(
                code="CARD_NOT_FOUND",
                message=f"カード '{card_id}' が見つかりません",
            )
        card.name = data.name
        await self.session.commit()
        await self.session.refresh(card)
        return MeCardListItem(
            card_id=card.id,
            card_idm=card.card_idm,
            name=card.name,
            is_active=bool(card.is_active),
            created_at=card.created_at,
        )

    async def delete_user_card(self, user_id: str, card_id: str) -> None:
        """指定ユーザーの NFC カードを削除する。ユーザーまたはカードが存在しない場合は KintNotFoundError。"""
        user = await self.session.get(User, user_id)
        if user is None:
            raise KintNotFoundError(
                code="USER_NOT_FOUND",
                message=f"ユーザー '{user_id}' が見つかりません",
            )
        result = await self.session.execute(
            select(Card).where(Card.id == card_id, Card.user_id == user_id)
        )
        card = result.scalar_one_or_none()
        if card is None:
            raise KintNotFoundError(
                code="CARD_NOT_FOUND",
                message=f"カード '{card_id}' が見つかりません",
            )
        await self.session.delete(card)
        await self.session.commit()

    async def request_email_change(
        self,
        current_user: User,
        data: EmailChangeRequestCreate,
        mailer: MailAdapter,
    ) -> EmailChangeAcceptedResponse:
        """new_email 宛に確認メールを送信し、EmailVerificationRequest を作成する。
        email 重複時は KintConflictError。メール送信失敗時は KintBadGatewayError。
        """
        new_email = str(data.new_email)

        # 重複チェック（自分自身のメールアドレスも含めて重複扱い）
        dup = await self.session.execute(select(User.id).where(User.email == new_email))
        if dup.scalar_one_or_none() is not None:
            raise KintConflictError(
                code="EMAIL_CONFLICT",
                message=f"メールアドレス '{new_email}' はすでに使用されています",
                detail={"email": new_email},
            )

        # 未完了リクエストをキャンセル
        await self._cancel_pending_email_verification(current_user.id, "email_change")

        # トークン生成・ハッシュ化
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        expires_at = datetime.now(tz=UTC).replace(tzinfo=None) + timedelta(
            hours=settings.email_verification_expire_hours
        )

        evr = EmailVerificationRequest(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            requested_email=new_email,
            verification_type="email_change",
            token_hash=token_hash,
            requested_by_user_id=current_user.id,
            sent_via="resend",
            expires_at=expires_at,
        )
        self.session.add(evr)

        # 監査ログ
        log = UserProfileChangeLog(
            id=str(uuid.uuid4()),
            user_id=current_user.id,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            event_type="email_change_requested",
            before_email=current_user.email,
            after_email=new_email,
            reason="本人によるメールアドレス変更リクエスト",
        )
        self.session.add(log)

        # メール送信（失敗時はロールバック）
        try:
            mailer.send_email_verification(new_email, raw_token, "email_change")
        except KintBadGatewayError:
            await self.session.rollback()
            raise

        await self.session.commit()
        return EmailChangeAcceptedResponse(
            status="pending_confirmation",
            requested_email=new_email,
            expires_at=expires_at,
        )

    async def confirm_email_verification(self, token: str) -> EmailVerificationConfirmResponse:
        """トークンを検証してメールアドレスを確定する。
        email_change の場合はユーザーの email を更新し token_version をインクリメントする。
        """
        token_hash = hashlib.sha256(token.encode()).hexdigest()

        result = await self.session.execute(
            select(EmailVerificationRequest).where(
                EmailVerificationRequest.token_hash == token_hash
            )
        )
        evr = result.scalar_one_or_none()

        if evr is None:
            raise KintBadRequestError(
                code="INVALID_TOKEN",
                message="トークンが無効です",
            )
        now = datetime.now(tz=UTC).replace(tzinfo=None)
        if evr.consumed_at is not None or evr.cancelled_at is not None:
            raise KintBadRequestError(
                code="TOKEN_ALREADY_USED",
                message="このトークンはすでに使用済みです",
            )
        if evr.expires_at < now:
            raise KintBadRequestError(
                code="TOKEN_EXPIRED",
                message="トークンの有効期限が切れています",
            )

        # ユーザー取得
        user_result = await self.session.execute(select(User).where(User.id == evr.user_id))
        user = user_result.scalar_one_or_none()
        if user is None:
            raise KintBadRequestError(
                code="USER_NOT_FOUND",
                message="対象ユーザーが見つかりません",
            )

        before_email = user.email
        confirmed_email = evr.requested_email

        # トークンを消費済みに更新
        evr.consumed_at = now

        if evr.verification_type == "email_change":
            user.email = confirmed_email
            user.email_verified_at = now
            user.token_version = (user.token_version or 1) + 1

            log = UserProfileChangeLog(
                id=str(uuid.uuid4()),
                user_id=user.id,
                actor_user_id=user.id,
                actor_role=user.role,
                event_type="email_change_confirmed",
                before_email=before_email,
                after_email=confirmed_email,
                reason="メールアドレス変更確認完了",
            )
            self.session.add(log)
        elif evr.verification_type == "signup":
            user.email_verified_at = now

        await self.session.commit()
        return EmailVerificationConfirmResponse(
            verification_type=evr.verification_type,  # type: ignore[arg-type]
            email=confirmed_email,
            status="confirmed",
        )

    async def _cancel_pending_email_verification(
        self, user_id: str, verification_type: str
    ) -> None:
        """指定ユーザーの未消費・未キャンセルな確認リクエストをキャンセルする。"""
        now = datetime.now(tz=UTC).replace(tzinfo=None)
        result = await self.session.execute(
            select(EmailVerificationRequest).where(
                EmailVerificationRequest.user_id == user_id,
                EmailVerificationRequest.verification_type == verification_type,
                EmailVerificationRequest.consumed_at.is_(None),
                EmailVerificationRequest.cancelled_at.is_(None),
            )
        )
        for evr in result.scalars().all():
            evr.cancelled_at = now

    async def export_users(self) -> list[UserBackupSchema]:
        """全ユーザーとそれに紐づくカード情報をエクスポート形式で取得する。"""
        result = await self.session.execute(
            select(User).options(selectinload(User.cards)).order_by(User.created_at)
        )
        users = result.scalars().all()

        backup_list = []
        for u in users:
            cards_backup = [
                CardBackupSchema(card_idm=c.card_idm, name=c.name, is_active=bool(c.is_active))
                for c in u.cards
            ]
            backup_list.append(
                UserBackupSchema(
                    id=u.id,
                    name=u.name,
                    full_name=u.full_name,
                    name_kana=u.name_kana,
                    department=u.department,
                    worker_id=u.worker_id,
                    hourly_wage=u.hourly_wage,
                    commuting_allowance=u.commuting_allowance,
                    tax_category=u.tax_category,  # type: ignore[arg-type]
                    email=u.email,
                    google_sub=u.google_sub,
                    role=u.role,  # type: ignore[arg-type]
                    google_calendar_id=u.google_calendar_id,
                    email_verified_at=u.email_verified_at,
                    is_active=bool(u.is_active),
                    cards=cards_backup,
                )
            )
        return backup_list

    async def import_users(self, backup_data: list[UserBackupSchema]) -> dict:
        """ユーザーとカード情報の一括復元（UPSERT）を行う。エラー時は該当ユーザーのみスキップする。"""
        imported_count = 0
        updated_count = 0
        failed_count = 0
        errors = []

        # ファイル内でのカードIDmの重複チェック用
        idm_to_user = {}
        file_duplicate_idms = set()
        for u_data in backup_data:
            for c_data in u_data.cards:
                if c_data.card_idm in idm_to_user:
                    file_duplicate_idms.add(c_data.card_idm)
                idm_to_user[c_data.card_idm] = u_data.id

        # 順次UPSERT処理
        for u_data in backup_data:
            # 各ユーザーごとにセーブポイントを作成し、エラー時はそのユーザーのみロールバックする
            async with self.session.begin_nested():
                try:
                    # 1. ファイル内重複チェックに引っかかっているか検証
                    for c_data in u_data.cards:
                        if c_data.card_idm in file_duplicate_idms:
                            raise KintConflictError(
                                code="CARD_IDM_CONFLICT",
                                message=f"カード IDm '{c_data.card_idm}' がインポートファイル内で複数定義されています",
                            )

                    # 2. 既存DBのカード重複チェック (他ユーザーが既にそのIDmを使っているか)
                    for c_data in u_data.cards:
                        stmt = select(Card).where(Card.card_idm == c_data.card_idm)
                        res = await self.session.execute(stmt)
                        existing_card = res.scalar_one_or_none()
                        if existing_card is not None and existing_card.user_id != u_data.id:
                            raise KintConflictError(
                                code="CARD_IDM_CONFLICT",
                                message=f"カード IDm '{c_data.card_idm}' はすでに別のユーザー（ID: {existing_card.user_id}）に登録されています",
                            )

                    # 3. 既存DBのメールアドレス重複チェック (他ユーザーが既にそのアドレスを使っているか)
                    stmt = select(User).where(User.email == u_data.email, User.id != u_data.id)
                    res = await self.session.execute(stmt)
                    dup_email_user = res.scalar_one_or_none()
                    if dup_email_user is not None:
                        raise KintConflictError(
                            code="EMAIL_CONFLICT",
                            message=f"メールアドレス '{u_data.email}' はすでに別のユーザー（ID: {dup_email_user.id}）に使用されています",
                        )

                    # 4. ユーザー情報のUPSERT
                    stmt = (
                        select(User).where(User.id == u_data.id).options(selectinload(User.cards))
                    )
                    res = await self.session.execute(stmt)
                    user = res.scalar_one_or_none()

                    is_new = False
                    if user is None:
                        is_new = True
                        user = User(id=u_data.id)
                        self.session.add(user)

                    user.name = u_data.name
                    user.full_name = u_data.full_name
                    user.name_kana = u_data.name_kana
                    user.department = u_data.department
                    user.worker_id = u_data.worker_id
                    user.hourly_wage = u_data.hourly_wage
                    user.commuting_allowance = u_data.commuting_allowance
                    user.tax_category = u_data.tax_category
                    user.email = u_data.email
                    user.role = u_data.role
                    user.is_active = 1 if u_data.is_active else 0
                    user.google_sub = u_data.google_sub
                    user.google_calendar_id = u_data.google_calendar_id
                    user.email_verified_at = u_data.email_verified_at

                    # 5. カード同期
                    backup_idms = {c.card_idm for c in u_data.cards}

                    # インポートファイルに含まれない既存カードは物理削除
                    if not is_new:
                        for existing_card in list(user.cards):
                            if existing_card.card_idm not in backup_idms:
                                await self.session.delete(existing_card)

                    # インポートに含まれるカードをUPSERT
                    existing_cards_by_idm = (
                        {c.card_idm: c for c in user.cards} if not is_new else {}
                    )
                    for c_data in u_data.cards:
                        if c_data.card_idm in existing_cards_by_idm:
                            c_obj = existing_cards_by_idm[c_data.card_idm]
                            c_obj.name = c_data.name
                            c_obj.is_active = 1 if c_data.is_active else 0
                        else:
                            new_card = Card(
                                id=str(uuid.uuid4()),
                                user_id=user.id,
                                card_idm=c_data.card_idm,
                                name=c_data.name,
                                is_active=1 if c_data.is_active else 0,
                            )
                            self.session.add(new_card)

                    # セーブポイント内で一時的にDBへフラッシュし制約違反等を検知する
                    await self.session.flush()

                    if is_new:
                        imported_count += 1
                    else:
                        updated_count += 1

                except Exception as e:
                    # このユーザーのセーブポイントでの変更のみロールバックされる
                    failed_count += 1
                    code = getattr(e, "code", "IMPORT_ERROR")
                    message = getattr(e, "message", str(e))
                    errors.append(ImportErrorItem(id=u_data.id, code=code, message=message))

        await self.session.commit()
        return {
            "imported_count": imported_count,
            "updated_count": updated_count,
            "failed_count": failed_count,
            "errors": errors,
        }
