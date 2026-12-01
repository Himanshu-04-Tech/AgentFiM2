"""
Action Executor Registry and Dry-Run Executor (Day 10).

Executors NEVER receive the DB session or any JWT/auth tokens.
Default ACTION_EXECUTION_MODE='dry_run' records what WOULD happen without
sending emails or performing external side effects.
Day 11 registers live adapters (e.g. email reminder adapter) via register_executor().
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol
import uuid

from fastapi import HTTPException, status

from backend.core.config import settings
from backend.schemas.action_proposal import ExecutionResultRead


@dataclass(frozen=True)
class ExecutionContext:
    business_id: uuid.UUID
    user_id: uuid.UUID
    role: str
    request_id: Optional[str] = None


@dataclass(frozen=True)
class ProposalExecutionSnapshot:
    id: uuid.UUID
    action_type: str
    title: str
    payload: Dict[str, Any]
    related_entity_type: Optional[str]
    related_entity_id: Optional[uuid.UUID]


class ActionExecutor(Protocol):
    def execute(
        self,
        ctx: ExecutionContext,
        proposal: ProposalExecutionSnapshot,
    ) -> ExecutionResultRead:
        ...


class DryRunExecutor:
    """Default safe executor: logs intent without email body/recipient PII or external calls."""

    def execute(
        self,
        ctx: ExecutionContext,
        proposal: ProposalExecutionSnapshot,
    ) -> ExecutionResultRead:
        entity_desc = (
            f"{proposal.related_entity_type or 'entity'}:{proposal.related_entity_id}"
            if proposal.related_entity_id
            else "business_scope"
        )
        would_do = f"dry_run:{proposal.action_type} on {entity_desc}"
        return ExecutionResultRead(
            mode="dry_run",
            would_do=would_do,
            executed=False,
            details={
                "action_type": proposal.action_type,
                "related_entity_type": proposal.related_entity_type,
                "related_entity_id": str(proposal.related_entity_id) if proposal.related_entity_id else None,
            },
        )


_DRY_RUN_EXECUTOR = DryRunExecutor()
_LIVE_EXECUTOR_REGISTRY: Dict[str, ActionExecutor] = {}


def register_executor(action_type: str, executor: ActionExecutor) -> None:
    """Register a live executor for an action_type (used by Day 11 adapters)."""
    _LIVE_EXECUTOR_REGISTRY[action_type] = executor


def unregister_executor(action_type: str) -> None:
    """Remove a registered live executor (useful in tests)."""
    _LIVE_EXECUTOR_REGISTRY.pop(action_type, None)


def execute_proposal_action(
    ctx: ExecutionContext,
    proposal: ProposalExecutionSnapshot,
) -> ExecutionResultRead:
    """
    Dispatch execution according to ACTION_EXECUTION_MODE.
    - 'dry_run' (default): always runs DryRunExecutor.
    - 'live': dispatches to registered ActionExecutor or raises 501 EXECUTOR_NOT_CONFIGURED.
    """
    mode = (settings.ACTION_EXECUTION_MODE or "dry_run").strip().lower()
    if mode != "live":
        return _DRY_RUN_EXECUTOR.execute(ctx, proposal)

    executor = _LIVE_EXECUTOR_REGISTRY.get(proposal.action_type)
    if executor is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail={
                "code": "EXECUTOR_NOT_CONFIGURED",
                "message": f"No live executor configured for action_type '{proposal.action_type}'",
            },
        )
    return executor.execute(ctx, proposal)
