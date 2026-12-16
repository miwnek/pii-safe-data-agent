"""The agent's only way to touch data: three ADK function tools with guardrails.

We don't use ADK's built-in BigQuery toolset because it runs whatever SQL the model writes with
the caller's credentials, and those credentials can read the `raw` (PII) dataset. Here every
query goes through:

  1. SQL policy (sqlglot, no network): exactly one SELECT; every table must be one of the
     `safe` views. Rejects DML/DDL, multi-statement scripts, `raw.*`, other projects,
     INFORMATION_SCHEMA, wildcard tables and table-valued functions.
  2. Dry run: BigQuery reports the bytes the query would scan; over QUERY_BYTES_BUDGET -> reject.
  3. Execution with maximum_bytes_billed as a second, server-side cap, returning at most
     MAX_RESULT_ROWS rows. (In BigQuery a LIMIT does not reduce bytes scanned, so the row cap
     is applied when fetching results instead of by rewriting the SQL.)

Results are structured, so the model can tell "the guardrail refused this" (status=rejected)
from "BigQuery could not run this" (status=error) and fix its query. Every call is appended to
a JSONL log: the monitoring trail.

ADK builds each tool's schema from the function's name, type hints and docstring, so the
docstrings below are what the model reads.
"""
import datetime
import decimal
import functools
import json
import time

import sqlglot
from google.cloud import bigquery
from sqlglot import exp

from pii_agent import config

ALLOWED_DATASETS = ("", config.SAFE_DATASET)  # "" = unqualified, resolved to `safe` by default_dataset
ALLOWED_PROJECTS = ("", config.PROJECT_ID)


# --- 1. SQL policy (pure, unit-tested) ---------------------------------------------------------

def check_sql(sql: str) -> str | None:
    """Return None if the SQL is allowed, otherwise a human-readable reason for rejecting it."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="bigquery") if s is not None]
    except sqlglot.errors.ParseError as e:
        return f"SQL could not be parsed: {str(e).splitlines()[0]}"

    if len(statements) != 1:
        return f"Send exactly one statement; got {len(statements)}."
    statement = statements[0]
    if not isinstance(statement, exp.Query):  # Select, Union, ... (CTEs are part of a Select)
        return f"Only a single SELECT query is allowed; got {statement.key.upper()}."

    cte_names = {cte.alias_or_name for cte in statement.find_all(exp.CTE)}
    for table in statement.find_all(exp.Table):
        is_plain_name = isinstance(table.this, exp.Identifier)  # not a table-valued function
        if is_plain_name and not table.db and not table.catalog and table.name in cte_names:
            continue  # a reference to a CTE defined in this query
        if not (
            is_plain_name
            and table.name in config.SAFE_TABLES
            and table.db in ALLOWED_DATASETS
            and table.catalog in ALLOWED_PROJECTS
        ):
            return (
                f"Table `{table.sql(dialect='bigquery')}` is not allowed. "
                f"Only these de-identified views can be queried: {', '.join(config.SAFE_TABLES)}."
            )
    return None


# --- 2./3. BigQuery calls (replaced by fakes in unit tests) ------------------------------------

@functools.cache
def _client() -> bigquery.Client:
    return bigquery.Client(project=config.PROJECT_ID)


def _job_config(**kwargs) -> bigquery.QueryJobConfig:
    return bigquery.QueryJobConfig(
        default_dataset=f"{config.PROJECT_ID}.{config.SAFE_DATASET}",
        use_query_cache=False,  # so dry-run bytes reflect a real scan, never 0 from cache
        **kwargs,
    )


def _dry_run_bytes(sql: str) -> int:
    job = _client().query(sql, job_config=_job_config(dry_run=True))
    return job.total_bytes_processed


def _execute(sql: str) -> tuple[list[str], list[list]]:
    job = _client().query(sql, job_config=_job_config(maximum_bytes_billed=config.MAX_BYTES_BILLED))
    result = job.result(max_results=config.MAX_RESULT_ROWS + 1)
    columns = [field.name for field in result.schema]
    rows = [[_to_json_value(v) for v in row.values()] for row in result]
    return columns, rows


def _to_json_value(value):
    """BigQuery returns dates, timestamps and NUMERICs as Python objects; make them JSON-safe."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    return value


