---
name: backend-contract
description: Test an API write contract against a disposable database. Check retries, duplicate writes, rejected input and persisted effects.
---

# Backend review

## Workflow

Pin the route, input schema, authentication boundary and unique operation key. Record expected status and persisted fields for one successful request and one invalid request.

## Acceptance and evidence

Use an isolated database. Submit the same synthetic operation twice, verify exactly one row and a stable result, then submit an invalid value and verify no mutation. Attach the command, statuses and row counts; do not include credentials.

## Boundary

These instructions do not grant permission to execute commands, access accounts or change production. Review the project scope and use only data authorized for the task.
