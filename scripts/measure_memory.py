"""Run 100 fixture briefs and compare current RSS after warm-up and at completion."""
import asyncio
import gc
import os
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx

from research_desk.config import Config
from research_desk.service import ResearchService


def rss():
    if os.name == "nt":
        import subprocess
        return int(subprocess.check_output([
            "powershell.exe", "-NoProfile", "-Command", f"(Get-Process -Id {os.getpid()}).WorkingSet64",
        ]).strip())
    return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")


async def measure():
    with tempfile.TemporaryDirectory() as folder:
        async with httpx.AsyncClient() as client:
            service = ResearchService(Config(
                Path(folder) / "state.sqlite3", "http://127.0.0.1:8000", "", "demo",
                demo=True, day_limit=100, month_limit=100,
            ), client)
            service.store.initialize()

            for i in range(1, 101):
                job = service.submit(str(uuid4()), f"Sample question {i}", "openai")
                await service.run(service.store.claim())
                assert service.store.get("demo", job)["status"] == "complete"
                if i == 20:
                    gc.collect()
                    warm = rss()
            gc.collect()
            end = rss()
    drift = (end - warm) / (1024 * 1024)
    print(f"100 briefs completed. Post-warm-up RSS drift: {drift:.2f} MiB.")
    return drift > 32


if __name__ == "__main__":
    raise SystemExit(asyncio.run(measure()))
