import json
from uuid import uuid4

import httpx
import pytest
from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config
from research_desk.store import Store


def test_browser_archives_only_owned_citations_and_reports_partial_failure(tmp_path):
    browser = "https://desk.example.com"
    config = Config(
        tmp_path / "state.sqlite3", browser, "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture",
        karakeep_url="http://karakeep.example.com", karakeep_token="bookmark-fixture",
        archivebox_url="http://archivebox.example.com", archivebox_token="archive-fixture",
    )
    urls = ["https://example.org/first", "https://example.org/second"]
    sources = [{"id": f"S{n}", "url": url, "title": f"Source {n}"} for n, url in enumerate(urls, 1)]
    result = {"title": "Example", "facts": [{"text": "Example", "source_ids": ["S1"]}], "sources": sources}
    requests = []

    def upstream(request):
        payload = json.loads(request.content)
        requests.append((request.url.host, request.url.path, request.headers["Authorization"], payload))
        if request.url.host == "karakeep.example.com":
            if payload["url"] == urls[1]:
                return httpx.Response(503)
            return httpx.Response(201, json={"id": "saved"})
        return httpx.Response(200, json={"success": True, "result": {"queued_urls": urls}})

    store = Store(config.database, config.day_limit, config.month_limit)
    store.initialize()
    owned = store.submit("owner", uuid4().hex, "Example", "openai")
    assert store.claim()["id"] == owned
    store.finish(owned, result=result)
    other = store.submit("another-owner", uuid4().hex, "Other", "openai")
    assert store.claim()["id"] == other
    store.finish(other, result=result)

    headers = {"Origin": browser, "Remote-User": "reader"}
    path = f"/briefs/{owned}/sources"
    with TestClient(create_app(config, httpx.MockTransport(upstream)), base_url=browser) as client:
        assert client.post(f"{path}/archivebox").status_code == 401
        assert client.post(f"{path}/archivebox", headers={"Remote-User": "reader"}).status_code == 403
        assert client.post(f"/briefs/{other}/sources/karakeep", headers=headers).status_code == 404
        assert requests == []

        archived = client.post(f"{path}/archivebox", headers=headers, data={"url": "https://ignored.example"})
        assert archived.status_code == 200
        assert "2 submitted to ArchiveBox" in archived.text
        assert requests[0] == ("archivebox.example.com", "/api/v1/cli/add", "Bearer archive-fixture", {
            "urls": urls, "tag": "research-desk", "depth": 0, "only_new": True,
        })
        saved = client.post(f"{path}/karakeep", headers=headers)
        assert saved.status_code == 502
        assert "1 submitted to Karakeep" in saved.text
        assert "Could not submit S2." in saved.text
        assert {item[2] for item in requests[1:]} == {"Bearer bookmark-fixture"}
        assert {item[3]["url"] for item in requests[1:]} == set(urls)


@pytest.mark.parametrize("origin,token", [
    ("https://archive.example.com/path", "fixture"),
    ("https://archive.example.com", ""),
    ("", "fixture"),
])
def test_archives_require_only_an_origin_and_token(tmp_path, origin, token):
    with pytest.raises(ValueError, match="private ArchiveBox origin"):
        Config(
            tmp_path / "state.sqlite3", "https://desk.example.com", "reader", "owner",
            webhook="https://workflow.example.com/webhook", webhook_token="fixture",
            archivebox_url=origin, archivebox_token=token,
        )
