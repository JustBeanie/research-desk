import json

import httpx
import pytest

from research_desk.config import Config
from research_desk.providers import generate
from research_desk.retrieval import UpstreamError, approved_url, retrieve, validate_query


@pytest.mark.parametrize("url", [
    "http://docs.k3s.io/release-notes", "https://example.com", "https://docs.k3s.io.example.com",
    "https://docs.k3s.io:443/path", "https://user@docs.k3s.io/", "https://docs.k3s.io/#example",
])
def test_reject_unapproved_sources(url):
    assert not approved_url(url)


async def test_direct_public_page_uses_isolated_fetcher(tmp_path):
    config = Config(
        tmp_path / "data.sqlite3", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture",
        public_fetch_url="http://fetcher.example.internal/fetch",
    )

    def respond(request):
        assert request.url.host == "fetcher.example.internal"
        assert "authorization" not in request.headers
        assert json.loads(request.content) == {"url": "https://example.org/read"}
        return httpx.Response(200, json={"source": {
            "url": "https://example.org/read", "title": "Public example", "text": "Sample public text",
        }})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        sources = await retrieve(config, client, validate_query("https://example.org/read#part"))
    assert sources == [{"id": "S1", "url": "https://example.org/read", "title": "Public example",
                        "text": "Sample public text"}]


@pytest.mark.parametrize("scheme, response_scheme, expected_fetcher, accepted", [
    ("https", "https", "reader.example.internal", True),
    ("https", "http", "reader.example.internal", False),
    ("http", "http", "fetcher.example.internal", True),
])
async def test_brief_url_uses_shared_reader_only_for_https(tmp_path, scheme, response_scheme, expected_fetcher,
                                                     accepted):
    config = Config(
        tmp_path / "data.sqlite3", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture",
        public_fetch_url="http://fetcher.example.internal/fetch", reader_fetch_url="http://reader.example.internal/source",
    )

    def respond(request):
        assert request.url.host == expected_fetcher
        assert "authorization" not in request.headers
        assert json.loads(request.content) == {"url": f"{scheme}://example.org/read"}
        return httpx.Response(200, json={"source": {
            "url": f"{response_scheme}://example.org/final", "title": "Page", "text": "Article text",
        }})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        sources = await retrieve(config, client, f"{scheme}://example.org/read#chapter")
    assert bool(sources) is accepted
    if accepted:
        assert sources == [{"id": "S1", "url": f"{response_scheme}://example.org/final", "title": "Page",
                            "text": "Article text"}]


async def test_question_can_cite_allowlisted_release_from_workflow(tmp_path):
    config = Config(
        tmp_path / "data.sqlite3", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture",
    )
    wanted = "https://github.com/k3s-io/k3s/releases/tag/v1.37.2%2Bk3s1"
    sources = [{"url": url, "title": "Example", "text": "Public release notes."} for url in (
        wanted, "https://github.com/other/k3s/releases/tag/v1.37.2",
    )]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"sources": sources}))
    async with httpx.AsyncClient(transport=transport) as client:
        assert [source["url"] for source in await retrieve(config, client, "K3s release notes")] == [wanted]


@pytest.mark.parametrize("name", ["openai", "openrouter"])
async def test_fixture_retrieval_and_model_controls(tmp_path, name):
    config = Config(
        tmp_path / "data.sqlite3", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture", openai_key="fixture",
        openrouter_key="fixture",
    )
    citation = "S1"

    def respond(request):
        body = json.loads(request.content)
        if request.url.host == "workflow.example.com":
            assert body == {"query": "sample", "url": None}
            return httpx.Response(200, json={"sources": [
                {"url": "https://docs.k3s.io/release-notes", "title": "Example", "text": "Sample public text"},
                {"url": "https://example.com/redirect", "title": "Excluded", "text": "Out of scope"},
            ]})
        output = json.dumps({"title": "Example", "facts": [{"text": "Sample", "source_ids": [citation]}]})
        if name == "openai":
            assert request.url.host == "api.openai.com"
            assert body["store"] is False
            facts = body["text"]["format"]["schema"]["properties"]["facts"]
            assert (facts["minItems"], facts["maxItems"]) == (1, 6)
            return httpx.Response(200, json={"status": "completed", "output": [
                {"type": "message", "content": [{"type": "output_text", "text": output}]},
            ]})
        assert request.url.host == "openrouter.ai"
        assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": output}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        sources = await retrieve(config, client, "sample")
        assert [source["id"] for source in sources] == ["S1"]
        assert (await generate(config, client, name, "sample", sources)).title == "Example"
        citation = "S2"
        with pytest.raises(UpstreamError, match="outside"):
            await generate(config, client, name, "sample", sources)


@pytest.mark.parametrize(("provider", "response", "error_pattern"), [
    ("openai", {"status": "completed", "output": [
        {"type": "message", "content": [{"type": "refusal", "refusal": "Fixture response"}]},
    ]}, "declined"),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}, "declined"),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, "response limit"),
    ("openai", {"status": "incomplete", "incomplete_details": None}, "stopped"),
    ("openai", {"status": "completed", "output": []}, "did not return a usable brief"),
    ("openrouter", {"choices": [{"finish_reason": "content_filter"}]}, "declined"),
    ("openrouter", {"choices": [{"finish_reason": "length"}]}, "response limit"),
    ("openrouter", {"choices": [{"finish_reason": "stop", "message": {"refusal": "Fixture response"}}]}, "declined"),
    ("openrouter", {"choices": [{"finish_reason": "stop", "message": None}]}, "did not return a usable brief"),
])
async def test_provider_reports_failure_reason(tmp_path, provider, response, error_pattern):
    config = Config(
        tmp_path / "data.sqlite3", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/webhook", webhook_token="fixture",
        openai_key="fixture", openrouter_key="fixture",
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=response))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(UpstreamError, match=error_pattern):
            await generate(config, client, provider, "sample", [])
