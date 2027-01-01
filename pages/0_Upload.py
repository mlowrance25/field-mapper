import json
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from utils.datasets import load_sample
from utils.ingest import parse_json, parse_parquet

load_dotenv()

st.set_page_config(page_title="FieldMapper", layout="wide")


# Saved results that belong to one dataset. Report findings are kept on purpose.
DATASET_KEYS = ["df", "filename", "dictionary_result", "dictionary_flags",
                "assessment_result", "assessment_flags", "assessment_profiles"]
DATASET_KEY_PREFIXES = ("_dict_", "_assess_", "_rel_", "_comp_", "_coverage_", "_cov_")


def clear_dataset():
    for key in list(st.session_state):
        if key in DATASET_KEYS or key.startswith(DATASET_KEY_PREFIXES):
            st.session_state.pop(key, None)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

st.title("FieldMapper")
st.caption("Upload a dataset to generate a data dictionary or run a data assessment.")

uploaded_file = st.file_uploader("Upload Dataset", type=["csv", "json", "parquet"])

if uploaded_file is None and st.button(
    "Load sample dataset",
    help="6,781 rows of San Francisco sign inventory data, downloaded from Hugging Face.",
):
    try:
        with st.spinner("Downloading sample…"):
            sample_df, sample_name = load_sample()
    except Exception as e:
        st.error(f"Could not load the sample dataset: {e}")
    else:
        clear_dataset()
        st.session_state["df"] = sample_df
        st.session_state["filename"] = sample_name

if uploaded_file is not None:
    if st.session_state.get("filename") != uploaded_file.name:
        clear_dataset()

    if "df" not in st.session_state:
        size_mb = uploaded_file.size / (1024 * 1024)

        if size_mb > 50:
            st.error(f"File is {size_mb:.1f}MB — exceeds the 50MB limit. Please upload a smaller file.")
            st.stop()

        if size_mb > 10:
            st.warning(f"File is {size_mb:.1f}MB — large files may take longer to process.")

        try:
            nested_cols = []
            filename = uploaded_file.name.lower()
            if filename.endswith(".csv"):
                df = pd.read_csv(uploaded_file)
            elif filename.endswith(".parquet"):
                df, nested_cols = parse_parquet(uploaded_file)
            else:
                raw = json.load(uploaded_file)
                df, nested_cols = parse_json(raw)
            if nested_cols:
                st.warning(
                    f"Nested values in `{'`, `'.join(nested_cols)}` are shown as JSON text. "
                    "Empty lists and objects count as missing."
                )

            if df.empty:
                st.warning("The uploaded file contains no rows. Please upload a file with data.")
                st.stop()

            st.session_state["df"] = df
            st.session_state["filename"] = uploaded_file.name

        except Exception as e:
            st.error(f"Could not parse file: {e}")
            st.stop()

if "df" in st.session_state:
    df = st.session_state["df"]

    st.text_area(
        "Dataset context (optional, recommended)",
        key="dataset_context",
        placeholder=(
            "e.g. Asset inventory export from a work order system; each row is one asset. "
            "Mention the source system, domain, and what each row represents."
        ),
        help=(
            "Provided to the model to ground field descriptions. Leave blank to let it infer "
            "(descriptions will be flagged lower-confidence)."
        ),
    )

    st.success(f"Loaded **{st.session_state['filename']}** — {len(df):,} rows × {len(df.columns)} columns")

    tab_sample, = st.tabs(["Data Sample"])
    with tab_sample:
        selected_cols = st.multiselect(
            "Columns",
            options=df.columns.tolist(),
            default=df.columns.tolist(),
            label_visibility="collapsed",
        )
        if selected_cols:
            st.dataframe(df[selected_cols], use_container_width=True)
        else:
            st.info("Select at least one column to display.")

    st.info("Use the sidebar to navigate to **Data Dictionary** or **Data Assessment**.")

else:
    st.info("Upload a CSV, JSON or Parquet file, or load the sample dataset.")
