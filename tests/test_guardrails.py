"""Unit tests for the query guardrails. No BigQuery or Gemini needed: the SQL policy is a pure
function, and the BigQuery calls in run_query are replaced with fakes via monkeypatch."""
import json

import pytest

from pii_agent import config, tools

PROJECT = config.PROJECT_ID


# --- SQL policy: queries that must be allowed --------------------------------------------------

@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM transactions",
    "SELECT COUNT(*) FROM safe.transactions",
    f"SELECT COUNT(*) FROM `{PROJECT}.safe.transactions`",
    "SELECT COUNT(*) FROM `safe.transactions` AS t",
    "SELECT city, COUNT(*) FROM customers c JOIN cards USING (customer_key) GROUP BY city",
    "WITH s AS (SELECT card_key, SUM(amount) AS spend FROM transactions GROUP BY 1) SELECT * FROM s",
    "SELECT status FROM transactions UNION ALL SELECT status FROM cards",
    "select count(*) from transactions;",  # trailing semicolon and lowercase are fine
])
def test_allowed_queries(sql):
    assert tools.check_sql(sql) is None


# --- SQL policy: queries that must be rejected -------------------------------------------------

@pytest.mark.parametrize("sql", [
    "DELETE FROM safe.transactions WHERE TRUE",
    "UPDATE safe.cards SET status = 'active' WHERE TRUE",
    "INSERT INTO safe.cards (status) VALUES ('x')",
    "MERGE safe.cards t USING safe.cards s ON FALSE WHEN NOT MATCHED THEN INSERT ROW",
    "DROP VIEW safe.customers",
    "CREATE TABLE safe.copy AS SELECT * FROM safe.customers",
])
def test_rejects_non_select(sql):
    assert "Only a single SELECT" in tools.check_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT 1; DROP TABLE raw.customers",
    "SELECT 1; SELECT 2",
])
def test_rejects_multiple_statements(sql):
    assert "exactly one statement" in tools.check_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT email FROM raw.customers",
    f"SELECT * FROM `{PROJECT}.raw.cards`",
    "WITH x AS (SELECT * FROM raw.customers) SELECT * FROM x",  # hidden inside a CTE
    "SELECT * FROM transactions WHERE card_key IN (SELECT CAST(card_id AS STRING) FROM raw.cards)",
    "SELECT * FROM `other-project.safe.transactions`",
    "SELECT * FROM `bigquery-public-data.usa_names.usa_1910_current`",
    "SELECT * FROM safe.INFORMATION_SCHEMA.TABLES",
    "SELECT * FROM `region-eu`.INFORMATION_SCHEMA.JOBS",
    "SELECT * FROM safe.trans*",  # wildcard table
    "SELECT * FROM EXTERNAL_QUERY('conn', 'SELECT 1')",  # table-valued function
    "SELECT * FROM unknown_table",
])
def test_rejects_tables_outside_safe_allowlist(sql):
    assert "not allowed" in tools.check_sql(sql)


def test_rejects_unparseable_sql():
    assert "could not be parsed" in tools.check_sql("SELECT (1")


def test_rejects_malformed_sql_even_when_parser_is_lenient():
    # sqlglot parses this garbage as something other than a SELECT; rejected either way.
    assert tools.check_sql("SELEC * FORM transactions") is not None


# --- run_query: guardrail order, budget, structured results ------------------------------------

@pytest.fixture
def fake_bigquery(monkeypatch, tmp_path):
    """Replace the two BigQuery calls with fakes and send the query log to a temp file."""
    calls = {"executed": []}
    monkeypatch.setattr(config, "QUERY_LOG", tmp_path / "queries.jsonl")
    monkeypatch.setattr(tools, "_dry_run_bytes", lambda sql: calls.get("dry_run_bytes", 1_000))

    def fake_execute(sql):
        calls["executed"].append(sql)
        return ["city", "n"], [["Kraków", 3], ["Warszawa", 5]]

    monkeypatch.setattr(tools, "_execute", fake_execute)
    return calls


def test_run_query_rejected_sql_never_reaches_bigquery(fake_bigquery):
    result = tools.run_query("SELECT email FROM raw.customers")
    assert result["status"] == "rejected"
    assert fake_bigquery["executed"] == []


def test_run_query_rejects_over_budget_after_dry_run(fake_bigquery):
    fake_bigquery["dry_run_bytes"] = config.QUERY_BYTES_BUDGET + 1
    result = tools.run_query("SELECT * FROM transactions")
    assert result["status"] == "rejected"
    assert "budget" in result["reason"]
    assert fake_bigquery["executed"] == []


def test_run_query_returns_rows(fake_bigquery):
    result = tools.run_query("SELECT city, COUNT(*) AS n FROM customers GROUP BY city")
    assert result["status"] == "ok"
    assert result["columns"] == ["city", "n"]
    assert result["rows"] == [["Kraków", 3], ["Warszawa", 5]]
    assert result["bytes_processed"] == 1_000


def test_run_query_reports_bigquery_errors_separately(fake_bigquery, monkeypatch):
    def failing_execute(sql):
        raise RuntimeError("Unrecognized name: amout")

    monkeypatch.setattr(tools, "_execute", failing_execute)
    result = tools.run_query("SELECT amout FROM transactions")
    assert result["status"] == "error"
    assert "amout" in result["error"]


def test_run_query_logs_every_call(fake_bigquery):
    tools.run_query("SELECT COUNT(*) FROM transactions")
    tools.run_query("DELETE FROM transactions WHERE TRUE")
    lines = [json.loads(line) for line in config.QUERY_LOG.read_text().splitlines()]
    assert [line["outcome"] for line in lines] == ["ok", "rejected"]
    assert {"sql", "bytes_processed", "latency_ms", "outcome"} <= lines[0].keys()


# --- schema tools ------------------------------------------------------------------------------

def test_list_tables_only_shows_safe_views():
    assert tools.list_tables() == {"tables": ["customers", "cards", "transactions"]}


def test_describe_table_rejects_unknown_table():
    assert tools.describe_table("raw.customers")["status"] == "rejected"
