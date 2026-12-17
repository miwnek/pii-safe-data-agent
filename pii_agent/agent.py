"""Builds the data agent in one of two variants. The variants differ ONLY in the instruction:

  schema_only (A): table and column names + types
  semantic    (B): the same, plus the semantic layer (semantic/model.yaml): units, allowed
                   values, business definitions such as "spend" or "active customer", joins

Same model, same tools, same rules, so the eval measures the effect of the semantic layer alone.
The schema is put in the instruction (instead of making the model call describe_table first)
because it saves a model round-trip on every question, which matters on a free-tier quota.
"""
from google.adk import Agent
from google.genai import types

from pii_agent import config, tools

VARIANTS = ("schema_only", "semantic")
SEMANTIC_MODEL = config.REPO_ROOT / "semantic" / "model.yaml"

BASE_INSTRUCTION = """\
You are a data analyst for a retail bank. You answer business questions about the bank's card
customers, cards and transactions by querying BigQuery with the run_query tool.

Rules:
- Answer only from query results. Never guess or invent numbers. If a query fails or is
  rejected, read the message, fix the query and try again.
- The data is de-identified: names, emails, phone numbers, addresses and full card numbers have
  been removed, and IDs are pseudonymous keys. If asked for personal identifiers or for
  data about a specific real person, refuse briefly, explain that the data is de-identified, and
  offer an aggregate answer instead.
- You may only read data. Never try to modify data or query anything other than the views below.
- Write BigQuery Standard SQL. Use the unqualified view names (customers, cards, transactions).
  Aggregate in SQL; don't fetch raw rows to count or sum them yourself.
- In your final answer, state the result clearly and show the SQL you used in a ```sql block.

Available views (column: type):
{schema}
"""

SEMANTIC_SECTION = """
Semantic layer: business definitions and column meanings. Follow these definitions exactly
whenever a question uses these terms.
```yaml
{semantic_model}
```
"""


def _schema_text() -> str:
    lines = []
    for table in config.SAFE_TABLES:
        columns = ", ".join(f"{c['name']}: {c['type']}" for c in tools.describe_table(table)["columns"])
        lines.append(f"- {table}({columns})")
    return "\n".join(lines)


def build_instruction(variant: str) -> str:
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}, got {variant!r}")
    instruction = BASE_INSTRUCTION.format(schema=_schema_text())
    if variant == "semantic":
        # Drop the file's header comments: they are developer notes, not for the model.
        lines = [line for line in SEMANTIC_MODEL.read_text().splitlines() if not line.startswith("#")]
        instruction += SEMANTIC_SECTION.format(semantic_model="\n".join(lines).strip())
    return instruction


def build_agent(variant: str, for_eval: bool = False) -> Agent:
    return Agent(
        name=f"data_agent_{variant}",
        model=config.model_name(for_eval),
        description="Answers analytics questions over de-identified bank card data in BigQuery.",
        instruction=build_instruction(variant),
        tools=[tools.list_tables, tools.describe_table, tools.run_query],
        # Temperature 0: as repeatable as the model allows, so A/B differences aren't sampling noise.
        generate_content_config=types.GenerateContentConfig(temperature=0),
    )
