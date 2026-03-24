#!/usr/bin/env python3
"""
Unit tests for the Fallback Policy Resolver.

Run with: python3 -m pytest test_fallback_policy.py
Or simply: python3 test_fallback_policy.py
"""

from fallback_policy import (
    FallbackPolicyResolver,
    AgentContext,
    FailureReport,
    FailureType,
    FallbackAction,
    ToolInfo,
    ToolSafety,
)


def test_timeout_with_slow_tool_triggers_retry():
    """Timeout on a typically slow tool should retry with increased timeout."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="slow_api",
        typical_duration_ms=5000,
    )
    resolver.tools_registry["slow_api"] = tool

    agent = AgentContext(agent_id="test_agent")

    failure = FailureReport(
        failure_type=FailureType.TIMEOUT,
        tool_id="slow_api",
        duration_ms=3000,  # Aborted after 3s, but tool typically needs 5s
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.RETRY, f"Expected RETRY, got {decision.action}"
    assert decision.retry_params is not None, "retry_params should not be None"
    assert decision.retry_params.timeout_ms is not None, "timeout_ms should not be None"
    assert decision.retry_params.timeout_ms >= 10000, f"timeout_ms {decision.retry_params.timeout_ms} < 10000"
    assert "timeout" in decision.reason.lower()


def test_contract_mismatch_with_safe_sandbox_triggers_stub():
    """Contract mismatch on a safe tool with sandbox should use stub."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="read_only_db",
        safety=ToolSafety.SAFE,
        supports_sandbox=True,
        sandbox_response={"data": "stub"},
        alternate_tools=["alternative_db"],
    )
    resolver.tools_registry["read_only_db"] = tool

    agent = AgentContext(agent_id="test_agent")

    failure = FailureReport(
        failure_type=FailureType.CONTRACT_MISMATCH,
        tool_id="read_only_db",
        error_message="schema validation failed: unexpected field",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.USE_STUB
    assert decision.use_sandbox is True


def test_contract_mismatch_with_unsafe_no_alternates_triggers_escalate():
    """Contract mismatch on unsafe tool with no alternates should escalate."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="send_email",
        safety=ToolSafety.UNSAFE,
        supports_sandbox=False,
        side_effects=True,
        alternate_tools=[],  # No alternates
    )
    resolver.tools_registry["send_email"] = tool

    agent = AgentContext(
        agent_id="test_agent",
        escalation_targets=["supervisor"],
    )

    failure = FailureReport(
        failure_type=FailureType.CONTRACT_MISMATCH,
        tool_id="send_email",
        error_message="recipient field required",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.ESCALATE
    assert decision.escalation_target == "supervisor"


def test_rate_limited_retries_until_max_then_switches():
    """Rate limited should retry up to max, then switch to alternate."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="llm_api",
        max_retries=2,
        alternate_tools=["llm_api_backup"],
        backoff_ms=1000,
    )
    resolver.tools_registry["llm_api"] = tool

    agent = AgentContext(agent_id="test_agent")

    # First retry attempt (retry_count=1)
    failure = FailureReport(
        failure_type=FailureType.RATE_LIMITED,
        tool_id="llm_api",
        retry_count=1,
    )
    decision = resolver.resolve(agent, failure)
    assert decision.action == FallbackAction.RETRY

    # At max retries (retry_count=2)
    failure.retry_count = 2
    decision = resolver.resolve(agent, failure)
    assert decision.action == FallbackAction.SWITCH_TOOL
    assert decision.alternate_tool_id == "llm_api_backup"


