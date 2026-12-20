/**
 * End-to-end assertions against the running product.
 *
 * Drives a real browser through a real session: register → dashboard → traces →
 * trace detail → providers → playground. Fails loudly (exit 1) on the first
 * broken expectation, so `make e2e` is a gate rather than a screenshot script.
 *
 *   make dev            # in one terminal (api :8080, web :5173)
 *   make e2e            # in another
 */
import { chromium } from "playwright-core";
import { existsSync } from "node:fs";

const BASE = process.env.BASE ?? "http://localhost:5173";
const API = process.env.API ?? "http://127.0.0.1:8080";
const CHROME = [
  process.env.CHROME_PATH,
  `${process.env.HOME}/.cache/ms-playwright/chromium-1260/chrome-linux64/chrome`,
  `${process.env.HOME}/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`,
  "/usr/bin/chromium",
].filter(Boolean).find((path) => existsSync(path));

if (!CHROME) {
  console.error("No Chromium found; set CHROME_PATH");
  process.exit(1);
}

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`  [${ok ? "PASS" : "FAIL"}] ${name}${detail ? ` — ${detail}` : ""}`);
  return ok;
}

async function main() {
  const email = `e2e-${Date.now()}@pulse.dev`;
  const browser = await chromium.launch({ executablePath: CHROME, args: ["--no-sandbox"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const consoleErrors = [];
  const notFound = [];
  page.on("response", (response) => {
    if (response.status() === 404) notFound.push(response.url().replace(BASE, ""), );
  });
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text().slice(0, 200));
  });
  page.on("pageerror", (error) => consoleErrors.push(`pageerror: ${error.message}`));

  // ---------------------------------------------------------------- sign up
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  check("sign-in renders", await page.locator("form").isVisible());
  check(
    "product preview frame is present",
    await page.getByText("pulse.local/traces", { exact: false }).first().isVisible(),
  );

  await page.getByRole("button", { name: "Create account" }).click();
  await page.fill('input[autocomplete="name"]', "E2E");
  await page.fill('input[type="email"]', email);
  await page.fill('input[type="password"]', "Pulse-E2E-2026!");
  await page.waitForTimeout(200);
  check(
    "password strength meter reacts",
    await page.getByText(/strong|good|fair/i).first().isVisible(),
  );
  await page.click('button[type="submit"]');
  await page.waitForTimeout(1500);
  check("workspace created (ingest key shown)", await page.getByRole("heading", { name: "Your ingest key" }).isVisible());

  await page.getByRole("button", { name: /Open the dashboard/ }).click();
  await page.waitForTimeout(1200);
  check("dashboard loads", page.url().endsWith("/"));

  // ------------------------------------------------------------ seed + KPIs
  await page.getByRole("button", { name: /Generate demo traces/ }).first().click();
  await page.waitForTimeout(2500);
  const kpiValues = await page.locator(".num").allInnerTexts();
  check("KPI strip renders numbers", kpiValues.some((value) => /\d/.test(value)), kpiValues.slice(0, 3).join(" · "));

  // --------------------------------------------------------------- explorer
  await page.goto(`${BASE}/traces`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1200);
  const rows = await page.locator('[role="row"]').count();
  check("trace explorer lists spans", rows > 1, `${rows - 1} rows`);

  await page.getByRole("button", { name: "Semantic", exact: true }).click();
  await page.waitForTimeout(500);
  check(
    "semantic panel opens with an honest state",
    await page.getByText("Semantic search", { exact: false }).first().isVisible(),
  );

  await page.locator('[role="row"]').nth(1).dblclick();
  await page.waitForTimeout(1500);
  check("trace detail opens", /\/traces\/[0-9a-f-]{36}/.test(page.url()), page.url().split("/").pop());
  const waterfallRows = await page.getByText("Waterfall").count();
  check("waterfall renders", waterfallRows > 0);

  // -------------------------------------------------------------- providers
  await page.goto(`${BASE}/providers`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1200);
  const providerRows = await page.locator("table tbody tr").count();
  check("providers catalogue loads", providerRows >= 10, `${providerRows} cloud rows`);
  check(
    "local runtimes section present",
    await page.getByText("Local runtimes", { exact: false }).first().isVisible(),
  );

  // ------------------------------------------------------------- playground
  await page.goto(`${BASE}/playground`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: /^Run/ }).click();
  await page.waitForTimeout(2500);
  const responseText = await page.locator("pre").first().innerText().catch(() => "");
  check("playground streams a response", responseText.length > 10, `${responseText.length} chars`);

  // ----------------------------------------------------------------- prompts
  await page.goto(`${BASE}/prompts`, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
  await page.getByRole("button", { name: "New prompt" }).click();
  await page.getByPlaceholder("support-reply").fill("e2e-prompt");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await page.waitForTimeout(1200);
  const editorVisible = await page.getByRole("button", { name: "Save version" }).isVisible().catch(() => false);
  check("prompt created and version editor opens", editorVisible);
  if (editorVisible) {
    await page.getByRole("button", { name: "Save version" }).click();
    await page.waitForTimeout(1200);
    const versions = await page.getByText(/^v\d+$/).count();
    check("prompt version saved", versions > 0, `${versions} versions listed`);
  }

  // ---------------------------------------------------------------- datasets
  await page.goto(`${BASE}/datasets`, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
  await page.getByRole("button", { name: "New dataset" }).click();
  await page.getByPlaceholder("support-refunds").fill("e2e-dataset");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await page.waitForTimeout(1000);
  const addItem = await page.getByRole("button", { name: "Add item" }).first().isVisible().catch(() => false);
  check("dataset created", addItem);
  if (addItem) {
    await page.getByRole("button", { name: "Add item" }).first().click();
    await page.waitForTimeout(400);
    await page.getByRole("button", { name: "Add item" }).last().click();
    await page.waitForTimeout(1200);
    const rows = await page.locator("table tbody tr").count();
    check("dataset item added", rows > 0, `${rows} rows`);
  }

  // ----------------------------------------------------------------- alerts
  await page.goto(`${BASE}/alerts`, { waitUntil: "networkidle" });
  await page.waitForTimeout(900);
  check("alerts screen loads", await page.getByText("Rules", { exact: false }).first().isVisible());
  check(
    "delivery channels panel present",
    await page.getByText("Delivery channels", { exact: false }).first().isVisible(),
  );

  // ----------------------------------------------------------- keyboard nav
  await page.goto(`${BASE}/`, { waitUntil: "networkidle" });
  await page.waitForTimeout(600);
  await page.keyboard.press("Control+k");
  await page.waitForTimeout(400);
  check("command palette opens", await page.getByRole("heading", { name: "Command palette" }).isVisible());
  await page.keyboard.press("Escape");

  check("no console errors", consoleErrors.length === 0, consoleErrors.slice(0, 2).join(" | "));
  check("no 404s", notFound.length === 0, notFound.slice(0, 3).join(" | "));

  await browser.close();

  const failed = results.filter((result) => !result.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  if (failed.length) {
    for (const failure of failed) console.log(`  failed: ${failure.name} ${failure.detail}`);
    process.exit(1);
  }
}

main().catch((error) => {
  console.error("e2e crashed:", error.message);
  process.exit(1);
});
