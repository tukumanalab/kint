"""打刻ルーター。打刻登録とカード忘れ打刻向け公開ユーザー検索を提供する。"""

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from kint.db import get_db
from kint.dependencies import require_punch_device
from kint.schemas.punch import PunchRequest, PunchResponse, PunchUserCandidateListResponse
from kint.services.attendance import PunchService
from kint.services.user import UserService

router = APIRouter(prefix="/punches", tags=["Punch"])


@router.get("/users", response_model=PunchUserCandidateListResponse)
async def search_punch_users(
    q: str = Query(..., min_length=1, max_length=100),
    _device_name: str | None = Depends(require_punch_device),
    session: AsyncSession = Depends(get_db),
) -> PunchUserCandidateListResponse:
    """カード忘れ打刻向けにユーザー候補（氏名と短命の選択トークン）を返す。打刻端末必須。"""
    service = UserService(session)
    return await service.search_punch_candidates(q)


@router.post("", response_model=PunchResponse, status_code=200)
async def punch(
    body: PunchRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    device_name: str | None = Depends(require_punch_device),
    session: AsyncSession = Depends(get_db),
) -> PunchResponse:
    """打刻を登録する。打刻端末必須。

    NFC（card_idm）、顔認証（face_match_token）、
    カード忘れ（user_selection_token / user_id + reason）に対応。
    """
    service = PunchService(session)
    return await service.punch(body, device_name=device_name)
