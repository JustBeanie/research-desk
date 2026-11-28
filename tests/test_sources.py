import json

import httpx
import pytest

from research_desk.config import Config
from research_desk.providers import generate
from research_desk.retrieval import UpstreamError, approved_url, retrieve


@pytest.mark.parametrize("url", [
    "http://docs.k3s.io/release-notes", "https://example.com", "https://docs.k3s.io.example.com",
    "https://docs.k3s.io:443/path", "https://user@docs.k3s.io/", "https://docs.k3s.io/#example",
])
def test_reject_unapproved_sources(url):
    assert not approved_url(url)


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
