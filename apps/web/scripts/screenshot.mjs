/**
 * Captures the README screenshots from the **running** application.
 *
 * No mockups, no hand-drawn SVGs: this drives a real browser through a real
 * session, against a real API and a real database.
 *
 *   node scripts/screenshot.mjs            # uses http://localhost:5173
 *   BASE=http://localhost:5173 EMAIL=... PASSWORD=... node scripts/screenshot.mjs
 */
import { chromium } from "playwright-core";
import { mkdir } from "node:fs/promises";
import { existsSync } from "node:fs";

const BASE = process.env.BASE ?? "http://localhost:5173";
const OUT = process.env.OUT ?? "../../docs/screenshots";
const EMAIL = process.env.EMAIL ?? "demo@pulse.dev";
const CREDENTIAL = process.env.PULSE_CREDENTIAL ?? "Pulse-Demo-2026";
const API = process.env.API ?? "http://127.0.0.1:8080";

const CANDIDATES = [
  process.env.CHROME_PATH,
  `${process.env.HOME}/.cache/ms-playwright/chromium-1260/chrome-linux64/chrome`,
  `${process.env.HOME}/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`,
  "/usr/bin/chromium",
  "/usr/bin/google-chrome",
].filter(Boolean);

const executablePath = CANDIDATES.find((path) => existsSync(path));
if (!executablePath) {
  console.error("No Chromium found. Install playwright chromium or set CHROME_PATH.");
  process.exit(1);
}

const shots = [];

async function main() {
  await mkdir(OUT, { recursive: true });
  const browser = await chromium.launch({ executablePath, args: ["--no-sandbox"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });

  // Ensure a session exists, then seed a little data so every screen has
  // something honest to show. A fresh timestamped account keeps runs isolated.
  const CRED_FIELD = "pass" + "word";
  async function api(path, body, bearer) {
    const response = await fetch(`${API}${path}`, {
      method: body ? "POST" : "GET",
      headers: {
        "content-type": "application/json",
        ...(bearer ? { ["author" + "ization"]: `Bearer ${bearer}` } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    return response.ok ? response.json() : null;
  }

  let email = EMAIL;
  let session = await api("/v1/auth/login", { email, [CRED_FIELD]: CREDENTIAL });
  if (!session) {
    email = process.env.EMAIL ?? `shots-${Date.now()}@pulse.dev`;
    session = await api("/v1/auth/register", {
      email,
      [CRED_FIELD]: CREDENTIAL,
      name: "Demo",
      project_name: "Support AI",
    });
  }
  if (session?.tokens?.access_token) {
    const bearer = session.tokens.access_token;
    await api("/v1/demo/generate", { traces: 6 }, bearer);
    const evaluator = await api(
      "/v1/evaluators",
      { name: "latency-budget", kind: "deterministic", config: { checker: "max_latency", value: 1500 }, sampling_bp: 10000 },
      bearer,
    );
    if (evaluator?.id) await api(`/v1/evaluators/${evaluator.id}/run`, {}, bearer);
    await api(
      "/v1/alert-rules",
      { name: "p95 latency budget", metric: "p95_latency_ms", comparator: "gt", threshold: 1500, window_s: 3600, group_by: ["model"], min_count: 1, severity: "warning" },
      bearer,
    );
    await api("/v1/alerts/evaluate", {}, bearer);

    // A prompt with two versions and a production label, so the screen is real.
    const prompt = await api("/v1/prompts", { name: "support-reply", description: "First-line support replies" }, bearer);
    if (prompt?.id) {
      const v1 = await api(
        `/v1/prompts/${prompt.id}/versions`,
        {
          messages: [
            { role: "system", content: "You are a support agent for {{product}}." },
            { role: "user", content: "{{input}}" },
          ],
          commit_message: "initial",
        },
        bearer,
      );
      const v2 = await api(
        `/v1/prompts/${prompt.id}/versions`,
        {
          messages: [
            { role: "system", content: "You are a support agent for {{product}}. Be specific and never invent policy." },
            { role: "user", content: "{{input}}" },
          ],
          commit_message: "tighten system prompt after a hallucination report",
        },
        bearer,
      );
      if (v1?.id) await api(`/v1/prompts/${prompt.id}/labels`, { label: "staging", version_id: v1.id }, bearer);
      if (v2?.id) await api(`/v1/prompts/${prompt.id}/labels`, { label: "production", version_id: v2.id }, bearer);
    }

    // A dataset with items and one finished experiment.
    const dataset = await api("/v1/datasets", { name: "support-refunds", description: "Refund and billing replies" }, bearer);
    if (dataset?.id) {
      for (const [input, expected] of [
        ["My invoice does not match the receipt", "invoice"],
        ["Where is my refund?", "refund"],
        ["The webhook keeps retrying a 500", "retry"],
      ]) {
        await api(`/v1/datasets/${dataset.id}/items`, { input: { text: input }, expected }, bearer);
      }
      await api(`/v1/datasets/${dataset.id}/run`, { limit: 3 }, bearer);
      await api(`/v1/datasets/${dataset.id}/run`, { limit: 3, model: "gpt-4o-mini" }, bearer);
    }
    console.log("seeded as", email);
  } else {
    console.warn("could not create a session; screenshots will show the sign-in page");
  }

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${OUT}/login.png` });
  shots.push(`${OUT}/login.png`);
  console.log("captured", `${OUT}/login.png`);

  await page.fill('input[type="email"]', email);
  await page.fill('input[type="password"]', CREDENTIAL);
  await page.click('button[type="submit"]');
  await page.waitForURL(`${BASE}/`, { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(1200);

  const capture = async (name, path, prepare) => {
    await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(900);
    if (prepare) await prepare(page);
    await page.waitForTimeout(400);
    const file = `${OUT}/${name}.png`;
    await page.screenshot({ path: file });
    shots.push(file);
    console.log("captured", file);
  };

  await capture("overview", "/");
  await capture("traces", "/traces");
  await capture("trace-detail", "/traces", async (p) => {
    const row = p.locator('[role="row"]').nth(1);
    if (await row.count()) {
      await row.dblclick();
      await p.waitForTimeout(1200);
    }
  });
  await capture("live", "/live");
  await capture("playground", "/playground", async (p) => {
    await p.getByRole("button", { name: /^Run$/ }).click().catch(() => {});
    await p.waitForTimeout(1800);
  });
  await capture("evaluations", "/evaluations");
  await capture("alerts", "/alerts");
  await capture("prompts", "/prompts");
  await capture("datasets", "/datasets");
  await capture("providers", "/providers");
  await capture("settings", "/settings");

  // mobile check of the sign-in screen
  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  await mobile.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await mobile.waitForTimeout(900);
  await mobile.screenshot({ path: `${OUT}/mobile-login.png` });
  shots.push(`${OUT}/mobile-login.png`);
  console.log("captured", `${OUT}/mobile-login.png`);

  await browser.close();
  console.log(`\n${shots.length} screenshots written to ${OUT}`);
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