def test_non_retryable_with_side_effects_aborts():
    """Non-retryable error on tool with side effects should abort."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="delete_database",
        side_effects=True,
    )
    resolver.tools_registry["delete_database"] = tool

    agent = AgentContext(agent_id="test_agent")

    failure = FailureReport(
        failure_type=FailureType.NON_RETRYABLE_ERROR,
        tool_id="delete_database",
        error_message="permission denied",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.ABORT
    assert "side effects" in decision.reason.lower()


def test_unavailable_with_alternates_switches():
    """Unavailable tool with alternates should switch."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="primary_service",
        alternate_tools=["fallback_service"],
    )
    resolver.tools_registry["primary_service"] = tool

    agent = AgentContext(agent_id="test_agent")

    failure = FailureReport(
        failure_type=FailureType.UNAVAILABLE,
        tool_id="primary_service",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.SWITCH_TOOL
    assert decision.alternate_tool_id == "fallback_service"


def test_cost_budget_exceeded_with_alternates_switches():
    """Cost budget exceeded should switch if alternates exist."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="expensive_llm",
        alternate_tools=["cheaper_llm"],
        cost_per_call=1.0,
    )
    resolver.tools_registry["expensive_llm"] = tool

    agent = AgentContext(
        agent_id="test_agent",
        cost_budget_remaining=0.0,
    )

    failure = FailureReport(
        failure_type=FailureType.COST_BUDGET_EXCEEDED,
        tool_id="expensive_llm",
        cost_incurred=100.0,
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.SWITCH_TOOL


def test_retry_backoff_increases_with_retry_count():
    """Backoff should increase with each retry."""
    resolver = FallbackPolicyResolver(default_backoff_ms=1000)

    tool = ToolInfo(tool_id="test_tool", backoff_ms=1000, max_retries=3)
    resolver.tools_registry["test_tool"] = tool

    agent = AgentContext(agent_id="test_agent")

    # First retry
    failure1 = FailureReport(
        failure_type=FailureType.RETRYABLE_ERROR,
        tool_id="test_tool",
        retry_count=0,
    )
    decision1 = resolver.resolve(agent, failure1)
    # Debug
    print(f"DEBUG retry_count=0: backoff={decision1.retry_params.backoff_ms if decision1.retry_params else 'None'}")
    assert decision1.retry_params is not None
    assert decision1.retry_params.backoff_ms == 1000, f"Expected 1000, got {decision1.retry_params.backoff_ms}"

    # Second retry
    failure2 = FailureReport(
        failure_type=FailureType.RETRYABLE_ERROR,
        tool_id="test_tool",
        retry_count=1,
    )
    decision2 = resolver.resolve(agent, failure2)
    assert decision2.retry_params is not None
    assert decision2.retry_params.backoff_ms == 2000, f"Expected 2000, got {decision2.retry_params.backoff_ms}"

    # Third retry (still before max)
    failure3 = FailureReport(
        failure_type=FailureType.RETRYABLE_ERROR,
        tool_id="test_tool",
        retry_count=2,
    )
    decision3 = resolver.resolve(agent, failure3)
    assert decision3.retry_params is not None
    assert decision3.retry_params.backoff_ms == 4000, f"Expected 4000, got {decision3.retry_params.backoff_ms}"


def test_critical_path_uses_faster_backoff():
    """Critical path should use different backoff multiplier."""
    resolver = FallbackPolicyResolver(
        default_backoff_ms=1000,
        critical_path_backoff_multiplier=1.5,  # Smaller than default 2.0 for somewhat-controlled growth
    )

    tool = ToolInfo(tool_id="critical_tool", backoff_ms=1000, max_retries=3)
    resolver.tools_registry["critical_tool"] = tool

    agent_critical = AgentContext(agent_id="critical_agent", is_critical_path=True)
    agent_normal = AgentContext(agent_id="normal_agent", is_critical_path=False)

    failure = FailureReport(
        failure_type=FailureType.RETRYABLE_ERROR,
        tool_id="critical_tool",
        retry_count=1,
    )

    decision_critical = resolver.resolve(agent_critical, failure)
    decision_normal = resolver.resolve(agent_normal, failure)

    # Critical path uses 1.5 multiplier, normal uses 2.0
    assert decision_critical.action == FallbackAction.RETRY
    assert decision_normal.action == FallbackAction.RETRY
    assert decision_critical.retry_params is not None
    assert decision_normal.retry_params is not None
    # Critical should have smaller backoff than normal (1.5 < 2.0)
    assert decision_critical.retry_params.backoff_ms < decision_normal.retry_params.backoff_ms


def test_unavailable_without_alternates_uses_sandbox_if_safe():
    """Unavailable tool without alternates but with sandbox should use stub."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="read_only_cache",
        safety=ToolSafety.SAFE,
        supports_sandbox=True,
        alternate_tools=[],
    )
    resolver.tools_registry["read_only_cache"] = tool

    agent = AgentContext(agent_id="test_agent")

    failure = FailureReport(
        failure_type=FailureType.UNAVAILABLE,
        tool_id="read_only_cache",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.USE_STUB
    assert decision.use_sandbox is True


def test_unavailable_without_alternates_or_sandbox_escalates():
    """Unavailable tool with no options should escalate."""
    resolver = FallbackPolicyResolver()

    tool = ToolInfo(
        tool_id="unique_tool",
        safety=ToolSafety.UNSAFE,
        supports_sandbox=False,
        alternate_tools=[],
    )
    resolver.tools_registry["unique_tool"] = tool

    agent = AgentContext(agent_id="test_agent", escalation_targets=["runbook_123"])

    failure = FailureReport(
        failure_type=FailureType.UNAVAILABLE,
        tool_id="unique_tool",
    )

    decision = resolver.resolve(agent, failure)

    assert decision.action == FallbackAction.ESCALATE
    assert decision.escalation_target == "runbook_123"


def run_all_tests():
    """Run all tests and report results."""
    tests = [
        test_timeout_with_slow_tool_triggers_retry,
        test_contract_mismatch_with_safe_sandbox_triggers_stub,
        test_contract_mismatch_with_unsafe_no_alternates_triggers_escalate,
        test_rate_limited_retries_until_max_then_switches,
        test_non_retryable_with_side_effects_aborts,
        test_unavailable_with_alternates_switches,
        test_cost_budget_exceeded_with_alternates_switches,
        test_retry_backoff_increases_with_retry_count,
        test_critical_path_uses_faster_backoff,
        test_unavailable_without_alternates_uses_sandbox_if_safe,
        test_unavailable_without_alternates_or_sandbox_escalates,
    ]

    passed = 0
    failed = 0

    for test in tests:
        try:
            test()
            print(f"PASS: {test.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"FAIL: {test.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"ERROR: {test.__name__}: {e}")
            failed += 1

    print(f"\n{'='*50}")
    print(f"Results: {passed} passed, {failed} failed")
    print(f"{'='*50}")

    if failed == 0:
        print("All tests passed!")
        return True
    else:
        print("Some tests failed.")
        return False


if __name__ == "__main__":
    import sys
    success = run_all_tests()
    sys.exit(0 if success else 1)
