"""セキュリティ設定・防御のテスト。"""

import importlib
from unittest.mock import patch

from httpx import ASGITransport, AsyncClient


class TestProductionDocsDisabled:
    async def test_docs_and_openapi_disabled_when_debug_false(self) -> None:
        """DEBUG=False のとき /docs, /redoc, /openapi.json が 404 を返すこと。"""
        import kint.config as config_mod
        import kint.main as main_mod

        try:
            with patch.object(config_mod.settings, "debug", False):
                reloaded = importlib.reload(main_mod)
                async with AsyncClient(
                    transport=ASGITransport(app=reloaded.app),
                    base_url="http://test",
                ) as ac:
                    for path in ("/docs", "/redoc", "/openapi.json"):
                        resp = await ac.get(path)
                        assert resp.status_code == 404, f"{path} returned {resp.status_code}"
        finally:
            importlib.reload(main_mod)


class TestGoogleOAuthCallbackValidation:
    async def test_rejects_non_jwt_credential(self, client: AsyncClient) -> None:
        """POST / の credential が JWT 形式でない場合は 400 を返すこと（XSS 対策）。"""
        resp = await client.post(
            "/",
            data={"credential": "</script><script>alert(1)</script>"},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_CREDENTIAL"

    async def test_accepts_jwt_shaped_credential(self, client: AsyncClient) -> None:
        """POST / の credential が JWT 形式なら 200 HTML を返すこと。"""
        fake_jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0In0.sig_abc-123"
        resp = await client.post("/", data={"credential": fake_jwt})
        assert resp.status_code == 200
        assert "sessionStorage.setItem('google_credential'" in resp.text
        assert fake_jwt in resp.text
