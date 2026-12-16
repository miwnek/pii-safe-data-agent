"""Generate the synthetic data and load it into the `raw` dataset.

Uses load jobs (not INSERT / streaming), because the BigQuery sandbox has no DML. Explicit
schemas, so types never depend on pandas inference. WRITE_TRUNCATE makes the load re-runnable,
but note that sandbox storage is a 10 GiB *lifetime* allowance, so don't reload in a loop.

Run: uv run python -m pii_agent.load_raw
"""
from google.cloud import bigquery

from pii_agent import config
from pii_agent.synthetic import generate

F = bigquery.SchemaField
SCHEMAS = {
    "customers": [
        F("customer_id", "INT64", mode="REQUIRED"),
        F("full_name", "STRING"), F("email", "STRING"), F("phone", "STRING"),
        F("date_of_birth", "DATE"), F("address", "STRING"),
        F("city", "STRING"), F("country", "STRING"),
        F("signup_date", "DATE"), F("segment", "STRING"),
    ],
    "cards": [
        F("card_id", "INT64", mode="REQUIRED"), F("customer_id", "INT64", mode="REQUIRED"),
        F("card_number", "STRING"), F("card_type", "STRING"),
        F("issued_date", "DATE"), F("status", "STRING"),
    ],
    "transactions": [
        F("txn_id", "INT64", mode="REQUIRED"), F("card_id", "INT64", mode="REQUIRED"),
        F("ts", "TIMESTAMP"), F("amount", "FLOAT64"), F("currency", "STRING"),
        F("merchant_name", "STRING"), F("merchant_category", "STRING"),
        F("status", "STRING"), F("is_flagged_fraud", "BOOL"),
    ],
}


def main() -> None:
    client = bigquery.Client(project=config.PROJECT_ID)
    dataset = bigquery.Dataset(f"{config.PROJECT_ID}.{config.RAW_DATASET}")
    dataset.location = config.LOCATION
    client.create_dataset(dataset, exists_ok=True)

    for name, df in generate().items():
        table_id = f"{config.PROJECT_ID}.{config.RAW_DATASET}.{name}"
        job_config = bigquery.LoadJobConfig(
            schema=SCHEMAS[name], write_disposition="WRITE_TRUNCATE"
        )
        client.load_table_from_dataframe(df, table_id, job_config=job_config).result()
        table = client.get_table(table_id)
        print(f"{table_id}: {table.num_rows} rows, {table.num_bytes / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
