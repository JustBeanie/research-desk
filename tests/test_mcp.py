import json
from datetime import UTC, datetime

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from research_desk.app import create_app
from research_desk.config import Config
from research_desk.oauth import CLIENT_ID, CREATE_SCOPE, METADATA_PATH, READ_SCOPE


def test_authenticated_mcp_discovery_and_scope_isolation(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="fixture", use="sig", alg="RS256")
    host = "https://mcp.example.com"
    issuer = "https://issuer.example.com"
    subject = "fixture-subject"
    config = Config(
        tmp_path / "test.db", "https://desk.example.com", "reader", "owner",
        webhook="https://workflow.example.com/research", webhook_token="fixture",
        openai_key="fixture", mcp_url=f"{host}/mcp", issuer=issuer, oauth_subject=subject,
    )

    def respond(request):
        assert str(request.url) == f"{issuer}/jwks.json"
        return httpx.Response(200, json={"keys": [jwk]})

    now = int(datetime.now(UTC).timestamp())

    def token(**overrides):
        claims = {"iss": issuer, "aud": config.mcp_url, "sub": subject, "client_id": CLIENT_ID,
                  "iat": now - 60, "exp": now + 300, "scope": READ_SCOPE}
        return jwt.encode(claims | overrides, key, algorithm="RS256", headers={"kid": "fixture", "typ": "at+jwt"})

    with TestClient(create_app(config, httpx.MockTransport(respond)), base_url=host) as client:
        assert client.get(METADATA_PATH).json()["resource"] == config.mcp_url
        assert client.get("/").status_code == 404
        assert client.get("/metrics").status_code == 404
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        accept = {"Accept": "application/json, text/event-stream"}
        unauth = client.post("/mcp", json=call, headers=accept)
        assert unauth.status_code == 401
        assert METADATA_PATH in unauth.headers["www-authenticate"]

        def send(value, payload=call, headers=None):
            return client.post("/mcp", json=payload, headers=accept | {"Authorization": f"Bearer {value}"} | (
                headers or {}
            ))

        for invalid in (token(exp=now - 1), token(aud=issuer), token(iss=host), token(sub="other"), token(client_id="other")):
            assert send(invalid).status_code == 401
        listing = send(token()).json()["result"]["tools"]
        assert {tool["name"] for tool in listing} == {"create_brief", "get_brief"}
        assert {tool["name"]: tool["_meta"]["securitySchemes"][0]["scopes"] for tool in listing} == {
            "create_brief": [CREATE_SCOPE], "get_brief": [READ_SCOPE],
        }
        assert send(token(), headers={"Origin": "https://untrusted.example.org"}).status_code == 403
        oversized = call | {"params": {"_meta": {"padding": "x" * 16384}}}
        assert send(token(), oversized).status_code == 413

        modern = {"MCP-Protocol-Version": "2026-07-28", "MCP-Method": "server/discover", "Origin": "https://chatgpt.com"}
        discover = {"jsonrpc": "2.0", "id": 3, "method": "server/discover", "params": {"_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "Fixture client", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }}}
        assert "tools" in send(token(), discover, modern).json()["result"]["capabilities"]

        create = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "create_brief", "arguments": {"question": "Example question", "request_id": "unneeded"},
        }}
        assert send(token(), create).json()["result"]["isError"] is True
