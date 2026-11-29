import asyncio
import time

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .archives import ArchiveTarget
from .providers import Provider
from .retrieval import UpstreamError, bounded_json
from .store import Busy

READ_SCOPE = "briefs:read"
CREATE_SCOPE = "briefs:create"
CLIENT_ID = "research-desk-chatgpt"
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


class OAuthVerifier:
    def __init__(self, config, client):
        self.config = config
        self.client = client
        self.keys = {}
        self.refresh_at = 0.0
        self.refresh_lock = asyncio.Lock()

    async def verify_token(self, token):
        if len(token) > 8192:
            return None
        try:
            header = jwt.get_unverified_header(token)
            if header.get("typ", "").lower() != "at+jwt" or header.get("alg") != "RS256":
                return None
            kid = header.get("kid")
            if not isinstance(kid, str):
                return None
            async with self.refresh_lock:
                if time.monotonic() >= self.refresh_at:
                    self.refresh_at = time.monotonic() + 10
                    self.keys = {}
                    data = await asyncio.wait_for(
                        bounded_json(self.client, "GET", f"{self.config.issuer}/jwks.json"), timeout=5,
                    )
                    self.keys = {
                        key.key_id: key for key in jwt.PyJWKSet.from_dict(data).keys
                        if key.key_type == "RSA" and key.public_key_use in {None, "sig"}
                    }
                    self.refresh_at = time.monotonic() + 120
            key = self.keys.get(kid)
            if key is None:
                return None
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], audience=self.config.mcp_url,
                issuer=self.config.issuer, options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
            if claims["sub"] != self.config.oauth_subject or claims.get("client_id") != CLIENT_ID:
                return None
            scopes = claims.get("scope", "")
            if not isinstance(scopes, str):
                return None
            return AccessToken(
                token=token, client_id=CLIENT_ID, scopes=scopes.split(), expires_at=claims["exp"],
                resource=self.config.mcp_url, subject=claims["sub"],
            )
        except (jwt.PyJWTError, UpstreamError, TimeoutError, TypeError, KeyError, ValueError, AttributeError):
            return None


def build_mcp(config, client, service):
    server = MCPServer(
        "Research Desk",
        instructions="Create a cited brief using a public web page or documentation search. Inputs may go to the selected AI provider.",
        token_verifier=OAuthVerifier(config, client),
        auth=AuthSettings(
            issuer_url=config.issuer, resource_server_url=config.mcp_url, validate_token_resource=True,
        ),
    )

    def authorized(scope):
        token = get_access_token()
        if token is None or scope not in token.scopes:
            raise PermissionError("OAuth permission required")

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True, open_world_hint=True),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": [CREATE_SCOPE]}]},
    )
    async def create_brief(question: str, request_id: str, provider: Provider = "openai") -> dict:
        """Queue a cited brief. Supply one UUID and reuse it when retrying the same request."""
        authorized(CREATE_SCOPE)
        try:
            return {"job_id": service.submit(request_id, question, provider)}
        except (Busy, ValueError) as exc:
            return {"error": str(exc)}

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        meta={"securitySchemes": [{"type": "oauth2", "scopes": [READ_SCOPE]}]},
    )
    async def get_brief(job_id: str) -> dict:
        """Read a brief's status, result and sources using the returned job ID."""
        authorized(READ_SCOPE)
        brief = service.store.get(config.owner, job_id)
        return brief if brief is not None else {"error": "Brief not found"}

    if config.archive_targets:
        @server.tool(
            annotations=ToolAnnotations(read_only_hint=False, idempotent_hint=True, open_world_hint=True),
            meta={"securitySchemes": [{"type": "oauth2", "scopes": [CREATE_SCOPE]}]},
        )
        async def save_brief_sources(job_id: str, destination: ArchiveTarget) -> dict:
            """Save a completed brief's cited URLs to Karakeep or queue them in private ArchiveBox."""
            authorized(CREATE_SCOPE)
            brief = service.store.get(config.owner, job_id)
            if brief is None or brief["status"] != "complete":
                return {"error": "Completed brief not found"}
            try:
                return await service.archive_sources(brief, destination)
            except (Busy, ValueError) as exc:
                return {"error": str(exc)}

    return server
