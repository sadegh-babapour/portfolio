"""Drop the retired SEC research tables (portfolio.research_*).

The SEC research feature was removed from the site in #14 (D14); its 20 tables stayed until
the owner had a private backup. Owner approval 2026-12-23. The order is the reverse of the
four migrations that created them (09, 08, 07, 06), so no table is dropped before one that
points at it. IF EXISTS keeps this safe on a database that never had them.

downgrade() rebuilds the empty tables by re-running those four migrations. The rows come
back only from the backup (pg_dump, kept outside the repo).

Revision ID: 20261223_11
Revises: 20261023_10
Create Date: 2026-12-23
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op


revision: str = "20261223_11"
down_revision: Union[str, Sequence[str], None] = "20261023_10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Newest first: the drop order of each creating migration's own downgrade().
RESEARCH_TABLES = (
    # 20260906_09
    "research_automation_attempts", "research_automation_runs",
    # 20260906_08
    "research_open_questions", "research_claim_documents", "research_claims",
    "research_document_entity_roles", "research_entities", "research_text_evidence",
    "research_documents",
    # 20260906_07
    "research_derived_measure_inputs", "research_derived_measures",
    # 20260905_06
    "research_rejects", "research_fact_metric_mappings", "research_transformation_versions",
    "research_canonical_mappings", "research_fact_observations", "research_filings",
    "research_securities", "research_ingestion_runs", "research_filers",
)

CREATING_MIGRATIONS = (
    "20260905_06_financial_research.py",
    "20260906_07_financial_measures.py",
    "20260906_08_financial_documents.py",
    "20260906_09_research_automation.py",
)


def upgrade() -> None:
    for table in RESEARCH_TABLES:
        op.execute(f"DROP TABLE IF EXISTS portfolio.{table}")


def downgrade() -> None:
    here = Path(__file__).resolve().parent
    for name in CREATING_MIGRATIONS:
        spec = importlib.util.spec_from_file_location(f"_sec_{name[:11]}", here / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.upgrade()
