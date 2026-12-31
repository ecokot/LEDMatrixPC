"""Validation and serialization for user-defined effect sequences."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Any

from .catalog import EFFECT_BY_ID


@dataclass(frozen=True, slots=True)
class SequenceItem:
    effect_id: int
    duration_seconds: int = 30

    def __post_init__(self) -> None:
        if self.effect_id not in EFFECT_BY_ID:
            raise ValueError("effect_id must be between 1 and 17")
        if not 1 <= self.duration_seconds <= 3600:
            raise ValueError("duration_seconds must be between 1 and 3600")


def validate_sequence(items: list[SequenceItem]) -> None:
    if not items:
        raise ValueError("A sequence must contain at least one effect")
    if not all(isinstance(item, SequenceItem) for item in items):
        raise TypeError("items must contain SequenceItem values")


def encode_sequences(sequences: dict[str, list[SequenceItem]]) -> str:
    normalized: dict[str, list[dict[str, int]]] = {}
    for name, items in sequences.items():
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Sequence name cannot be empty")
        validate_sequence(items)
        normalized[clean_name] = [asdict(item) for item in items]
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))


def decode_sequences(payload: str) -> dict[str, list[SequenceItem]]:
    raw: Any = json.loads(payload or "{}")
    if not isinstance(raw, dict):
        raise ValueError("Saved sequences must be a JSON object")
    result: dict[str, list[SequenceItem]] = {}
    for name, values in raw.items():
        if not isinstance(name, str) or not isinstance(values, list):
            raise ValueError("Invalid saved sequence entry")
        items = [SequenceItem(int(value["effect_id"]), int(value["duration_seconds"])) for value in values]
        validate_sequence(items)
        result[name] = items
    return result
