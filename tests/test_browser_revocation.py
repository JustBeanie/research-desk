import httpx
from fastapi.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config


def test_browser_permissions_are_rechecked_for_an_existing_session(tmp_path):
    config = Config(
        tmp_path / "db.sqlite3", "https://research.example.com", "operator", "operator",
        webhook="https://workflow.example.com/hook", webhook_token="fixture",
        browser_userinfo_url="https://auth.example.com/userinfo",
    )
    outcome = 200
    observed = []

    def authorize(request):
        observed.append(request)
        assert request.url == config.browser_userinfo_url
        assert request.headers["authorization"] == "Bearer fixture-token"
        assert "cookie" not in request.headers
        return httpx.Response(
            outcome, json={"preferred_username": "operator"},
            headers={"Set-Cookie": "session=ignored; Path=/"},
        )

    with TestClient(
        create_app(config, httpx.MockTransport(authorize)), base_url=config.browser_origin,
    ) as browser:
        headers = {"Remote-User": "operator", "X-Research-Desk-Access-Token": "fixture-token"}
        assert browser.get("/").status_code == 401
        assert browser.get("/", headers=headers).status_code == 200
        outcome = 403
        denied = browser.get("/", headers=headers)
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"
        outcome = 302
        assert browser.get("/", headers=headers).status_code == 503
        assert browser.get("/livez").status_code == 204
    assert len(observed) == 3
