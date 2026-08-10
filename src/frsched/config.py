"""Load a cluster description from TOML."""

from __future__ import annotations

import tomllib
from dataclasses import fields
from pathlib import Path
from typing import Any

from .cluster import Cluster, ConfigError, Node

_AUTO = "auto"


def _channels(value: Any, where: str) -> tuple[str, ...]:
    if isinstance(value, str):
        value = list(value)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f'{where}: channels must be a list such as ["A", "B"]')
    return tuple(sorted(item.upper() for item in value))


def cluster_from_dict(data: dict[str, Any], source: str = "cluster") -> Cluster:
    table = dict(data.get("cluster", {}))
    nodes_data = data.get("node", [])
    if not isinstance(nodes_data, list) or not nodes_data:
        raise ConfigError(f"{source}: at least one [[node]] table is required")
    nodes = []
    for index, entry in enumerate(nodes_data, start=1):
        where = f"{source}: node {index}"
        unknown = set(entry) - {"name", "channels", "sync"}
        if unknown:
            raise ConfigError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
        if "name" not in entry:
            raise ConfigError(f"{where}: name is required")
        nodes.append(
            Node(
                name=str(entry["name"]),
                channels=_channels(entry.get("channels", table.get("channels", ["A", "B"])), where),
                sync=bool(entry.get("sync", False)),
            )
        )

    known = {item.name for item in fields(Cluster)} - {"nodes"}
    unknown = set(table) - known
    if unknown:
        raise ConfigError(f"{source}: unknown [cluster] key(s) {', '.join(sorted(unknown))}")
    for key in ("static_payload_bytes", "static_slots"):
        if table.get(key) == _AUTO:
            table[key] = None
    if "channels" in table:
        table["channels"] = _channels(table["channels"], source)
    for item in fields(Cluster):
        if item.name not in table or item.name in ("channels", "nodes"):
            continue
        value = table[item.name]
        numeric = isinstance(value, int | float) and not isinstance(value, bool)
        if isinstance(item.default, int | float) or item.default is None:
            if not (numeric or (value is None and item.default is None)):
                raise ConfigError(f"{source}: {item.name} must be a number, not {value!r}")
        elif not isinstance(value, str):
            raise ConfigError(f"{source}: {item.name} must be text, not {value!r}")
    table.setdefault("name", Path(source).stem)
    try:
        cluster = Cluster(nodes=tuple(nodes), **table)
    except TypeError as error:
        raise ConfigError(f"{source}: {error}") from None
    return cluster


def load_cluster(path: Path) -> Cluster:
    with path.open("rb") as handle:
        try:
            data = tomllib.load(handle)
        except tomllib.TOMLDecodeError as error:
            raise ConfigError(f"{path}: {error}") from None
    return cluster_from_dict(data, str(path))
