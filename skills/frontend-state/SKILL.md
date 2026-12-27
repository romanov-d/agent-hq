---
name: frontend-state
description: Review interactive UI state transitions, failed retries, keyboard focus and stale responses when requests finish out of order.
---

# Frontend review

## Workflow

Pick a screen with one async action. Write down idle, pending, success, empty and error states. Identify what the browser must preserve when an older response arrives late.

## Acceptance and evidence

Using a disposable fixture, make request B finish before A. Confirm B remains visible and the focused control is still reachable by keyboard. Save the input order, observed result and a screenshot; do not capture real profiles.

## Boundary

These instructions do not grant permission to execute commands, access accounts or change production. Review the project scope and use only data authorized for the task.
