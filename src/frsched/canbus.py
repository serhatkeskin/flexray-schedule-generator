"""Worst-case CAN and CAN FD frame times, for comparing the same message set across buses.

Classic CAN follows Davis et al. (2007): a frame with n data bytes is at most
8n + 47 + floor((34 + 8n - 1) / 4) bit times with an 11-bit identifier and
8n + 67 + floor((54 + 8n - 1) / 4) with a 29-bit one, interframe space included.

CAN FD (ISO 11898-1:2015) switches to the data bit rate after the BRS bit and back at the
CRC delimiter. Dynamic stuff bits can occur from SOF to the end of the data field; at most
floor((L - 1) / 4) of them in L bits, and at most floor((A - 1) / 4) of those fall in the
A arbitration bits, which are the slow ones. The CRC field carries a 4-bit stuff count and
fixed stuff bits: 6 with CRC-17 (up to 16 data bytes) and 7 with CRC-21. Counting the CRC
delimiter at the nominal rate keeps the figure an upper bound.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .kmatrix import Message

CAN_FD_SIZES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


def can_frame_bits(data_bytes: int, *, extended: bool = False) -> int:
    if not 0 <= data_bytes <= 8:
        raise ValueError(f"classic CAN carries 0..8 bytes, not {data_bytes}")
    data = 8 * data_bytes
    if extended:
        return data + 67 + (54 + data - 1) // 4
    return data + 47 + (34 + data - 1) // 4


def can_fd_padded(data_bytes: int) -> int:
    """Smallest CAN FD data length code size that holds ``data_bytes``."""
    for size in CAN_FD_SIZES:
        if size >= data_bytes:
            return size
    raise ValueError(f"CAN FD carries at most 64 bytes, not {data_bytes}")


def can_fd_frame_bits(data_bytes: int, *, extended: bool = False) -> tuple[int, int]:
    """(bits at the nominal rate, bits at the data rate), worst-case stuffing, IFS included."""
    size = can_fd_padded(data_bytes)
    arbitration = 36 if extended else 17  # SOF .. BRS
    stuffable = arbitration + 1 + 4 + 8 * size  # .. ESI, DLC, data
    stuff_total = (stuffable - 1) // 4
    stuff_arbitration = (arbitration - 1) // 4
    crc, fixed = (17, 6) if size <= 16 else (21, 7)
    nominal = arbitration + stuff_arbitration + 1 + 2 + 7 + 3  # CRC delim, ACK, EOF, IFS
    data = 1 + 4 + 8 * size + (stuff_total - stuff_arbitration) + 4 + crc + fixed
    return nominal, data


BusKind = Literal["can", "canfd"]


@dataclass(frozen=True)
class Bus:
    name: str
    kind: BusKind
    nominal_kbps: float
    data_kbps: float | None = None
    extended_ids: bool = False

    def frame_us(self, data_bytes: int) -> float:
        if self.kind == "can":
            return can_frame_bits(data_bytes, extended=self.extended_ids) * 1000 / self.nominal_kbps
        nominal, data = can_fd_frame_bits(data_bytes, extended=self.extended_ids)
        return (nominal / self.nominal_kbps + data / (self.data_kbps or self.nominal_kbps)) * 1000

    @property
    def max_payload(self) -> int:
        return 8 if self.kind == "can" else 64

    def split(self, size_bytes: int) -> list[int]:
        """Frames a PDU of ``size_bytes`` needs: full frames plus one remainder."""
        count = max(1, math.ceil(size_bytes / self.max_payload))
        return [min(self.max_payload, size_bytes - i * self.max_payload) for i in range(count)]


DEFAULT_BUSES = (
    Bus("CAN 500 kbit/s", "can", 500),
    Bus("CAN FD 500k/2M", "canfd", 500, 2000),
    Bus("CAN FD 500k/5M", "canfd", 500, 5000),
)


@dataclass(frozen=True)
class BusLoad:
    bus: str
    frames_per_s: float
    busy_us_per_s: float
    payload_bytes_per_s: float
    wire_bits_per_s: float

    @property
    def load(self) -> float:
        return self.busy_us_per_s / 1e6

    @property
    def efficiency(self) -> float:
        """Payload bits over all bits on the wire, stuffing and protocol overhead included."""
        return self.payload_bytes_per_s * 8 / self.wire_bits_per_s if self.wire_bits_per_s else 0.0


def wire_bits(bus: Bus, data_bytes: int) -> int:
    if bus.kind == "can":
        return can_frame_bits(data_bytes, extended=bus.extended_ids)
    return sum(can_fd_frame_bits(data_bytes, extended=bus.extended_ids))


def bus_load(messages: Iterable[Message], bus: Bus) -> BusLoad:
    """Worst-case load: every PDU at its period (or minimum inter-arrival) with maximum stuffing."""
    frames = busy = payload = wire = 0.0
    for message in messages:
        rate = 1e6 / message.period_us
        for size in bus.split(message.size_bytes):
            frames += rate
            busy += bus.frame_us(size) * rate
            wire += wire_bits(bus, size) * rate
        payload += message.size_bytes * rate
    return BusLoad(bus.name, frames, busy, payload, wire)
