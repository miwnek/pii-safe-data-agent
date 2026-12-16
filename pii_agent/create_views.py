"""Create the `safe` dataset and its de-identified views from sql/views.sql.

Views are DDL (CREATE VIEW), which the BigQuery sandbox allows. The views deliberately get no
column descriptions: the eval's variant A must see only names and types, and all business
meaning comes from the semantic layer (variant B).

Run: uv run python -m pii_agent.create_views
"""
from google.cloud import bigquery

from pii_agent import config

VIEWS_SQL = config.REPO_ROOT / "sql" / "views.sql"


def main() -> None:
    client = bigquery.Client(project=config.PROJECT_ID)
    dataset = bigquery.Dataset(f"{config.PROJECT_ID}.{config.SAFE_DATASET}")
    dataset.location = config.LOCATION
    client.create_dataset(dataset, exists_ok=True)

    sql = VIEWS_SQL.read_text().replace("{project}", config.PROJECT_ID).replace("{salt}", config.KEY_SALT)
    client.query(sql).result()  # a multi-statement script: one job, runs in order

    for name in config.SAFE_TABLES:
        table = client.get_table(f"{config.PROJECT_ID}.{config.SAFE_DATASET}.{name}")
        print(f"safe.{name}: {[f.name for f in table.schema]}")


if __name__ == "__main__":
    main()
