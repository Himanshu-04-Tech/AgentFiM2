"""
Single Source of Truth: Role x Route Permission Matrix for AgentFi (Day 12).

Maps every non-excluded HTTP (method, path_template) to expected outcomes for:
- anonymous
- viewer
- admin
- owner

Special semantics noted per route:
- User-private resources (conversations): owner/admin of the SAME business still receive 404
  for another user's conversation.
- Proposal cancel: requester (including viewer) may cancel their OWN pending proposal;
  owner/admin may cancel any pending proposal in their business.
"""

from typing import Dict, Set, Tuple

# Public or infrastructure routes excluded from tenant-role enforcement
EXCLUDED_ROUTES: Set[Tuple[str, str]] = {
    ("GET", "/"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    ("GET", "/api/openapi.json"),
    ("GET", "/api/health"),
    ("GET", "/api/health/db"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
}

# Outcome tokens:
# "allow" -> must NOT be 401 or 403 (e.g. 200/201/204/404/409/422)
# 401     -> unauthenticated rejected
# 403     -> forbidden for this role
PERMISSION_MATRIX: Dict[Tuple[str, str], Dict[str, object]] = {
    # Authentication
    ("GET", "/api/auth/me"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},

    # Imports
    ("POST", "/api/imports"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("POST", "/api/businesses/{business_id}/upload"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("GET", "/api/imports"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/imports/templates/{import_type}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/imports/{batch_id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/imports/{batch_id}/errors"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},

    # Canonical Read APIs
    ("GET", "/api/transactions"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/transactions/{id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/businesses/{business_id}/transactions"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/invoices"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/invoices/{id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/businesses/{business_id}/invoices"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/expenses"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/expenses/{id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/businesses/{business_id}/expenses"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},

    # Lookups & Financial Summary
    ("GET", "/api/accounts"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/customers"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/vendors"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/categories"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/meta/data-range"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/financial-summary"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/businesses/{business_id}/financial-summary"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},

    # Chat & Conversations (user-private for conversations)
    ("POST", "/api/chat"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/chat/status"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/conversations"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/conversations/{conversation_id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("PATCH", "/api/conversations/{conversation_id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("DELETE", "/api/conversations/{conversation_id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},

    # Action Proposals & Audit Log
    ("GET", "/api/action-proposals"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/action-proposals/summary"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/action-proposals/{proposal_id}"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("POST", "/api/action-proposals/{proposal_id}/approve"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("POST", "/api/action-proposals/{proposal_id}/reject"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    # Requester may cancel own pending proposal; non-requester viewer gets 403
    ("POST", "/api/action-proposals/{proposal_id}/cancel"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("POST", "/api/action-proposals/{proposal_id}/execute"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("GET", "/api/audit-events"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},

    # Integrations & Email Outbox
    ("POST", "/api/integrations/mock-bank/sync"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("POST", "/integrations/mock-bank/sync"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("GET", "/api/integrations/status"): {"anonymous": 401, "viewer": "allow", "admin": "allow", "owner": "allow"},
    ("GET", "/api/email-outbox"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
    ("GET", "/api/email-outbox/{outbox_id}"): {"anonymous": 401, "viewer": 403, "admin": "allow", "owner": "allow"},
}
