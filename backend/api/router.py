"""
Central API router that aggregates all domain route handlers.
"""

from fastapi import APIRouter

from backend.api import (
    action_proposals,
    audit_events,
    auth,
    chat,
    conversations,
    email_outbox,
    expenses,
    financial_summary,
    health,
    imports,
    integrations,
    invoices,
    lookups,
    transactions,
)

api_router = APIRouter()

# Register health check endpoints directly under /api (e.g. /api/health, /api/health/db)
api_router.include_router(health.router)

# Register auth endpoints under /api/auth (e.g. /api/auth/register, /api/auth/login, /api/auth/me)
api_router.include_router(auth.router)

# Register imports endpoints under /api (e.g. /api/imports, /api/imports/templates/..., /api/businesses/.../upload)
api_router.include_router(imports.router)

# Register Day 4 Read APIs under /api
api_router.include_router(transactions.router)
api_router.include_router(invoices.router)
api_router.include_router(expenses.router)
api_router.include_router(lookups.router)

# Register Day 5 Financial Summary API under /api
api_router.include_router(financial_summary.router)

# Register Day 8 Chat Orchestration API under /api/chat
api_router.include_router(chat.router)

# Register Day 9 Persisted Conversations API under /api/conversations
api_router.include_router(conversations.router)

# Register Day 10 Action Proposals & Audit Log APIs under /api
api_router.include_router(action_proposals.router)
api_router.include_router(audit_events.router)

# Register Day 11 Integrations & Email Outbox APIs under /api
api_router.include_router(integrations.router)
api_router.include_router(email_outbox.router)
