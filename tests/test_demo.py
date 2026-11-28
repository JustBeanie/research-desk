from uuid import uuid4

from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config


def test_browser_demo(tmp_path):
    origin = "http://127.0.0.1:8000"
    config = Config(tmp_path / "test.sqlite3", origin, "", "demo", demo=True)
    with TestClient(create_app(config), base_url=origin) as browser:
        assert "Research Desk" in browser.get("/").text
        assert browser.get("/mcp").status_code == 404
        assert browser.get("/livez").status_code == 204
        form = {"request_id": str(uuid4()), "question": "What changed?", "provider": "openrouter"}
        assert browser.post("/briefs", data=form).status_code == 403
        result = browser.post("/briefs", data=form, headers={"Origin": origin}, follow_redirects=False)
        assert result.status_code == 303
        page = browser.get(result.headers["location"])
        assert "Example documentation brief" in page.text
        assert "https://docs.k3s.io/release-notes" in page.text
        assert browser.get(f"{page.url}/markdown").text.startswith("# Example")
        assert browser.get("/briefs/unknown").status_code == 404
        assert browser.get("/static/desk.css").status_code == 200
