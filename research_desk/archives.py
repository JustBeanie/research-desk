import asyncio
from typing import Literal

from .public_url import public_page_url
from .retrieval import UpstreamError, bounded_json

ArchiveTarget = Literal["karakeep", "archivebox"]


async def submit_sources(config, client, destination: ArchiveTarget, sources):
    urls = {}
    failed = []
    for source in sources:
        url = public_page_url(source["url"])
        if url is None:
            failed.append(source["id"])
            continue
        urls.setdefault(str(url), []).append(source["id"])

    async def send(origin, endpoint, token, payload):
        async with asyncio.timeout(12):
            return await bounded_json(
                client, "POST", f"{origin}{endpoint}", json=payload,
                headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
            )

    if destination == "archivebox":
        if urls:
            try:
                data = await send(
                    config.archivebox_url, "/api/v1/cli/add", config.archivebox_token,
                    {"urls": list(urls), "tag": "research-desk", "depth": 0, "only_new": True},
                )
                result = data.get("result") if isinstance(data, dict) and data.get("success") is True else None
                accepted = result.get("queued_urls") if isinstance(result, dict) else None
                if not isinstance(accepted, list):
                    raise UpstreamError("ArchiveBox did not confirm the request.")
                failed.extend(source for url, ids in urls.items() if url not in accepted for source in ids)
            except (UpstreamError, TimeoutError):
                failed.extend(source for ids in urls.values() for source in ids)
    else:
        async def bookmark(url):
            try:
                data = await send(
                    config.karakeep_url, "/api/v1/bookmarks", config.karakeep_token,
                    {"type": "link", "url": url, "source": "api"},
                )
                return isinstance(data, dict) and bool(data.get("id"))
            except (UpstreamError, TimeoutError):
                return False

        outcomes = await asyncio.gather(*(bookmark(url) for url in urls))
        failed.extend(source for ids, saved in zip(urls.values(), outcomes, strict=True)
                      if not saved for source in ids)

    return {"destination": destination, "submitted": len(sources) - len(failed), "failed": sorted(failed)}
