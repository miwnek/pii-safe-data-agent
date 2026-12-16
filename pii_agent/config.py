"""All settings in one place, read from the environment (.env at the repo root).

Nothing here is a secret except GOOGLE_API_KEY, which only the Gemini client reads.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

PROJECT_ID = os.environ["GOOGLE_CLOUD_PROJECT"]
# EU keeps the data near the user; raw and safe must be in the same location for views to work.
LOCATION = "EU"
RAW_DATASET = "raw"
SAFE_DATASET = "safe"
SAFE_TABLES = ("customers", "cards", "transactions")

# Salt for pseudonymizing join keys. Committed on purpose: the data is synthetic.
# Production would keep it in Secret Manager or use a tokenization service.
KEY_SALT = "pii-safe-demo-salt-v1"

# Guardrails (bytes). The budget is the policy limit checked on the dry run;
# MAX_BYTES_BILLED is a hard cap BigQuery enforces on the job itself.
QUERY_BYTES_BUDGET = int(os.getenv("QUERY_BYTES_BUDGET", "12000000"))
MAX_BYTES_BILLED = int(os.getenv("MAX_BYTES_BILLED", "100000000"))
MAX_RESULT_ROWS = 1000

QUERY_LOG = REPO_ROOT / "logs" / "queries.jsonl"


def model_name(for_eval: bool = False) -> str:
    """Model names come only from .env (free-tier availability changes; never hardcode)."""
    return os.environ["GEMINI_MODEL" if for_eval else "GEMINI_MODEL_DEV"]
