import json

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import mcp_server
from utils import ingest
from utils.cardinality import analyze_cardinality
from utils.completeness import analyze_completeness
from utils.profiler import profile_dataframe


def check_analysis(df, field, present):
    profiles = {p["field_name"]: p for p in profile_dataframe(df)}
    assert profiles[field]["num_present"] == present
    assert df[field].value_counts().sum() == present
    assert analyze_cardinality(df, "id", field)["working_rows"] == present
    assert analyze_completeness(df, [field])["complete_count"] == present


@pytest.mark.parametrize("raw, field, value", [
    ([{"id": 1, "tags": ["x", "y"]}], "tags", ["x", "y"]),
    ([{"id": 1, "a": {"b": {"c": 1}}}], "a.b", {"c": 1}),
    ({"type": "FeatureCollection", "features": [
        {"id": 1, "geometry": {"type": "Point", "coordinates": [1, 2]}},
    ]}, "geometry.coordinates", [1, 2]),
])
def test_json_keeps_one_level_and_profiles_the_rest(raw, field, value):
    df, nested = ingest.parse_json(raw)
    assert nested == [field]
    check_analysis(df, field, 1)
    assert json.loads(df.loc[0, field]) == value


def test_single_record_with_a_list_is_not_a_wrapper():
    df, nested = ingest.parse_json({"id": 1, "tags": ["x", "y"]})
    assert nested == ["tags"]
    assert df.loc[0, "id"] == 1
    assert json.loads(df.loc[0, "tags"]) == ["x", "y"]


def test_empty_record_list_and_empty_field():
    wrapped, _ = ingest.parse_json({"records": []})
    assert wrapped.empty
    record, _ = ingest.parse_json({"id": 1, "tags": []})
    assert record.loc[0, "id"] == 1
    assert pd.isna(record.loc[0, "tags"])


def test_empty_list_does_not_coerce_a_large_integer_to_float():
    number = 2**60 + 1
    df, _ = ingest.parse_json([{"v": number}, {"v": []}])
    assert df.loc[0, "v"] == number
    assert str(df.loc[0, "v"]) == str(number)
    assert pd.isna(df.loc[1, "v"])


def test_mixed_cells_and_empty_containers():
    raw = [{"id": i, "a": {"b": v}, "empty": {}}
           for i, v in enumerate([["雪"], "x", 7, None, [], {}, {"b": 2, "a": 1}, {"a": 1, "b": 2}])]
    df, _ = ingest.parse_json(raw)
    check_analysis(df, "a.b", 5)
    assert df["a.b"].tolist()[1:3] == ["x", 7]
    assert df["a.b"].iloc[3:6].isna().all()
    assert df.loc[6, "a.b"] == df.loc[7, "a.b"]
    assert df["empty"].isna().all()


@pytest.mark.parametrize("suffix", ["json", "parquet"])
def test_upload_and_mcp_agree(tmp_path, monkeypatch, suffix):
    monkeypatch.setattr(mcp_server, "_DATA_ROOT", tmp_path)
    path = tmp_path / f"sample.{suffix}"
    rows = [{"id": 1, "tags": ["x", "y"]}, {"id": 2, "tags": []}, {"id": 3, "tags": None}]
    if suffix == "json":
        path.write_text(json.dumps(rows))
        df, nested = ingest.parse_json(rows)
    else:
        pd.DataFrame(rows).to_parquet(path)
        df, nested = ingest.parse_parquet(path)

    assert nested == ["tags"]
    assert json.loads(df.loc[0, "tags"]) == ["x", "y"]
    check_analysis(df, "tags", 1)
    result = mcp_server.load_dataset(path.name)
    try:
        assert result["nested_columns"] == nested
        pd.testing.assert_frame_equal(mcp_server._get_df(result["dataset_id"]), df)
    finally:
        mcp_server.unload_dataset(result["dataset_id"])


def test_parquet_lists_keep_nested_nulls_and_numbers(tmp_path):
    path = tmp_path / "coords.PARQUET"
    pd.DataFrame({"id": [1, 2], "points": [[[1, None], [2, 3]], []]}).to_parquet(path)
    df, nested = ingest.parse_parquet(path)
    assert nested == ["points"]
    assert json.loads(df.loc[0, "points"]) == [[1, None], [2, 3]]
    check_analysis(df, "points", 1)


