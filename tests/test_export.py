"""JSON, CSV and the C header, compiled and checked by an independent C program."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from frsched.export import to_c_header, to_csv, to_dict, to_json

CHECKER = Path(__file__).parent / "c" / "check_schedule.c"
CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


def test_json_is_complete(chassis):
    data = json.loads(to_json(chassis))
    assert data["parameters"]["gNumberOfStaticSlots"] == chassis.layout.static_slots
    assert (
        data["parameters"]["gPayloadLengthStatic_words"] == chassis.layout.static_payload_bytes // 2
    )
    assert len(data["static_frames"]) == len(chassis.triggerings)
    assert len(data["dynamic_frames"]) == len(chassis.dynamic_frames)
    assert {t["message"] for t in data["static_timing"]} == set(chassis.static_timing)
    placed = {p["name"] for f in data["static_frames"] for p in f["pdus"]}
    assert placed == set(chassis.static_timing)
    assert to_dict(chassis)["key_slots"] == chassis.key_slots


def test_csv_rows(chassis):
    rows = list(csv.DictReader(io.StringIO(to_csv(chassis))))
    assert len(rows) == len(chassis.triggerings) + len(chassis.dynamic_frames)
    assert rows[0]["slot"] == "1" and rows[0]["sync"] == "1"
    assert {r["segment"] for r in rows} == {"static", "dynamic"}


def _compile(tmp_path: Path, header: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "schedule_cfg.h").write_text(header)
    binary = tmp_path / "check"
    flags = ["-std=c99", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]
    subprocess.run(
        [CC, *flags, "-include", str(tmp_path / "schedule_cfg.h"), str(CHECKER), "-o", str(binary)],
        check=True,
        capture_output=True,
        text=True,
    )
    return subprocess.run([str(binary)], capture_output=True, text=True, check=False)


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_header_compiles_and_passes_the_c_checker(chassis, tmp_path):
    header = to_c_header(chassis)
    assert "#define FRSCHED_G_NUMBER_OF_STATIC_SLOTS" in header
    assert "#define FRSCHED_GD_TSS_TRANSMITTER 11u" in header
    result = _compile(tmp_path, header)
    assert result.returncode == 0, result.stdout
    assert f"{len(chassis.triggerings)} static entries checked, 0 errors" in result.stdout


@pytest.mark.skipif(CC is None, reason="no C compiler")
def test_c_checker_rejects_a_conflict(chassis, tmp_path):
    header = to_c_header(chassis)
    first = next(line for line in header.splitlines() if line.startswith("    {1u, 0u, 1u"))
    broken = header.replace(first, first + "\n" + first.replace("1u, 0u, 1u", "1u, 0u, 2u", 1))
    result = _compile(tmp_path, broken)
    assert result.returncode == 1
    assert "share a cycle" in result.stdout
