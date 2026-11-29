import asyncio
import json
import socket
import ssl
from enum import Enum
from html.parser import HTMLParser
from ipaddress import ip_address
from os import environ
from urllib.parse import urljoin

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from .public_url import MAX_URL_LENGTH, public_page_url

MAX_PAGE_BYTES = 1024 * 1024
MAX_TEXT = 5000
REDIRECTS = {301, 302, 303, 307, 308}
PAGE_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
READER_TEXT_LIMIT = 64 * 1024
BROWSER_RESPONSE_LIMIT = 2 * MAX_PAGE_BYTES


class PageFailure(Enum):
    INVALID_URL = "Use a public HTTP or HTTPS URL."
    HTTPS_REQUIRED = "Use a public HTTPS URL."
    BLOCKED_HOST = "This hostname is excluded from public page fetching."
    DNS_ERROR = "The page hostname could not be resolved."
    NON_PUBLIC_ADDRESS = "The page resolves to a non-public network address."
    NO_IPV4 = "The page does not have a public IPv4 address."
    HTTP_ERROR = "The website returned an HTTP error."
    MEDIA_TYPE = "The URL must return a web page or plain text."
    CONTENT_ENCODING = "The page uses an unsupported content encoding."
    TOO_LARGE = "The response was too large."
    PARSE_ERROR = "The page could not be parsed."
    NO_TEXT = "No readable text was found on the page."
    REDIRECT_LIMIT = "The page redirected too many times."


PAGE_ERROR_MESSAGES = {failure: failure.value for failure in PageFailure}
FETCH_UNAVAILABLE = "The public page could not be reached."
RENDER_FAILURES = frozenset({
    PageFailure.HTTP_ERROR, PageFailure.CONTENT_ENCODING, PageFailure.PARSE_ERROR, PageFailure.NO_TEXT,
})


class PageError(ValueError):
    def __init__(self, failure):
        super().__init__(failure.value)
        self.failure = failure


class PageText(HTMLParser):
    ignored_tags = frozenset({"script", "style", "template", "noscript", "svg", "nav", "footer", "iframe"})

    def __init__(self):
        super().__init__()
        self.title = []
        self.text = []
        self.preferred = []
        self.in_title = False
        self.main_depth = 0
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored_tags:
            self.ignored.append(tag)
        elif tag == "title":
            self.in_title = True
        elif tag in {"main", "article"}:
            self.main_depth += 1

    def handle_endtag(self, tag):
        if self.ignored and tag == self.ignored[-1]:
            self.ignored.pop()
        elif tag == "title":
            self.in_title = False
        elif tag in {"main", "article"}:
            self.main_depth = max(0, self.main_depth - 1)

    def handle_data(self, data):
        if not self.ignored and (data := " ".join(data.split())):
            if self.in_title:
                self.title.append(data)
                return
            else:
                self.text.append(data)
                if self.main_depth:
                    self.preferred.append(data)


async def resolve_public(host, port):
    try:
        replies = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PageError(PageFailure.DNS_ERROR) from exc
    addresses = {ip_address(reply[4][0]) for reply in replies}
    if not addresses or any(not addr.is_global or addr.is_multicast or addr.is_reserved for addr in addresses):
        raise PageError(PageFailure.NON_PUBLIC_ADDRESS)
    ipv4 = sorted(addr for addr in addresses if addr.version == 4)
    if not ipv4:
        raise PageError(PageFailure.NO_IPV4)
    return str(ipv4[0])


async def checked_target(value, blocked_domains, *, https_only=False, exact_url=None):
    url = public_page_url(value)
    if url is None or (https_only and url.scheme != "https"):
        raise PageError(PageFailure.HTTPS_REQUIRED if https_only else PageFailure.INVALID_URL)
    host = url.raw_host.decode("ascii")
    if exact_url is not None and str(url) != exact_url:
        raise PageError(PageFailure.BLOCKED_HOST)
    if any(host == domain or host.endswith("." + domain) for domain in blocked_domains):
        raise PageError(PageFailure.BLOCKED_HOST)
    address = await resolve_public(host, url.port or (443 if url.scheme == "https" else 80))
    return url, host, address


async def fetch_document(value, blocked_domains, media_types, *, exact_url=None, require_complete=False,
                         https_only=False):
    for _ in range(5):
        url, host, address = await checked_target(value, blocked_domains, https_only=https_only, exact_url=exact_url)
        # The socket uses the checked IP. TLS still validates the original hostname.
        async with (
            httpx.AsyncClient(timeout=7, follow_redirects=False, trust_env=False) as http,
            http.stream(
                "GET", url.copy_with(host=address),
                headers={"Host": host, "Accept-Encoding": "identity", "User-Agent": "Research Desk"},
                extensions={"sni_hostname": host},
            ) as response,
        ):
            if response.status_code in REDIRECTS and response.headers.get("location"):
                value = urljoin(str(url), response.headers["location"])
                continue
            if not response.is_success:
                raise PageError(PageFailure.HTTP_ERROR)
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower().strip()
            if content_type not in media_types:
                raise PageError(PageFailure.MEDIA_TYPE)
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise PageError(PageFailure.CONTENT_ENCODING)
            body = bytearray()
            async for chunk in response.aiter_raw(chunk_size=16384):
                if require_complete and len(body) + len(chunk) > MAX_PAGE_BYTES:
                    raise PageError(PageFailure.TOO_LARGE)
                body.extend(chunk[:MAX_PAGE_BYTES - len(body)])
                if not require_complete and len(body) >= MAX_PAGE_BYTES:
                    break
            try:
                decoded = body.decode(response.encoding or "utf-8", errors="replace")
            except LookupError:
                decoded = body.decode("utf-8", errors="replace")
        return url, content_type, decoded
    raise PageError(PageFailure.REDIRECT_LIMIT)


