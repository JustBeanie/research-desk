# <img src="research_desk/static/research-desk.png" width="48" height="48" alt=""> Research Desk

[![CI](https://github.com/JustBeanie/research-desk/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/JustBeanie/research-desk/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Keep it chill](docs/low-cortisol.svg)](https://github.com/JustBeanie/chill-foss/blob/main/CHILL.md)

Turn a question or a public web page into a brief with citations. Use the browser or an OAuth-capable MCP client. Export finished briefs as Markdown, bookmark their sources in Karakeep, or queue private snapshots in ArchiveBox.

<a href="https://www.buymeacoffee.com/JustBeanie"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy me a coffee" width="180" align="middle"></a> <a href="https://github.com/JustBeanie/chill-foss/blob/main/CHILL.md"><img src="docs/chill-button.svg" alt="Keep it chill: the Low-Cortisol Project Standard" width="180" align="middle"></a>

## Architecture

```mermaid
flowchart LR
    Browser["Browser"] --> SSO["SSO proxy"] --> Desk["Research Desk"]
    MCP["MCP client"] --> OAuth["OAuth verification"] --> Desk
    Desk --> State[("SQLite jobs and briefs")]
    Desk -->|Public URL| Fetch["Isolated page fetcher"] --> Pages["Public web pages"]
    Desk -->|Question| Workflow["n8n workflow"]
    Workflow --> Search["SearXNG search"]
    Workflow --> Crawl["Firecrawl extraction"]
    Desk --> Models["OpenAI or OpenRouter"]
    Desk -->|Markdown export| Nextcloud["Nextcloud via WebDAV"]
    Desk -->|Bookmark citations| Karakeep
    Desk -->|Queue snapshots| ArchiveBox
```

## Run the demo

Install Python 3.12 and [uv](https://docs.astral.sh/uv/), then run:

```bash
uv sync --locked
RD_DEMO=1 uv run uvicorn research_desk.app:create_app --factory --host 127.0.0.1
```

On PowerShell, set `$env:RD_DEMO = "1"` before running the Uvicorn command. Open [Research Desk](http://127.0.0.1:8000), ask any sample question, and follow a citation. The demo uses synthetic responses and requires no API credentials.

## Self-host

```bash
podman pull ghcr.io/justbeanie/research-desk:main
```

The same app is available from the **Packages** tab on Forgejo. The page fetcher runs as a separate service from the same image.

[Deployment guide](docs/deployment.md) · [Security review](docs/security-review.md) · [Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md)

Development happens in Forgejo. Open issues and pull requests on the GitHub mirror for maintainer review.
