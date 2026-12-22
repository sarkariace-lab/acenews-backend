"""Premium purchase checks (premium/). Made-up tokens, accounts and products only."""

import pytest

from premium import checks as P
from premium import job as J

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
    assert P.check_request({"purchase_token": TOKEN, "requested_at": object()}) == TOKEN
    assert len(P.token_key(TOKEN)) == 64 and TOKEN not in P.token_key(TOKEN)


def test_millis_handles_nanoseconds_and_plain_seconds():
    assert P.millis("2027-01-01T00:00:00Z") == 1798761600000
    assert P.millis("2027-01-01T00:00:00.123456789Z") == 1798761600123


def test_acknowledge_only_pending_purchases_of_our_product():
    pending = sub(acknowledgementState="ACKNOWLEDGEMENT_STATE_PENDING")
    assert P.acknowledge_product(pending, PRODUCTS) == "premium_monthly"
    assert P.acknowledge_product(sub(acknowledgementState="ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"), PRODUCTS) is None


def test_claims_keep_other_claims():
    assert P.merged_claims({"admin": True, "premium_until": 1}, 5) == {"admin": True, "premium_until": 5}
    assert P.merged_claims(None, 5) == {"premium_until": 5}


def test_play_errors_split_into_final_and_retry():
    assert P.play_error(404) == "invalid_token" and P.play_error(410) == "invalid_token"
    assert P.play_error(500) is None and P.play_error(429) is None


class FakePlay:
    def __init__(self, sub=None, error=None):
        self.sub, self.error, self.acked = sub, error, []

    def get(self, token):
        if self.error:
            raise self.error
        return self.sub

    def acknowledge(self, product, token):
        self.acked.append(product)


class FakeAccounts:
    def __init__(self):
        self.claims = {}

    def set_premium(self, uid, until):
        self.claims[uid] = until


def test_activate_binds_acknowledges_and_sets_the_claim(monkeypatch):
    bound = {}
    monkeypatch.setattr(J, "bind", lambda db, uid, token, until, now: bound.setdefault(P.token_key(token), uid) == uid)
    play, accounts = FakePlay(sub(acknowledgementState="ACKNOWLEDGEMENT_STATE_PENDING")), FakeAccounts()
    until = J.activate(None, accounts, play, "user-a", TOKEN, PRODUCTS, NOW)
    assert until == P.millis("2027-01-22T10:00:00.123Z") and accounts.claims == {"user-a": until}
    assert play.acked == ["premium_monthly"]
    with pytest.raises(P.Rejected) as e:
        J.activate(None, accounts, play, "user-b", TOKEN, PRODUCTS, NOW)
    assert str(e.value) == "used_by_another_account" and "user-b" not in accounts.claims


def test_activate_rejects_without_touching_the_account():
    accounts = FakeAccounts()
    with pytest.raises(P.Rejected):
        J.activate(None, accounts, FakePlay(sub("SUBSCRIPTION_STATE_EXPIRED")), "user-a", TOKEN, PRODUCTS, NOW)
    with pytest.raises(J.Retry):
        J.activate(None, accounts, FakePlay(error=J.Retry("play_503")), "user-a", TOKEN, PRODUCTS, NOW)
    assert accounts.claims == {}


def test_products_default_to_the_app_subscription(monkeypatch):
    monkeypatch.delenv("PREMIUM_PRODUCT_IDS", raising=False)
    monkeypatch.delenv("PREMIUM_ALLOW_TEST", raising=False)
    assert J.products() == {"ids": {"acenews_premium"}, "allow_test": False}
