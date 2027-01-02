"""Exercise FieldMapper on actual Los Angeles intersection counts.

The fixture contains the header and first ten records of the LADOT Traffic
Counts Summary (CC0 1.0), copied verbatim from the city export.
https://data.lacity.org/api/v3/views/94wu-3ps3/export.csv
"""

from pathlib import Path

import pytest

import mcp_server as server


def test_ladot_directional_counts(monkeypatch):
    monkeypatch.setattr(server, "_DATA_ROOT", Path(__file__).parent / "fixtures")
    dataset = server.load_dataset("ladot_counts.csv")
    dataset_id = dataset["dataset_id"]
    try:
        assert dataset["rows"] == 10
        assert len(dataset["columns"]) == 12
        assert dataset["columns"][-5:] == ["W/B", "E/B", "N/B", "S/B", "Total"]

        results = server.analyze_completeness_tool(dataset_id, [
            {"name": "directions", "columns": ["W/B", "E/B", "N/B", "S/B"]},
        ])
        directions = next(r for r in results if r["name"] == "directions")
        # Zero is a real observation. Only three rows lack north/south counts.
        assert directions["complete_count"] == 7
        assert directions["partial_rows"] == [
            {"index": i, "missing": ["N/B", "S/B"]} for i in (4, 7, 9)
        ]
    finally:
        server.unload_dataset(dataset_id)


@pytest.mark.parametrize("contents, message", [
    (None, "File not found"),
    ("Primary Street,Cross Street,Total\n", "File contains no rows"),
    ("", "header and at least one data row"),
    ("Primary Street,Total\nMain,1,127\n", "Quote fields containing commas"),
    ("ID,Total\n0,1,127\n1,1,128\n", "Quote fields containing commas"),
    ("Primary Street,Total\nMain,42\nOak,1,127\n", "Quote fields containing commas"),
    ('Primary Street,Total\nMain,"1,127\n', "close all quotes"),
])
def test_unavailable_counts(tmp_path, monkeypatch, contents, message):
    monkeypatch.setattr(server, "_DATA_ROOT", tmp_path)
    if contents is not None:
        (tmp_path / "counts.csv").write_text(contents)

    before = server.list_datasets()
    with pytest.raises(ValueError, match=message):
        server.load_dataset("counts.csv")
    assert server.list_datasets() == before


def test_extra_field_at_a_csv_chunk_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_DATA_ROOT", tmp_path)
    sample = Path(__file__).parent / "fixtures" / "ladot_counts.csv"
    header, row, *_ = sample.read_bytes().splitlines(keepends=True)
    # With 12 columns the pandas C parser can start a new chunk here
    # and silently read an unquoted 1,127 as 1.
    damaged = row.replace(b'"1,127"', b'1,127')
    (tmp_path / "counts.csv").write_bytes(header + row * 65_536 + damaged)

    before = server.list_datasets()
    with pytest.raises(ValueError, match="Quote fields containing commas"):
        server.load_dataset("counts.csv")
    assert server.list_datasets() == before


def test_quoted_and_missing_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_DATA_ROOT", tmp_path)
    (tmp_path / "counts.csv").write_text('Street,Total\n"Main, East","1,127"\nOak\n')
    dataset_id = server.load_dataset("counts.csv")["dataset_id"]
    try:
        result = server.analyze_completeness_tool(dataset_id, [
            {"name": "counts", "columns": ["Street", "Total"]},
        ])
        assert result[-1]["complete_count"] == 1
        assert result[-1]["partial_rows"] == [{"index": 1, "missing": ["Total"]}]
    finally:
        server.unload_dataset(dataset_id)
