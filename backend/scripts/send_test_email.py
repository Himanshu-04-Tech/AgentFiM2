"""
Optional manual SMTP verification script (Day 11).

Sends ONE test email to --to ONLY when the two-key switch is satisfied
(ACTION_EXECUTION_MODE=live, EMAIL_LIVE_ENABLED=true, EMAIL_PROVIDER=smtp)
and --to passes EMAIL_ALLOWED_RECIPIENTS. Prints only the result status.
"""

import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.core.config import settings
from backend.integrations.email.provider import PreparedEmail, SmtpProvider
from backend.services.email_policy import is_live_email_enabled, is_recipient_allowed


def main() -> None:
    parser = argparse.ArgumentParser(description="Manual one-shot SMTP test email")
    parser.add_argument("--to", required=True, help="Explicit recipient email address")
    args = parser.parse_args()

    if not is_live_email_enabled():
        print("REFUSED: Two-key switch not satisfied (requires ACTION_EXECUTION_MODE=live, EMAIL_LIVE_ENABLED=true, EMAIL_PROVIDER=smtp).")
        sys.exit(1)

    if not is_recipient_allowed(args.to):
        print("REFUSED: RECIPIENT_NOT_ALLOWED by EMAIL_ALLOWED_RECIPIENTS policy.")
        sys.exit(1)

    msg = PreparedEmail(
        to_email=args.to.strip(),
        subject="AgentFi SMTP Smoke Test",
        body="This is a manual test email from AgentFi.",
        from_email=settings.EMAIL_FROM,
        reply_to=settings.EMAIL_REPLY_TO,
        business_name="AgentFi Test",
    )
    res = SmtpProvider().send(msg)
    print(f"Send status: {res.status} (error_code={res.error_code})")


if __name__ == "__main__":
    main()
