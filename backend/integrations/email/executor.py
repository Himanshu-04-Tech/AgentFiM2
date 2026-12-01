"""
EmailReminderExecutor registered in Day 10's ActionExecutor registry (Day 11).

Never receives a DB session or auth tokens.
"""

from typing import Optional

from backend.integrations.email.provider import (
    EmailProvider,
    OutboxProvider,
    PreparedEmail,
    SendResult,
    SmtpProvider,
)
from backend.schemas.action_proposal import ExecutionResultRead
from backend.services.action_executors import (
    ExecutionContext,
    ProposalExecutionSnapshot,
    register_executor,
)
from backend.services.email_policy import is_live_email_enabled

_PROVIDER_OVERRIDE: Optional[EmailProvider] = None


def set_email_provider_override(provider: Optional[EmailProvider]) -> None:
    """Allow tests to inject a CountingFakeProvider without touching SMTP."""
    global _PROVIDER_OVERRIDE
    _PROVIDER_OVERRIDE = provider


def get_email_provider() -> EmailProvider:
    if _PROVIDER_OVERRIDE is not None:
        return _PROVIDER_OVERRIDE
    if is_live_email_enabled():
        return SmtpProvider()
    return OutboxProvider()


class EmailReminderExecutor:
    """Executes an approved invoice_reminder_email using the configured EmailProvider."""

    def send_prepared(self, prepared: PreparedEmail) -> SendResult:
        provider = get_email_provider()
        return provider.send(prepared)

    def execute(
        self,
        ctx: ExecutionContext,
        proposal: ProposalExecutionSnapshot,
    ) -> ExecutionResultRead:
        prepared = PreparedEmail(
            to_email=str(proposal.payload.get("to_email") or ""),
            subject=str(proposal.payload.get("subject") or ""),
            body=str(proposal.payload.get("body") or ""),
            from_email="no-reply@agentfi.local",
            cc=proposal.payload.get("cc"),
            business_name="",
        )
        res = self.send_prepared(prepared)
        mode = "email_sent_smtp" if res.mode_label == "email_sent_smtp" else "email_recorded_not_sent"
        return ExecutionResultRead(
            mode="live" if mode == "email_sent_smtp" else "dry_run",
            would_do=f"{mode}:outbox",
            executed=(res.status == "sent"),
            details={
                "mode": mode,
                "status": res.status,
                "provider_message_id": res.provider_message_id,
            },
        )


register_executor("invoice_reminder_email", EmailReminderExecutor())
