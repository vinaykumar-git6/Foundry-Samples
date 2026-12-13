id: PAT-003
title: Power BI reporting over Databricks SQL
status: approved
last_reviewed: 2025-02-10

Power BI semantic models connect to a Databricks SQL warehouse and read gold tables or Unity Catalog
metric views only. Use DirectQuery for large or frequently refreshed facts and Import for small
dimensions. Identity passes through with SSO so Unity Catalog row filters and column masks apply.

Reports are published to a governed workspace; datasets are endorsed as certified when built on
certified metric views.