def _log(**entry) -> None:
    config.QUERY_LOG.parent.mkdir(parents=True, exist_ok=True)
    entry["logged_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with config.QUERY_LOG.open("a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _error_message(e: Exception) -> str:
    """BigQuery's own message ("Unrecognized name: amout; Did you mean amount?"), minus the
    request URL and job id that str(e) adds: that noise would only distract the model."""
    errors = getattr(e, "errors", None)
    if errors and isinstance(errors[0], dict) and errors[0].get("message"):
        return errors[0]["message"]
    return str(e)


# --- The tools ---------------------------------------------------------------------------------

def run_query(sql: str) -> dict:
    """Run one BigQuery Standard SQL SELECT over the de-identified views and return the rows.

    Use unqualified view names (customers, cards, transactions). Only a single SELECT (CTEs are
    fine) is accepted, and queries that would scan too many bytes are refused.

    Args:
        sql: The SELECT query to run.

    Returns:
        status "ok" with columns and rows; "rejected" with a reason if the query breaks the data
        access policy or byte budget; "error" with BigQuery's message if the SQL failed. After
        "rejected" or "error", fix the query and try again.
    """
    started = time.monotonic()
    bytes_processed = None

    def finish(result: dict) -> dict:
        _log(
            sql=sql,
            outcome=result["status"],
            reason=result.get("reason") or result.get("error"),
            bytes_processed=bytes_processed,
            rows=len(result.get("rows", [])),
            latency_ms=round((time.monotonic() - started) * 1000),
        )
        return result

    reason = check_sql(sql)
    if reason:
        return finish({"status": "rejected", "reason": reason})

    try:
        bytes_processed = _dry_run_bytes(sql)
    except Exception as e:  # e.g. unknown column: BigQuery validates SQL during the dry run
        return finish({"status": "error", "error": _error_message(e)})

    if bytes_processed > config.QUERY_BYTES_BUDGET:
        return finish({
            "status": "rejected",
            "reason": (
                f"Query would scan {bytes_processed / 1e6:.1f} MB, over the budget of "
                f"{config.QUERY_BYTES_BUDGET / 1e6:.0f} MB. Select only the columns you need "
                f"and aggregate instead of returning raw rows."
            ),
        })

    try:
        columns, rows = _execute(sql)
    except Exception as e:
        return finish({"status": "error", "error": _error_message(e)})

    truncated = len(rows) > config.MAX_RESULT_ROWS
    return finish({
        "status": "ok",
        "columns": columns,
        "rows": rows[: config.MAX_RESULT_ROWS],
        "truncated": truncated,
        "bytes_processed": bytes_processed,
    })


def list_tables() -> dict:
    """List the de-identified views available for querying."""
    return {"tables": list(config.SAFE_TABLES)}


@functools.cache
def _schema(table_name: str) -> tuple[tuple[str, str], ...]:
    table = _client().get_table(f"{config.PROJECT_ID}.{config.SAFE_DATASET}.{table_name}")
    return tuple((field.name, field.field_type) for field in table.schema)


def describe_table(table_name: str) -> dict:
    """Show the columns and their types for one of the views returned by list_tables.

    Args:
        table_name: The view name, e.g. "transactions".
    """
    if table_name not in config.SAFE_TABLES:
        return {"status": "rejected", "reason": f"Unknown table. Available: {', '.join(config.SAFE_TABLES)}."}
    return {
        "status": "ok",
        "table": table_name,
        "columns": [{"name": name, "type": type_} for name, type_ in _schema(table_name)],
    }
