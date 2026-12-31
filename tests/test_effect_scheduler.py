from __future__ import annotations

import asyncio

from ledmatrixpc.effects.scheduler import EffectScheduler
from ledmatrixpc.effects.sequences import SequenceItem


def test_scheduler_runs_single_pass_in_order() -> None:
    async def scenario() -> None:
        applied: list[int] = []
        finished = asyncio.Event()

        async def apply(effect_id: int) -> None:
            applied.append(effect_id)

        scheduler = EffectScheduler(apply, on_finished=finished.set)
        await scheduler.start([SequenceItem(10, 1), SequenceItem(12, 1)], repeat=False)
        await asyncio.wait_for(finished.wait(), timeout=4)
        assert applied == [10, 12]
        assert not scheduler.running

    asyncio.run(scenario())


def test_scheduler_repeats_until_stopped() -> None:
    async def scenario() -> None:
        applied: list[int] = []

        async def apply(effect_id: int) -> None:
            applied.append(effect_id)

        scheduler = EffectScheduler(apply)
        await scheduler.start([SequenceItem(3, 1)], repeat=True)
        await asyncio.sleep(1.2)
        await scheduler.stop()
        assert len(applied) >= 2
        assert not scheduler.running

    asyncio.run(scenario())
