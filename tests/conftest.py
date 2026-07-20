from __future__ import annotations

from pathlib import Path

import pytest

from frsched.cluster import Cluster, Node
from frsched.config import load_cluster
from frsched.kmatrix import Message, load_kmatrix
from frsched.schedule import Schedule, generate

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "chassis"


@pytest.fixture(scope="session")
def chassis_cluster() -> Cluster:
    return load_cluster(EXAMPLE / "cluster.toml")


@pytest.fixture(scope="session")
def chassis_messages() -> list[Message]:
    return load_kmatrix(EXAMPLE / "kmatrix.csv")


@pytest.fixture(scope="session")
def chassis(chassis_cluster: Cluster, chassis_messages: list[Message]) -> Schedule:
    return generate(chassis_cluster, chassis_messages)


def small_cluster(**overrides: object) -> Cluster:
    """Three sync nodes on both channels plus one single-channel node."""
    nodes = (
        Node("N1", ("A", "B"), sync=True),
        Node("N2", ("A", "B"), sync=True),
        Node("N3", ("A", "B"), sync=True),
        Node("N4", ("A",)),
    )
    params: dict[str, object] = {
        "name": "small",
        "nodes": nodes,
        "assumed_precision_us": 1.0,
        "max_propagation_delay_us": 1.0,
    }
    params.update(overrides)
    return Cluster(**params)  # type: ignore[arg-type]
