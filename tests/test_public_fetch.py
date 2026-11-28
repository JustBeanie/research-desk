import asyncio
import socket

import httpx
import pytest

from research_desk import public_fetch
from research_desk.public_url import public_page_url


@pytest.mark.parametrize("url", [
    "file:///tmp/page.html",
    "http://127.0.0.1/",
    "https://example.internal/",
    "https://example.org:8080/",
    "https://someone@example.org/",
])
def test_reject_non_public_page_urls(url):
    assert public_page_url(url) is None


async def test_reject_public_names_with_a_private_dns_answer(monkeypatch):
    async def dns(*args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0)),
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    with pytest.raises(public_fetch.PageError, match="non-public network"):
        await public_fetch.resolve_public("example.org", 443)


async def test_fetch_error_uses_public_message_instead_of_exception_text(monkeypatch):
    async def dns(*args, **kwargs):
        raise OSError("Internal resolver detail")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
    transport = httpx.ASGITransport(app=public_fetch.create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://fetcher") as client:
        response = await client.post("/fetch", json={"url": "https://example.org/"})
    assert response.json() == {"error": "The page hostname could not be resolved."}


async def test_public_redirect_is_checked_and_connection_uses_resolved_ip(monkeypatch):
    resolved = []
    original_client = httpx.AsyncClient

    async def resolve(host, port):
        resolved.append((host, port))
        return "93.184.216.34"

    def respond(request):
        assert request.url.host == "93.184.216.34"
        assert request.extensions["sni_hostname"] == request.headers["host"]
        if request.headers["host"] == "example.org":
            return httpx.Response(302, headers={"location": "https://www.example.com/read#chapter"})
        assert request.headers["host"] == "www.example.com"
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, stream=httpx.ByteStream(
            b"<title>Test page</title><nav>Links</nav><main><p>Readable text.</p><script>Hidden</script></main>",
        ))

    monkeypatch.setattr(public_fetch, "resolve_public", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original_client(
        transport=httpx.MockTransport(respond), **kw,
    ))
    result = await public_fetch.fetch_page("http://example.org/", ())
    assert resolved == [("example.org", 80), ("www.example.com", 443)]
    assert result == {"url": "https://www.example.com/read", "title": "Test page", "text": "Readable text."}
    with pytest.raises(public_fetch.PageError, match="excluded"):
        await public_fetch.fetch_page("http://example.org/", ("example.com",))
