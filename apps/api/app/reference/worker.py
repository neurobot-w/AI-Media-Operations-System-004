"""Durable reference-analysis worker.

Jobs are leased rows: the worker extends the lease while it works, so a crashed
or redeployed worker's job becomes claimable again once the lease expires (up
to ``max_attempts``). Cancellation is a flag the heartbeat reads; the analysis
checks it between frames and stops cleanly.

The API process starts this worker itself (``reference_worker_enabled``), so it
shares the API's storage volume. ``python -m app.reference.worker`` runs the same
loop as a separate service; that needs shared object storage for the sources.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import threading
import uuid
from contextlib import suppress
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.engine import Database
from app.reference import analyzer as az
from app.reference.service import ReferenceService, overall_progress

logger = logging.getLogger(__name__)


class ReferenceWorker:
    def __init__(self, service: ReferenceService, *, worker_id: str | None = None) -> None:
        self.service = service
        self.worker_id = (worker_id or f"reference-{os.getpid()}-{uuid.uuid4().hex[:8]}")[:120]
        self._stopping = asyncio.Event()
        self.beat_seconds = 5.0
        self.info: dict[str, Any] = {"pid": os.getpid(), "tools": az.capabilities()}

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self) -> bool:
        job = await self.service.claim(self.worker_id)
        if job is None:
            return False
        cancel = threading.Event()
        state: dict[str, Any] = {"stage": "starting", "progress": 0.0}

        def progress(stage: str, value: float) -> None:
            # Weighted over the ten stages; never moves backwards within a run.
            label, overall = overall_progress(stage, value)
            state["stage"] = label
            state["progress"] = max(state["progress"], overall)

        async def beat() -> None:
            while True:
                await asyncio.sleep(self.beat_seconds)
                await self.service.worker_beat(self.worker_id, job_id=job.id)
                if await self.service.heartbeat(job.id, state["stage"], state["progress"]):
                    cancel.set()

        heartbeat = asyncio.create_task(beat())
        try:
            source = await self.service.source_path(job)
            if not source.is_file():
                raise FileNotFoundError("The reference file is missing from storage.")
            manifest = await asyncio.to_thread(
                self.service.run_analysis, job, source, progress=progress, cancel=cancel
            )
            progress("profile", 0.0)
            await self.service.heartbeat(job.id, state["stage"], state["progress"])
            await self.service.finish(job.id, manifest)
            logger.info("reference_analysis_completed", extra={"job_id": str(job.id)})
        except az.AnalysisCancelled:
            await self.service.fail(
                job.id, category="cancelled", message="Cancelled.", retryable=False
            )
        except FileNotFoundError as exc:
            await self.service.fail(
                job.id, category="source_missing", message=str(exc), retryable=False
            )
        except (ValueError, RuntimeError) as exc:
            await self.service.fail(
                job.id, category="analysis_error", message=str(exc), retryable=True
            )
            logger.warning("reference_analysis_failed", extra={"job_id": str(job.id)})
        except MemoryError:
            await self.service.fail(
                job.id,
                category="out_of_memory",
                message="The analysis ran out of memory; analyse a shorter interval.",
                retryable=False,
            )
        except Exception as exc:  # noqa: BLE001 - the job records the failure class
            await self.service.fail(
                job.id,
                category="worker_error",
                message=f"The analysis failed ({type(exc).__name__}: {str(exc)[:300]}).",
                retryable=True,
            )
            logger.exception(
                "reference_analysis_unexpected %s: %s", type(exc).__name__, str(exc)[:300]
            )
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def run_forever(self) -> None:
        poll = self.service.settings.reference_worker_poll_seconds
        logger.info("reference_worker_started worker=%s", self.worker_id)
        while not self._stopping.is_set():
            try:
                await self.service.worker_beat(self.worker_id, info=self.info)
                worked = await self.run_once()
            except Exception:  # noqa: BLE001 - a database blip must not kill the loop
                logger.exception("reference_worker_loop_error")
                worked = False
            if not worked:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=poll)
        with suppress(Exception):
            await self.service.worker_gone(self.worker_id)


async def _main(settings: Settings, once: bool) -> None:
    database = Database(
        settings.database_url,
        pool_size=2,
        max_overflow=1,
        pool_timeout=settings.database_pool_timeout_seconds,
    )
    worker = ReferenceWorker(ReferenceService(database, settings))
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, worker.stop)
    try:
        if once:
            await worker.run_once()
        else:
            await worker.run_forever()
    finally:
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Reference analysis worker")
    parser.add_argument("--once", action="store_true", help="Process at most one job and exit.")
    args = parser.parse_args()
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(_main(settings, args.once))


if __name__ == "__main__":
    main()