def page_text(content_type, decoded):
    if content_type == "text/plain":
        return "", " ".join(decoded.split())
    parser = PageText()
    try:
        parser.feed(decoded)
        parser.close()
    except (ValueError, AssertionError) as exc:
        raise PageError(PageFailure.PARSE_ERROR) from exc
    return " ".join(parser.title), " ".join(parser.preferred or parser.text)


async def fetch_page(value, blocked_domains, *, exact_url=None):
    url, content_type, decoded = await fetch_document(value, blocked_domains, PAGE_TYPES, exact_url=exact_url)
    title, text = page_text(content_type, decoded)
    return source_summary(url, title, text)


def source_summary(url, title, text):
    if not text:
        raise PageError(PageFailure.NO_TEXT)
    return {"url": str(url), "title": (title or url.host)[:200], "text": text[:MAX_TEXT]}


async def render_reader_page(endpoint, value, blocked, *, source_only=False):
    url, _, _ = await checked_target(value, blocked, https_only=True)
    verify = ssl.create_default_context(cafile=ca) if (ca := environ.get("RD_INTERNAL_CA")) else True
    async with (
        httpx.AsyncClient(timeout=15, trust_env=False, verify=verify) as client,
        client.stream("POST", endpoint, json={
            "url": str(url), "timeout": 12000, "wait_after_load": 500, "skip_tls_verification": False,
        }) as response,
    ):
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes(16384):
            if len(data) + len(chunk) > BROWSER_RESPONSE_LIMIT:
                raise PageError(PageFailure.TOO_LARGE)
            data.extend(chunk)
    page = json.loads(data)
    if not isinstance(page, dict) or page.get("pageError") or page.get("pageStatusCode") != 200:
        raise PageError(PageFailure.HTTP_ERROR)
    final_url, _, _ = await checked_target(page.get("url"), blocked, https_only=True)
    media_type = str(page.get("contentType", "")).split(";", 1)[0].lower().strip()
    if media_type not in PAGE_TYPES or not isinstance(page.get("content"), str):
        raise PageError(PageFailure.MEDIA_TYPE)
    title, text = page_text(media_type, page["content"])
    if source_only:
        return source_summary(final_url, title, text)
    if not text:
        raise PageError(PageFailure.NO_TEXT)
    return {"url": str(final_url), "media_type": "text/plain", "document": text[:READER_TEXT_LIMIT],
            "renderer": "firecrawl"}


async def fetch_reader_page(value, blocked, renderer, *, source_only=False):
    try:
        async with asyncio.timeout(8 if renderer else 20):
            origin, media_type, document = await fetch_document(value, blocked, PAGE_TYPES, https_only=True)
            if renderer or source_only:
                title, text = page_text(media_type, document)
                if not text or (len(text) < 200 and any(message in text.lower() for message in (
                    "enable javascript", "javascript is required", "checking your browser",
                ))):
                    raise PageError(PageFailure.NO_TEXT)
                if source_only:
                    return source_summary(origin, title, text)
        return {"url": str(origin), "media_type": media_type, "document": document}
    except PageError as exc:
        if not renderer or exc.failure not in RENDER_FAILURES:
            raise
    except (httpx.HTTPError, TimeoutError):
        if not renderer:
            raise
    return await render_reader_page(renderer, value, blocked, source_only=source_only)


def create_app(*, reader=False):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    blocked = tuple(domain.strip().lower().strip(".") for domain in environ.get("RD_BLOCKED_DOMAINS", "").split(",")
                    if domain.strip())
    renderer = environ.get("RD_READER_FIRECRAWL_URL", "") if reader else ""
    active = asyncio.Semaphore(2)

    @app.get("/livez")
    async def health():
        return Response(status_code=204)

    @app.post("/fetch")
    async def fetch(request: Request):
        length = request.headers.get("content-length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 4 or int(length) > 4096:
            return Response(status_code=413)
        try:
            payload = await request.json()
        except ValueError:
            return Response(status_code=400)
        url = payload.get("url") if isinstance(payload, dict) else None
        if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
            return Response(status_code=400)
        source_only = request.url.path == "/source"
        fallback = renderer if source_only or payload.get("fallback") is True else ""
        try:
            async with asyncio.timeout(25 if fallback else 20), active:
                if reader:
                    page = await fetch_reader_page(url, blocked, fallback, source_only=source_only)
                else:
                    page = await fetch_page(url, blocked)
        except PageError as exc:
            return JSONResponse({"error": PAGE_ERROR_MESSAGES.get(exc.failure, FETCH_UNAVAILABLE)})
        except (httpx.HTTPError, TimeoutError, ValueError):
            return JSONResponse({"error": FETCH_UNAVAILABLE})
        return JSONResponse({"source": page})

    if reader:
        app.add_api_route("/source", fetch, methods=["POST"])
    return app


def create_reader_app():
    return create_app(reader=True)
