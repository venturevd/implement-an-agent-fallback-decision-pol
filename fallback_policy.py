#!/usr/bin/env python3
"""
Agent Fallback Decision Policy Resolver

Determines what an agent should do when its primary tool is unavailable,
slow, or contract-invalid. Converts failure signals into deterministic
fallback actions: retry, switch tools, use stub, or escalate.
"""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any


# ============================================================================
# Types and Enums
# ============================================================================

class FailureType(Enum):
    """Types of tool failures that trigger fallback decisions."""
    TIMEOUT = "timeout"
    CONTRACT_MISMATCH = "contract_mismatch"
    RETRYABLE_ERROR = "retryable_error"
    NON_RETRYABLE_ERROR = "non_retryable_error"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    COST_BUDGET_EXCEEDED = "cost_budget_exceeded"


class FallbackAction(Enum):
    """Deterministic fallback actions the policy can return."""
    RETRY = "retry"
    SWITCH_TOOL = "switch_tool"
    USE_STUB = "use_stub"
    ESCALATE = "escalate"
    ABORT = "abort"


class ToolSafety(Enum):
    """Safety classification for stub/sandbox usage."""
    SAFE = "safe"      # Read-only, no side effects
    UNSAFE = "unsafe"  # Has side effects, avoid stubbing
    CONDITIONAL = "conditional"  # Safe under specific conditions


@dataclass
class ToolInfo:
    """Metadata about a tool for fallback decision-making."""
    tool_id: str
    alternate_tools: list[str] = field(default_factory=list)
    safety: ToolSafety = ToolSafety.SAFE
    supports_sandbox: bool = False
    sandbox_response: dict[str, Any] | None = None
    typical_duration_ms: int = 1000
    cost_per_call: float = 0.0
    side_effects: bool = False
    retry_count: int = 0
    max_retries: int = 3
    backoff_ms: int = 1000


@dataclass
class AgentContext:
    """Context about the agent making the decision."""
    agent_id: str
    cost_budget_remaining: float = 100.0
    is_critical_path: bool = False
    escalation_targets: list[str] = field(default_factory=list)
    runbook_id: str | None = None
    checkpointer_id: str | None = None


@dataclass
class FailureReport:
    """Report of a tool failure that requires a fallback decision."""
    failure_type: FailureType
    tool_id: str
    duration_ms: int | None = None
    error_message: str | None = None
    schema_violations: list[str] | None = None
    retry_count: int = 0
    tokens_used: int = 0
    cost_incurred: float = 0.0
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class RetryParams:
    """Parameters for a retry action."""
    max_retries: int
    backoff_ms: int
    backoff_multiplier: float = 2.0
    jitter_ms: int = 100
    timeout_ms: int | None = None


