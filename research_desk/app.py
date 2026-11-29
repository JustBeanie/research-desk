import asyncio
import json
import ssl
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.templating import Jinja2Templates

from .archives import ArchiveTarget
from .config import Config
from .oauth import CREATE_SCOPE, METADATA_PATH, READ_SCOPE, build_mcp
from .providers import OPENAI_ENDPOINT, OPENROUTER_ENDPOINT
from .public_url import public_page_url
from .service import ResearchService, markdown, nextcloud_filename
from .store import Busy

ROOT = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=ROOT / "templates")


def create_app(config=None, transport=None):
    config = config or Config.from_env()
    limits = httpx.Limits(max_connections=8, max_keepalive_connections=4)
    internal_trust = None
    if config.internal_ca:
        internal_trust = ssl.create_default_context()
        internal_trust.load_verify_locations(config.internal_ca)
    mounts = {}
    if config.provider_proxy and not config.demo:
        proxy = httpx.Proxy(config.provider_proxy, ssl_context=internal_trust)
        mounts = {
            f"https://{urlsplit(endpoint).netloc}": httpx.AsyncHTTPTransport(
                proxy=proxy, trust_env=False, limits=limits,
            )
            for endpoint in (OPENAI_ENDPOINT, OPENROUTER_ENDPOINT)
        }
    client = httpx.AsyncClient(
        transport=transport, follow_redirects=False, trust_env=False, timeout=45,
        limits=limits, mounts=mounts, verify=internal_trust or True,
    )
    service = ResearchService(config, client)
    mcp_host = urlsplit(config.mcp_url).netloc if config.mcp_url else None
    mcp = build_mcp(config, client, service) if mcp_host else None
    mcp_app = None
    if mcp:
        mcp_app = mcp.streamable_http_app(
            stateless_http=True, json_response=True, max_request_body_size=16384,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[mcp_host],
                allowed_origins=["https://chatgpt.com"],
            ),
        )

    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(client)
            if mcp:
                await stack.enter_async_context(mcp.session_manager.run())
            service.store.initialize()
            worker = asyncio.create_task(service.worker())
            app.state.worker = worker
            try:
                yield
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    browser_host = urlsplit(config.browser_origin).netloc

    @app.middleware("http")
    async def route_gate(request, call_next):
        host = request.headers.get("host")
        path = request.url.path
        if mcp_host and host == mcp_host:
            if path not in {"/mcp", METADATA_PATH}:
                return Response(status_code=404)
            if path == METADATA_PATH:
                return JSONResponse({
                    "resource": config.mcp_url, "authorization_servers": [config.issuer],
                    "scopes_supported": [READ_SCOPE, CREATE_SCOPE], "bearer_methods_supported": ["header"],
                })
        elif path in {"/livez", "/metrics"}:
            return await call_next(request)
        elif host != browser_host or path in {"/mcp", METADATA_PATH}:
            return Response(status_code=404)
        elif not config.demo and request.headers.getlist("remote-user") != [config.browser_user]:
            return Response(status_code=401)
        elif request.method == "POST":
            if request.headers.get("origin") != config.browser_origin:
                return Response(status_code=403)
            length = request.headers.get("content-length", "")
            if not length.isascii() or not length.isdecimal() or len(length) > 4 or int(length) > 8192:
                return Response(status_code=413)
        if config.browser_userinfo_url and host == browser_host and not config.demo:
            tokens = request.headers.getlist("x-research-desk-access-token")
            if (
                len(tokens) != 1 or not tokens[0].isascii() or not tokens[0].isprintable()
                or not 1 <= len(tokens[0]) <= 4096 or any(char.isspace() for char in tokens[0])
            ):
                return Response(status_code=401, headers={"Cache-Control": "no-store"})
            userinfo_request = client.build_request(
                "GET", config.browser_userinfo_url, timeout=3,
                headers={"Authorization": f"Bearer {tokens[0]}", "Accept-Encoding": "identity"},
            )
            userinfo_request.headers.pop("cookie", None)
            try:
                decision = await client.send(userinfo_request, stream=True)
                try:
                    if decision.status_code in (401, 403):
                        return Response(status_code=401, headers={"Cache-Control": "no-store"})
                    if decision.status_code != 200 or decision.headers.get("content-encoding", "identity") != "identity":
                        return Response(status_code=503, headers={"Cache-Control": "no-store"})
                    payload = bytearray()
                    async for chunk in decision.aiter_bytes(4096):
                        if len(payload) + len(chunk) > 16384:
                            return Response(status_code=503, headers={"Cache-Control": "no-store"})
                        payload.extend(chunk)
                    userinfo = json.loads(payload)
                    if not isinstance(userinfo, dict) or userinfo.get("preferred_username") != config.browser_user:
                        return Response(status_code=401, headers={"Cache-Control": "no-store"})
                finally:
                    await decision.aclose()
            except (httpx.HTTPError, ValueError):
                return Response(status_code=503, headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # Native form posts need their same-origin Origin for the check above.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.get("/livez")
    async def health():
        return Response(status_code=503 if app.state.worker.done() else 204)

    @app.get("/metrics")
    async def metrics():
        return Response(generate_latest(service.metrics), headers={"Content-Type": CONTENT_TYPE_LATEST})

    @app.get("/")
    async def home(request: Request):
        return render(request)

    def render(request, brief=None, error=None, status=200, question="", archive_result=None):
        reader_links = {}
        if config.reader_url and brief and brief["result"]:
            for source in brief["result"]["sources"]:
                url = public_page_url(source["url"])
                if url and url.scheme == "https":
                    reader_links[source["id"]] = f"{config.reader_url}/open?{urlencode({'url': str(url)})}"
        return TEMPLATES.TemplateResponse(request, "desk.html", {
            "request_id": str(uuid4()), "jobs": service.store.recent(config.owner),
            "brief": brief, "error": error, "dav": bool(config.dav_url),
            "question": question,
            "archive_targets": config.archive_targets, "archive_result": archive_result,
            "reader_links": reader_links,
            "browser_sign_out": bool(config.browser_userinfo_url),
            "demo": config.demo, "openai": bool(config.openai_key), "openrouter": bool(config.openrouter_key),
        }, status_code=status)

    @app.post("/briefs")
    async def create(request: Request):
        async with request.form() as form:
            question = str(form.get("question", ""))
            try:
                job = service.submit(str(form.get("request_id", "")), question,
                                     str(form.get("provider", "openai")))
            except (ValueError, Busy) as exc:
                return render(request, error=str(exc), status=429 if isinstance(exc, Busy) else 400, question=question)
        return RedirectResponse(f"/briefs/{job}", status_code=303)

    def owner_brief(job):
        brief = service.store.get(config.owner, job)
        if not brief:
            raise HTTPException(404)
        return brief

    @app.get("/briefs/{job}")
    async def open_brief(request: Request, job: str):
        return render(request, owner_brief(job))

    @app.get("/briefs/{job}/status")
    async def status_brief(job: str):
        return {"status": owner_brief(job)["status"]}

    def completed_brief(job):
        brief = owner_brief(job)
        if brief["status"] != "complete":
            raise HTTPException(409)
        return brief

    @app.get("/briefs/{job}/markdown")
    async def download(job: str):
        brief = completed_brief(job)
        return PlainTextResponse(
            markdown(brief), headers={"Content-Disposition": f'attachment; filename="brief-{brief["id"]}.md"'},
        )

    @app.post("/briefs/{job}/export")
    async def export(job: str):
        if not config.dav_url:
            raise HTTPException(404)
        brief = completed_brief(job)
        base = config.dav_url.rstrip("/")
        legacy = f"{base}/brief-{brief['id']}.md"
        auth = (config.dav_user, config.dav_password)
        try:
            async with asyncio.timeout(15):
                # Reuse the file if an older version of Research Desk already saved this brief.
                previous = await client.head(legacy, auth=auth)
                if previous.status_code == 404:
                    target = f"{base}/{quote(nextcloud_filename(brief), safe='')}"
                else:
                    previous.raise_for_status()
                    target = legacy
                async with client.stream(
                    "PUT", target, content=markdown(brief).encode(),
                    auth=auth, headers={"Content-Type": "text/markdown"},
                ) as response:
                    response.raise_for_status()
        except (httpx.HTTPError, TimeoutError) as exc:
            raise HTTPException(502, "Nextcloud export failed. Try again.") from exc
        return PlainTextResponse("Brief saved to Nextcloud.")

    @app.post("/briefs/{job}/sources/{destination}")
    async def save_sources(request: Request, job: str, destination: ArchiveTarget):
        if destination not in config.archive_targets:
            raise HTTPException(404)
        brief = completed_brief(job)
        try:
            result = await service.archive_sources(brief, destination)
        except Busy as exc:
            return render(request, brief, error=str(exc), status=429)
        return render(request, brief, archive_result=result, status=502 if result["failed"] else 200)

    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    if mcp_app:
        app.mount("/", mcp_app)
    return app
