from dataclasses import dataclass
from os import environ
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Config:
    database: Path
    browser_origin: str
    browser_user: str
    owner: str
    demo: bool = False
    webhook: str = ""
    webhook_token: str = ""
    public_fetch_url: str = ""
    reader_fetch_url: str = ""
    openai_key: str = ""
    openrouter_key: str = ""
    provider_proxy: str = ""
    dav_url: str = ""
    dav_user: str = ""
    dav_password: str = ""
    karakeep_url: str = ""
    karakeep_token: str = ""
    archivebox_url: str = ""
    archivebox_token: str = ""
    reader_url: str = ""
    mcp_url: str = ""
    issuer: str = ""
    oauth_subject: str = ""
    browser_userinfo_url: str = ""
    internal_ca: Path | None = None
    day_limit: int = 10
    month_limit: int = 200

    def __post_init__(self):
        browser = urlsplit(self.browser_origin)
        if self.reader_url:
            reader = urlsplit(self.reader_url)
            if (
                not reader.hostname or reader.username is not None or reader.port not in (None, 443)
                or self.reader_url != f"https://{reader.netloc}" or reader.hostname == browser.hostname
            ):
                raise ValueError("Set 13ft to a separate HTTPS origin")
        if self.demo:
            if browser.hostname not in {"127.0.0.1", "localhost"} or self.mcp_url or self.archive_targets:
                raise ValueError("Demo mode requires a loopback browser and disables MCP and archives")
            return
        if self.provider_proxy:
            proxy = urlsplit(self.provider_proxy)
            if (
                proxy.scheme not in {"http", "https"} or not proxy.hostname or proxy.username is not None
                or proxy.path not in {"", "/"} or proxy.query or proxy.fragment
            ):
                raise ValueError("Set a credential-free HTTP or HTTPS provider proxy URL")
        if not browser.hostname or browser.username or self.browser_origin != f"https://{browser.netloc}":
            raise ValueError("Set a canonical HTTPS browser origin")
        if self.browser_userinfo_url:
            userinfo = urlsplit(self.browser_userinfo_url)
            if (
                userinfo.scheme != "https" or not userinfo.hostname or userinfo.username is not None
                or not userinfo.path or userinfo.query or userinfo.fragment
            ):
                raise ValueError("Set an HTTPS browser UserInfo endpoint")
        if not (self.webhook and self.webhook_token and self.browser_user and self.owner):
            raise ValueError("Set the webhook, its credential and the browser account")
        webhook = urlsplit(self.webhook)
        if webhook.scheme not in {"http", "https"} or not webhook.hostname or webhook.username:
            raise ValueError("Set a valid private webhook URL")
        for url in (self.public_fetch_url, self.reader_fetch_url):
            if not url:
                continue
            fetcher = urlsplit(url)
            if (
                fetcher.scheme not in {"http", "https"} or not fetcher.hostname or fetcher.username is not None
                or fetcher.query or fetcher.fragment
            ):
                raise ValueError("Set a valid private page fetcher URL")
        dav = urlsplit(self.dav_url)
        if self.dav_url and (dav.scheme != "https" or not dav.hostname or not self.dav_user or not self.dav_password):
            raise ValueError("Nextcloud requires HTTPS and app credentials")
        for name, origin, token in (
            ("Karakeep", self.karakeep_url, self.karakeep_token),
            ("ArchiveBox", self.archivebox_url, self.archivebox_token),
        ):
            if not (origin or token):
                continue
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or origin != f"{parsed.scheme}://{parsed.netloc}" or not token
            ):
                raise ValueError(f"Set a private {name} origin and API token")
        if any((self.mcp_url, self.issuer, self.oauth_subject)):
            mcp, issuer = urlsplit(self.mcp_url), urlsplit(self.issuer)
            if (
                not mcp.hostname or mcp.username or self.mcp_url != f"https://{mcp.netloc}/mcp"
                or mcp.netloc == browser.netloc or not issuer.hostname or issuer.username
                or self.issuer != f"https://{issuer.netloc}" or not self.oauth_subject
            ):
                raise ValueError("MCP requires a separate HTTPS host, OAuth issuer and allowed subject")

    @classmethod
    def from_env(cls):
        demo = environ.get("RD_DEMO") == "1"
        return cls(
            database=Path(environ.get("RD_DATABASE", "data/research.sqlite3")),
            browser_origin=environ.get("RD_BROWSER_ORIGIN", "http://127.0.0.1:8000" if demo else ""),
            browser_user=environ.get("RD_BROWSER_USER", ""),
            owner=environ.get("RD_OWNER", "demo" if demo else ""),
            demo=demo,
            webhook=environ.get("RD_WEBHOOK", ""),
            webhook_token=environ.get("RD_WEBHOOK_TOKEN", ""),
            public_fetch_url=environ.get("RD_PUBLIC_FETCH_URL", ""),
            reader_fetch_url=environ.get("RD_READER_FETCH_URL", ""),
            openai_key=environ.get("RD_OPENAI_KEY", ""),
            openrouter_key=environ.get("RD_OPENROUTER_KEY", ""),
            provider_proxy=environ.get("RD_PROVIDER_PROXY", ""),
            dav_url=environ.get("RD_DAV_URL", ""),
            dav_user=environ.get("RD_DAV_USER", ""),
            dav_password=environ.get("RD_DAV_PASSWORD", ""),
            karakeep_url=environ.get("RD_KARAKEEP_URL", ""),
            karakeep_token=environ.get("RD_KARAKEEP_TOKEN", ""),
            archivebox_url=environ.get("RD_ARCHIVEBOX_URL", ""),
            archivebox_token=environ.get("RD_ARCHIVEBOX_TOKEN", ""),
            reader_url=environ.get("RD_READER_URL", ""),
            mcp_url=environ.get("RD_MCP_URL", ""),
            issuer=environ.get("RD_OAUTH_ISSUER", ""),
            oauth_subject=environ.get("RD_OAUTH_SUBJECT", ""),
            browser_userinfo_url=environ.get("RD_BROWSER_USERINFO_URL", ""),
            internal_ca=Path(ca) if (ca := environ.get("RD_INTERNAL_CA")) else None,
        )

    @property
    def archive_targets(self):
        return {
            key: name for key, name, origin in (
                ("karakeep", "Karakeep", self.karakeep_url),
                ("archivebox", "ArchiveBox", self.archivebox_url),
            ) if origin
        }
