import asyncio
import re
from dataclasses import dataclass
from urllib.parse import unquote

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import FastAPI, Request, Response

from .public_fetch import MAX_TEXT, PageError, PageText, fetch_document, fetch_page

ATOM = "{http://www.w3.org/2005/Atom}"
XML_TYPES = {"application/atom+xml", "application/xml", "text/xml"}
TAG = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9._+@-]|%2[Bb]|%40){0,100}")
VERSION = re.compile(r"(?<!\w)v?([0-9]{1,6}(?:\.[0-9]{1,6}){1,2})(?![0-9]|\.[0-9])")
PREVIEW = re.compile(r"(?:^(?:alpha|beta|nightly|next)|[-.](?:rc|alpha|beta)[.\d]*|\d[ab]\d+)(?:\+.*)?$",
                     re.IGNORECASE)


@dataclass(frozen=True)
class Project:
    aliases: tuple[str, ...]
    docs: str
    releases: str = ""


PROJECTS = (
    Project(("k3s",), "https://docs.k3s.io/", "https://github.com/k3s-io/k3s/releases"),
    Project(("forgejo",), "https://forgejo.org/releases/", "https://codeberg.org/forgejo/forgejo/releases"),
    Project(("n8n",), "https://docs.n8n.io/changelog/release-notes", "https://github.com/n8n-io/n8n/releases"),
    Project(("home assistant", "home-assistant", "hass"), "https://www.home-assistant.io/blog/categories/release-notes/",
            "https://github.com/home-assistant/core/releases"),
    Project(("searxng", "searx ng", "sear xng", "searx"), "https://docs.searxng.org/"),
)


def release_tag(value, project):
    if not project.releases:
        return None
    prefix = project.releases + "/tag/"
    if value.startswith(prefix) and TAG.fullmatch(tag := value[len(prefix):]):
        return tag
    return None


def approved_release_url(value):
    return isinstance(value, str) and any(release_tag(value, project) for project in PROJECTS)


def release_source(document, project, query):
    root = ElementTree.fromstring(document, forbid_dtd=True)
    versions = set(VERSION.findall(query.lower()))
    wants_preview = bool(re.search(r"\b(?:rc\d*|beta|alpha|prerelease|preview)\b|\d[ab]\d+", query.lower()))
    for entry in root.iterfind(f"{ATOM}entry"):
        for link in entry.iterfind(f"{ATOM}link"):
            if link.get("rel", "alternate") != "alternate":
                continue
            url = link.get("href", "")
            tag = release_tag(url, project)
            if tag is not None:
                break
        else:
            continue
        tag = unquote(tag)
        tag_versions = VERSION.findall(tag.lower())
        if versions and not any(actual == wanted or actual.startswith(wanted + ".")
                                for wanted in versions for actual in tag_versions):
            continue
        if not wants_preview and PREVIEW.search(tag):
            continue
        title = entry.findtext(f"{ATOM}title", default=tag).strip() or tag
        content = entry.findtext(f"{ATOM}content") or entry.findtext(f"{ATOM}summary") or ""
        parser = PageText()
        parser.feed(content)
        parser.close()
        text = " ".join([title, *parser.text])
        return {"url": url, "title": title[:200], "text": text[:MAX_TEXT]}
    return None


async def official_sources(query):
    query_lower = query.lower()
    projects = [
        project for project in PROJECTS
        if any(re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", query_lower) for alias in project.aliases)
    ][:2]

    async def docs(project):
        try:
            async with asyncio.timeout(12):
                return await fetch_page(project.docs, (), exact_url=project.docs)
        except (PageError, httpx.HTTPError, TimeoutError, ValueError):
            return None

    async def release(project):
        feed = project.releases + ".atom"
        try:
            async with asyncio.timeout(12):
                _, _, document = await fetch_document(feed, (), XML_TYPES, exact_url=feed, require_complete=True)
                return release_source(document, project, query)
        except (DefusedXmlException, ElementTree.ParseError, httpx.HTTPError, TimeoutError, ValueError, AssertionError):
            return None

    tasks = [docs(project) for project in projects]
    tasks[:0] = [release(project) for project in projects if project.releases]
    sources = await asyncio.gather(*tasks)
    return [source for source in sources if source is not None]


def create_app():
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    active = asyncio.Semaphore(2)

    @app.get("/livez")
    async def health():
        return Response(status_code=204)

    @app.post("/sources")
    async def sources(request: Request):
        length = request.headers.get("content-length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 4 or int(length) > 4096:
            return Response(status_code=413)
        try:
            payload = await request.json()
        except ValueError:
            return Response(status_code=400)
        query = payload.get("query") if isinstance(payload, dict) else None
        if not isinstance(query, str) or len(query) > 600:
            return Response(status_code=400)
        try:
            async with asyncio.timeout(16), active:
                return {"sources": await official_sources(query)}
        except TimeoutError:
            return {"sources": []}

    return app
