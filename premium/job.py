"""Premium purchase check, run every 5 minutes by .github/workflows/premium.yml.

A free alternative to a Cloud Function (no Blaze plan): the app writes
premium_requests/{uid} = {purchase_token, requested_at}. This job checks the token with the
Google Play Developer API, binds it to that account, sets the premium_until custom claim,
writes premium_status/{uid} and acknowledges the purchase. The Firestore rules open Premium with
the hand-over already, so this answer confirms it or takes it back (firestore.rules, justPaid).
It also re-checks purchases that end soon, so renewals carry on without the app.

The Actions log is public: it gets counts and short codes only, never tokens or account ids.
"""

import json
import os
import time
from collections import Counter

from . import checks as P

PROJECT = "acenews-a8c01"
PACKAGE = os.getenv("PLAY_PACKAGE", "com.ultimateacenew.acenews")
REQUESTS, STATUS, PURCHASES = "premium_requests", "premium_status", "_purchases"
DAY_MS = 86_400_000
RENEW_WINDOW_MS = 2 * DAY_MS
LIMIT = 50


class Retry(Exception):
    """A temporary failure (Play or Auth unreachable): leave the request for the next run."""


def products():
    ids = {p.strip() for p in os.getenv("PREMIUM_PRODUCT_IDS", "acenews_premium").split(",") if p.strip()}
    return {"ids": ids, "allow_test": os.getenv("PREMIUM_ALLOW_TEST") == "1"}


def service_account():
    raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
    if raw:
        return json.loads(raw)
    with open(os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "firebase-service-account.json")) as f:
        return json.load(f)


class Play:
    def __init__(self, info):
        from google.oauth2 import service_account as sa
        from googleapiclient.discovery import build

        creds = sa.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/androidpublisher"])
        self.api = build("androidpublisher", "v3", credentials=creds, cache_discovery=False)

    def _run(self, request):
        from googleapiclient.errors import HttpError

        try:
            return request.execute(num_retries=2)
        except HttpError as e:
            code = P.play_error(e.resp.status)
            if code:
                raise P.Rejected(code) from None
            raise Retry(f"play_{e.resp.status}") from None
        except OSError:
            raise Retry("play_network") from None

    def get(self, token):
        return self._run(self.api.purchases().subscriptionsv2().get(packageName=PACKAGE, token=token))

    def acknowledge(self, product, token):
        self._run(self.api.purchases().subscriptions().acknowledge(
            packageName=PACKAGE, subscriptionId=product, token=token, body={}))


class Accounts:
    """Firebase Auth custom claims (free on the Spark plan)."""

    def __init__(self, auth):
        self.auth = auth

    def set_premium(self, uid, until):
        try:
            user = self.auth.get_user(uid)
        except self.auth.UserNotFoundError:
            raise P.Rejected("no_account") from None
        self.auth.set_custom_user_claims(uid, P.merged_claims(user.custom_claims, until))


def verify(play, token, prods, now):
    """Active subscription to our product -> (subscription, premium_until), else Rejected."""
    sub = play.get(token)
    return sub, P.premium_until(sub, prods, now)


def bind(db, uid, token, until, now):
    """One purchase unlocks one account: the first account that hands in a token owns it.
    The token is kept (admin-only collection) so renewals can be checked without the app."""
    from google.cloud import firestore as gcf

    ref = db.collection(PURCHASES).document(P.token_key(token))

    @gcf.transactional
    def run(tx):
        snap = ref.get(transaction=tx)
        owner = (snap.to_dict() or {}).get("uid") if snap.exists else None
        if owner not in (None, uid):
            return False
        tx.set(ref, {"uid": uid, "token": token, "premium_until": until, "next_check": until - RENEW_WINDOW_MS,
                     "updated_at": now})
        return True

    return run(db.transaction())


def activate(db, accounts, play, uid, token, prods, now):
    """Unlocks the account and returns (subscription, premium_until)."""
    sub, until = verify(play, token, prods, now)
    if not bind(db, uid, token, until, now):
        raise P.Rejected("used_by_another_account")
    accounts.set_premium(uid, until)
    return sub, until


