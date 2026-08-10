"""K-Matrix CSV and cluster TOML parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from frsched.cluster import ConfigError, Node
from frsched.config import cluster_from_dict, load_cluster
from frsched.kmatrix import KMatrixError, Message, check_against_cluster, load_kmatrix

from .conftest import small_cluster

HEADER = "name,sender,bytes,period_ms,deadline_ms,segment,channels,producer\n"


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "kmatrix.csv"
    path.write_text("# comment line\n" + HEADER + body)
    return path


def test_rows_with_defaults(tmp_path):
    path = write(tmp_path, "a,N1,8,10,,,,\nb,N2,4,20,15,dynamic,ab,sync\n\n")
    a, b = load_kmatrix(path)
    assert a == Message("a", "N1", 8, 10.0)
    assert (b.deadline_ms, b.segment, b.channels, b.producer) == (
        15.0,
        "dynamic",
        ("A", "B"),
        "sync",
    )
    assert b.period_us == 20_000 and b.deadline_us == 15_000 and a.deadline_us is None


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("a,N1,0,10,,,,", "bytes must be a positive integer"),
        ("a,N1,8,-1,,,,", "period_ms must be a positive number"),
        ("a,N1,8,nan,,,,", "positive number"),
        ("a,N1,8,,,,,", "period_ms is required"),
        ("a,N1,8,10,,burst,,", "segment must be static or dynamic"),
        ("a,N1,8,10,,,C,", "channels must be A, B or AB"),
        ("a,N1,8,10,,,AA,", "channels must be A, B or AB"),
        ("a,N1,8,10,,,,eager", "producer must be async or sync"),
        (",N1,8,10,,,,", "name and sender are required"),
    ],
)
def test_bad_rows_name_file_and_line(tmp_path, row, message):
    path = write(tmp_path, "ok,N1,8,10,,,,\n" + row + "\n")
    with pytest.raises(KMatrixError, match=rf"kmatrix.csv:4: .*{message}"):
        load_kmatrix(path)


def test_missing_columns(tmp_path):
    path = tmp_path / "k.csv"
    path.write_text("name,sender,bytes\na,N1,8\n")
    with pytest.raises(KMatrixError, match="missing column"):
        load_kmatrix(path)


def test_messages_must_fit_the_cluster():
    cluster = small_cluster()
    with pytest.raises(KMatrixError, match="defined twice"):
        check_against_cluster([Message("a", "N1", 8, 10), Message("a", "N2", 8, 10)], cluster)
    with pytest.raises(KMatrixError, match="not a cluster node"):
        check_against_cluster([Message("a", "X", 8, 10)], cluster)
    with pytest.raises(KMatrixError, match="not connected to channel"):
        check_against_cluster([Message("a", "N4", 8, 10, channels=("B",))], cluster)
    with pytest.raises(KMatrixError, match="at most 254"):
        check_against_cluster([Message("a", "N1", 300, 10, segment="dynamic")], cluster)


def test_example_cluster_loads(chassis_cluster):
    assert chassis_cluster.static_payload_bytes is None and chassis_cluster.static_slots is None
    assert chassis_cluster.node("RDR") == Node("RDR", ("A",))
    assert [n.name for n in chassis_cluster.sync_nodes] == ["VCU", "ESC", "EPS", "GW"]
    assert chassis_cluster.validate() == []


def test_cluster_dict_errors():
    node = {"name": "N", "channels": ["A", "B"], "sync": True}
    with pytest.raises(ConfigError, match="at least one"):
        cluster_from_dict({"cluster": {}})
    with pytest.raises(ConfigError, match="unknown key"):
        cluster_from_dict({"node": [{**node, "colour": "red"}]})
    with pytest.raises(ConfigError, match="name is required"):
        cluster_from_dict({"node": [{"channels": ["A"]}]})
    with pytest.raises(ConfigError, match=r"unknown \[cluster\] key"):
        cluster_from_dict({"cluster": {"baud": 500}, "node": [node]})
    with pytest.raises(ConfigError, match="channels must be a list"):
        cluster_from_dict({"node": [{"name": "N", "channels": 5}]})
    with pytest.raises(ConfigError, match="bit_rate_mbps must be a number"):
        cluster_from_dict({"cluster": {"bit_rate_mbps": "fast"}, "node": [node]})
    with pytest.raises(ConfigError, match="protocol must be text"):
        cluster_from_dict({"cluster": {"protocol": 3.0}, "node": [node]})
    cluster = cluster_from_dict({"cluster": {"channels": "A"}, "node": [{"name": "N"}]}, "x.toml")
    assert cluster.name == "x" and cluster.nodes[0].channels == ("A",)


def test_bad_toml(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[cluster\n")
    with pytest.raises(ConfigError, match=r"c\.toml"):
        load_cluster(path)
