"""pytest フィクスチャ定義。"""

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from kint.db import Base, get_db
from kint.main import app

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture
async def engine():
    """テスト用インメモリ SQLite エンジン。テストごとにスキーマを作り直す。"""
    _engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield _engine
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await _engine.dispose()


@pytest.fixture
async def session(engine):
    """テスト用 DB セッション。"""
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as _session:
        yield _session


@pytest.fixture
async def client(session):
    """テスト用 httpx AsyncClient。DB セッションをオーバーライドして実 FastAPI に接続する。"""

    async def _override_get_db():
        yield session

    app.dependency_overrides[get_db] = _override_get_db
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as _client:
        yield _client
    app.dependency_overrides.clear()


@pytest.fixture
def device_headers() -> dict[str, str]:
    """テスト用の有効な打刻端末トークンヘッダーを返す。"""
    from kint.services.punch_device import PunchDeviceService

    token = PunchDeviceService.create_device_token("test-device").device_token
    return {"X-Punch-Device-Token": token}


@pytest.fixture(autouse=True)
def clear_punch_cache():
    """テスト実行ごとに最終打刻時刻のメモリキャッシュをクリアする。"""
    from kint.services.attendance import _LAST_PUNCH_TIME

    _LAST_PUNCH_TIME.clear()
    yield
    _LAST_PUNCH_TIME.clear()


@pytest.fixture(autouse=True)
def reset_shift_sync_state():
    """テスト実行ごとにシフト最終同期時刻（再同期のスロットル用）をクリアする。"""
    from kint.services.calendar_sync import reset_sync_state

    reset_sync_state()
    yield
    reset_sync_state()
