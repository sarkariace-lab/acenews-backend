import refresh_stock as stock


def test_rollover(monkeypatch):
    fixtures = [{"source": "pexels", "asset_id": str(i)} for i in range(3)]
    monkeypatch.setattr(stock, "candidates", lambda cat: iter(fixtures))
    pool = stock.Pool({stock.ledger_key(fixtures[0])})
    chosen = [pool.choose("science", str(i)) for i in range(5)]
    assert chosen == [fixtures[1], fixtures[2], fixtures[1], fixtures[2], None]
    assert pool.choose("space", "other") is None
