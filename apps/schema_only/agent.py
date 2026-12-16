"""ADK app for `adk web apps` / `adk run apps/schema_only`: variant A, schema only."""
from pii_agent.agent import build_agent

root_agent = build_agent("schema_only")
