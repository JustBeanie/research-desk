import json
import re
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config
from research_desk.service import nextcloud_filename


@pytest.mark.parametrize("legacy_status", [200, 404, 503])
def test_nextcloud_retries_use_one_owned_filename(tmp_path, legacy_status):
    browser = "https://desk.example.com"
    config = Config(
        tmp_path / "state.sqlite3", browser, "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture", openai_key="fixture",
        dav_url="https://files.example.com/remote.php/dav/files/reader/Briefs", dav_user="reader",
        dav_password="fixture",
    )
    saves = []
    lookups = []

    def upstream(request):
        if request.url.host == "workflow.example.com":
            return httpx.Response(200, json={"sources": [
                {"url": "https://docs.k3s.io/release-notes", "title": "Example", "text": "Example."},
            ]})
        if request.url.host == "api.openai.com":
            data = json.dumps({"title": "<sample> – Café/Release?", "facts": [{"text": "<tag>", "source_ids": ["S1"]}]})
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": data}]},
            ]})
        assert request.url.host == "files.example.com"
        if request.method == "HEAD":
            lookups.append(request.url.path)
            return httpx.Response(legacy_status)
        assert request.method == "PUT"
        saves.append((str(request.url), request.content))
        return httpx.Response(204)

    with TestClient(create_app(config, httpx.MockTransport(upstream)), base_url=browser) as client:
        assert client.get("/").status_code == 401
        headers = {"Origin": browser, "Remote-User": "reader"}
        result = client.post("/briefs", data={"question": "Example", "request_id": str(uuid4())},
                             headers=headers, follow_redirects=False)
        path = result.headers["location"]
        deadline = monotonic() + 3
        while client.get(f"{path}/status", headers=headers).json()["status"] != "complete":
            assert monotonic() < deadline
            sleep(0.01)
        assert "&lt;sample&gt;" in client.get(path, headers=headers).text
        assert client.post(f"{path}/export", headers={"Remote-User": "reader"}).status_code == 403
        job_id = path.rsplit("/", 1)[-1]
        for _ in range(2):
            expected = 502 if legacy_status == 503 else 200
            assert client.post(f"{path}/export", headers=headers, content=b"").status_code == expected
        legacy = f"/remote.php/dav/files/reader/Briefs/brief-{job_id}.md"
        assert lookups == [legacy, legacy]
        if legacy_status == 503:
            assert saves == []
            return
        assert len(saves) == 2 and saves[0] == saves[1]
        if legacy_status == 200:
            assert httpx.URL(saves[0][0]).path == legacy
        else:
            assert re.search(rf"/\d{{4}}-\d{{2}}-\d{{2}}-sample-caf%C3%A9-release--{job_id}\.md$", saves[0][0])
        assert b"\\<tag\\>" in saves[0][1]


def test_nextcloud_filename_bounds_unicode_and_handles_punctuation_only():
    brief = {"id": "b" * 32, "created": "2026-09-09T18:00:00+00:00", "result": {"title": "研" * 100}}
    assert nextcloud_filename(brief) == "2026-09-09-" + "研" * 26 + "--" + "b" * 32 + ".md"
    brief["result"]["title"] = "../!?"
    assert nextcloud_filename(brief) == "2026-09-09-research-brief--" + "b" * 32 + ".md"
