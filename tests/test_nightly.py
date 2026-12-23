"""The two starts of the day, midnight and 13:30 IST: the Worker's timer and the inputs it sends."""

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NEWS = (ROOT / ".github/workflows/current_affairs.yml").read_text()
RELEVANCE = (ROOT / ".github/workflows/relevance.yml").read_text()

SCRIPT = """
const { default: worker } = await import(process.argv[1]);
const { time, statuses } = JSON.parse(process.argv[2]);
const calls = [];
const many = Array.isArray(time);
let at;
globalThis.fetch = async (url, init) => {
  const file = url.split("/workflows/")[1].split("/")[0];
  calls.push({ file, ...JSON.parse(init.body), ...(many && { at }) });
  const next = (statuses[file] ?? []).shift() ?? 204;
  if (next === "network") throw new TypeError("fetch failed");
  return { status: next };
};
let error = "";
try {
  for (at of [].concat(time))
    await worker.scheduled({ scheduledTime: Date.parse(at) }, { REPO: "o/r", GITHUB_TOKEN: "t", RETRY_MS: 0 });
} catch (e) { error = e.message; }
console.log(JSON.stringify({ calls, error }));
"""


def timer(tmp_path, time, **statuses):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    module = tmp_path / "worker.mjs"
    module.write_text((ROOT / "premium/worker/index.js").read_text())
    out = subprocess.run(
        ["node", "--input-type=module", "-e", SCRIPT, module.as_uri(),
         json.dumps({"time": time, "statuses": {f"{k}.yml": v for k, v in statuses.items()}})],
        capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def files(result):
    return sorted(c["file"] for c in result["calls"])


def test_midnight_starts_news_and_relevance_together(tmp_path):
    result = timer(tmp_path, "2026-12-23T18:30:00Z")
    by_file = {c["file"]: c for c in result["calls"]}
    assert files(result) == ["current_affairs.yml", "premium.yml", "relevance.yml"]
    assert by_file["current_affairs.yml"] == {
        "file": "current_affairs.yml", "ref": "main",
        "inputs": {"mode": "nightly", "article_limit": "50"}}
    assert by_file["relevance.yml"]["inputs"] == {"max_articles": "50"}
    assert "inputs" not in by_file["premium.yml"]
    assert result["error"] == ""


def test_half_past_one_starts_the_midday_edition(tmp_path):
    result = timer(tmp_path, "2026-12-24T08:00:00Z")
    by_file = {c["file"]: c for c in result["calls"]}
    # Its exam relevance follows when the edition ends.
    assert files(result) == ["current_affairs.yml", "premium.yml"]
    assert by_file["current_affairs.yml"] == {
        "file": "current_affairs.yml", "ref": "main",
        "inputs": {"mode": "midday", "article_limit": "25"}}
    assert result["error"] == ""


def test_a_day_of_calls_starts_two_editions(tmp_path):
    began = datetime(2026, 12, 23, 18, 30, tzinfo=timezone.utc)
    times = [f"{began + timedelta(minutes=5 * i):%Y-%m-%dT%H:%M:%SZ}" for i in range(288)]
    calls = timer(tmp_path, times)["calls"]
    news = [(c["inputs"]["mode"], c["at"][11:16]) for c in calls if c["file"] == "current_affairs.yml"]
    assert news == [("nightly", "18:30"), ("midday", "08:00")]
    assert sum(c["file"] == "premium.yml" for c in calls) == 288


@pytest.mark.parametrize("time, expected", [
    ("2026-12-23T07:55:00Z", ["premium.yml"]),
    ("2026-12-23T08:05:00Z", ["premium.yml"]),
    ("2026-12-23T20:00:00Z", ["premium.yml"]),
    ("2026-12-23T18:25:00Z", ["premium.yml"]),
    ("2026-12-23T18:35:00Z", ["premium.yml"]),
    ("2026-12-23T06:30:00Z", ["premium.yml"]),
    ("2026-12-23T18:15:00Z", ["account-cleanup.yml", "premium.yml"]),
])
def test_other_calls_start_no_edition(tmp_path, time, expected):
    assert files(timer(tmp_path, time)) == expected


def test_failed_nightly_start_is_tried_again(tmp_path):
    result = timer(tmp_path, "2026-12-23T18:30:00Z", current_affairs=[502, "network"])
    assert files(result).count("current_affairs.yml") == 3
    assert files(result).count("relevance.yml") == 1
    assert result["error"] == ""


def test_nightly_start_that_never_works_is_reported(tmp_path):
    result = timer(tmp_path, "2026-12-23T18:30:00Z", current_affairs=[403, 403, 403], premium=[500])
    assert files(result).count("current_affairs.yml") == 3
    assert files(result).count("premium.yml") == 1
    assert "current_affairs.yml (github_403)" in result["error"]


def test_failed_midday_start_is_tried_again(tmp_path):
    result = timer(tmp_path, "2026-12-23T08:00:00Z", current_affairs=[503, 204])
    assert files(result).count("current_affairs.yml") == 2
    assert result["error"] == ""


def options(workflow, name):
    block = workflow.split(f"      {name}:\n")[1]
    return re.findall(r"[\w-]+", re.search(r"options: \[(.*?)\]", block).group(1))


def test_workflows_accept_what_the_worker_sends():
    assert {"nightly", "midday"} <= set(options(NEWS, "mode"))
    assert {"25", "50"} <= set(options(NEWS, "article_limit"))
    assert "50" in options(RELEVANCE, "max_articles")


MIDDAY_CRON = "40 13 * * *"


def value(name, mode="", schedule="", limit=""):
    """What GitHub makes of an expression of the publish job, for one way to start it."""
    line = re.search(rf"^      {name}: (.*?)(?=^      \S)", NEWS, re.M | re.S).group(1)
    code = " ".join(line.replace(">-", "").split()).strip().removeprefix("${{").removesuffix("}}")
    event = "schedule" if schedule else "workflow_dispatch"
    for found, given in (
        ("github.event.schedule", schedule), ("github.event_name", event), ("inputs.mode", mode),
        ("inputs.article_limit", limit), ("vars.ACENEWS_RUN_SECONDS", ""),
    ):
        code = code.replace(found, repr(given))
    return eval(code.replace("&&", " and ").replace("||", " or "))


def test_each_edition_has_its_size_time_and_requests():
    names = ("ACENEWS_MAX_ARTICLES", "ACENEWS_RUN_SECONDS", "ACENEWS_EDUCATION_MAX_CALLS", "ACENEWS_PUBLISH")
    night, midday = ["50", "17400", "800", "1"], ["25", "10800", "400", "1"]
    assert [value(n, "nightly", limit="50") for n in names] == night
    assert [value(n, schedule="0 0 * * *") for n in names] == night
    assert [value(n, "midday", limit="25") for n in names] == midday
    assert [value(n, schedule=MIDDAY_CRON) for n in names] == midday
    assert [value(n, "preview", limit="1") for n in names] == ["1", "1500", "220", "0"]
    assert [value(n, "publish", limit="25") for n in names] == ["25", "8400", "320", "1"]


def test_both_editions_fit_into_one_day_of_free_requests():
    # The night takes at most 620 of its 800, see the first full nights.
    assert int(value("ACENEWS_EDUCATION_MAX_CALLS", "midday")) + 620 <= 1060


def test_late_github_schedule_looks_for_the_title_of_its_edition():
    assert "inputs.mode == 'nightly' && 'Nightly edition' || inputs.mode == 'midday' && 'Midday edition' ||" in NEWS
    assert "title='Midday edition'; clock=13:30; else title='Nightly edition'; clock=00:00;" in NEWS
    assert "needs.edition.outputs.started != 'true'" in NEWS
    crons = re.findall(r'- cron: "(.*?)"\n\s+timezone: "Asia/Kolkata"', NEWS)
    assert crons == ["0 0 * * *", MIDDAY_CRON]
    # Every place that asks for the midday start names the same time.
    assert set(re.findall(r"github\.event\.schedule == '(.*?)'", NEWS)) == {MIDDAY_CRON}


GNU_DATE = subprocess.run(["date", "--version"], capture_output=True).returncode == 0


@pytest.mark.skipif(not GNU_DATE, reason="the runners have GNU date")
@pytest.mark.parametrize("midday, hour, minute", [("false", 0, 0), ("true", 13, 30)])
def test_the_fallback_only_counts_editions_since_their_time_in_india(midday, hour, minute):
    lines = re.findall(r"^ +((?:if test \"\$MIDDAY\".*; fi|(?:due|since)=\$\(.*\)))$", NEWS, re.M)
    assert len(lines) == 3
    since = subprocess.run(
        ["bash", "-c", "\n".join([f"MIDDAY={midday}", *lines, 'echo "$since"'])],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    due = datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    expected = (due - timedelta(minutes=10)).astimezone(timezone.utc)
    assert since == expected.strftime("%Y-%m-%dT%H:%M:%SZ")