def test_flat_frames_keep_values_and_types(tmp_path):
    rows = [{"id": 1, "name": "雪"}, {"id": 2, "name": None}]
    expected = pd.DataFrame(rows)
    path = tmp_path / "flat.parquet"
    expected.to_parquet(path)
    for df, nested in (ingest.parse_json(rows), ingest.parse_parquet(path)):
        assert nested == []
        pd.testing.assert_frame_equal(df, expected)
        assert profile_dataframe(df) == profile_dataframe(expected)


def test_parquet_nullable_lists_keep_distinct_large_ids(tmp_path):
    path = tmp_path / "routes.parquet"
    ids = [2**53, 2**53 + 1]
    routes = pd.DataFrame({"id": [1, 2], "routes": [[n, None] for n in ids]})
    routes.attrs["source"] = "schedule"
    routes.to_parquet(path)

    df, nested = ingest.parse_parquet(path)

    assert df.attrs == routes.attrs
    assert nested == ["routes"]
    assert [json.loads(cell) for cell in df["routes"]] == [[n, None] for n in ids]
    assert df["routes"].nunique() == 2


def test_parquet_all_missing_lists_still_support_counts(tmp_path):
    path = tmp_path / "unknown.parquet"
    tags = pa.array([None, None], type=pa.list_(pa.string()))
    pq.write_table(pa.table({"id": [1, 2], "tags": tags}), path)

    df, nested = ingest.parse_parquet(path)

    assert df["tags"].value_counts().empty
    assert nested == ["tags"]
    assert df["tags"].isna().all()


@pytest.mark.parametrize("obj", [{}, {"stop": "Main"}])
def test_object_in_integer_column_preserves_distinct_ids(obj):
    ids = [2**53, 2**53 + 1]
    rows = [{"id": i, "route": route, "fare": i or None}
            for i, route in enumerate([*ids, obj])]

    df, _ = ingest.parse_json(rows)

    assert df["route"].nunique() == 2
    assert df["route"].dropna().map(str).tolist() == list(map(str, ids))
    assert pd.isna(df.loc[2, "route"])
    if obj:
        assert df.loc[2, "route.stop"] == "Main"
    pd.testing.assert_series_equal(df["fare"], pd.DataFrame(rows)["fare"])
    check_analysis(df, "route", 2)


@pytest.mark.parametrize("dtype, value, expected", [
    (pa.map_(pa.string(), pa.float64()), [("a", float("nan")), ("a", 3)], [["a", None], ["a", 3]]),
    (pa.list_(pa.float64()), [float("inf"), float("-inf"), float("nan")], ["inf", "-inf", None]),
])
def test_parquet_nested_nonfinite_numbers_are_valid_json(tmp_path, dtype, value, expected):
    path = tmp_path / "stops.parquet"
    stops = pa.array([value, None], type=dtype)
    pq.write_table(pa.table({"id": [1, 2], "stops": stops}), path)

    df, nested = ingest.parse_parquet(path)

    assert nested == ["stops"]
    assert json.loads(df.loc[0, "stops"], parse_constant=pytest.fail) == expected
    check_analysis(df, "stops", 1)


def test_flattened_ids_take_precedence_over_literal_dotted_keys():
    ids = [2**53, 2**53 + 1]
    records = [
        {"route.id": 2**60 + 1, "route": {"id": ids[0]}},
        {"route": {"id": ids[1]}},
        {"route.id": {}, "route": {}},
    ]

    df, _ = ingest.parse_json(records)

    assert df["route.id"].dropna().tolist() == ids
    assert pd.isna(df.loc[2, "route.id"])


def test_literal_and_flattened_ids_share_one_column():
    ids = [2**53, 2**53 + 1]
    records = [{"r": {"id": ids[0]}}, {"r.id": ids[1]}, {"r": {}}]

    df, _ = ingest.parse_json(records)

    assert df["r.id"].dropna().map(str).tolist() == list(map(str, ids))
