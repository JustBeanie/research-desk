import asyncio
import logging
import re
from unicodedata import normalize
from uuid import UUID

from prometheus_client import CollectorRegistry, Counter, Histogram, PlatformCollector, ProcessCollector

from .archives import submit_sources
from .providers import generate
from .retrieval import UpstreamError, retrieve, validate_query
from .store import Busy, Store

log = logging.getLogger(__name__)


def nextcloud_filename(brief):
    title = normalize("NFKC", brief["result"]["title"]).lower()
    slug = "-".join(re.findall(r"[^\W_]+", title))
    slug = slug.encode("utf-8")[:80].decode("utf-8", errors="ignore").rstrip("-")
    return f"{brief['created'][:10]}-{slug or 'research-brief'}--{brief['id']}.md"


def markdown(brief):
    def escape(value):
        text = " ".join(value.split())
        return re.sub(r"([\\\x21-\x2f\x3a-\x40\x5b-\x60\x7b-\x7e])", r"\\\1", text)

    result = brief["result"]
    content = [f"# {escape(result['title'])}", ""]
    for fact in result["facts"]:
        ids = ", ".join(fact["source_ids"])
        content.append(f"- {escape(fact['text'])} ({ids})")
    content.extend(("", "## Sources", ""))
    for source in result["sources"]:
        content.append(f"- {source['id']}: [{escape(source['title'])}](<{source['url']}>)")
    return "\n".join(content) + "\n"


class ResearchService:
    def __init__(self, config, client):
        self.config = config
        self.client = client
        self.store = Store(config.database, config.day_limit, config.month_limit)
        self.event = asyncio.Event()
        self.metrics = CollectorRegistry()
        ProcessCollector(registry=self.metrics)
        PlatformCollector(registry=self.metrics)
        self.jobs = Counter("research_jobs", "Completed jobs by outcome", ["outcome"], registry=self.metrics)
        self.duration = Histogram("research_job_duration_seconds", "Time to run a job", registry=self.metrics)
        self.archive_slots = asyncio.Semaphore(2)

    async def archive_sources(self, brief, destination):
        if destination not in self.config.archive_targets:
            raise ValueError("That archive destination is unavailable.")
        if self.archive_slots.locked():
            raise Busy("Source saves are busy. Try again in a moment.")
        async with self.archive_slots:
            return await submit_sources(self.config, self.client, destination, brief["result"]["sources"])

    def submit(self, request_id, question, provider):
        try:
            request_id = UUID(request_id).hex
        except (ValueError, AttributeError) as exc:
            raise ValueError("Use a UUID as the request ID.") from exc
        if provider == "openai":
            configured = self.config.openai_key
        elif provider == "openrouter":
            configured = self.config.openrouter_key
        else:
            raise ValueError("Select an available provider.")
        if not self.config.demo and not configured:
            raise ValueError("That provider has not been configured.")
        job_id = self.store.submit(self.config.owner, request_id, validate_query(question), provider)
        self.event.set()
        return job_id

    async def worker(self):
        while True:
            self.event.clear()
            job = self.store.claim()
            if job is None:
                await self.event.wait()
                continue
            with self.duration.time():
                await self.run(job)

    async def run(self, job):
        try:
            async with asyncio.timeout(90):
                sources = await retrieve(self.config, self.client, job["query"])
                if not sources:
                    raise UpstreamError("No readable sources were found. Try a direct public web page URL.")
                brief = await generate(self.config, self.client, job["provider"], job["query"], sources)
            result = brief.model_dump()
            result["sources"] = [{k: v for k, v in source.items() if k != "text"} for source in sources]
            self.store.finish(job["id"], result=result)
            self.jobs.labels("complete").inc()
        except (UpstreamError, TimeoutError) as exc:
            self.store.finish(job["id"], error=str(exc) or "The request timed out. Start another brief to retry.")
            self.jobs.labels("failed").inc()
        except (KeyError, TypeError, ValueError):
            log.error("Unhandled job failure")
            self.store.finish(job["id"], error="The brief could not be created.")
            self.jobs.labels("failed").inc()
