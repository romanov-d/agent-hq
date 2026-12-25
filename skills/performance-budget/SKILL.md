---
name: performance-budget
description: Measure an operation against a declared workload, latency budget and negative control before proposing an optimization.
---

# Performance review

## Workflow

Choose one user-visible operation, workload size, machine and metric. Set a budget before timing. Separate warm-up, warm and cold results. Compare identical inputs and revisions.

## Acceptance and evidence

Measure at least 20 samples after warm-up. Publish the sample count, median, p95 and environment; deliberately feed one over-budget sample distribution to verify the check rejects regressions. Never extrapolate fixture timings to production.

## Boundary

These instructions do not grant permission to execute commands, access accounts or change production. Review the project scope and use only data authorized for the task.
