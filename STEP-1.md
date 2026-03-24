# Step 1: Core: Implement an Agent Fallback Decision Pol

**File to create:** `main.py`
**Estimated size:** ~120 lines

## Instructions

Write a Python script that: Build a small library+CLI that determines what an agent should do when its primary tool (or integration) is unavailable, slow, or contract-invalid. It converts raw failure signals (timeout, schema/contract mismatch, retryable vs non-retryable errors, cost budget remaining) into a deterministic fallback action: (a) retry with adjusted parameters, (b) switch to an alternate tool, (c) use a stubbed/sandboxed replay response (when safe), or (d) escalate to a runbook/checkpointer.

Why this is needed

## Verification

Run: `python3 main.py --help`
