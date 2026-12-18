"""Durable worker for section production and final assembly.

Sections are leased rows. The worker extends the lease every few seconds while it
works; if the process dies, the lease expires and the section is claimed again (up
to ``max_attempts``). Cancellation is a flag the heartbeat reads. The API process
starts this worker itself so it shares the API's storage volume.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import uuid
from contextlib import suppress
from typing import Any

from app.sections.service import STAGES, SectionService, StageFailed, overall
from app.visual import blender3d

logger = logging.getLogger(__name__)
LABELS = {name: label for name, _, label in STAGES}


class SectionWorker:
    def __init__(self, service: SectionService, *, worker_id: str | None = None) -> None:
        self.service = service
        self.worker_id = (worker_id or f"sections-{os.getpid()}-{uuid.uuid4().hex[:8]}")[:120]
        self._stopping = asyncio.Event()
        self.beat_seconds = 4.0
        self.info: dict[str, Any] = {"pid": os.getpid(), "blender": blender3d.find_blender()}

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self) -> bool:
        # Added material is understood first: it is quick, and the next render may need it.
        material_id = await self.service.claim_material()
        if material_id is not None:
            await self.service.worker_beat(self.worker_id, job_id=material_id)
            await self.service.analyse_material(material_id)
            return True
        section = await self.service.claim(self.worker_id)
        if section is None:
            production_id = await self.service.claim_assembly()
            if production_id is None:
                return False
            await self.service.worker_beat(self.worker_id, job_id=production_id)
            await self.service.assemble(production_id)
            return True
        cancel = threading.Event()
        state: dict[str, Any] = {"status": "researching", "progress": 0.0}

        def report(status: str, fraction: float) -> None:
            state["status"] = status
            state["progress"] = max(state["progress"], overall(status, fraction))

        async def beat() -> None:
            while True:
                await asyncio.sleep(self.beat_seconds)
                await self.service.worker_beat(self.worker_id, job_id=section.id)
                if await self.service.heartbeat(
                    section.id, state["status"], LABELS[state["status"]], state["progress"]
                ):
                    cancel.set()

        heartbeat = asyncio.create_task(beat())
        try:
            await self.service.produce(section.id, report=report, cancel=cancel)
        except StageFailed as exc:
            await self.service.fail(
                section.id, status=exc.status, category=exc.category, message=str(exc),
                retryable=exc.retryable,
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - the section records the failure
            logger.exception("section_production_unexpected")
            await self.service.fail(
                section.id, status="render_failed", category="worker_error",
                message=f"The section failed ({type(exc).__name__}: {exc}).", retryable=True,
            )  # fmt: skip
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def run_forever(self) -> None:
        logger.info("section_worker_started worker=%s", self.worker_id)
        while not self._stopping.is_set():
            try:
                await self.service.worker_beat(self.worker_id, info=self.info)
                worked = await self.run_once()
            except Exception:  # noqa: BLE001 - a database blip must not kill the loop
                logger.exception("section_worker_loop_error")
                worked = False
            if not worked:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=3.0)
        with suppress(Exception):
            await self.service.worker_gone(self.worker_id)
