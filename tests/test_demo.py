import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config


def test_browser_demo(tmp_path):
    origin = "http://127.0.0.1:8000"
    config = Config(tmp_path / "test.sqlite3", origin, "", "demo", demo=True)
    with TestClient(create_app(config), base_url=origin) as browser:
        home = browser.get("/")
        assert "Research Desk" in home.text
        assert home.headers["referrer-policy"] == "same-origin"
        assert browser.get("/mcp").status_code == 404
        assert browser.get("/livez").status_code == 204
        form = {"request_id": str(uuid4()), "question": "What changed?", "provider": "openrouter"}
        assert browser.post("/briefs", data=form).status_code == 403
        assert browser.post("/briefs", data=form, headers={"Origin": "null"}).status_code == 403
        result = browser.post("/briefs", data=form, headers={"Origin": origin}, follow_redirects=False)
        assert result.status_code == 303
        page = browser.get(result.headers["location"])
        assert "Example documentation brief" in page.text
        assert "https://docs.k3s.io/release-notes" in page.text
        markdown = browser.get(f"{page.url}/markdown").text
        assert markdown.startswith("# Example")
        assert "https://docs.k3s.io/release-notes" in markdown
        assert browser.get("/briefs/unknown").status_code == 404
        assert browser.get("/static/desk.css").status_code == 200

        # Take the backup while the source app is still serving requests.
        backup = tmp_path / "restored.sqlite3"
        script = Path(__file__).resolve().parents[1] / "scripts" / "backup_sqlite.py"
        subprocess.run([sys.executable, str(script), str(config.database), str(backup)], check=True)

    with TestClient(create_app(replace(config, database=backup)), base_url=origin) as restored:
        restored_page = restored.get(page.url.path)
        assert restored_page.status_code == 200
        assert "Example documentation brief" in restored_page.text
        assert restored.get(f"{page.url.path}/markdown").text == markdown
