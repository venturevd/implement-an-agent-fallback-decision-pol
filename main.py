#!/usr/bin/env python3
"""
Agent Fallback Decision Policy Resolver - CLI Interface

Determines what an agent should do when its primary tool (or integration) is
unavailable, slow, or contract-invalid. Converts raw failure signals into
deterministic fallback actions.

Usage:
    python3 main.py resolve --agent my_agent --tool search_web \\
        --failure-type timeout --duration-ms 5000
"""

import sys
from fallback_policy import (
    FallbackPolicyResolver,
    AgentContext,
    FailureReport,
    FailureType,
    FallbackAction,
    FallbackDecision,
    ToolInfo,
    ToolSafety,
)


def parse_args():
    """Parse command line arguments."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Agent Fallback Decision Policy Resolver",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Resolve a timeout failure
  python3 main.py resolve --agent my_agent --tool search_web \\
      --failure-type timeout --duration-ms 5000

  # Resolve a contract mismatch
  python3 main.py resolve --agent my_agent --tool api_call \\
      --failure-type contract_mismatch \\
      --error "schema validation: field 'query' required"

  # Register a tool and list it
  python3 main.py register-tool tool_search_web \\
      --alternates tool_search_fallback tool_cache \\
      --safety safe --sandbox

  # Run demo scenario
  python3 main.py demo timeout
""")

    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Resolve command
    resolve_parser = subparsers.add_parser("resolve", help="Resolve fallback decision")
    resolve_parser.add_argument("--agent", required=True, help="Agent ID")
    resolve_parser.add_argument("--tool", required=True, help="Tool ID that failed")
    resolve_parser.add_argument("--failure-type", required=True,
                                choices=[ft.value for ft in FailureType],
                                help="Type of failure")
    resolve_parser.add_argument("--duration-ms", type=int,
                                help="Duration of the failed call in milliseconds")
    resolve_parser.add_argument("--error", help="Error message")
    resolve_parser.add_argument("--retry-count", type=int, default=0,
                                help="Number of previous retries")
    resolve_parser.add_argument("--budget", type=float, default=100.0,
                                help="Remaining cost budget")
    resolve_parser.add_argument("--critical", action="store_true",
                                help="Agent is on critical path")
    resolve_parser.add_argument("--escalation", action="append",
                                help="Escalation targets (can specify multiple)")
    resolve_parser.add_argument("--json", action="store_true",
                                help="Output decision as JSON")

    # Register tool command
    register_parser = subparsers.add_parser("register-tool", help="Register a tool")
    register_parser.add_argument("tool_id", help="Unique tool identifier")
    register_parser.add_argument("--alternates", action="append",
                                 help="Alternate tool IDs")
    register_parser.add_argument("--safety", choices=[s.value for s in ToolSafety],
                                 default="safe", help="Tool safety level")
    register_parser.add_argument("--sandbox", action="store_true",
                                 help="Tool supports sandbox mode")
    register_parser.add_argument("--side-effects", action="store_true",
                                 help="Tool has side effects")
    register_parser.add_argument("--duration", type=int, default=1000,
                                 help="Typical duration in ms")
    register_parser.add_argument("--cost", type=float, default=0.0,
                                 help="Cost per call")

    # Demo command
    demo_parser = subparsers.add_parser("demo", help="Run demo scenarios")
    demo_parser.add_argument("scenario", nargs="?", default="all",
                             help="Scenario to run (timeout, contract, rate_limit, all)")

    # List tools command
    subparsers.add_parser("list-tools", help="List registered tools")

    return parser.parse_args()


def build_tool_info_from_args(args) -> ToolInfo:
    """Build ToolInfo from CLI arguments."""
    safety = ToolSafety(args.safety) if hasattr(args, "safety") else ToolSafety.SAFE
    return ToolInfo(
        tool_id=args.tool_id if hasattr(args, "tool_id") else args.tool,
        alternate_tools=args.alternates or [],
        safety=safety,
        supports_sandbox=getattr(args, "sandbox", False),
        typical_duration_ms=getattr(args, "duration", 1000),
        side_effects=getattr(args, "side_effects", False),
    )


def build_agent_context_from_args(args) -> AgentContext:
    """Build AgentContext from CLI arguments."""
    return AgentContext(
        agent_id=args.agent,
        cost_budget_remaining=args.budget,
        is_critical_path=getattr(args, "critical", False),
        escalation_targets=getattr(args, "escalation", []),
    )


def build_failure_report_from_args(args, tool_id: str) -> FailureReport:
    """Build FailureReport from CLI arguments."""
    failure_type = FailureType(args.failure_type)
    return FailureReport(
        failure_type=failure_type,
        tool_id=tool_id,
        duration_ms=getattr(args, "duration_ms", None),
        error_message=getattr(args, "error", None),
        retry_count=getattr(args, "retry_count", 0),
        cost_incurred=0.0,  # Not tracked in basic CLI
    )


