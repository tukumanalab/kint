import pytest
from httpx import AsyncClient
from sqlalchemy import select

from kint.models.user import User
from kint.routers.auth import _create_access_token


@pytest.mark.asyncio
async def test_user_create_and_patch_with_new_fields(client: AsyncClient, session) -> None:
    admin = User(
        id="admin@example.com",
        name="管理者",
        full_name="Test Admin",
        email="admin@example.com",
        role="admin",
        is_active=1,
        token_version=1,
    )
    session.add(admin)
    await session.commit()

    token = _create_access_token(admin.id, admin.token_version)
    headers = {"Authorization": f"Bearer {token}"}

    create_payload = {
        "id": "employee1@example.com",
        "name": "emp1",
        "full_name": "青山 太郎",
        "name_kana": "アオヤマ タロウ",
        "department": "情報システム学科",
        "worker_id": "15123001",
        "email": "employee1@example.com",
        "role": "employee",
    }
    resp = await client.post("/api/v1/users", json=create_payload, headers=headers)
    assert resp.status_code == 201, resp.text

    data = resp.json()
    assert data["name_kana"] == "アオヤマ タロウ"
    assert data["department"] == "情報システム学科"
    assert data["worker_id"] == "15123001"

    patch_payload = {
        "name_kana": "アオヤマ ジロウ",
        "department": "メディア社会学科",
        "worker_id": "15123999",
    }
    resp = await client.patch(f"/api/v1/users/{data['id']}", json=patch_payload, headers=headers)
    assert resp.status_code == 200, resp.text

    patched_data = resp.json()
    assert patched_data["name_kana"] == "アオヤマ ジロウ"
    assert patched_data["department"] == "メディア社会学科"
    assert patched_data["worker_id"] == "15123999"

    user_in_db = (
        await session.execute(select(User).where(User.id == "employee1@example.com"))
    ).scalar_one()
    assert user_in_db.name_kana == "アオヤマ ジロウ"
    assert user_in_db.department == "メディア社会学科"
    assert user_in_db.worker_id == "15123999"

    # 時給単価と税区分の設定および null クリア
    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"hourly_wage": 1500, "tax_category": "monthly_otsu"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["hourly_wage"] == 1500
    assert resp.json()["tax_category"] == "monthly_otsu"

    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"hourly_wage": None},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["hourly_wage"] is None

    # 通勤手当の設定・null クリア・バリデーション
    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"commuting_allowance": 640},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["commuting_allowance"] == 640

    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"commuting_allowance": None},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["commuting_allowance"] is None

    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"commuting_allowance": -1},
        headers=headers,
    )
    assert resp.status_code == 422

    resp = await client.patch(
        f"/api/v1/users/{data['id']}",
        json={"commuting_allowance": 100001},
        headers=headers,
    )
    assert resp.status_code == 422
