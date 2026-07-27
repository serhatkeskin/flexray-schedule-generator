"""Static slot allocation with cycle multiplexing.

The static segment is a grid of slot IDs by 64 cycles per channel. A frame triggering with
cycle repetition r (a power of two) and base cycle b occupies cycles b, b + r, b + 2r ...
Two triggerings in the same slot and channel collide exactly when their base cycles agree
modulo the smaller repetition, so each slot keeps a 64-bit cycle mask per channel.

Frames are placed most frequent first. With power-of-two repetitions this is the buddy
argument: a slot that is not completely full always has a free residue class for a frame at
least as infrequent as everything already in it, so first fit leaves no fragmentation and
the number of slots reaches the lower bound ceil(sum 1/r) whenever ownership rules allow.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .cluster import CYCLE_COUNT, Protocol
from .packing import ScheduleError, StaticFrame

FULL = (1 << CYCLE_COUNT) - 1


def cycle_mask(repetition: int, base: int) -> int:
    if repetition not in (1, 2, 4, 8, 16, 32, 64) or not 0 <= base < repetition:
        raise ValueError(f"invalid repetition {repetition} / base cycle {base}")
    mask = 0
    for cycle in range(base, CYCLE_COUNT, repetition):
        mask |= 1 << cycle
    return mask


MASKS = {(r, b): cycle_mask(r, b) for r in (1, 2, 4, 8, 16, 32, 64) for b in range(r)}


@dataclass(frozen=True)
class Triggering:
    """One frame triggering: who sends which frame in which slot and cycles."""

    slot: int
    base_cycle: int
    repetition: int
    channels: tuple[str, ...]
    sender: str
    frame: int  # index into the schedule's frame list
    sync: bool = False

    @property
    def mask(self) -> int:
        return MASKS[(self.repetition, self.base_cycle)]

    def cycles(self) -> range:
        return range(self.base_cycle, CYCLE_COUNT, self.repetition)


class SlotGrid:
    """Occupancy and ownership of static slots per channel."""

    def __init__(self, protocol: Protocol, channels: tuple[str, ...], slots: int) -> None:
        self.protocol = protocol
        self.channels = channels
        self.slots = slots
        self.occupied = {ch: [0] * (slots + 1) for ch in channels}
        self.owners: dict[str, list[set[str]]] = {
            ch: [set() for _ in range(slots + 1)] for ch in channels
        }
        self.exclusive = [False] * (slots + 1)
        self.key_slots: dict[str, int] = {}

    def allowed(self, slot: int, node: str, channels: tuple[str, ...]) -> bool:
        for ch in channels:
            owners = self.owners[ch][slot]
            if owners and node not in owners and (self.protocol == "2.1" or self.exclusive[slot]):
                return False
        return True

    def fits(self, slot: int, mask: int, node: str, channels: tuple[str, ...]) -> bool:
        if not self.allowed(slot, node, channels):
            return False
        return all(self.occupied[ch][slot] & mask == 0 for ch in channels)

    def take(self, slot: int, mask: int, node: str, channels: tuple[str, ...]) -> None:
        assert self.fits(slot, mask, node, channels)
        for ch in channels:
            self.occupied[ch][slot] |= mask
            self.owners[ch][slot].add(node)

    def reserve_key_slot(self, node: str) -> int:
        for slot in range(1, self.slots + 1):
            if not any(self.owners[ch][slot] for ch in self.channels):
                for ch in self.channels:
                    self.owners[ch][slot].add(node)
                self.exclusive[slot] = True
                self.key_slots[node] = slot
                return slot
        raise ScheduleError(f"no free static slot left for the key slot of {node}")

    def used_cells(self, slot: int, channels: tuple[str, ...]) -> int:
        return sum(bin(self.occupied[ch][slot]).count("1") for ch in channels)

    def preference(self, node: str, channels: tuple[str, ...]) -> list[int]:
        """Slots to try: ones this node already uses (fullest first), then fresh ones."""
        shared: list[int] = []
        fresh: list[int] = []
        for slot in range(1, self.slots + 1):
            if not self.allowed(slot, node, channels):
                continue
            owned = any(self.owners[ch][slot] for ch in channels)
            (shared if owned else fresh).append(slot)
        shared.sort(key=lambda slot: (-self.used_cells(slot, channels), slot))
        return shared + fresh

    @property
    def owned(self) -> int:
        """Slots with an owner on at least one channel."""
        return sum(
            1
            for slot in range(1, self.slots + 1)
            if any(self.owners[ch][slot] for ch in self.channels)
        )

    @property
    def highest_used(self) -> int:
        top = 0
        for slot in range(1, self.slots + 1):
            if any(self.owners[ch][slot] for ch in self.channels):
                top = slot
        return top


def _place_sub_cycle(
    grid: SlotGrid,
    frame: StaticFrame,
    cycle_us: float,
    slot_us: float,
    index: int,
    max_per_cycle: int,
) -> list[Triggering]:
    """Choose k slots per cycle so every gap, including the wrap into the next cycle, is short.

    Action points of slots p < q are (q - p) * slot_us apart; the wrap gap from the last
    slot to the first one of the next cycle is cycle_us - (p_k - p_1) * slot_us.
    """
    step = math.floor(frame.max_interval_us / slot_us + 1e-9)  # slots between two sends
    span = max(0, math.ceil((cycle_us - frame.max_interval_us) / slot_us - 1e-9))
    if step < 1 or span > grid.slots - 1:
        raise ScheduleError(
            f"{frame.label}: an interval of {frame.max_interval_us:.0f} us needs a static "
            f"segment spanning at least {span} slots of {slot_us:.0f} us"
        )
    free = [
        slot
        for slot in range(1, grid.slots + 1)
        if grid.fits(slot, FULL, frame.sender, frame.channels)
    ]
    k_min = 1 + math.ceil(span / step) if span else 1
    for k in range(max(k_min, 2), max_per_cycle + 1):
        for start in free:
            chosen = [start]
            for position in range(2, k + 1):
                remaining = k - position
                low = max(chosen[-1] + 1, start + span - remaining * step)
                high = chosen[-1] + step
                # Aim for even spacing over the shortest span that closes the wrap gap.
                target = start + round((position - 1) * span / (k - 1))
                window = [s for s in free if low <= s <= high]
                if not window:
                    break
                chosen.append(min(window, key=lambda s: (abs(s - target), s)))
            if len(chosen) == k and chosen[-1] - start >= span:
                for slot in chosen:
                    grid.take(slot, FULL, frame.sender, frame.channels)
                return [
                    Triggering(slot, 0, 1, frame.channels, frame.sender, index) for slot in chosen
                ]
    raise ScheduleError(
        f"{frame.label}: no {max_per_cycle} or fewer free slots keep every transmission gap "
        f"below {frame.max_interval_us:.0f} us"
    )


def _choose(
    grid: SlotGrid, frame: StaticFrame, r: int, need: int
) -> tuple[int, list[int]] | None:
    """Base cycle and slots for ``need`` frames of one unit (a frame or a fragment train).

    A single frame takes the first slot in preference order (partly used before fresh) that
    has any free base cycle, so a slot fills up before a new one opens. A fragment train
    needs ``need`` slots with one common base cycle and prefers consecutive slots that
    reuse already owned ones.
    """
    candidates = grid.preference(frame.sender, frame.channels)
    if need == 1:
        for slot in candidates:
            for base in range(r):
                if grid.fits(slot, MASKS[(r, base)], frame.sender, frame.channels):
                    return base, [slot]
        return None
    best: tuple[tuple[int, int, int], int, list[int]] | None = None
    for base in range(r):
        mask = MASKS[(r, base)]
        fitting = [s for s in candidates if grid.fits(s, mask, frame.sender, frame.channels)]
        if len(fitting) < need:
            continue
        run = _consecutive(fitting, need)
        chosen = run or fitting[:need]
        fresh = sum(1 for s in chosen if not any(grid.owners[ch][s] for ch in frame.channels))
        score = (0 if run else 1, fresh, min(chosen))
        if best is None or score < best[0]:
            best = (score, base, chosen)
    return None if best is None else (best[1], best[2])


def _consecutive(slots: list[int], need: int) -> list[int] | None:
    """First run of ``need`` consecutive slot IDs, keeping fragment trains short."""
    ordered = sorted(slots)
    for i in range(len(ordered) - need + 1):
        if ordered[i + need - 1] - ordered[i] == need - 1:
            return ordered[i : i + need]
    return None


def allocate(
    frames: list[StaticFrame],
    *,
    protocol: Protocol,
    channels: tuple[str, ...],
    slots: int,
    sync_nodes: tuple[str, ...],
    cycle_us: float,
    slot_us: float,
    max_per_cycle: int = 16,
) -> tuple[list[Triggering], dict[str, int], SlotGrid]:
    """Place every frame on the slot grid or raise ScheduleError naming the first misfit."""
    grid = SlotGrid(protocol, channels, slots)
    for node in sync_nodes:
        grid.reserve_key_slot(node)
    triggerings: list[Triggering] = []

    order = sorted(
        range(len(frames)),
        key=lambda i: (frames[i].max_interval_us, frames[i].sender, frames[i].label),
    )
    for index in order:
        if frames[index].sub_cycle:
            triggerings += _place_sub_cycle(
                grid, frames[index], cycle_us, slot_us, index, max_per_cycle
            )

    groups: dict[str, list[int]] = {}
    singles: list[list[int]] = []
    for index, frame in enumerate(frames):
        if frame.sub_cycle:
            continue
        if frame.group is None:
            singles.append([index])
        else:
            groups.setdefault(frame.group, []).append(index)
    units = singles + list(groups.values())
    units.sort(
        key=lambda unit: (
            frames[unit[0]].repetition,
            -len(unit),
            -frames[unit[0]].used_bytes,
            frames[unit[0]].sender,
            frames[unit[0]].label,
        )
    )

    for unit in units:
        first = frames[unit[0]]
        r = first.repetition
        choice = _choose(grid, first, r, len(unit))
        if choice is None:
            raise ScheduleError(
                f"{first.label}: no free slot for {first.sender} with repetition {r} "
                f"in {slots} static slots"
            )
        base, chosen = choice
        for index, slot in zip(unit, chosen, strict=True):
            grid.take(slot, MASKS[(r, base)], first.sender, first.channels)
            triggerings.append(Triggering(slot, base, r, first.channels, first.sender, index))
    # Frames in a node's key slot carry the sync bit; cycles of the key slot without data
    # still carry a sync null frame.
    triggerings = [
        Triggering(
            t.slot,
            t.base_cycle,
            t.repetition,
            t.channels,
            t.sender,
            t.frame,
            sync=grid.key_slots.get(t.sender) == t.slot,
        )
        for t in triggerings
    ]
    triggerings.sort(key=lambda t: (t.slot, t.base_cycle, t.repetition, t.frame))
    return triggerings, grid.key_slots, grid
