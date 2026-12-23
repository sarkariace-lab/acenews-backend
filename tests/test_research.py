from datetime import date
from unittest.mock import Mock
import pytest
import requests
from acenews import research, storage

URL = "https://documents.worldbank.org/curated/en/1234"
YEAR = date.today().year - 1
TITLE = "Yemen food prices"
NOTES = ["Yemen food costs within households", "Yemen food prices affect families"]
TEXT = "A survey of households in Yemen measured changes in food prices and income. The study also tracked which categories of purchases families were most likely to postpone when earnings fell short of the cost of basic needs."


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "news@example.org")
    c = research.Research(set())
    c.crawl.get = Mock()
    return c


def bank(client):
    row = dict(
        url=URL,
        display_title="Cost of living",
        abstracts={"cdata!": "<p>" + TEXT + "</p>"},
        docdt=f"{YEAR}-03-01T00:00:00Z",
    )
    client.crawl.get.return_value.json.return_value = {
        "documents": {
            "x": dict(
                row, url="https://documents.worldbank.org.fake.invalid/curated/en/1234"
            ),
            "y": dict(
                row, abstracts={"cdata!": "An unrelated study of traffic. " * 10}
            ),
            "z": row,
        }
    }


def test_relevant_context_is_cached_and_cited(client):
    bank(client)
    expected = [dict(label="World Bank", url=URL, date=f"{YEAR}-03-01", text=TEXT)]
    for _ in range(2):
        assert client.lookup(TITLE, NOTES, "economy") == expected
    client.crawl.get.assert_called_once()
    assert "within+households" not in client.crawl.get.call_args.args[0]


def test_blocked_reference(client):
    bank(client)
    client.blocks.add(storage.keys(URL, "World Bank")[0])
    assert client.lookup(TITLE, NOTES, "economy") == []


@pytest.mark.parametrize("error", [ValueError("robots_denied"), requests.Timeout()])
def test_unavailable_context_never_becomes_a_citation(client, error):
    client.crawl.get.side_effect = error
    assert client.lookup(TITLE, NOTES, "economy") == []


def test_scientific_references_are_dated_dois(client):
    paper = {
        "DOI": "10.1234/abc",
        "title": ["Food prices"],
        "abstract": TEXT,
        "published": {"date-parts": [[YEAR]]},
    }
    client.crawl.get.return_value.json.return_value = {
        "message": {"items": [dict(paper, DOI="https://fake.invalid"), paper]}
    }
    assert client.lookup(TITLE, NOTES, "science") == [
        dict(
            label="Research paper",
            url="https://doi.org/10.1234/abc",
            date=str(YEAR),
            text=TEXT,
        )
    ]


def test_stale_future_and_duplicate_documents_do_not_crowd_out_evidence(client):
    bank(client)
    docs = client.crawl.get.return_value.json.return_value["documents"]
    doc = docs["z"]
    docs.update(
        stale=dict(
            doc, docdt="2007-06-01", url=URL + "1", abstracts={"cdata!": "Old. " + TEXT}
        ),
        future=dict(
            doc,
            docdt="2099-01-01",
            url=URL + "2",
            abstracts={"cdata!": "Future. " + TEXT},
        ),
        duplicate=dict(doc, url=URL + "3"),
    )
    assert [item["url"] for item in client.lookup(TITLE, NOTES, "economy")] == [URL]


def test_other_feed_requires_a_recent_unblocked_full_independent_page(client):
    from datetime import datetime, timedelta

    client.news_crawl = Mock()
    client.lookup = Mock(return_value=[])
    original = dict(title=TITLE, source="Agency", link="https://www.agency.org/a")
    raw = "A report on food expenditure in Yemen describes the proportion of family budgets spent on grain."
    today = datetime.now()
    other = dict(
        source="Second",
        link="https://news.second.co.in/1",
        title=TITLE,
        date="today",
        datetime=today,
    )
    unrelated = dict(other, title="Flooding disrupts traffic in London")
    forbidden = dict(other, link="https://news.second.co.in/2")
    client.blocks.add(storage.keys(forbidden["link"], "Second")[0])
    client.index(
        [
            dict(other, link="https://business.agency.org/b"),
            dict(other, source="Agency"),
            dict(other, datetime=today - timedelta(days=5)),
            forbidden,
            unrelated,
            other,
        ]
    )
    resp = client.news_crawl.get.return_value
    resp.url = other["link"]
    resp.text = "<article><p>" + TEXT + "</p></article>"
    refs = client.for_story(original, raw, NOTES, "economy")
    assert refs == [
        dict(
            label="Second", url=other["link"], text=TEXT, date=today.date().isoformat()
        )
    ]
    client.news_crawl.get.assert_called_once_with(other["link"])
    assert not client.for_story(original, TEXT, NOTES, "economy")
    resp.url = original["link"]
    assert not client.for_story(original, raw, NOTES, "economy")
    resp.url = other["link"]
    resp.text += "<p>Subscribe to continue</p>"
    assert not client.for_story(original, raw, NOTES, "economy")
    client.news_crawl.get.side_effect = requests.Timeout()
    assert not client.for_story(original, raw, NOTES, "economy")
    assert research.site("https://news.bbc.co.uk/a") == research.site(
        "https://bbc.com/b"
    )


def test_missing_index_result_tries_second_research_catalog(client):
    bank(client)
    docs = client.lookup(TITLE, NOTES, "economy")
    client.lookup = Mock(side_effect=[[], docs])
    row = dict(title=TITLE, source="Independent", link="https://example.org/story")
    assert client.for_story(row, "A study of prices in Yemen", NOTES, "science") == docs
    assert [call.args[-1] for call in client.lookup.call_args_list] == [
        "science",
        "economy",
    ]
