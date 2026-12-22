"""Premium purchase checks (functions/premium.py). Made-up tokens and products only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functions"))
import premium as P  # noqa: E402

NOW = P.millis("2026-12-22T00:00:00Z")
PRODUCTS = {"ids": {"premium_monthly"}, "allow_test": False}
TOKEN = "a" * 40


def sub(state="SUBSCRIPTION_STATE_ACTIVE", product="premium_monthly", expiry="2027-01-22T10:00:00.123Z", **kw):
    return {"subscriptionState": state, "lineItems": [{"productId": product, "expiryTime": expiry}], **kw}


def test_active_subscription_gives_its_expiry():
    assert P.premium_until(sub(), PRODUCTS, NOW) == P.millis("2027-01-22T10:00:00.123Z")
    assert P.premium_until(sub("SUBSCRIPTION_STATE_IN_GRACE_PERIOD"), PRODUCTS, NOW) > NOW


@pytest.mark.parametrize("s, code", [
    (sub("SUBSCRIPTION_STATE_EXPIRED"), "not_active"),
    (sub("SUBSCRIPTION_STATE_CANCELED"), "not_active"),
    (sub(product="other_app_product"), "wrong_product"),
    (sub(expiry="2026-12-01T00:00:00Z"), "expired"),
    (sub(testPurchase={}), "test_purchase"),
    ({"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE"}, "wrong_product"),
])
def test_rejected(s, code):
    with pytest.raises(P.Rejected) as e:
        P.premium_until(s, PRODUCTS, NOW)
    assert str(e.value) == code


def test_test_purchases_only_when_allowed():
    assert P.premium_until(sub(testPurchase={}), {**PRODUCTS, "allow_test": True}, NOW) > NOW


@pytest.mark.parametrize("data", [None, {}, {"purchase_token": 5}, {"purchase_token": "short"},
                                  {"purchase_token": TOKEN, "uid": "x"}, {"purchase_token": "bad token " * 5}])
def test_bad_requests(data):
    with pytest.raises(P.Rejected):
        P.check_request(data)


def test_good_request_and_token_key():
    assert P.check_request({"purchase_token": TOKEN}) == TOKEN
    assert len(P.token_key(TOKEN)) == 64 and TOKEN not in P.token_key(TOKEN)


def test_millis_handles_nanoseconds_and_plain_seconds():
    assert P.millis("2027-01-01T00:00:00Z") == 1798761600000
    assert P.millis("2027-01-01T00:00:00.123456789Z") == 1798761600123
