from __future__ import annotations

import pytest

from ledmatrixpc.effects.catalog import EFFECTS
from ledmatrixpc.effects.sequences import SequenceItem, decode_sequences, encode_sequences, validate_sequence


def test_catalog_contains_all_seventeen_ids() -> None:
    assert [effect.effect_id for effect in EFFECTS] == list(range(1, 18))


def test_sequence_round_trip() -> None:
    source = {"Вечер": [SequenceItem(10, 30), SequenceItem(12, 45), SequenceItem(14, 20)]}
    assert decode_sequences(encode_sequences(source)) == source


@pytest.mark.parametrize("effect_id", [0, 18, -1])
def test_invalid_effect_id_rejected(effect_id: int) -> None:
    with pytest.raises(ValueError):
        SequenceItem(effect_id, 10)


@pytest.mark.parametrize("duration", [0, 3601])
def test_invalid_duration_rejected(duration: int) -> None:
    with pytest.raises(ValueError):
        SequenceItem(1, duration)


def test_empty_sequence_rejected() -> None:
    with pytest.raises(ValueError):
        validate_sequence([])


def test_invalid_saved_sequence_rejected() -> None:
    with pytest.raises(ValueError):
        decode_sequences('{"bad":[{"effect_id":2,"duration_seconds":0}]}')
