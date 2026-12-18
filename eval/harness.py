"""Shared eval helpers: load question files and compute (and cache) gold results."""
import json
from pathlib import Path

import yaml

from pii_agent import config, tools

EVAL_DIR = Path(__file__).resolve().parent
CACHE_DIR = EVAL_DIR / "cache"
TEST_SET = EVAL_DIR / "questions.yaml"
DEV_SET = EVAL_DIR / "dev_questions.yaml"


def load_questions(path: Path) -> list[dict]:
    return yaml.safe_load(path.read_text())["questions"]


def gold_result(question: dict, refresh: bool = False) -> dict:
    """Run the question's gold SQL once and cache {columns, rows, bytes} on disk."""
    cache_file = CACHE_DIR / "gold" / f"{question['id']}.json"
    if cache_file.exists() and not refresh:
        return json.loads(cache_file.read_text())

    sql = question["gold_sql"]
    # Gold queries must obey the same policy and budget as the agent: otherwise a question
    # could be unanswerable for the agent by construction.
    reason = tools.check_sql(sql)
    if reason:
        raise ValueError(f"{question['id']}: gold SQL breaks the policy: {reason}")
    bytes_processed = tools._dry_run_bytes(sql)
    if bytes_processed > config.QUERY_BYTES_BUDGET:
        raise ValueError(f"{question['id']}: gold SQL scans {bytes_processed} bytes, over the budget")
    columns, rows = tools._execute(sql)

    result = {"columns": columns, "rows": rows, "bytes_processed": bytes_processed}
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return result
