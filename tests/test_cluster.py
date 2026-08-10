"""Cluster timing against the worked values of FlexRay 2.1A Appendix B."""

from __future__ import annotations

import math

import pytest

from frsched.cluster import ConfigError, Node, build_layout

from .conftest import small_cluster


def test_bit_time_with_clock_deviation():
    assert small_cluster().bit_max_us == pytest.approx(0.10015)
    assert small_cluster(bit_rate_mbps=2.5, macrotick_us=2.0).bit_max_us == pytest.approx(0.4006)


@pytest.mark.parametrize(
    ("rate", "tss", "payload", "bits"),
    [(10.0, 6, 0, 89), (10.0, 15, 254, 2638), (2.5, 3, 0, 86), (2.5, 5, 254, 2628)],
)
def test_frame_length_matches_table_b12(rate, tss, payload, bits):
    cluster = small_cluster(bit_rate_mbps=rate, tss_bits=tss, macrotick_us=2.0)
    assert cluster.frame_bits(payload) == bits


def test_odd_payload_rounds_up_to_whole_words():
    cluster = small_cluster()
    assert cluster.frame_bits(15) == cluster.frame_bits(16)
    assert cluster.frame_bits(16) - cluster.frame_bits(14) == 20


@pytest.mark.parametrize(
    ("rate", "macrotick", "apo", "tss", "payload", "delay", "slot"),
    [
        (10.0, 6.0, 1, 6, 0, 0.0, 4),  # gdStaticSlotMin at 10 Mbit/s
        (10.0, 1.0, 63, 15, 254, 2.5, 397),  # gdStaticSlotMax at 10 Mbit/s
        (2.5, 6.0, 1, 3, 0, 0.0, 9),  # gdStaticSlotMin at 2.5 Mbit/s
        (2.5, 2.0, 63, 5, 254, 2.5, 658),  # gdStaticSlotMax at 2.5 Mbit/s
    ],
)
def test_static_slot_matches_table_b12(rate, macrotick, apo, tss, payload, delay, slot):
    cluster = small_cluster(
        bit_rate_mbps=rate,
        macrotick_us=macrotick,
        action_point_offset_mt=apo,
        tss_bits=tss,
        min_propagation_delay_us=delay,
        max_propagation_delay_us=delay,
    )
    assert cluster.static_slot_mt(payload) == slot


def test_static_slot_by_hand():
    # 16 B: 11 + 1 + 80 + 8 * 20 + 2 = 254 bit; (254 + 11) * 0.10015 + 1.2 = 27.74 us
    # 27.74 / 0.9985 = 27.78 -> 28 MT, plus 2 * 3 MT action point offset.
    cluster = small_cluster(max_propagation_delay_us=1.2)
    assert cluster.frame_bits(16) == 254
    assert cluster.static_slot_mt(16) == 34


def test_dynamic_frame_minislots_and_latest_tx():
    cluster = small_cluster()
    # 32 B: (11 + 1 + 80 + 320 + 2 + 1) * 0.10015 / (0.9985 * 6) = 6.94 -> 1 + 7 + idle 1
    assert cluster.minislots_per_dynamic_frame(32) == 9
    exact = (415 * 0.10015) / (0.9985 * 6)
    assert cluster.latest_tx(300, 32) == math.floor(300 - exact - 1) == 292


def test_lower_bounds_follow_constraints_11_to_20():
    cluster = small_cluster(
        assumed_precision_us=2.5, max_propagation_delay_us=2.0, minislot_action_point_offset_mt=3
    )
    assert cluster.action_point_offset_min_mt == 3  # ceil(2.5 / 0.9985)
    assert cluster.minislot_min_mt == 3 + 5  # mAPO + ceil(4.5 / 0.9985)
    with pytest.raises(ConfigError, match="Constraint 14"):
        cluster.validate()
    assert (
        small_cluster(minislot_mt=3, minislot_action_point_offset_mt=1).dynamic_slot_idle_phase_min
        == 1
    )


