# Research Desk

[![CI](https://github.com/JustBeanie/research-desk/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/JustBeanie/research-desk/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-JustBeanie-FFDD00?logo=buymeacoffee)](https://www.buymeacoffee.com/JustBeanie)

Turn a question or an approved public documentation URL into a brief with citations. Use the browser interface or connect an OAuth-capable MCP client. Export finished briefs as Markdown.

## Run the demo

Install Python 3.12 and [uv](https://docs.astral.sh/uv/), then run:

```bash
uv sync --locked
RD_DEMO=1 uv run uvicorn research_desk.app:create_app --factory --host 127.0.0.1
```

On PowerShell, set `$env:RD_DEMO = "1"` before running the Uvicorn command. Open [Research Desk](http://127.0.0.1:8000), ask any sample question, and follow a citation. The demo uses synthetic responses and requires no API credentials.

## Self-host

[Deployment guide](docs/deployment.md) · [Security review](docs/security-review.md) · [Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md)

Development happens in Forgejo. Open issues and pull requests on the GitHub mirror for maintainer review.
