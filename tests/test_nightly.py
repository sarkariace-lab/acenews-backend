"""The midnight IST start: the Worker's timer, and the workflow inputs it sends."""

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
globalThis.fetch = async (url, init) => {
  const file = url.split("/workflows/")[1].split("/")[0];
  calls.push({ file, ...JSON.parse(init.body) });
  const next = (statuses[file] ?? []).shift() ?? 204;
  if (next === "network") throw new TypeError("fetch failed");
  return { status: next };
};
let error = "";
try {
  await worker.scheduled({ scheduledTime: Date.parse(time) }, { REPO: "o/r", GITHUB_TOKEN: "t", RETRY_MS: 0 });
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


@pytest.mark.parametrize("time, expected", [
    ("2026-12-23T18:25:00Z", ["premium.yml"]),
    ("2026-12-23T18:35:00Z", ["premium.yml"]),
    ("2026-12-23T06:30:00Z", ["premium.yml"]),
    ("2026-12-23T18:15:00Z", ["account-cleanup.yml", "premium.yml"]),
])
def test_other_calls_do_not_start_the_nightly_jobs(tmp_path, time, expected):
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


def options(workflow, name):
    block = workflow.split(f"      {name}:\n")[1]
    return re.findall(r"[\w-]+", re.search(r"options: \[(.*?)\]", block).group(1))


def test_workflows_accept_what_the_worker_sends():
    assert "nightly" in options(NEWS, "mode")
    assert "50" in options(NEWS, "article_limit")
    assert "50" in options(RELEVANCE, "max_articles")


def test_late_github_schedule_looks_for_the_nightly_title():
    assert "run-name: ${{ inputs.mode == 'nightly' && 'Nightly edition' ||" in NEWS
    assert 'select(.displayTitle == "Nightly edition")' in NEWS
    assert "needs.edition.outputs.started != 'true'" in NEWS


GNU_DATE = subprocess.run(["date", "--version"], capture_output=True).returncode == 0


@pytest.mark.skipif(not GNU_DATE, reason="the runners have GNU date")
def test_the_fallback_only_counts_editions_since_midnight_in_india():
    lines = re.findall(r"^ +((?:midnight|since)=\$\(.*\))$", NEWS, re.M)
    assert len(lines) == 2
    since = subprocess.run(
        ["bash", "-c", "\n".join([*lines, 'echo "$since"'])], capture_output=True, text=True, check=True
    ).stdout.strip()
    midnight = datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    expected = (midnight - timedelta(minutes=10)).astimezone(timezone.utc)
    assert since == expected.strftime("%Y-%m-%dT%H:%M:%SZ")
