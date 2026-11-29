# Deploy Research Desk

## Container and network

Build the pinned Containerfile with `podman build -t research-desk .`. Run a single worker with a writable volume at `/data` and a read-only root filesystem. Use a pod startup and liveness probe on `/livez`, scrape `/metrics` from private monitoring, and use a Recreate deployment strategy. Do not send these paths through the MCP edge.

Set variables from [.env.example](../.env.example) through your secret manager. Restrict ingress to the trusted reverse proxy. The private browser proxy must strip any incoming `Remote-User`, authenticate the caller, and set its own `Remote-User` header. Restrict Internet egress to the configured providers and issuer. Restrict private egress to the webhook, Nextcloud, and any configured archive services.

Set `RD_PROVIDER_PROXY` to a private HTTP CONNECT proxy when the app's network policy blocks direct Internet access. Allow only the OpenAI and OpenRouter HTTPS hosts in that proxy. Webhook, WebDAV, and OAuth traffic use the app's default connection.

## Retrieval and export

For direct public page URLs, run a separate instance of the application image with this command:

```bash
/app/.venv/bin/uvicorn research_desk.public_fetch:create_app --factory --host 0.0.0.0 --port 8080 --no-access-log --limit-concurrency 8
```

Set `RD_PUBLIC_FETCH_URL` on Research Desk to the fetcher's private `/fetch` endpoint. Allow requests only from Research Desk, and give the fetcher only DNS and public IPv4 egress on ports 80 and 443. Keep application credentials out of the fetcher. Set its optional `RD_BLOCKED_DOMAINS` to a comma-separated list of domain names that belong to the deployment.

The fetcher reads HTML or plain text. It verifies TLS, rechecks and pins the address at each redirect, and uses no browser cookies. Documentation searches continue through n8n.

1. Generate an inactive workflow with `uv run python -m scripts.render_n8n_workflow > workflow.json`. Import it into n8n and replace the placeholder service URLs.
2. Bind a Header Auth credential with name `Authorization` and value `Bearer <shared token>`. Store the same token as `RD_WEBHOOK_TOKEN`. Enable the workflow after its network policy is in place.
3. Use a Firecrawl deployment whose scraper routes all outbound traffic through an allowlist enforcing the documentation origins in the workflow. Enforce HTTPS, disallow private or reserved destinations and require the policy at each redirect. Restrict network access so direct scraper egress cannot bypass the policy. Workflow URL checks also validate the returned page URL. Commission with a real search and an excluded synthetic redirect before enabling production.
4. Set the WebDAV URL to an existing dedicated folder, with an app password issued to an account dedicated to Research Desk. Exports use one stable filename per brief.

### Save cited sources

Set `RD_KARAKEEP_URL` and `RD_KARAKEEP_TOKEN` to the private Karakeep origin and its API token. Set `RD_ARCHIVEBOX_URL` and `RD_ARCHIVEBOX_TOKEN` to the private ArchiveBox origin and its API token. Each destination is optional. Use the service origin without an API path or trailing slash. Store tokens with the app's other secrets.

Set `RD_READER_URL` to the separate HTTPS origin of a 13ft reader that accepts `/open?url=...`. Research Desk then shows **Open in 13ft** for HTTPS citations. The reader can use a separate instance of `research_desk.public_fetch:create_reader_app` for private HTML retrieval. Give that instance only DNS and public IPv4 egress on TCP port 443, restrict access to the reader, and set `RD_BLOCKED_DOMAINS` to the deployment's own domains.

For citation fallback, set `RD_READER_FIRECRAWL_URL` on the reader fetcher to the private Firecrawl Playwright service's `/scrape` endpoint. The reader opts in with `"fallback": true` in its fetch request. Allow only the fetcher to reach that endpoint and enable Firecrawl's private-address checks and public-only egress. The reader uses rendered text after eligible direct read failures and checks the returned HTTPS destination again.

Set `RD_READER_FETCH_URL` on Research Desk to the same reader fetcher's private `/source` endpoint to use that retrieval chain for briefs started from an HTTPS URL. Allow the Research Desk app to reach the reader fetcher on its internal port. Keep `RD_PUBLIC_FETCH_URL` for HTTP links.

The browser buttons and the MCP `save_brief_sources` tool send only URLs already cited by the completed brief. Karakeep reuses existing bookmarks. ArchiveBox receives depth-zero requests with `only_new` enabled and processes them in the background. Keep ArchiveBox's Archive.org plugin disabled for private storage and restrict both services' fetchers to public destinations. The MCP tool requires `briefs:create`.

## Browser session checks

The LAN browser can check current user access on every request. Set `RD_BROWSER_USERINFO_URL` to the identity provider's HTTPS OpenID Connect UserInfo endpoint. It must validate the access token and resolve current account access on every request. Include `preferred_username` in the response. Configure the browser proxy to remove inbound `X-Research-Desk-Access-Token` values before injecting the signed-in session's access token. Use a server-side session store so signing out invalidates the stored browser session.

Set `RD_INTERNAL_CA` to the internal trust bundle when the deployment uses a private certificate authority. Install that authority only on hosts and containers that need to trust it.

## Hosted MCP

Use a separate HTTPS hostname and publish only `/mcp` and `/.well-known/oauth-protected-resource/mcp`. Configure an isolated issuer with a pre-registered OAuth client ID of `research-desk-chatgpt`, authorization code flow, S256 PKCE, and ChatGPT's exact displayed callback. Enable RS256 RFC 9068 access tokens, the exact MCP resource audience, and the custom scopes `briefs:read` and `briefs:create`. Set the approved issuer subject in `RD_OAUTH_SUBJECT` and verify the two identity mappings belong to the same owner before enabling the connection.

Remove the public route to roll back exposure. Keep the browser service on its private route.

## Backup and restore

Run `python scripts/backup_sqlite.py /data/research.sqlite3 /backup/research.sqlite3` to create an online, integrity-checked copy. Encrypt the backup and preserve the separate configuration in the secret manager. Restore to an isolated volume and verify a known completed brief and its citations before switching traffic.

CI rehearses this with a sample brief. It takes a backup while the app is running, then opens that copy in a fresh app instance and compares the downloaded Markdown.

## Release images

On Forgejo, create a stable release from a commit on `main` whose `validate` status passed. Use a tag like `v0.1.0` that matches the tagged project's version in `pyproject.toml` and `uv.lock`.

The **Publish Research Desk release** workflow copies the scanned GitHub CI image for that exact commit to `justbeanie/research-desk:<version-tag>` in the Forgejo registry. The workflow reports the immutable digest for deployments. If GitHub CI is delayed or a registry request fails, rerun the release workflow after resolving the failure.
