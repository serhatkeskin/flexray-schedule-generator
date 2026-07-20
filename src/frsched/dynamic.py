"""Dynamic segment: frame IDs, minislot demand and worst-case response times.

Dynamic slots follow the static slots. On each channel the minislot counter starts at 1;
an idle dynamic slot consumes one minislot and a slot with a frame consumes
aMinislotPerDynamicFrame minislots. A node may only start a frame while the counter is at
most its pLatestTx, so lower frame IDs (higher priority) that transmit long frames can push
a frame out of the cycle ("displacement").

Response time bound for frame k on one channel
----------------------------------------------
pos_min   = 1 + (ID_k - first dynamic ID): counter when no lower ID transmits
w_j       = minislots(j) - 1: extra minislots a transmission of lower ID j costs
slack D   = pLatestTx(sender of k) - pos_min: extra minislots k tolerates in a cycle
k is displaced in a cycle only if the lower IDs that transmit in it cost more than D. Over
m displaced cycles, starting at most one cycle after release, ID j can transmit at most
n_j(m) = min(m, ceil(((m + 1) gdCycle + R_j) / T_j)) times (once per cycle, sporadic with
minimum inter-arrival T_j and carry-in R_j). Each displaced cycle needs at least D + 1 extra
minislots, so m displacements need E(m) = sum w_j n_j(m) >= m (D + 1). The bound takes the
largest such m (a relaxation of the bin-covering argument of Pop et al., 2008) and gives
R_k = (m + 1) gdCycle + (pos_max - pos_min) gdMinislot + frame duration,
with pos_max = min(pLatestTx, pos_min + sum w_j) the latest counter value at which k starts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .cluster import Cluster, CycleLayout
from .kmatrix import Message
from .packing import ScheduleError

FRAME_ID_MAX = 2047


@dataclass(frozen=True)
class DynamicFrame:
    message: Message
    frame_id: int
    minislots: int
    frame_us: float

    @property
    def sender(self) -> str:
        return self.message.sender


@dataclass(frozen=True)
class DynamicTiming:
    frame_id: int
    message: str
    channel: str
    earliest_minislot: int
    latest_minislot: int
    latest_tx: int
    displaced_cycles: float  # math.inf when no bound exists
    response_us: float
    deadline_us: float

    @property
    def meets_deadline(self) -> bool:
        return self.response_us <= self.deadline_us

    @property
    def may_be_displaced(self) -> bool:
        return self.displaced_cycles > 0


def assign_frame_ids(
    messages: list[Message], cluster: Cluster, layout: CycleLayout
) -> list[DynamicFrame]:
    """Deadline-monotonic frame IDs right after the static slots."""
    order = sorted(
        messages,
        key=lambda m: (m.deadline_ms or m.period_ms, m.period_ms, m.size_bytes, m.name),
    )
    frames = []
    for offset, message in enumerate(order):
        frame_id = layout.first_dynamic_slot + offset
        if frame_id > FRAME_ID_MAX:
            raise ScheduleError(f"{message.name}: frame ID {frame_id} exceeds {FRAME_ID_MAX}")
        frames.append(
            DynamicFrame(
                message,
                frame_id,
                cluster.minislots_per_dynamic_frame(message.size_bytes),
                cluster.frame_us(message.size_bytes),
            )
        )
    return frames


def latest_tx_per_node(
    frames: list[DynamicFrame], cluster: Cluster, minislots: int
) -> dict[str, int]:
    longest: dict[str, int] = {}
    for frame in frames:
        longest[frame.sender] = max(longest.get(frame.sender, 0), frame.message.size_bytes)
    return {node: cluster.latest_tx(minislots, size) for node, size in longest.items()}


def _ceil(value: float) -> int:
    return math.ceil(value - 1e-9)


def displaced_cycles(
    slack: int, interferers: list[tuple[int, float, float]], cycle_us: float
) -> float:
    """Largest m with E(m) >= m (slack + 1); interferers are (w_j, T_j, R_j)."""
    if sum(w for w, _, _ in interferers) <= slack:
        return 0
    if any(math.isinf(r) for _, _, r in interferers):
        return math.inf
    need = slack + 1
    rate = sum(w * cycle_us / t for w, t, _ in interferers)
    if rate >= need:
        return math.inf
    offset = sum(w * ((cycle_us + r) / t + 1) for w, t, r in interferers)
    limit = math.floor(offset / (need - rate))
    best = 0
    for m in range(1, limit + 1):
        excess = sum(w * min(m, _ceil(((m + 1) * cycle_us + r) / t)) for w, t, r in interferers)
        if excess >= m * need:
            best = m
    return best


def analyse(
    frames: list[DynamicFrame], cluster: Cluster, layout: CycleLayout
) -> list[DynamicTiming]:
    latest = latest_tx_per_node(frames, cluster, layout.minislots)
    results: list[DynamicTiming] = []
    for channel in cluster.channels:
        on_channel = sorted(
            (f for f in frames if channel in f.message.channels), key=lambda f: f.frame_id
        )
        done: list[tuple[DynamicFrame, float]] = []
        for frame in on_channel:
            position = 1 + frame.frame_id - layout.first_dynamic_slot
            node_latest = latest[frame.sender]
            slack = node_latest - position
            deadline = frame.message.deadline_us or frame.message.period_us
            interferers = [(f.minislots - 1, f.message.period_us, r) for f, r in done]
            extra = sum(w for w, _, _ in interferers)
            if slack < 0:
                displaced: float = math.inf
            else:
                displaced = displaced_cycles(slack, interferers, cluster.cycle_us)
            latest_position = min(node_latest, position + extra)
            if math.isinf(displaced):
                response = math.inf
            else:
                response = (
                    (displaced + 1) * cluster.cycle_us
                    + (latest_position - position) * layout.minislot_us
                    + frame.frame_us
                )
            results.append(
                DynamicTiming(
                    frame.frame_id,
                    frame.message.name,
                    channel,
                    position,
                    latest_position,
                    node_latest,
                    displaced,
                    response,
                    deadline,
                )
            )
            done.append((frame, response))
    return results
