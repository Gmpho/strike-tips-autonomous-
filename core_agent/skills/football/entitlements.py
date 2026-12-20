"""Server-side paid entitlements and Paystack webhook verification.

All entitlement checks fail closed: missing DB, expired rows, or unset webhook
secrets never grant access.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger("football-entitlements")

ENTITLEMENT_FEATURES = ("football", "pro_bundle")
ACTIVE_STATUSES = ("active", "trialing")


def verify_paystack_signature(
    raw_body: bytes,
    signature_header: Optional[str],
    secret_key: Optional[str] = None,
) -> bool:
    """Verify Paystack HMAC-SHA512 webhook signature in constant time.

    Args:
        raw_body: Exact raw request bytes received from Paystack.
        signature_header: Value of the ``x-paystack-signature`` header.
        secret_key: Optional explicit secret override (defaults to env var).

    Returns:
        True only when secret is configured and the digest matches exactly.
    """
    secret = secret_key if secret_key is not None else os.getenv("PAYSTACK_SECRET_KEY", "")
    if not secret or not signature_header:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip().lower())


def parse_paystack_event(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Map a verified Paystack webhook payload into an entitlement update dict.

    Supports ``charge.success``, ``subscription.create``, and
    ``subscription.disable`` / ``invoice.payment_failed`` events.

    Args:
        payload: Parsed JSON body from a signature-verified Paystack webhook.

    Returns:
        Normalized update dict with ``user_id``, ``feature``, ``status``,
        ``provider_ref``, and ``current_period_end``, or None if irrelevant.
    """
    event_name = str(payload.get("event") or "")
    data = payload.get("data") or {}
    metadata = data.get("metadata") or {}
    user_id = str(metadata.get("user_id") or "").strip()
    feature = str(metadata.get("feature") or "football").strip().lower()

    if not user_id or feature not in ENTITLEMENT_FEATURES:
        return None

    provider_ref = str(
        data.get("subscription_code")
        or data.get("reference")
        or data.get("id")
        or ""
    ).strip()
    if not provider_ref:
        return None

    if event_name in ("charge.success", "subscription.create"):
        status = "active"
        period_end = data.get("next_payment_date") or metadata.get("period_end")
        if not period_end:
            return None
    elif event_name == "invoice.payment_failed":
        status = "past_due"
        period_end = data.get("next_payment_date")
    elif event_name in ("subscription.disable", "subscription.not_renew"):
        status = "canceled"
        period_end = data.get("next_payment_date")
    else:
        return None

    return {
        "user_id": user_id,
        "feature": feature,
        "status": status,
        "provider": "paystack",
        "provider_ref": provider_ref,
        "current_period_end": period_end,
    }


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def is_entitlement_row_active(
    row: Dict[str, Any],
    now: Optional[datetime] = None,
) -> bool:
    """Return True if a single ``premium_entitlements`` row grants access now."""
    status = str(row.get("status") or "").lower()
    if status not in ACTIVE_STATUSES:
        return False
    feature = str(row.get("feature") or "").lower()
    if feature not in ENTITLEMENT_FEATURES:
        return False
    period_end = _parse_iso_utc(row.get("current_period_end"))
    if period_end is None:
        return False
    current = now or datetime.now(timezone.utc)
    return period_end > current


def has_active_entitlement(
    user_id: str,
    feature: str = "football",
    client: Any = None,
) -> bool:
    """Check Supabase ``premium_entitlements`` for active access (fail-closed).

    Args:
        user_id: Verified Supabase user UUID from JWT auth.
        feature: Feature key required (``pro_bundle`` satisfies ``football``).
        client: Optional injected Supabase service client for testing.

    Returns:
        True only if an active, unexpired row matches.
    """
    if not user_id:
        return False
    accepted = [feature]
    if feature == "football" and "pro_bundle" not in accepted:
        accepted.append("pro_bundle")
    try:
        sb = client
        if sb is None:
            from core_agent.db.client import get_service_client

            sb = get_service_client()
        res = (
            sb.table("premium_entitlements")
            .select("feature,status,current_period_end")
            .eq("user_id", user_id)
            .in_("feature", accepted)
            .execute()
        )
        rows = getattr(res, "data", None) or []
        now = datetime.now(timezone.utc)
        return any(is_entitlement_row_active(row, now=now) for row in rows)
    except Exception as exc:
        logger.warning("entitlement lookup failed (fail-closed): %r", exc)
        return False
