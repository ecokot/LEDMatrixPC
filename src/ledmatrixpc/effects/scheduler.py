"""Pause-aware sequential effect playback scheduler."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import math

from .sequences import SequenceItem, validate_sequence

ApplyEffect = Callable[[int], Awaitable[None]]
StatusCallback = Callable[[int, int, int, int], None]
ErrorCallback = Callable[[Exception], None]
FinishedCallback = Callable[[], None]
CompletedCallback = Callable[[], None]


class EffectScheduler:
    def __init__(
        self,
        apply_effect: ApplyEffect,
        on_step: StatusCallback | None = None,
        on_error: ErrorCallback | None = None,
        on_finished: FinishedCallback | None = None,
        on_completed: CompletedCallback | None = None,
    ) -> None:
        self._apply_effect = apply_effect
        self._on_step = on_step
        self._on_error = on_error
        self._on_finished = on_finished
        self._on_completed = on_completed
        self._task: asyncio.Task[None] | None = None
        self._pause_event = asyncio.Event()
        self._resume_event = asyncio.Event()
        self._resume_event.set()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def paused(self) -> bool:
        return self._pause_event.is_set() and self.running

    async def start(self, items: list[SequenceItem], *, repeat: bool) -> None:
        validate_sequence(items)
        await self.stop()
        self._pause_event.clear()
        self._resume_event.set()
        self._task = asyncio.create_task(self._run(list(items), repeat))

    async def _run(self, items: list[SequenceItem], repeat: bool) -> None:
        pass_number = 0
        try:
            while True:
                pass_number += 1
                for index, item in enumerate(items, start=1):
                    await self._resume_event.wait()
                    await self._apply_effect(item.effect_id)
                    remaining = float(item.duration_seconds)
                    while remaining > 0:
                        await self._resume_event.wait()
                        if self._on_step:
                            self._on_step(pass_number, index, item.effect_id, math.ceil(remaining))
                        started = asyncio.get_running_loop().time()
                        try:
                            await asyncio.wait_for(self._pause_event.wait(), timeout=min(1.0, remaining))
                        except TimeoutError:
                            remaining = max(0.0, remaining - (asyncio.get_running_loop().time() - started))
                        else:
                            remaining = max(0.0, remaining - (asyncio.get_running_loop().time() - started))
                if not repeat:
                    if self._on_completed:
                        self._on_completed()
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self._on_error:
                self._on_error(exc)
        finally:
            if self._on_finished:
                self._on_finished()

    def pause(self) -> None:
        if self.running:
            self._pause_event.set()
            self._resume_event.clear()

    def resume(self) -> None:
        if self.running:
            self._pause_event.clear()
            self._resume_event.set()

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._pause_event.clear()
        self._resume_event.set()