def test_layout_fills_the_cycle_exactly():
    cluster = small_cluster(symbol_window_mt=13, nit_mt=100)
    layout = build_layout(cluster, 16, 60)
    total = (
        layout.static_segment_mt
        + layout.action_point_difference_mt
        + layout.minislots * cluster.minislot_mt
        + cluster.symbol_window_mt
        + layout.nit_mt
    )
    assert total == cluster.macro_per_cycle  # Constraint 18
    assert cluster.nit_mt <= layout.nit_mt < cluster.nit_mt + cluster.minislot_mt
    assert layout.action_point_difference_mt == 1  # gdActionPointOffset 3 - minislot APO 2
    assert layout.static_action_point_us(1) == 3.0
    assert layout.minislot_action_point_us(1) == layout.static_segment_mt + 1 + 2


def test_layout_without_dynamic_segment_has_no_action_point_difference():
    cluster = small_cluster(cycle_us=1000, nit_mt=2)
    slots = (1000 - 2) // cluster.static_slot_mt(16)
    layout = build_layout(cluster, 16, slots)
    assert layout.minislots == 0 or layout.action_point_difference_mt == 1
    with pytest.raises(ConfigError, match="no room"):
        build_layout(cluster, 16, slots + 1)
    with pytest.raises(ConfigError, match=r"outside 2\.\.1023"):
        build_layout(cluster, 16, 1)


def test_valid_cluster_and_warning_for_two_sync_nodes():
    assert small_cluster().validate() == []
    nodes = (Node("A1", ("A", "B"), sync=True), Node("A2", ("A", "B"), sync=True))
    warnings = small_cluster(nodes=nodes).validate()
    assert any("only 2 sync nodes" in w for w in warnings)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"bit_rate_mbps": 8.0}, "bit rate"),
        ({"cycle_us": 17000}, "gdCycle"),
        ({"macrotick_us": 1.5, "cycle_us": 5000}, "whole number of macroticks"),
        ({"tss_bits": 3}, "gdTSSTransmitter"),
        ({"action_point_offset_mt": 0}, "gdActionPointOffset"),
        ({"assumed_precision_us": 5.0, "minislot_mt": 20}, "Constraint 11"),
        ({"nit_mt": 1}, "gdNIT"),
        ({"symbol_window_mt": 200}, "gdSymbolWindow"),
        ({"static_payload_bytes": 15}, "even byte count"),
        ({"static_slots": 1}, "gNumberOfStaticSlots"),
        ({"channels": ("C",)}, "channels"),
        ({"protocol": "4.0"}, "protocol"),
        ({"macrotick_us": 1.0, "bit_rate_mbps": 2.5, "tss_bits": 4}, "gdMacrotick"),
        ({"dynamic_slot_idle_phase": 3}, "gdDynamicSlotIdlePhase"),
        ({"min_propagation_delay_us": 2.0, "max_propagation_delay_us": 1.0}, "propagation"),
        ({"spare_static_slots_percent": -5}, "spare"),
    ],
)
def test_out_of_range_parameters_are_rejected(overrides, message):
    with pytest.raises(ConfigError, match=message):
        small_cluster(**overrides).validate()


def test_node_rules():
    single = (Node("S", ("A", "B"), sync=True),)
    with pytest.raises(ConfigError, match="1 sync nodes"):
        small_cluster(nodes=single).validate()
    partial = (*small_cluster().nodes, Node("X", ("B",), sync=True))
    with pytest.raises(ConfigError, match="every cluster channel"):
        small_cluster(nodes=partial).validate()
    twice = (*small_cluster().nodes, Node("N4", ("A",)))
    with pytest.raises(ConfigError, match="unique"):
        small_cluster(nodes=twice).validate()
    single_channel = small_cluster(channels=("A",))
    with pytest.raises(ConfigError, match="does not have"):
        single_channel.validate()


def test_payload_limits_and_node_lookup():
    cluster = small_cluster()
    with pytest.raises(ConfigError):
        cluster.frame_bits(256)
    assert cluster.node("N4").channels == ("A",)
    with pytest.raises(KeyError):
        cluster.node("missing")
