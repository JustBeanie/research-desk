import json
from time import monotonic, sleep
from uuid import uuid4

import httpx
from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config


def test_nextcloud_retries_use_one_owned_filename(tmp_path):
    browser = "https://desk.example.com"
    config = Config(
        tmp_path / "state.sqlite3", browser, "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture", openai_key="fixture",
        dav_url="https://files.example.com/remote.php/dav/files/reader/Briefs", dav_user="reader",
        dav_password="fixture",
    )
    saves = []

    def upstream(request):
        if request.url.host == "workflow.example.com":
            return httpx.Response(200, json={"sources": [
                {"url": "https://docs.k3s.io/release-notes", "title": "Example", "text": "Example."},
            ]})
        if request.url.host == "api.openai.com":
            data = json.dumps({"title": "<sample>", "facts": [{"text": "<tag>", "source_ids": ["S1"]}]})
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": data}]},
            ]})
        assert request.method == "PUT"
        assert request.url.host == "files.example.com"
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
        for _ in range(2):
            assert client.post(f"{path}/export", headers=headers, content=b"").status_code == 200
        assert len(saves) == 2 and saves[0] == saves[1]
        assert b"\\<tag\\>" in saves[0][1]
