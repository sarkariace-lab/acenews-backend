// AceNews premium "doorbell" (Cloudflare Workers, free plan).
//
// After a purchase the app writes premium_requests/{uid} in Firestore and then POSTs here.
// This Worker only starts the "AceNews premium check" GitHub workflow at once, so the purchase
// is checked in about a minute instead of at the next 5-minute run. It holds one secret, a
// GitHub token that can run workflows in acenews-backend, and no Google keys or user data.
// Extra calls are harmless: the workflow's concurrency group keeps one run waiting at most.

const MIN_GAP_MS = 20_000;
let lastStart = 0; // per Worker instance; GitHub's concurrency group is the real limit

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("POST only", { status: 405 });
    const now = Date.now();
    if (now - lastStart < MIN_GAP_MS) return Response.json({ started: false, reason: "recent" });
    lastStart = now;
    const res = await fetch(
      `https://api.github.com/repos/${env.REPO}/actions/workflows/premium.yml/dispatches`,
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
    if (res.status !== 204) {
      lastStart = 0;
      return Response.json({ started: false, reason: `github_${res.status}` }, { status: 502 });
    }
    return Response.json({ started: true });
  },
};
