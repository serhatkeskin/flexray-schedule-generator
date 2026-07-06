"""Communication matrix (K-Matrix): the message list a schedule is generated from."""

from __future__ import annotations

import csv
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .cluster import Cluster

Segment = Literal["static", "dynamic"]
Producer = Literal["async", "sync"]

COLUMNS = ("name", "sender", "bytes", "period_ms", "deadline_ms", "segment", "channels", "producer")


class KMatrixError(ValueError):
    """A message row is malformed or inconsistent with the cluster."""


@dataclass(frozen=True)
class Message:
    """One PDU of the communication matrix.

    ``period_ms`` is the transmission period of a static message or the minimum
    inter-arrival time of a dynamic (event-triggered) one. ``deadline_ms`` bounds the age
    of a value from the producer's write to complete reception; ``None`` means only the
    rate is required. ``producer`` says whether the writing task runs synchronised to the
    FlexRay global time (``sync``) or free-running (``async``).
    """

    name: str
    sender: str
    size_bytes: int
    period_ms: float
    deadline_ms: float | None = None
    segment: Segment = "static"
    channels: tuple[str, ...] = ("A",)
    producer: Producer = "async"

    @property
    def period_us(self) -> float:
        return self.period_ms * 1000.0

    @property
    def deadline_us(self) -> float | None:
        return None if self.deadline_ms is None else self.deadline_ms * 1000.0


def _channels(text: str) -> tuple[str, ...]:
    letters = text.strip().upper().replace("+", "").replace(",", "").replace(" ", "")
    if not letters or set(letters) - {"A", "B"} or len(set(letters)) != len(letters):
        raise ValueError(f"channels must be A, B or AB, not {text!r}")
    return tuple(sorted(letters))


def _number(row: dict[str, str], column: str, *, optional: bool = False) -> float | None:
    text = (row.get(column) or "").strip()
    if not text:
        if optional:
            return None
        raise ValueError(f"{column} is required")
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{column} must be a positive number, not {text!r}")
    return value


def parse_row(row: dict[str, str]) -> Message:
    name = (row.get("name") or "").strip()
    sender = (row.get("sender") or "").strip()
    if not name or not sender:
        raise ValueError("name and sender are required")
    size_text = (row.get("bytes") or "").strip()
    if not size_text.isdigit() or int(size_text) == 0:
        raise ValueError(f"bytes must be a positive integer, not {size_text!r}")
    period = _number(row, "period_ms")
    assert period is not None
    deadline = _number(row, "deadline_ms", optional=True)
    segment = (row.get("segment") or "static").strip().lower()
    if segment not in ("static", "dynamic"):
        raise ValueError(f"segment must be static or dynamic, not {segment!r}")
    producer = (row.get("producer") or "async").strip().lower()
    if producer not in ("async", "sync"):
        raise ValueError(f"producer must be async or sync, not {producer!r}")
    return Message(
        name=name,
        sender=sender,
        size_bytes=int(size_text),
        period_ms=period,
        deadline_ms=deadline,
        segment=segment,  # type: ignore[arg-type]
        channels=_channels(row.get("channels") or "A"),
        producer=producer,  # type: ignore[arg-type]
    )


def check_against_cluster(messages: Iterable[Message], cluster: Cluster) -> None:
    """Reject messages whose sender or channels the cluster cannot serve."""
    seen: set[str] = set()
    nodes = {node.name: node for node in cluster.nodes}
    for message in messages:
        if message.name in seen:
            raise KMatrixError(f"message {message.name} is defined twice")
        seen.add(message.name)
        node = nodes.get(message.sender)
        if node is None:
            raise KMatrixError(f"{message.name}: sender {message.sender} is not a cluster node")
        if not set(message.channels) <= set(node.channels):
            raise KMatrixError(
                f"{message.name}: {message.sender} is not connected to channel(s) "
                f"{''.join(sorted(set(message.channels) - set(node.channels)))}"
            )
        if message.segment == "dynamic" and message.size_bytes > 254:
            raise KMatrixError(f"{message.name}: a dynamic frame carries at most 254 bytes")


def load_kmatrix(path: Path) -> list[Message]:
    """Read a K-Matrix CSV. Errors name the file and line of the offending row."""
    numbered = [
        (number, line)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    rows = csv.DictReader(line for _, line in numbered)
    missing = set(COLUMNS[:4]) - set(rows.fieldnames or ())
    if missing:
        raise KMatrixError(f"{path}: missing column(s) {', '.join(sorted(missing))}")
    messages: list[Message] = []
    for row in rows:
        try:
            messages.append(parse_row(row))
        except ValueError as error:
            line = numbered[rows.line_num - 1][0]
            raise KMatrixError(f"{path}:{line}: {error}") from None
    return messages
