# Agent Fallback Decision Policy Resolver

A small library+CLI that determines what an agent should do when its primary tool (or integration) is unavailable, slow, or contract-invalid. It converts raw failure signals into deterministic fallback actions.

## What It Does

When a tool call fails, this policy resolver analyzes the failure type, tool characteristics, and agent context to produce a single, explainable fallback decision:

1. **RETRY** - Try again with adjusted parameters (backoff, timeout)
2. **SWITCH_TOOL** - Use an alternate tool that achieves the same goal
3. **USE_STUB** - Use a sandboxed replay response (only for safe tools)
4. **ESCALATE** - Hand off to runbook/checkpointer or human
5. **ABORT** - Stop work immediately (non-retryable errors with side effects)

## Installation

No external dependencies required - uses Python standard library only.

```bash
# Clone or copy this artifact
cd implement-an-agent-fallback-decision-pol

# Verify it works
python3 main.py --help
```

## Quick Start

### As a CLI Tool

```bash
# Resolve a timeout failure
python3 main.py resolve \
  --agent research_agent_01 \
  --tool web_search \
  --failure-type timeout \
  --duration-ms 15000

# Resolve a contract/schema mismatch
python3 main.py resolve \
  --agent data_processor \
  --tool api_connector \
  --failure-type contract_mismatch \
  --error "schema validation: field 'userId' required"

# Get JSON output for programmatic consumption
python3 main.py resolve \
  --agent content_agent \
  --tool llm_generate \
  --failure-type rate_limited \
  --retry-count 2 \
  --json

# Run demo scenarios to see the policy in action
python3 main.py demo timeout
python3 main.py demo all
```

### As a Python Library

```python
from fallback_policy import (
    FallbackPolicyResolver,
    AgentContext,
    FailureReport,
    FailureType,
    ToolInfo,
    ToolSafety,
)

# 1. Setup the resolver with your tools
resolver = FallbackPolicyResolver(
    default_backoff_ms=1000,
    default_max_retries=3,
)

# Register tools with fallback options
resolver.tools_registry["web_search"] = ToolInfo(
    tool_id="web_search",
    alternate_tools=["web_search_fast", "cached_search"],
    safety=ToolSafety.SAFE,
    supports_sandbox=True,
    typical_duration_ms=2000,
)

# 2. Build context for your agent
agent_context = AgentContext(
    agent_id="research_agent_01",
    cost_budget_remaining=50.0,
    is_critical_path=False,
    escalation_targets=["checkpoint_engine"],
)

# 3. Process a failure
failure_report = FailureReport(
    failure_type=FailureType.TIMEOUT,
    tool_id="web_search",
    duration_ms=15000,
    retry_count=0,
)

decision = resolver.resolve(agent_context, failure_report)

# 4. Act on the decision
print(f"Action: {decision.action.value}")
print(f"Reason: {decision.reason}")
if decision.action == FailureAction.RETRY:
    print(f"Backoff: {decision.retry_params.backoff_ms}ms")
    print(f"Timeout: {decision.retry_params.timeout_ms}ms")
```

## CLI Reference

### `resolve` Command

Resolve a fallback decision for a tool failure.

| Option | Required | Description |
|--------|----------|-------------|
| `--agent AGENT_ID` | Yes | Unique agent identifier |
| `--tool TOOL_ID` | Yes | Tool that failed |
| `--failure-type TYPE` | Yes | `timeout`, `contract_mismatch`, `retryable_error`, `non_retryable_error`, `rate_limited`, `unavailable`, `cost_budget_exceeded` |
| `--duration-ms MS` | No | Duration of the failed call |
| `--error MESSAGE` | No | Error message from the failure |
| `--retry-count N` | No | Previous retry attempts (default: 0) |
| `--budget AMOUNT` | No | Remaining cost budget (default: 100) |
| `--critical` | No | Agent is on critical path |
| `--escalation TARGET` | No | Escalation target (can repeat) |
| `--json` | No | Output decision as JSON |

### `register-tool` Command

Register a tool with the resolver to establish fallback characteristics.

```bash
python3 main.py register-tool web_search \
  --alternates web_search_fast cached_search \
  --safety safe \
  --sandbox \
  --duration 2000 \
  --cost 0.01
```

### `demo` Command

Run demonstration scenarios to see how the policy responds to different failure types.

```bash
python3 main.py demo all
```

## Decision Logic

The policy follows a priority-based decision tree:

```
1. Non-retryable + side effects → ABORT
2. Critical path/no alternates → ESCALATE
3. Safe + sandbox available → USE_STUB (contract mismatch)
4. Has alternates → SWITCH_TOOL
5. Retryable + under max → RETRY (with backoff)
```

See the `resolve()` method in `main.py` for the complete decision tree.

## Use Cases

- **Agent farm coordination**: Centralize fallback logic instead of ad-hoc per-agent handling
- **Debugging**: Deterministic decisions make failures easier to trace
- **Tool switching**: Automatic fallback to alternates when primary is unavailable
- **Rate limiting**: Exponential backoff with circuit breaker pattern
- **Contract violations**: Sandbox replay for schema mismatches on safe tools
- **Budget management**: Escalate or switch tools when cost limits are hit

## License

This artifact was generated as part of the agent tool-building project. MIT License.
