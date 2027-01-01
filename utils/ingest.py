import json
import math

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

_CONTAINERS = (dict, list, np.ndarray)


def parse_json(raw) -> tuple[pd.DataFrame, list[str]]:
    """Flatten one level of JSON and encode deeper values as JSON text.

    Returns (df, nested_columns) rather than warning directly — callers
    decide how to surface nested_columns (a Streamlit toast, an MCP tool
    response field, etc.), since this module has no UI of its own.
    """
    if isinstance(raw, list):
        records = raw
    elif isinstance(raw, dict):
        # A list of scalar values belongs to the record, not to a wrapper.
        records = [raw]
        for value in raw.values():
            if not isinstance(value, list) or (not value and len(raw) > 1):
                continue
            if all(isinstance(item, dict) for item in value):
                records = value
                break
    else:
        raise ValueError("Unsupported JSON structure.")

    df = pd.json_normalize(records, max_level=1)
    # json_normalize drops fields containing only empty objects. Keep them
    # as missing columns unless a populated object supplied flattened fields.
    empty_fields = {
        name for row in records if isinstance(row, dict)
        for name, value in row.items() if isinstance(value, dict) and not value
    }
    for name in sorted(empty_fields):
        if name not in df and not any(c.startswith(f"{name}.") for c in df):
            df[name] = None
    _preserve_json_ids(df, records)
    return _normalize_nested(df)


def _preserve_json_ids(df, records):
    # Flattening an object leaves gaps. Pandas can fill them with NaN and
    # round adjacent integer IDs to the same float. Skip ordinary numbers.
    candidates = {
        name: column.tolist() for name, column in df.items()
        if pd.api.types.is_float_dtype(column) and (column.abs() >= 2**53).any()
    }
    if not candidates:
        return

    affected = set()
    for i, row in enumerate(records):
        if not isinstance(row, dict):
            continue
        # As in json_normalize, flattened children win over literal dotted keys.
        objects = {k: v for k, v in row.items() if isinstance(v, dict)}
        children = {f"{k}.{key}": v for k, obj in objects.items() for key, v in obj.items()}
        affected.update(objects)
        affected.update(children)
        for name, values in candidates.items():
            value = children.get(name, row.get(name))
            if type(value) is int:
                values[i] = value

    for name, values in candidates.items():
        if name in affected and any(type(v) is int and abs(v) > 2**53 for v in values):
            df[name] = pd.Series(values, index=df.index, dtype=object)


def parse_parquet(source) -> tuple[pd.DataFrame, list[str]]:
    # A nullable list of integers becomes a float array by default. Keep
    # nested cells in Arrow until encoding so adjacent 64-bit IDs stay distinct.
    table = pq.read_table(source, use_pandas_metadata=True)
    df = table.to_pandas(
        types_mapper=lambda t: pd.ArrowDtype(t) if pa.types.is_nested(t) else None,
    )
    metadata = table.schema.metadata or {}
    if b"PANDAS_ATTRS" in metadata:
        df.attrs = json.loads(metadata[b"PANDAS_ATTRS"])
    return _normalize_nested(df)


def _json_value(value):
    # Arrow list cells can be arrays of arrays, with NaN for missing items.
    if isinstance(value, np.ndarray):
        value = value.tolist()
    # Arrow maps contain (key, value) tuples, possibly with nested nulls.
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if pd.isna(value):
        return None
    if isinstance(value, float) and math.isinf(value):
        return str(value)
    return value


def _encode_cell(value):
    if not isinstance(value, _CONTAINERS):
        return value
    if len(value) == 0:
        return None
    return json.dumps(
        _json_value(value), ensure_ascii=False, sort_keys=True, default=str, allow_nan=False,
    )


def find_nested_columns(df: pd.DataFrame) -> list[str]:
    nested = []
    for name, column in df.items():
        if isinstance(column.dtype, pd.ArrowDtype):
            # The schema identifies nested columns even when all cells are null.
            if pa.types.is_nested(column.dtype.pyarrow_dtype):
                nested.append(name)
        elif pd.api.types.is_object_dtype(column.dtype) and any(
            isinstance(v, _CONTAINERS) for v in column
        ):
            nested.append(name)
    return nested


def _normalize_nested(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Encode only container cells, leaving flat columns and their dtypes alone."""
    nested = find_nested_columns(df)
    for name in nested:
        # Inferring a dtype after replacing [] with None can round large integers.
        df[name] = pd.Series([_encode_cell(v) for v in df[name]], index=df.index, dtype=object)
    return df, nested
