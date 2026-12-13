id: PAT-001
title: Batch file ingestion (CSV over SFTP)
status: approved
last_reviewed: 2020-03-15

Source systems drop daily CSV extracts on an SFTP server. A scheduled job copies the files into the
bronze layer of the lakehouse, then notebooks parse and load them into silver tables.

When to use: source systems that cannot expose an API or event stream.
Known limits: daily latency at best, schema drift breaks loads, no replay, credentials stored per source.
