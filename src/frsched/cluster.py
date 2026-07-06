"""FlexRay cluster parameters and the timing derived from them.

Equation and constraint numbers refer to the FlexRay Protocol Specification v2.1 Rev. A,
Appendix B ("Configuration Constraints"). Times are in microseconds unless a name says MT
(macroticks), bits (gdBit) or minislots.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

C_CLOCK_DEVIATION_MAX = 0.0015  # 1500 ppm
C_CHANNEL_IDLE_DELIMITER = 11  # gdBit
CD_FSS = 1  # frame start sequence, gdBit
CD_FES = 2  # frame end sequence, gdBit
HEADER_TRAILER_BITS = 80  # 5 header + 3 CRC bytes, each 8 bits + 2 bit byte start sequence
BITS_PER_PAYLOAD_WORD = 20  # two bytes, each with its byte start sequence
V_DTS_LOW_MIN = 1  # shortest dynamic trailing sequence low phase, gdBit
C_PAYLOAD_LENGTH_MAX = 127  # two-byte words
C_STATIC_SLOT_ID_MAX = 1023
C_SYNC_NODE_MAX = 15
CD_CYCLE_MAX_US = 16_000
MINISLOTS_MAX = 7986
CYCLE_COUNT = 64
REPETITIONS = (1, 2, 4, 8, 16, 32, 64)

# gdTSSTransmitter range and shortest macrotick per bit rate (Table B-12, B-14).
TSS_RANGE = {2.5: (3, 5), 5.0: (4, 8), 10.0: (6, 15)}
MACROTICK_MIN_US = {2.5: 2.0, 5.0: 1.0, 10.0: 1.0}

Protocol = Literal["2.1", "3.0"]
CHANNELS = ("A", "B")


class ConfigError(ValueError):
    """A parameter is outside its protocol range or breaks a configuration constraint."""


@dataclass(frozen=True)
class Node:
    name: str
    channels: tuple[str, ...]
    sync: bool = False


@dataclass(frozen=True)
class Cluster:
    """Global cluster parameters plus the generator's own policy knobs.

    ``static_payload_bytes`` and ``static_slots`` set to ``None`` let the generator choose
    them. ``nit_mt`` is the minimum network idle time; whatever does not divide into whole
    minislots is added to it.
    """

    name: str
    nodes: tuple[Node, ...]
    protocol: Protocol = "2.1"
    channels: tuple[str, ...] = CHANNELS
    bit_rate_mbps: float = 10.0
    macrotick_us: float = 1.0
    cycle_us: int = 5000
    tss_bits: int = 11
    action_point_offset_mt: int = 3
    minislot_mt: int = 6
    minislot_action_point_offset_mt: int = 2
    dynamic_slot_idle_phase: int = 1
    symbol_window_mt: int = 0
    nit_mt: int = 100
    assumed_precision_us: float = 1.0
    min_propagation_delay_us: float = 0.0
    max_propagation_delay_us: float = 1.0
    static_payload_bytes: int | None = None
    static_slots: int | None = None
    spare_static_slots_percent: float = 0.0
    sync_lead_us: float = 200.0
    message_buffers_per_node: int = 128

    # ------------------------------------------------------------------ bit timing
    @property
    def bit_us(self) -> float:
        return 1.0 / self.bit_rate_mbps

    @property
    def bit_max_us(self) -> float:
        """gdBitMax: nominal bit time stretched by the worst clock deviation."""
        return self.bit_us * (1 + C_CLOCK_DEVIATION_MAX)

    @property
    def macrotick_min_us(self) -> float:
        """Shortest macrotick a node may observe under clock deviation."""
        return self.macrotick_us * (1 - C_CLOCK_DEVIATION_MAX)

    @property
    def macro_per_cycle(self) -> int:
        return round(self.cycle_us / self.macrotick_us)

    def node(self, name: str) -> Node:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    @property
    def sync_nodes(self) -> tuple[Node, ...]:
        return tuple(node for node in self.nodes if node.sync)

    # ------------------------------------------------------------------ frames
    @staticmethod
    def payload_words(payload_bytes: int) -> int:
        if not 0 <= payload_bytes <= 2 * C_PAYLOAD_LENGTH_MAX:
            raise ConfigError(f"payload of {payload_bytes} bytes outside 0..254")
        return math.ceil(payload_bytes / 2)

    def frame_bits(self, payload_bytes: int) -> int:
        """aFrameLength, equation [9]: TSS + FSS + header/trailer + payload words + FES."""
        words = self.payload_words(payload_bytes)
        return self.tss_bits + CD_FSS + HEADER_TRAILER_BITS + BITS_PER_PAYLOAD_WORD * words + CD_FES

    def frame_us(self, payload_bytes: int) -> float:
        return self.frame_bits(payload_bytes) * self.bit_us

    def static_slot_mt(self, payload_bytes: int) -> int:
        """gdStaticSlot, Constraint 15."""
        bits = self.frame_bits(payload_bytes) + C_CHANNEL_IDLE_DELIMITER
        span = (
            bits * self.bit_max_us + self.min_propagation_delay_us + self.max_propagation_delay_us
        )
        return 2 * self.action_point_offset_mt + math.ceil(span / self.macrotick_min_us)

    def _dynamic_frame_minislots_exact(self, payload_bytes: int) -> float:
        bits = self.frame_bits(payload_bytes) + V_DTS_LOW_MIN
        return bits * self.bit_max_us / (self.macrotick_min_us * self.minislot_mt)

    def minislots_per_dynamic_frame(self, payload_bytes: int) -> int:
        """aMinislotPerDynamicFrame, equation [13]: minislots one dynamic slot with a frame uses."""
        return (
            1
            + math.ceil(self._dynamic_frame_minislots_exact(payload_bytes))
            + self.dynamic_slot_idle_phase
        )

    def latest_tx(self, minislots: int, max_payload_bytes: int) -> int:
        """pLatestTx upper bound, Constraint 36, for a node whose longest dynamic frame is given."""
        value = (
            minislots
            - self._dynamic_frame_minislots_exact(max_payload_bytes)
            - self.dynamic_slot_idle_phase
        )
        return math.floor(value)

    # ------------------------------------------------------------------ lower bounds
    def _mt_ceil(self, microseconds: float) -> int:
        return math.ceil(microseconds / self.macrotick_min_us)

    @property
    def action_point_offset_min_mt(self) -> int:
        """Constraint 11."""
        return self._mt_ceil(self.assumed_precision_us - self.min_propagation_delay_us)

    @property
    def minislot_action_point_offset_min_mt(self) -> int:
        """Constraint 13."""
        return self._mt_ceil(self.assumed_precision_us - self.min_propagation_delay_us)

    @property
    def minislot_min_mt(self) -> int:
        """Constraint 14."""
        return self.minislot_action_point_offset_mt + self._mt_ceil(
            self.max_propagation_delay_us + self.assumed_precision_us
        )

    @property
    def dynamic_slot_idle_phase_min(self) -> int:
        """Constraint 20, in minislots."""
        idle_mt = self._mt_ceil(
            C_CHANNEL_IDLE_DELIMITER * self.bit_max_us
            + self.assumed_precision_us
            + self.max_propagation_delay_us
        )
        remaining = idle_mt - (self.minislot_mt - self.minislot_action_point_offset_mt)
        return max(0, math.ceil(remaining / self.minislot_mt))

    # ------------------------------------------------------------------ validation
    def validate(self) -> list[str]:
        """Raise ConfigError on a hard violation and return warnings for questionable choices."""
        warnings: list[str] = []

        def need(condition: bool, message: str) -> None:
            if not condition:
                raise ConfigError(f"{self.name}: {message}")

        need(self.protocol in ("2.1", "3.0"), f"protocol must be 2.1 or 3.0, not {self.protocol}")
        need(self.bit_rate_mbps in TSS_RANGE, "bit rate must be 2.5, 5 or 10 Mbit/s")
        need(
            bool(self.channels) and set(self.channels) <= set(CHANNELS),
            "channels must be A, B or both",
        )
        need(
            MACROTICK_MIN_US[self.bit_rate_mbps] <= self.macrotick_us <= 6.0,
            f"gdMacrotick {self.macrotick_us} us outside "
            f"{MACROTICK_MIN_US[self.bit_rate_mbps]}..6 us at {self.bit_rate_mbps} Mbit/s",
        )
        need(0 < self.cycle_us <= CD_CYCLE_MAX_US, f"gdCycle must be at most {CD_CYCLE_MAX_US} us")
        need(
            math.isclose(self.cycle_us / self.macrotick_us, self.macro_per_cycle),
            "gdCycle must be a whole number of macroticks (Constraint 17)",
        )
        need(10 <= self.macro_per_cycle <= 16_000, "gMacroPerCycle outside 10..16000 MT")
        low, high = TSS_RANGE[self.bit_rate_mbps]
        need(
            low <= self.tss_bits <= high,
            f"gdTSSTransmitter {self.tss_bits} outside {low}..{high} gdBit",
        )
        need(1 <= self.action_point_offset_mt <= 63, "gdActionPointOffset outside 1..63 MT")
        need(
            self.action_point_offset_mt >= self.action_point_offset_min_mt,
            f"gdActionPointOffset below {self.action_point_offset_min_mt} MT (Constraint 11)",
        )
        need(
            1 <= self.minislot_action_point_offset_mt <= 31,
            "gdMinislotActionPointOffset outside 1..31 MT",
        )
        need(
            self.minislot_action_point_offset_mt >= self.minislot_action_point_offset_min_mt,
            "gdMinislotActionPointOffset below "
            f"{self.minislot_action_point_offset_min_mt} MT (Constraint 13)",
        )
        need(2 <= self.minislot_mt <= 63, "gdMinislot outside 2..63 MT")
        need(
            self.minislot_mt >= self.minislot_min_mt,
            f"gdMinislot below {self.minislot_min_mt} MT (Constraint 14)",
        )
        need(0 <= self.dynamic_slot_idle_phase <= 2, "gdDynamicSlotIdlePhase outside 0..2")
        need(
            self.dynamic_slot_idle_phase >= self.dynamic_slot_idle_phase_min,
            f"gdDynamicSlotIdlePhase below {self.dynamic_slot_idle_phase_min} (Constraint 20)",
        )
        need(0 <= self.symbol_window_mt <= 142, "gdSymbolWindow outside 0..142 MT")
        need(2 <= self.nit_mt <= 805, "gdNIT outside 2..805 MT")
        need(
            0 <= self.min_propagation_delay_us <= self.max_propagation_delay_us <= 2.5,
            "propagation delays must satisfy 0 <= min <= max <= 2.5 us",
        )
        if self.static_payload_bytes is not None:
            need(
                0 <= self.static_payload_bytes <= 254 and self.static_payload_bytes % 2 == 0,
                "gPayloadLengthStatic must be an even byte count in 0..254",
            )
        if self.static_slots is not None:
            need(
                2 <= self.static_slots <= C_STATIC_SLOT_ID_MAX,
                "gNumberOfStaticSlots outside 2..1023",
            )
        need(
            0 <= self.spare_static_slots_percent <= 200, "spare static slots must be 0..200 %"
        )

        names = [node.name for node in self.nodes]
        need(len(names) == len(set(names)), "node names must be unique")
        for node in self.nodes:
            need(
                bool(node.channels) and set(node.channels) <= set(self.channels),
                f"node {node.name} uses a channel the cluster does not have",
            )
            if node.sync:
                need(
                    set(node.channels) == set(self.channels),
                    f"sync node {node.name} must be connected to every cluster channel (8.8)",
                )
        sync = len(self.sync_nodes)
        need(2 <= sync <= C_SYNC_NODE_MAX, f"{sync} sync nodes, the protocol needs 2..15")
        if sync < 3:
            warnings.append(
                f"only {sync} sync nodes: v2.1 section 8.8 asks for three, and with two the "
                "cluster stops when either fails"
            )
        return warnings


@dataclass(frozen=True)
class CycleLayout:
    """One communication cycle: static segment, dynamic segment, symbol window, NIT."""

    cluster: Cluster
    static_payload_bytes: int
    static_slots: int
    static_slot_mt: int
    action_point_difference_mt: int
    minislots: int
    nit_mt: int

    @property
    def macrotick_us(self) -> float:
        return self.cluster.macrotick_us

    @property
    def static_segment_mt(self) -> int:
        return self.static_slots * self.static_slot_mt

    @property
    def dynamic_segment_mt(self) -> int:
        return self.action_point_difference_mt + self.minislots * self.cluster.minislot_mt

    @property
    def dynamic_start_us(self) -> float:
        return self.static_segment_mt * self.macrotick_us

    @property
    def symbol_window_start_us(self) -> float:
        return (self.static_segment_mt + self.dynamic_segment_mt) * self.macrotick_us

    @property
    def nit_start_us(self) -> float:
        return self.symbol_window_start_us + self.cluster.symbol_window_mt * self.macrotick_us

    @property
    def static_slot_us(self) -> float:
        return self.static_slot_mt * self.macrotick_us

    @property
    def minislot_us(self) -> float:
        return self.cluster.minislot_mt * self.macrotick_us

    def static_action_point_us(self, slot: int) -> float:
        """Offset from cycle start at which a frame in static slot ``slot`` (1-based) starts."""
        if not 1 <= slot <= self.static_slots:
            raise ValueError(f"static slot {slot} outside 1..{self.static_slots}")
        mt = (slot - 1) * self.static_slot_mt + self.cluster.action_point_offset_mt
        return mt * self.macrotick_us

    def minislot_action_point_us(self, minislot: int) -> float:
        """Offset from cycle start of the action point of minislot ``minislot`` (1-based)."""
        mt = (
            self.static_segment_mt
            + self.action_point_difference_mt
            + (minislot - 1) * self.cluster.minislot_mt
            + self.cluster.minislot_action_point_offset_mt
        )
        return mt * self.macrotick_us

    @property
    def first_dynamic_slot(self) -> int:
        return self.static_slots + 1


def build_layout(cluster: Cluster, static_payload_bytes: int, static_slots: int) -> CycleLayout:
    """Fit the static segment into the cycle and give the rest to minislots (Constraints 18, 21)."""
    if not 2 <= static_slots <= C_STATIC_SLOT_ID_MAX:
        raise ConfigError(f"gNumberOfStaticSlots {static_slots} outside 2..1023")
    slot_mt = cluster.static_slot_mt(static_payload_bytes)
    if slot_mt > 661:
        raise ConfigError(f"gdStaticSlot {slot_mt} MT exceeds 661 MT")
    available = (
        cluster.macro_per_cycle
        - cluster.nit_mt
        - static_slots * slot_mt
        - cluster.symbol_window_mt
    )
    if available < 0:
        raise ConfigError(
            f"{static_slots} static slots of {slot_mt} MT leave no room in a "
            f"{cluster.macro_per_cycle} MT cycle"
        )
    difference = max(0, cluster.action_point_offset_mt - cluster.minislot_action_point_offset_mt)
    minislots = max(0, (available - difference) // cluster.minislot_mt)
    if minislots == 0:
        difference = 0
    minislots = min(minislots, MINISLOTS_MAX)
    nit = (
        cluster.macro_per_cycle
        - static_slots * slot_mt
        - difference
        - minislots * cluster.minislot_mt
        - cluster.symbol_window_mt
    )
    if nit > 805:
        raise ConfigError(
            f"gdNIT would grow to {nit} MT (limit 805): use a longer gdMinislot or a shorter cycle"
        )
    return CycleLayout(cluster, static_payload_bytes, static_slots, slot_mt, difference, minislots, nit)
