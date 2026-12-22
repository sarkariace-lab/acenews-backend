"""verifyPurchase: callable Cloud Function that checks a Google Play subscription and sets the
premium_until custom claim (RELEVANCE_PLAN.md section 14, Option A).

Deploy (needs the Blaze plan):
    firebase deploy --only functions
Settings (environment, not secrets): PLAY_PACKAGE, PREMIUM_PRODUCT_IDS (comma-separated, default
acenews_premium, the id the app buys),
PREMIUM_ALLOW_TEST=1 only while testing with licence testers.
The function's service account needs "View financial data" and "Manage orders and
subscriptions" in Play Console > Users and permissions.
"""

import os
import time

from firebase_admin import auth, firestore, initialize_app
from firebase_functions import https_fn, options

from premium import Rejected, check_request, premium_until, token_key

initialize_app()
PACKAGE = os.environ.get("PLAY_PACKAGE", "com.ultimateacenew.acenews")


def products():
    ids = {p.strip() for p in os.environ.get("PREMIUM_PRODUCT_IDS", "acenews_premium").split(",") if p.strip()}
    return {"ids": ids, "allow_test": os.environ.get("PREMIUM_ALLOW_TEST") == "1"}


def play():
    from googleapiclient.discovery import build

    return build("androidpublisher", "v3", cache_discovery=False)


@https_fn.on_call(region="asia-south1", memory=options.MemoryOption.MB_256, max_instances=5,
                  enforce_app_check=False)
def verifyPurchase(req: https_fn.CallableRequest):
    if req.auth is None:
        raise https_fn.HttpsError(https_fn.FunctionsErrorCode.UNAUTHENTICATED, "sign_in_required")
    uid = req.auth.uid
    try:
        token = check_request(req.data)
        sub = play().purchases().subscriptionsv2().get(packageName=PACKAGE, token=token).execute()
        until = premium_until(sub, products(), int(time.time() * 1000))
    except Rejected as e:
        raise https_fn.HttpsError(https_fn.FunctionsErrorCode.FAILED_PRECONDITION, str(e))

    # One purchase unlocks one account: the first account that verifies a token owns it.
    db = firestore.client()
    ref = db.collection("_purchases").document(token_key(token))

    @firestore.transactional
    def bind(tx):
        snap = ref.get(transaction=tx)
        owner = snap.to_dict().get("uid") if snap.exists else None
        if owner not in (None, uid):
            return False
        tx.set(ref, {"uid": uid, "premium_until": until, "updated_at": firestore.SERVER_TIMESTAMP})
        return True

    if not bind(db.transaction()):
        raise https_fn.HttpsError(https_fn.FunctionsErrorCode.PERMISSION_DENIED, "used_by_another_account")

    if sub.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_PENDING":
        product = next(i["productId"] for i in sub["lineItems"] if i.get("productId") in products()["ids"])
        play().purchases().subscriptions().acknowledge(
            packageName=PACKAGE, subscriptionId=product, token=token, body={}).execute()

    claims = dict(auth.get_user(uid).custom_claims or {})
    claims["premium_until"] = until
    auth.set_custom_user_claims(uid, claims)
    return {"premium_until": until}
