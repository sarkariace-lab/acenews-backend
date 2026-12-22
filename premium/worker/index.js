// AceNews premium "doorbell" and timer (Cloudflare Workers, free plan).
//
// Doorbell: after a purchase the app writes premium_requests/{uid} in Firestore and then POSTs
// here. The Worker starts the "AceNews premium check" GitHub workflow at once, so the purchase
// is checked in about a minute.
//
// Timer: GitHub skipped almost every scheduled run of this repository's workflows, so
// Cloudflare calls scheduled() every 5 minutes (wrangler.toml [triggers]). Each call starts the
// premium check, which also renews subscriptions, and once an hour the account cleanup.
//
// The Worker holds one secret, a GitHub token that can run workflows in acenews-backend, and no
// Google keys or user data. Extra starts are harmless: each workflow's concurrency group keeps
// one run waiting at most.

const MIN_GAP_MS = 20_000;
let lastStart = 0; // per Worker instance; GitHub's concurrency group is the real limit

const PREMIUM = "premium.yml";
const CLEANUP = "account-cleanup.yml";

async function startWorkflow(env, file) {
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
      body: JSON.stringify({ ref: "main" }),
    },
  );
  return res.status;
}

// The workflows to start for a timer call at this time: the cleanup runs in the call that
// falls in minutes 15-19 of each hour, the premium check in every call.
function dueWorkflows(scheduledTime) {
  const minute = new Date(scheduledTime).getUTCMinutes();
  return minute >= 15 && minute < 20 ? [PREMIUM, CLEANUP] : [PREMIUM];
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("POST only", { status: 405 });
    const now = Date.now();
    if (now - lastStart < MIN_GAP_MS) return Response.json({ started: false, reason: "recent" });
    lastStart = now;
    const status = await startWorkflow(env, PREMIUM);
    if (status !== 204) {
      lastStart = 0;
      return Response.json({ started: false, reason: `github_${status}` }, { status: 502 });
    }
    return Response.json({ started: true });
  },

  async scheduled(event, env) {
    const files = dueWorkflows(event.scheduledTime);
    const statuses = await Promise.all(files.map((file) => startWorkflow(env, file)));
    const failed = files.filter((_, i) => statuses[i] !== 204);
    // Throwing marks the call as failed in the Cloudflare dashboard; the next call retries.
    if (failed.length) {
      throw new Error(`not started: ${failed.map((f) => `${f} (github_${statuses[files.indexOf(f)]})`).join(", ")}`);
    }
  },
};
