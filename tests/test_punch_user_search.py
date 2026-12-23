import base64
from datetime import UTC, datetime

from httpx import AsyncClient


async def _create_user(session, **kwargs) -> object:
    """テスト用ユーザーを DB に作成する。"""
    from kint.models.user import User

    defaults = {
        "id": "user-001@example.com",
        "name": "taro",
        "full_name": "山田 太郎",
        "name_kana": "やまだ たろう",
        "department": "情報学部",
        "worker_id": "17124001",
        "email": "user-001@example.com",
        "role": "employee",
        "is_active": 1,
        "token_version": 1,
    }
    defaults.update(kwargs)
    user = User(**defaults)
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


class TestSearchPunchUsers:
    async def test_requires_device_token(self, client: AsyncClient) -> None:
        """打刻端末トークン未指定なら 401 を返す。"""
        resp = await client.get("/api/v1/punches/users", params={"q": "山田"})
        assert resp.status_code == 401
        assert resp.json()["code"] == "DEVICE_TOKEN_REQUIRED"

    async def test_invalid_device_token_returns_401(self, client: AsyncClient) -> None:
        """無効な打刻端末トークンなら 401 を返す。"""
        resp = await client.get(
            "/api/v1/punches/users",
            params={"q": "山田"},
            headers={"X-Punch-Device-Token": "invalid-token"},
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == "DEVICE_TOKEN_INVALID"

    async def test_search_returns_only_full_name_and_opaque_selection_token(
        self, client: AsyncClient, session: object, device_headers: dict[str, str]
    ) -> None:
        """氏名の部分一致で氏名と不透明トークンのみを返し、PII を含めない。"""
        await _create_user(session)
        await _create_user(
            session,
            id="user-002@example.com",
            name="hanako",
            full_name="山田 花子",
            name_kana="やまだ はなこ",
            email="user-002@example.com",
        )
        await _create_user(
            session,
            id="user-003@example.com",
            name="jiro",
            full_name="山田 次郎",
            email="user-003@example.com",
            is_active=0,
        )

        resp = await client.get(
            "/api/v1/punches/users",
            params={"q": "山田"},
            headers=device_headers,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert [user["full_name"] for user in data["users"]] == ["山田 太郎", "山田 花子"]
        first = data["users"][0]
        assert set(first.keys()) == {"selection_token", "full_name"}
        assert "example.com" not in resp.text
        assert "17124001" not in resp.text
        assert "情報学部" not in resp.text
        assert "やまだ" not in resp.text

        # JWT ペイロードをデコードしてもメールアドレス / user.id が含まれないこと
        payload_b64 = first["selection_token"].split(".")[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        decoded_payload = base64.urlsafe_b64decode(padded).decode("utf-8")
        assert "user-001" not in decoded_payload
        assert "example.com" not in decoded_payload

    async def test_search_by_partial_display_name_and_kana_returns_candidates(
        self, client: AsyncClient, session: object, device_headers: dict[str, str]
    ) -> None:
        """表示名・ふりがなの部分一致で候補を返す。"""
        await _create_user(session)

        resp_name = await client.get(
            "/api/v1/punches/users",
            params={"q": "tar"},
            headers=device_headers,
        )
        assert resp_name.status_code == 200
        assert [u["full_name"] for u in resp_name.json()["users"]] == ["山田 太郎"]

        resp_kana = await client.get(
            "/api/v1/punches/users",
            params={"q": "やまだ"},
            headers=device_headers,
        )
        assert resp_kana.status_code == 200
        assert [u["full_name"] for u in resp_kana.json()["users"]] == ["山田 太郎"]

    async def test_like_wildcards_are_escaped(
        self, client: AsyncClient, session: object, device_headers: dict[str, str]
    ) -> None:
        """% や _ の LIKE ワイルドカードが全件一致しないこと。"""
        await _create_user(session)

        for query in ("%", "_", "%%", "\\"):
            resp = await client.get(
                "/api/v1/punches/users",
                params={"q": query},
                headers=device_headers,
            )
            assert resp.status_code == 200
            assert resp.json()["users"] == []

    async def test_does_not_search_by_email_department_or_worker_id(
        self, client: AsyncClient, session: object, device_headers: dict[str, str]
    ) -> None:
        """id(メール)・所属・従業員ID では検索できないこと。"""
        await _create_user(session)

        for query in ("example.com", "情報学部", "17124001"):
            resp = await client.get(
                "/api/v1/punches/users",
                params={"q": query},
                headers=device_headers,
            )
            assert resp.status_code == 200
            assert resp.json()["users"] == []

    async def test_search_without_query_returns_422(
        self, client: AsyncClient, device_headers: dict[str, str]
    ) -> None:
        """検索語がない場合は 422 を返す。"""
        resp = await client.get("/api/v1/punches/users", headers=device_headers)
        assert resp.status_code == 422

    async def test_punch_with_selection_token_succeeds_and_invalid_token_returns_401(
        self, client: AsyncClient, session: object, device_headers: dict[str, str]
    ) -> None:
        """selection_token で打刻でき、改ざん・無効トークンは 401 を返す。"""
        await _create_user(session)

        search_resp = await client.get(
            "/api/v1/punches/users",
            params={"q": "山田"},
            headers=device_headers,
        )
        selection_token = search_resp.json()["users"][0]["selection_token"]

        punch_resp = await client.post(
            "/api/v1/punches",
            headers=device_headers,
            json={
                "user_selection_token": selection_token,
                "reason": "カード忘れのため",
                "device_id": "web-browser",
                "occurred_at": datetime.now(tz=UTC).isoformat(),
                "confirm": True,
            },
        )
        assert punch_resp.status_code == 200
        assert punch_resp.json()["action"] == "check_in"
        assert punch_resp.json()["method"] == "user_id"

        bad_resp = await client.post(
            "/api/v1/punches",
            headers=device_headers,
            json={
                "user_selection_token": "tampered.token.value",
                "reason": "カード忘れのため",
                "device_id": "web-browser",
                "occurred_at": datetime.now(tz=UTC).isoformat(),
            },
        )
        assert bad_resp.status_code == 401
        assert bad_resp.json()["code"] == "INVALID_PUNCH_USER_TOKEN"
