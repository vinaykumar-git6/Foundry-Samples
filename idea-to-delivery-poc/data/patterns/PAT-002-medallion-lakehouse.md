id: PAT-002
title: Medallion lakehouse on Databricks
status: approved
last_reviewed: 2025-06-01

All analytical data flows bronze (raw) -> silver (cleaned, conformed) -> gold (business-level aggregates).
Tables are Delta tables governed by Unity Catalog. Pipelines are Lakeflow Declarative Pipelines (DLT)
or Databricks Jobs, deployed with Databricks Asset Bundles from GitHub.

Rules: only gold tables and certified metric views may be used by reports; every new table gets an
owner, a description and tags in Unity Catalog; PII columns must have column masks.