def acknowledge(play, sub, token, prods):
    """Google refunds a purchase that nobody acknowledges within three days. An error here must
    not cost a paying reader the subscription that Google Play has just confirmed: after a
    refusal (somebody else was faster) there is nothing to do, after an outage Retry keeps the
    request for the next run."""
    product = P.acknowledge_product(sub, prods)
    if product:
        try:
            play.acknowledge(product, token)
        except P.Rejected:
            pass


def handle_request(db, accounts, play, snap, prods, now):
    """Returns 'active' or 'rejected' and removes the request; raises Retry to keep it."""
    from google.cloud.firestore_v1 import SERVER_TIMESTAMP, LastUpdateOption

    uid, data = snap.id, snap.to_dict()
    sub = None
    try:
        token = P.check_request(data)
        sub, until = activate(db, accounts, play, uid, token, prods, now)
        result = {"state": "active", "premium_until": until}
    except P.Rejected as e:
        result = {"state": "rejected", "reason": str(e)}
    # The rules and the app tell a refused purchase from a new one by this key.
    result["token_key"] = P.request_key(data)
    # Before the request goes, so that a paying reader is never without either of them.
    db.collection(STATUS).document(uid).set({**result, "checked_at": SERVER_TIMESTAMP})
    if sub:
        acknowledge(play, sub, token, prods)
    # Only if the app has not handed in a newer token meanwhile.
    snap.reference.delete(option=LastUpdateOption(snap.update_time))
    return result["state"]


def renew(db, accounts, play, prods, now, counts):
    """Re-check purchases that end within two days (or ended in the last week)."""
    from google.cloud.firestore_v1 import SERVER_TIMESTAMP
    from google.cloud.firestore_v1.base_query import FieldFilter

    soon = (db.collection(PURCHASES)
            .where(filter=FieldFilter("next_check", "<=", now))
            .where(filter=FieldFilter("next_check", ">=", now - 7 * DAY_MS))
            .limit(LIMIT))
    for snap in soon.stream():
        data = snap.to_dict() or {}
        try:
            sub, until = verify(play, data.get("token", ""), prods, now)
        except P.Rejected:
            snap.reference.update({"next_check": P.next_check(data.get("premium_until", 0), now)})
            counts["renew_lapsed"] += 1
            continue
        except Retry:
            counts["renew_retry"] += 1
            continue
        if until <= data.get("premium_until", 0):
            snap.reference.update({"next_check": P.next_check(data.get("premium_until", 0), now)})
            counts["renew_same"] += 1
            continue
        try:
            accounts.set_premium(data["uid"], until)
        except P.Rejected:
            snap.reference.delete()
            counts["renew_no_account"] += 1
            continue
        snap.reference.update({"premium_until": until, "next_check": until - RENEW_WINDOW_MS, "updated_at": now})
        db.collection(STATUS).document(data["uid"]).set(
            {"state": "active", "premium_until": until, "checked_at": SERVER_TIMESTAMP})
        counts["renewed"] += 1


def main():
    import firebase_admin
    from firebase_admin import auth, credentials, firestore

    info = service_account()
    if info.get("project_id") != PROJECT:
        raise RuntimeError("unexpected_project")
    firebase_admin.initialize_app(credentials.Certificate(info), {"projectId": PROJECT})
    db = firestore.client()
    accounts, play, prods = Accounts(auth), Play(info), products()
    now = int(time.time() * 1000)
    counts = Counter()
    for snap in db.collection(REQUESTS).limit(LIMIT).stream():
        try:
            counts[handle_request(db, accounts, play, snap, prods, now)] += 1
        except Retry as e:
            counts[str(e)] += 1
        except Exception as e:   # never print the message: it may hold a token
            counts["error_" + type(e).__name__] += 1
    renew(db, accounts, play, prods, now, counts)
    print("PREMIUM", dict(sorted(counts.items())) or "nothing to do")
    if any(k.startswith("error_") for k in counts):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
