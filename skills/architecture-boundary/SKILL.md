---
name: architecture-boundary
description: Trace a subsystem boundary from request handler to storage. Check dependency direction, module ownership and forbidden imports during architecture reviews.
---

# Architecture review

## Workflow

Trace an actual call from entry point to persistence. Sketch the imports and mark who owns validation, transactions and side effects. Write a three-sentence decision with alternatives and rollback.

## Acceptance and evidence

Run a dependency or import check that fails when the domain imports the delivery layer. Record one accepted and one rejected synthetic graph. A diagram without a check is only a design note.

## Boundary

These instructions do not grant permission to execute commands, access accounts or change production. Review the project scope and use only data authorized for the task.
