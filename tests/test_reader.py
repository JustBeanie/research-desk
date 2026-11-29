import asyncio
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from starlette.testclient import TestClient

from research_desk import public_fetch
from research_desk.app import create_app
from research_desk.config import Config
from research_desk.store import Store


def test_brief_link_preserves_the_citation_query_and_requires_https(tmp_path):
    origin = "https://reader.example.com"
    config = Config(tmp_path / "state.sqlite3", "http://127.0.0.1:8000", "", "owner",
                    demo=True, reader_url=origin)
    url = "https://example.org/notes?doc=a%26b&next=%2Fone"
    store = Store(config.database, config.day_limit, config.month_limit)
    store.initialize()
    job = store.submit("owner", uuid4().hex, "Example", "openai")
    store.claim()
    store.finish(job, result={"title": "Example", "facts": [], "sources": [
        {"id": "S1", "title": "HTTPS source", "url": url},
        {"id": "S2", "title": "HTTP source", "url": "http://example.org/notes"},
    ]})

    links = []

    class LinkParser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            if tag == "a" and attributes.get("class") == "reader-link":
                links.append(attributes)

    with TestClient(create_app(config), base_url=config.browser_origin) as client:
        page = client.get(f"/briefs/{job}")
    assert page.status_code == 200
    LinkParser().feed(page.text)
    assert len(links) == 1
    link = urlsplit(links[0]["href"])
    assert f"{link.scheme}://{link.netloc}" == origin
    assert link.path == "/open"
    assert parse_qs(link.query) == {"url": [url]}
    assert links[0]["rel"] == "noopener noreferrer"


@pytest.mark.parametrize("target,error", [
    ("https://www.example.com/read", None),
    ("https://private.example.com/read", "non-public network"),
    ("https://desk.example.net/read", "excluded"),
    ("http://www.example.com/read", "public HTTPS URL"),
])
async def test_reader_fetch_checks_the_destination_of_each_redirect(monkeypatch, target, error):
    original_client = httpx.AsyncClient
    requests = []

    async def resolve(host, port, **kwargs):
        assert port == 443
        address = "127.0.0.2" if host == "private.example.com" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    def respond(request):
        assert request.url.host == "93.184.216.34"
        assert request.extensions["sni_hostname"] == request.headers["host"]
        requests.append(request.headers["host"])
        if request.headers["host"] == "example.org":
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              stream=httpx.ByteStream(b"<main>Readable text.</main>"))

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setenv("RD_BLOCKED_DOMAINS", "example.net")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_client(
        transport=httpx.MockTransport(respond), **kw,
    ))
    transport = httpx.ASGITransport(app=public_fetch.create_reader_app())
    async with original_client(transport=transport, base_url="http://fetcher") as client:
        response = await client.post("/fetch", json={"url": "https://example.org/"})
    if error:
        assert error in response.json()["error"]
        assert requests == ["example.org"]
    else:
        assert requests == ["example.org", "www.example.com"]
        assert response.json() == {"source": {
            "url": target, "media_type": "text/html", "document": "<main>Readable text.</main>",
        }}


@pytest.mark.parametrize("route, mode, calls", [
    ("/fetch", "readable", 0), ("/fetch", "shell", 1), ("/fetch", "http_error", 1), ("/fetch", "opt_out", 0),
    ("/fetch", "private_redirect", 0), ("/fetch", "lab_redirect", 0), ("/fetch", "http_redirect", 0),
    ("/fetch", "unsafe_renderer_result", 1), ("/source", "readable", 0), ("/source", "shell", 1),
    ("/source", "private_redirect", 0), ("/source", "unsafe_renderer_result", 1),
])
async def test_reader_only_renders_after_an_eligible_read_failure(monkeypatch, route, mode, calls):
    endpoint = "http://renderer.example.com:3000/scrape"
    original_client = httpx.AsyncClient
    rendered = []

    async def resolve(host, port, **kwargs):
        address = "127.0.0.2" if host == "private.example.com" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    def respond(request):
        if str(request.url) == endpoint:
            rendered.append(request)
            return httpx.Response(200, json={
                "url": "https://private.example.com/" if mode == "unsafe_renderer_result" else "https://example.org/",
                "pageStatusCode": 200, "contentType": "text/html; charset=utf-8",
                "content": "<title>Rendered title</title><main>Rendered article.</main><script>Script text.</script>",
            })
        redirects = {
            "private_redirect": "https://private.example.com/",
            "lab_redirect": "https://desk.example.net/",
            "http_redirect": "http://example.org/",
        }
        if mode in redirects:
            return httpx.Response(302, headers={"location": redirects[mode]})
        if mode == "http_error":
            return httpx.Response(403)
        text = (b"<title>Direct title</title><main>Direct article.</main>" if mode == "readable"
                else b"<title>Example</title><div id='app'></div>")
        return httpx.Response(200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(text))

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setenv("RD_BLOCKED_DOMAINS", "example.net")
    monkeypatch.setenv("RD_READER_FIRECRAWL_URL", endpoint)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_client(
        transport=httpx.MockTransport(respond), **kw,
    ))
    transport = httpx.ASGITransport(app=public_fetch.create_reader_app())
    async with original_client(transport=transport, base_url="http://fetcher") as client:
        response = await client.post(route, json={"url": "https://example.org/",
                                                  "fallback": route == "/fetch" and mode != "opt_out"})
    assert len(rendered) == calls
    page = response.json()
    if route == "/source" and mode in {"readable", "shell"}:
        kind = "Direct" if mode == "readable" else "Rendered"
        assert page["source"] == {"url": "https://example.org/", "title": f"{kind} title", "text": f"{kind} article."}
    elif mode in {"shell", "http_error"}:
        assert page["source"]["document"] == "Rendered article."
        assert page["source"]["renderer"] == "firecrawl"
    elif mode in {"readable", "opt_out"}:
        assert page["source"]["media_type"] == "text/html"
        assert "renderer" not in page["source"]
    else:
        assert "error" in page and "source" not in page