@dataclass
class FallbackDecision:
    """The output of the policy resolver."""
    action: FallbackAction
    reason: str
    confidence: float = 1.0
    tool_id: str | None = None
    alternate_tool_id: str | None = None
    retry_params: RetryParams | None = None
    escalation_target: str | None = None
    use_sandbox: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert decision to JSON-serializable dict."""
        d = asdict(self)
        d["action"] = self.action.value
        if self.retry_params:
            d["retry_params"] = asdict(self.retry_params)
        return d


# ============================================================================
# Policy Resolver
# ============================================================================

class FallbackPolicyResolver:
    """
    Deterministic policy engine for agent fallback decisions.

    The resolver applies a priority-based decision tree to failure reports
    and returns a single, explainable fallback action.
    """

    def __init__(
        self,
        tools_registry: dict[str, ToolInfo] | None = None,
        default_backoff_ms: int = 1000,
        default_max_retries: int = 3,
        critical_path_backoff_multiplier: float = 1.5,
    ):
        self.tools_registry = tools_registry or {}
        self.default_backoff_ms = default_backoff_ms
        self.default_max_retries = default_max_retries
        self.critical_path_backoff_multiplier = critical_path_backoff_multiplier

    def get_tool_info(self, tool_id: str) -> ToolInfo:
        """Get tool metadata from registry or return default."""
        return self.tools_registry.get(tool_id, ToolInfo(tool_id=tool_id))

    def resolve(
        self,
        agent_context: AgentContext,
        failure_report: FailureReport,
    ) -> FallbackDecision:
        """
        Determine the fallback action for a tool failure.

        Decision priority (in order):
        1. ABORT if non-retryable error with side effects
        2. ESCALATE if critical path or no alternates available
        3. USE_STUB if tool is safe and sandbox available
        4. SWITCH_TOOL if alternates exist
        5. RETRY if retryable and under max retries

        Args:
            agent_context: Agent metadata and budget constraints
            failure_report: The failure that triggered this decision

        Returns:
            Deterministic fallback decision with parameters and explanation
        """
        tool_info = self.get_tool_info(failure_report.tool_id)

        # Decision 1: Non-retryable errors with side effects should abort
        if failure_report.failure_type == FailureType.NON_RETRYABLE_ERROR:
            if tool_info.side_effects:
                return FallbackDecision(
                    action=FallbackAction.ABORT,
                    reason=f"Non-retryable error with side effects: {failure_report.error_message or 'unknown'}",
                    confidence=0.95,
                )
            # Non-retryable but no side effects - can escalate
            return self._decide_escalate(
                agent_context, failure_report, tool_info,
                reason="Non-retryable error requires human intervention"
            )

        # Decision 2: Exceeded cost budget
        if failure_report.failure_type == FailureType.COST_BUDGET_EXCEEDED:
            if tool_info.alternate_tools:
                return self._decide_switch_tool(
                    agent_context, failure_report, tool_info,
                    reason="Cost budget exceeded, switching to alternate tool"
                )
            return self._decide_abort(
                failure_report, reason="Cost budget exceeded with no alternates"
            )

        # Decision 3: Contract mismatch - priority depends on safety
        if failure_report.failure_type == FailureType.CONTRACT_MISMATCH:
            if tool_info.supports_sandbox and tool_info.safety in (ToolSafety.SAFE, ToolSafety.CONDITIONAL):
                return self._decide_use_stub(
                    agent_context, failure_report, tool_info,
                    reason="Contract mismatch, using sandbox replay"
                )
            # For unsafe tools, escalate or switch if alternates exist
            if tool_info.alternate_tools:
                return self._decide_switch_tool(
                    agent_context, failure_report, tool_info,
                    reason="Contract mismatch, switching to alternate tool"
                )
            return self._decide_escalate(
                agent_context, failure_report, tool_info,
                reason="Contract mismatch with no safe alternates"
            )

        # Decision 4: Timeout - retry with backoff if slow tool, else escalate
        if failure_report.failure_type == FailureType.TIMEOUT:
            if tool_info.typical_duration_ms > (failure_report.duration_ms or 0):
                # Tool typically takes longer than this attempt - retry
                return self._decide_retry(
                    agent_context, failure_report, tool_info,
                    reason="Timeout on slow tool, retrying with increased timeout"
                )
            # Tool should have finished faster - may be systemic issue
            if failure_report.retry_count >= tool_info.max_retries - 1:
                return self._decide_switch_tool(
                    agent_context, failure_report, tool_info,
                    reason="Multiple timeouts, switching to alternate"
                )
            return self._decide_retry(
                agent_context, failure_report, tool_info,
                reason="Timeout, retrying with backoff"
            )

        # Decision 5: Rate limited - always retry with backoff
        if failure_report.failure_type == FailureType.RATE_LIMITED:
            if failure_report.retry_count >= tool_info.max_retries:
                return self._decide_switch_tool(
                    agent_context, failure_report, tool_info,
                    reason="Rate limit persists, switching to alternate"
                )
            return self._decide_retry(
                agent_context, failure_report, tool_info,
                reason="Rate limited, retrying with exponential backoff"
            )

        # Decision 6: UNAVAILABLE - check for alternates first
        if failure_report.failure_type == FailureType.UNAVAILABLE:
            if tool_info.alternate_tools:
                return self._decide_switch_tool(
                    agent_context, failure_report, tool_info,
                    reason="Primary tool unavailable, switching to alternate"
                )
            if tool_info.supports_sandbox and tool_info.safety == ToolSafety.SAFE:
                return self._decide_use_stub(
                    agent_context, failure_report, tool_info,
                    reason="Tool unavailable, using sandbox replay"
                )
            return self._decide_escalate(
                agent_context, failure_report, tool_info,
                reason="Tool unavailable with no alternatives"
            )

        # Decision 7: Retryable error - check retry count
        if failure_report.failure_type == FailureType.RETRYABLE_ERROR:
            if failure_report.retry_count >= tool_info.max_retries:
                if tool_info.alternate_tools:
                    return self._decide_switch_tool(
                        agent_context, failure_report, tool_info,
                        reason="Max retries exceeded, switching to alternate"
                    )
                return FallbackDecision(
                    action=FallbackAction.ABORT,
                    reason=f"Max retries ({tool_info.max_retries}) exceeded with no alternates",
                    confidence=0.9,
                )
            return self._decide_retry(
                agent_context, failure_report, tool_info,
                reason="Retryable error, attempting retry"
            )

        # Default: escalate for unknown failure types
        return self._decide_escalate(
            agent_context, failure_report, tool_info,
            reason="Unknown failure type, escalated for review"
        )

    def _decide_retry(
        self,
        agent_context: AgentContext,
        failure_report: FailureReport,
        tool_info: ToolInfo,
        reason: str,
    ) -> FallbackDecision:
        """Generate a retry decision with appropriate parameters."""
        # Determine base multiplier: always exponential (>=2), critical path may differ
        base_multiplier = self.critical_path_backoff_multiplier if agent_context.is_critical_path else 2.0
        backoff = int(tool_info.backoff_ms * (base_multiplier ** failure_report.retry_count))

        # Calculate timeout - increase for retries on timeouts
        timeout = None
        if failure_report.failure_type == FailureType.TIMEOUT:
            timeout = max(
                (failure_report.duration_ms or tool_info.typical_duration_ms) * 2,
                tool_info.typical_duration_ms * 3
            )

        return FallbackDecision(
            action=FallbackAction.RETRY,
            reason=reason,
            confidence=0.85,
            tool_id=failure_report.tool_id,
            retry_params=RetryParams(
                max_retries=tool_info.max_retries,
                backoff_ms=backoff,
                timeout_ms=timeout,
            ),
            metadata={
                "previous_retries": failure_report.retry_count,
                "failure_type": failure_report.failure_type.value,
            }
        )

    def _decide_switch_tool(
        self,
        agent_context: AgentContext,
        failure_report: FailureReport,
        tool_info: ToolInfo,
        reason: str,
    ) -> FallbackDecision:
        """Generate a switch tool decision."""
        if not tool_info.alternate_tools:
            return FallbackDecision(
                action=FallbackAction.ABORT,
                reason=reason + " (no alternates available)",
                confidence=1.0,
            )

        # Select first alternate (could be enhanced with scoring)
        alternate = tool_info.alternate_tools[0]

        return FallbackDecision(
            action=FallbackAction.SWITCH_TOOL,
            reason=reason,
            confidence=0.8,
            tool_id=failure_report.tool_id,
            alternate_tool_id=alternate,
            metadata={
                "available_alternates": tool_info.alternate_tools,
                "selected_alternate": alternate,
            }
        )

    def _decide_use_stub(
        self,
        agent_context: AgentContext,
        failure_report: FailureReport,
        tool_info: ToolInfo,
        reason: str,
    ) -> FallbackDecision:
        """Generate a use stub/sandbox decision."""
        if not tool_info.supports_sandbox:
            return self._decide_escalate(
                agent_context, failure_report, tool_info,
                reason="Sandbox requested but not supported"
            )

        return FallbackDecision(
            action=FallbackAction.USE_STUB,
            reason=reason,
            confidence=0.7 if tool_info.sandbox_response else 0.5,
            tool_id=failure_report.tool_id,
            use_sandbox=True,
            metadata={
                "sandbox_response_available": tool_info.sandbox_response is not None,
                "safety": tool_info.safety.value,
            }
        )

    def _decide_escalate(
        self,
        agent_context: AgentContext,
        failure_report: FailureReport,
        tool_info: ToolInfo,
        reason: str,
    ) -> FallbackDecision:
        """Generate an escalate decision."""
        target = agent_context.escalation_targets[0] if agent_context.escalation_targets else None
        if not target:
            target = agent_context.runbook_id or agent_context.checkpointer_id or "human_operator"

        return FallbackDecision(
            action=FallbackAction.ESCALATE,
            reason=reason,
            confidence=0.6,
            tool_id=failure_report.tool_id,
            escalation_target=target,
            metadata={
                "is_critical_path": agent_context.is_critical_path,
                "failure_type": failure_report.failure_type.value,
            }
        )

    def _decide_abort(
        self,
        failure_report: FailureReport,
        reason: str,
    ) -> FallbackDecision:
        """Generate an abort decision."""
        return FallbackDecision(
            action=FallbackAction.ABORT,
            reason=reason,
            confidence=0.95,
            tool_id=failure_report.tool_id,
            metadata={
                "failure_type": failure_report.failure_type.value,
                "error": failure_report.error_message,
            }
        )


__all__ = [
    "FallbackPolicyResolver",
    "AgentContext",
    "FailureReport",
    "FailureType",
    "FallbackAction",
    "ToolInfo",
    "ToolSafety",
    "RetryParams",
    "FallbackDecision",
]
