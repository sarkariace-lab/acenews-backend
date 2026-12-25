"""Pure checks for premium purchases (RELEVANCE_PLAN.md section 14, without the Blaze plan).

No Firebase or Google imports here, so the rules are unit-tested in the main test suite.
"""

import hashlib
import re
from datetime import datetime

# CANCELED means auto-renew is off but the user has paid until the expiry time (checked below).
ACTIVE = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD", "SUBSCRIPTION_STATE_CANCELED"}
TOKEN = re.compile(r"^[A-Za-z0-9._\-:]{20,4096}$")


class Rejected(ValueError):
    """A purchase that must not unlock premium. The message is a short code, safe to return."""


def check_request(data):
    """premium_requests/{uid} holds {"purchase_token", "requested_at"} (the rules allow nothing else)."""
    if not isinstance(data, dict) or not set(data) <= {"purchase_token", "requested_at"}:
        raise Rejected("bad_request")
    token = data.get("purchase_token")
    if not isinstance(token, str) or not TOKEN.match(token):
        raise Rejected("bad_token")
    return token


def token_key(token):
    """Firestore id for binding one purchase token to one account (the token is never stored)."""
    return hashlib.sha256(token.encode()).hexdigest()


def request_key(data):
    """token_key() of whatever a request holds, so that the answer names the purchase it is about."""
    token = data.get("purchase_token") if isinstance(data, dict) else None
    return token_key(token) if isinstance(token, str) else ""


def millis(rfc3339):
    """Google's RFC 3339 time ('2027-01-22T10:00:00.123Z') as epoch milliseconds."""
    text = re.sub(r"\.(\d{1,6})\d*Z$", lambda m: "." + m.group(1).ljust(6, "0") + "+00:00", rfc3339)
    text = text.replace("Z", "+00:00")
    return int(datetime.fromisoformat(text).timestamp() * 1000)


def premium_until(sub, products, now_ms):
    """Expiry (ms) of an active subscription to one of our products, else Rejected.

    sub: purchases.subscriptionsv2.get response. products: allowed subscription ids."""
    if sub.get("subscriptionState") not in ACTIVE:
        raise Rejected("not_active")
    if sub.get("testPurchase") is not None and not products.get("allow_test", False):
        raise Rejected("test_purchase")
    expiries = [millis(item["expiryTime"]) for item in sub.get("lineItems") or []
                if item.get("productId") in products["ids"] and item.get("expiryTime")]
    if not expiries:
        raise Rejected("wrong_product")
    until = max(expiries)
    if until <= now_ms:
        raise Rejected("expired")
    return until


def acknowledge_product(sub, products):
    """The product to acknowledge, or None when Play already has the acknowledgement."""
    if sub.get("acknowledgementState") != "ACKNOWLEDGEMENT_STATE_PENDING":
        return None
    return next((i["productId"] for i in sub.get("lineItems") or [] if i.get("productId") in products["ids"]), None)


def merged_claims(existing, until):
    """set_custom_user_claims replaces every claim, so keep the others."""
    claims = dict(existing or {})
    claims["premium_until"] = until
    return claims


MINUTE_MS = 60_000
HOUR_MS = 60 * MINUTE_MS
RECHECK_MS = 6 * HOUR_MS     # far from the end date
SOON_MS = 15 * MINUTE_MS     # around the end date
JUST_ENDED_MS = 24 * HOUR_MS  # how long after the end date to keep looking every 15 minutes


def next_check(until, now):
    """When to look at a purchase again whose end date (until) has not moved, or which Play
    did not show as active.

    Play renews a subscription at its end date, so the new date shows only around then.
    Looking every 6 hours would leave a paying user without premium for up to 6 hours at each
    renewal. So: look at the end date itself, then every 15 minutes for a day after it."""
    if until - now > RECHECK_MS or now - until > JUST_ENDED_MS:
        return now + RECHECK_MS
    return max(until, now + SOON_MS)


def play_error(status):
    """Play API HTTP status -> a final rejection code, or None to retry on the next run."""
    return "invalid_token" if status in (400, 404, 410) else None
