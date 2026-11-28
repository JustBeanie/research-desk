import httpx
import pytest
from defusedxml.common import DTDForbidden

from research_desk import official_sources

K3S = official_sources.PROJECTS[0]
K3S_RELEASE = "https://github.com/k3s-io/k3s/releases/tag/v1.37.2%2Bk3s1"
FEED = f"""<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>Other repository</title>
    <link href="https://github.com/example/k3s/releases/tag/v1.37.2"/>
  </entry>
  <entry>
    <title>Release candidate</title>
    <link href="https://github.com/k3s-io/k3s/releases/tag/v1.37.3-rc1%2Bk3s1"/>
  </entry>
  <entry>
    <title>K3s v1.37.2</title>
    <link href="{K3S_RELEASE}"/>
    <content type="html">&lt;p&gt;This release fixes an issue.&lt;/p&gt;</content>
  </entry>
</feed>"""


def test_release_feed_citations_are_repo_scoped_and_prefer_stable():
    source = official_sources.release_source(FEED, K3S, "K3s release notes")
    assert source == {"url": K3S_RELEASE, "title": "K3s v1.37.2", "text": "K3s v1.37.2 This release fixes an issue."}
    assert official_sources.approved_release_url(K3S_RELEASE)
    assert not official_sources.approved_release_url("https://github.com/k3s-io/k3s/releases/tag/v1%2Fother")
    assert not official_sources.approved_release_url("https://github.com/other/k3s/releases/tag/v1.37.2")
    assert official_sources.release_source(FEED, K3S, "K3s 1.36") is None
    assert official_sources.release_source(FEED, K3S, "K3s 1.37.3 rc")["title"] == "Release candidate"


def test_release_feed_disallows_doctypes():
    with pytest.raises(DTDForbidden):
        official_sources.release_source("<!DOCTYPE feed>" + FEED, K3S, "K3s")


async def test_official_reader_handles_partial_failure_and_unsupported_topics(monkeypatch):
    calls = []

    async def document(url, blocked, media_types, **kwargs):
        calls.append(url)
        assert url == K3S.releases + ".atom"
        assert kwargs == {"exact_url": url, "require_complete": True}
        return httpx.URL(url), "application/atom+xml", FEED

    async def docs(url, blocked, *, exact_url):
        calls.append(url)
        assert url == exact_url == K3S.docs
        raise httpx.ReadTimeout("fixture")

    monkeypatch.setattr(official_sources, "fetch_document", document)
    monkeypatch.setattr(official_sources, "fetch_page", docs)
    transport = httpx.ASGITransport(app=official_sources.create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://official") as client:
        response = await client.post("/sources", json={"query": "Unrelated project https://example.org/"})
        assert response.json() == {"sources": []}
        assert not calls
        response = await client.post("/sources", json={"query": "K3s release notes https://example.org/"})
        assert [source["url"] for source in response.json()["sources"]] == [K3S_RELEASE]
        assert set(calls) == {K3S.docs, K3S.releases + ".atom"}
