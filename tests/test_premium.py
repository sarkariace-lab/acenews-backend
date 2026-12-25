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
    # Auto-renew turned off: the user has still paid until the expiry time.
    assert P.premium_until(sub("SUBSCRIPTION_STATE_CANCELED"), PRODUCTS, NOW) == P.millis("2027-01-22T10:00:00.123Z")


@pytest.mark.parametrize("s, code", [
    (sub("SUBSCRIPTION_STATE_EXPIRED"), "not_active"),
    (sub("SUBSCRIPTION_STATE_ON_HOLD"), "not_active"),
    (sub("SUBSCRIPTION_STATE_PAUSED"), "not_active"),
    (sub("SUBSCRIPTION_STATE_CANCELED", expiry="2026-12-01T00:00:00Z"), "expired"),
    (sub(product="other_app_product"), "wrong_product"),
    (sub(expiry="2026-12-01T00:00:00Z"), "expired"),
    (sub(testPurchase={}), "test_purchase"),
    ({"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE"}, "wrong_product"),
])
def test_rejected(s, code):
    with pytest.raises(P.Rejected) as e:
        P.premium_until(s, PRODUCTS, NOW)
    assert str(e.value) == code


H, M = P.HOUR_MS, P.MINUTE_MS


@pytest.mark.parametrize("until_from_now, wait", [
    (48 * H, 6 * H),        # far from the end date: every 6 hours
    (6 * H + M, 6 * H),
    (6 * H, 6 * H),         # 6 hours before: wait for the end date itself
    (3 * H, 3 * H),
    (10 * M, 15 * M),       # at most every 15 minutes
    (-1 * H, 15 * M),       # just after the end date: every 15 minutes
    (-24 * H, 15 * M),
    (-24 * H - M, 6 * H),   # a day after it: back to every 6 hours
])
def test_next_check(until_from_now, wait):
    assert P.next_check(NOW + until_from_now, NOW) == NOW + wait


def test_renewal_is_seen_within_15_minutes_of_the_end_date():
    """The job looks first 2 days before the end date. If Play shows the new end date only
    20 minutes after the old one, the job still sees it by 35 minutes after the end."""
    until, renewed_at = NOW + 2 * 24 * H, NOW + 2 * 24 * H + 20 * M
    t, checks = until - 2 * 24 * H, []
    while t < renewed_at:
        checks.append(t)
        t = P.next_check(until, t)
    assert len([c for c in checks if c < until]) <= 9      # few looks before the end
    assert t <= until + 35 * M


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
    def __init__(self, sub=None, error=None, ack_error=None):
        self.sub, self.error, self.ack_error, self.acked = sub, error, ack_error, []

    def get(self, token):
        if self.error:
            raise self.error
        return self.sub

    def acknowledge(self, product, token):
        if self.ack_error:
            raise self.ack_error
        self.acked.append(product)


class FakeAccounts:
    def __init__(self):
        self.claims = {}

    def set_premium(self, uid, until):
        self.claims[uid] = until


def test_activate_binds_and_sets_the_claim(monkeypatch):
    bound = {}
    monkeypatch.setattr(J, "bind", lambda db, uid, token, until, now: bound.setdefault(P.token_key(token), uid) == uid)
    play, accounts = FakePlay(sub()), FakeAccounts()
    _, until = J.activate(None, accounts, play, "user-a", TOKEN, PRODUCTS, NOW)
    assert until == P.millis("2027-01-22T10:00:00.123Z") and accounts.claims == {"user-a": until}
    with pytest.raises(P.Rejected) as e:
        J.activate(None, accounts, play, "user-b", TOKEN, PRODUCTS, NOW)
    assert str(e.value) == "used_by_another_account" and "user-b" not in accounts.claims


class Request:
    """premium_requests/{uid} and premium_status/{uid} of one reader, and what happens to them."""

    id, update_time = "user-a", "version-1"

    def __init__(self, data=None):
        self.data = {"purchase_token": TOKEN, "requested_at": object()} if data is None else data
        self.log = []
        self.reference = self

    def to_dict(self):
        return self.data

    def delete(self, option):
        self.log.append("request removed")

    def collection(self, name):
        assert name == J.STATUS
        return self

    def document(self, uid):
        assert uid == self.id
        return self

    def set(self, fields):
        assert set(fields) <= {"state", "reason", "premium_until", "token_key", "checked_at"}
        self.log.append({k: v for k, v in fields.items() if k != "checked_at"})


def answer(monkeypatch, play, request, owner=True):
    monkeypatch.setattr(J, "bind", lambda *a: owner)
    accounts = FakeAccounts()
    try:
        return J.handle_request(request, accounts, play, request, PRODUCTS, NOW), accounts
    except J.Retry:
        return "retry", accounts


PENDING = {"acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING"}


def test_a_confirmed_purchase_is_answered_before_the_request_goes(monkeypatch):
    # The rules open Premium with the request or with the answer: one of them must always be there.
    play, request = FakePlay(sub(**PENDING)), Request()
    state, accounts = answer(monkeypatch, play, request)
    until = P.millis("2027-01-22T10:00:00.123Z")
    assert state == "active" and accounts.claims == {"user-a": until} and play.acked == ["premium_monthly"]
    assert request.log == [{"state": "active", "premium_until": until, "token_key": P.token_key(TOKEN)}, "request removed"]


def test_an_error_while_acknowledging_costs_nobody_premium(monkeypatch):
    # Google refuses, for example because somebody else has acknowledged the purchase meanwhile.
    request = Request()
    state, accounts = answer(monkeypatch, FakePlay(sub(**PENDING), ack_error=P.Rejected("invalid_token")), request)
    assert state == "active" and "user-a" in accounts.claims
    assert request.log[0]["state"] == "active" and request.log[-1] == "request removed"
    # Google cannot be reached: Premium is open, and the next run acknowledges the purchase.
    request = Request()
    state, accounts = answer(monkeypatch, FakePlay(sub(**PENDING), ack_error=J.Retry("play_503")), request)
    assert state == "retry" and "user-a" in accounts.claims
    assert [r["state"] for r in request.log] == ["active"]


def test_a_refusal_names_its_purchase(monkeypatch):
    # The rules keep that purchase closed and still open a new one at once.
    request = Request()
    state, accounts = answer(monkeypatch, FakePlay(sub("SUBSCRIPTION_STATE_EXPIRED")), request)
    assert state == "rejected" and not accounts.claims
    assert request.log == [{"state": "rejected", "reason": "not_active", "token_key": P.token_key(TOKEN)}, "request removed"]
    request = Request()
    assert answer(monkeypatch, FakePlay(sub()), request, owner=False)[0] == "rejected"
    assert request.log[0]["reason"] == "used_by_another_account"
    request = Request({"purchase_token": "bad token " * 5})
    assert answer(monkeypatch, FakePlay(sub()), request)[0] == "rejected"
    assert request.log[0] == {"state": "rejected", "reason": "bad_token", "token_key": P.token_key("bad token " * 5)}
    for data in (None, {}, {"purchase_token": 5}):
        assert P.request_key(data) == ""


def test_an_outage_keeps_the_request_and_gives_no_answer(monkeypatch):
    request = Request()
    assert answer(monkeypatch, FakePlay(error=J.Retry("play_503")), request)[0] == "retry"
    assert request.log == []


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
