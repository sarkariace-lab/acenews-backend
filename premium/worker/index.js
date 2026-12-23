// AceNews premium "doorbell" and timer (Cloudflare Workers, free plan).
//
// Doorbell: after a purchase the app writes premium_requests/{uid} in Firestore and then POSTs
// here. The Worker starts the "AceNews premium check" GitHub workflow at once, so the purchase
// is checked in about a minute.
//
// Timer: GitHub skipped almost every scheduled run of this repository's workflows, so
// Cloudflare calls scheduled() every 5 minutes (wrangler.toml [triggers]). Each call starts the
// premium check, which also renews subscriptions, and once an hour the account cleanup. The
// midnight IST call also starts the nightly news edition (50 articles, published to Firestore)
// and the exam relevance job. The 13:30 IST call starts the midday edition (25 articles), when
// Gemini's free requests for the day have just been renewed.
//
// The Worker holds one secret, a GitHub token that can run workflows in acenews-backend, and no
// Google keys or user data. Extra starts are harmless: each workflow's concurrency group keeps
// one run waiting at most.

const MIN_GAP_MS = 20_000;
let lastStart = 0; // per Worker instance; GitHub's concurrency group is the real limit

const PREMIUM = "premium.yml";
const CLEANUP = "account-cleanup.yml";
const NEWS = "current_affairs.yml";
const RELEVANCE = "relevance.yml";

const NIGHTLY = [
  { file: NEWS, inputs: { mode: "nightly", article_limit: "50" } },
  { file: RELEVANCE, inputs: { max_articles: "50" } },
];
// The exam relevance of its articles follows when the edition ends (relevance.yml workflow_run).
const MIDDAY = [{ file: NEWS, inputs: { mode: "midday", article_limit: "25" } }];

// An edition has one call a day, so a failed start is tried again in the same call.
const EDITION_TRIES = 3;
const RETRY_MS = 5_000;

async function startWorkflow(env, { file, inputs }) {
  const res = await fetch(
    `https://api.github.com/repos/${env.REPO}/actions/workflows/${file}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "acenews-premium-doorbell",
      },
      body: JSON.stringify({ ref: "main", ...(inputs && { inputs }) }),
    },
  );
  return res.status;
}

// The workflows to start for a timer call at this time: the cleanup runs in the call that
// falls in minutes 15-19 of each hour, the premium check in every call. India has no daylight
// saving: midnight there is 18:30 UTC, the call at 18:30-18:34, and 13:30 is 08:00 UTC, the
// call at 08:00-08:04. Gemini's day ends at midnight in California, which is 08:00 UTC in
// winter and 07:00 UTC in summer.
function dueWorkflows(scheduledTime) {
  const time = new Date(scheduledTime);
  const hour = time.getUTCHours();
  const minute = time.getUTCMinutes();
  const due = [{ file: PREMIUM }];
  if (minute >= 15 && minute < 20) due.push({ file: CLEANUP });
  if (hour === 18 && minute >= 30 && minute < 35) due.push(...NIGHTLY);
  if (hour === 8 && minute < 5) due.push(...MIDDAY);
  return due;
}

async function startDue(env, workflow) {
  const tries = workflow.inputs ? EDITION_TRIES : 1;
  let status = 0;
  for (let i = 0; i < tries; i++) {
    if (i) await new Promise((resolve) => setTimeout(resolve, env.RETRY_MS ?? RETRY_MS));
    // A network error counts as a failed try, so it cannot stop the other workflows.
    status = await startWorkflow(env, workflow).catch(() => 0);
    if (status === 204) break;
  }
  return status;
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("POST only", { status: 405 });
    const now = Date.now();
    if (now - lastStart < MIN_GAP_MS) return Response.json({ started: false, reason: "recent" });
    lastStart = now;
    const status = await startWorkflow(env, { file: PREMIUM });
    if (status !== 204) {
      lastStart = 0;
      return Response.json({ started: false, reason: `github_${status}` }, { status: 502 });
    }
    return Response.json({ started: true });
  },

  async scheduled(event, env) {
    const due = dueWorkflows(event.scheduledTime);
    const statuses = await Promise.all(due.map((workflow) => startDue(env, workflow)));
    const failed = due.map(({ file }, i) => [file, statuses[i]]).filter(([, status]) => status !== 204);
    // Throwing marks the call as failed in the Cloudflare dashboard; the next call retries.
    if (failed.length) {
      throw new Error(`not started: ${failed.map(([file, status]) => `${file} (github_${status})`).join(", ")}`);
    }
  },
};