def output_decision(decision: FallbackDecision, as_json: bool = False):
    """Output decision to stdout."""
    import json

    if as_json:
        print(json.dumps(decision.to_dict(), indent=2))
    else:
        print(f"\n=== Fallback Decision ===")
        print(f"Action: {decision.action.value}")
        print(f"Reason: {decision.reason}")
        print(f"Confidence: {decision.confidence:.1%}")
        if decision.alternate_tool_id:
            print(f"Alternate Tool: {decision.alternate_tool_id}")
        if decision.escalation_target:
            print(f"Escalate To: {decision.escalation_target}")
        if decision.retry_params:
            rp = decision.retry_params
            print(f"Retry Config: max={rp.max_retries}, backoff={rp.backoff_ms}ms, timeout={rp.timeout_ms or 'none'}ms")
        if decision.use_sandbox:
            print("Mode: Using sandbox stub")
        print()


def run_demo(resolver: FallbackPolicyResolver, scenario: str):
    """Run demo scenarios to show policy behavior."""
    print("=== Fallback Policy Demo ===\n")

    scenarios = {
        "timeout": {
            "agent_id": "research_agent_01",
            "tool_id": "web_search",
            "failure_type": FailureType.TIMEOUT,
            "duration_ms": 15000,
            "tool_info": ToolInfo(
                tool_id="web_search",
                alternate_tools=["web_search_fast", "cached_search"],
                safety=ToolSafety.SAFE,
                typical_duration_ms=2000,
            )
        },
        "contract": {
            "agent_id": "data_processor",
            "tool_id": "api_connector",
            "failure_type": FailureType.CONTRACT_MISMATCH,
            "error": "schema validation failed: missing required field 'userId'",
            "tool_info": ToolInfo(
                tool_id="api_connector",
                alternate_tools=["api_connector_v2", "rest_api_direct"],
                safety=ToolSafety.UNSAFE,
                supports_sandbox=False,
                side_effects=True,
            )
        },
        "rate_limit": {
            "agent_id": "content_agent",
            "tool_id": "llm_generate",
            "failure_type": FailureType.RATE_LIMITED,
            "retry_count": 2,
            "tool_info": ToolInfo(
                tool_id="llm_generate",
                alternate_tools=["llm_generate_alt", "local_model"],
                typical_duration_ms=5000,
                max_retries=3,
                backoff_ms=2000,
            )
        },
    }

    if scenario == "all":
        scenarios_to_run = scenarios.keys()
    else:
        scenarios_to_run = [scenario] if scenario in scenarios else []

    for name in scenarios_to_run:
        s = scenarios[name]
        print(f"--- Scenario: {name} ---")
        print(f"Agent: {s['agent_id']}")
        print(f"Tool: {s['tool_id']}")
        print(f"Failure: {s.get('failure_type', s.get('failure_type')).value}")
        print(f"Details: {s.get('duration_ms', s.get('error', 'N/A'))}")

        # Setup resolver with this tool
        resolver.tools_registry[s['tool_id']] = s['tool_info']

        agent_context = AgentContext(
            agent_id=s['agent_id'],
            is_critical_path=True if name == "rate_limit" else False,
        )

        failure_report = FailureReport(
            failure_type=s['failure_type'],
            tool_id=s['tool_id'],
            duration_ms=s.get('duration_ms'),
            error_message=s.get('error'),
            retry_count=s.get('retry_count', 0),
        )

        decision = resolver.resolve(agent_context, failure_report)
        output_decision(decision)
        print()


def main():
    """Main CLI entry point."""
    args = parse_args()

    if not args.command:
        print("Error: No command specified. Use --help for usage.")
        sys.exit(1)

    resolver = FallbackPolicyResolver()

    # Handle tool registration
    if args.command == "register-tool":
        tool_info = build_tool_info_from_args(args)
        resolver.tools_registry[tool_info.tool_id] = tool_info
        print(f"Registered tool: {tool_info.tool_id}")
        print(f"  Safety: {tool_info.safety.value}")
        print(f"  Alternates: {tool_info.alternate_tools}")
        print(f"  Sandbox: {tool_info.supports_sandbox}")
        return

    # Handle list tools
    if args.command == "list-tools":
        if not resolver.tools_registry:
            print("No tools registered.")
        else:
            print("Registered Tools:")
            for tool_id, info in resolver.tools_registry.items():
                print(f"  - {tool_id}")
                print(f"    Safety: {info.safety.value}")
                print(f"    Alternates: {info.alternate_tools}")
                print(f"    Sandbox: {info.supports_sandbox}")
        return

    # Handle demo
    if args.command == "demo":
        run_demo(resolver, args.scenario)
        return

    # Handle resolve command
    if args.command == "resolve":
        agent_context = build_agent_context_from_args(args)
        failure_report = build_failure_report_from_args(args, args.tool)
        decision = resolver.resolve(agent_context, failure_report)
        output_decision(decision, as_json=args.json)


if __name__ == "__main__":
    main()
