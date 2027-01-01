"""The sample dataset, read from Hugging Face."""
import pandas as pd
from huggingface_hub import hf_hub_download

from utils.ingest import parse_parquet

SAMPLE_REPO = "lowlow25/eams_parquet"
SAMPLE_FILE = "sf_eams_1000.parquet"
# Pinned so everyone gets the same rows. Change it on purpose when the dataset is updated.
SAMPLE_REVISION = "55630bcd7a3260e879b8ae198138c766510658de"


def load_sample() -> tuple[pd.DataFrame, str]:
    """Return (df, filename). Downloads once, then reads from the Hugging Face cache."""
    path = hf_hub_download(
        SAMPLE_REPO, SAMPLE_FILE, repo_type="dataset", revision=SAMPLE_REVISION,
        token=False,  # the dataset is public, so never send the user's token
    )
    df, _ = parse_parquet(path)
    return df, SAMPLE_FILE
