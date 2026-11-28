import json
import re
from urllib.parse import urlsplit

import httpx

ORIGINS = frozenset({
    "www.home-assistant.io", "docs.k3s.io", "forgejo.org", "docs.n8n.io", "docs.searxng.org",
})
MAX_PAYLOAD = 256 * 1024


class UpstreamError(Exception):
    pass


def approved_url(value):
    if not isinstance(value, str) or len(value) > 1800 or re.search(r"[\x00-\x20\\\x7f<>]", value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and url.netloc in ORIGINS and not url.fragment
    except ValueError:
        return False


def validate_query(value):
    query = value.strip()
    if not query or len(query) > 600 or any(ord(char) < 32 and char not in "\n\t" for char in query):
        raise ValueError("Enter a question or public documentation URL of up to 600 characters.")
    if re.match(r"^[a-zA-Z][\w+.-]*://", query) and not approved_url(query):
        raise ValueError("Use an HTTPS URL on one of the approved documentation sites.")
    return query


async def bounded_json(client, method, url, **kwargs):
    try:
        async with client.stream(method, url, **kwargs) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise UpstreamError("The upstream returned an unexpected encoding.")
            data = bytearray()
            async for chunk in response.aiter_bytes(16384):
                if len(data) + len(chunk) > MAX_PAYLOAD:
                    raise UpstreamError("The upstream returned too much data.")
                data.extend(chunk)
            return json.loads(data)
    except (httpx.HTTPError, ValueError) as exc:
        raise UpstreamError("The upstream request failed.") from exc


async def retrieve(config, client, query):
    if config.demo:
        return [{
            "id": "S1", "title": "Example release notes",
            "url": "https://docs.k3s.io/release-notes",
            "text": "For this sample, the release notes record upgrade considerations and fixes.",
        }]
    data = await bounded_json(
        client, "POST", config.webhook, json={"query": query, "url": query if approved_url(query) else None},
        headers={"Authorization": f"Bearer {config.webhook_token}", "Accept-Encoding": "identity"},
    )
    raw_sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(raw_sources, list) or len(raw_sources) > 5:
        raise UpstreamError("The retrieval workflow returned an unexpected response.")
    sources = []
    seen = set()
    for source in raw_sources:
        if not isinstance(source, dict):
            continue
        url = source.get("url")
        if not approved_url(url) or url in seen:
            continue
        if not isinstance(source.get("title"), str) or not isinstance(source.get("text"), str):
            continue
        text = source["text"].strip()[:5000]
        if text:
            seen.add(url)
            sources.append({"id": f"S{len(sources) + 1}", "url": url, "title": source["title"][:200], "text": text})
    return sources
