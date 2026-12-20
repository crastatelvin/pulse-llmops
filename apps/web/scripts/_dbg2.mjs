import { chromium } from "playwright-core";
const exe = `${process.env.HOME}/.cache/ms-playwright/chromium-1260/chrome-linux64/chrome`;
const b = await chromium.launch({ executablePath: exe, args: ["--no-sandbox"] });
const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
p.on("pageerror", (e) => console.log("PAGEERROR", e.message.slice(0, 160)));
await p.goto("http://localhost:5173/login", { waitUntil: "networkidle" });
const email = `dbg-${Date.now()}@pulse.dev`;
await p.click('button:has-text("Create account")');
await p.fill('input[type="email"]', email);
await p.fill('input[type="password"]', "Pulse-Debug-2026");
await p.fill('input[placeholder="Telvin"]', "Dbg");
await p.click('button[type="submit"]');
await p.waitForTimeout(2500);
console.log("URL:", p.url());
// seed via UI button if present
await p.getByRole("button", { name: /Generate 5 demo traces|Generate demo traces/ }).first().click().catch(() => {});
await p.waitForTimeout(2500);
const labels = await p.locator(".u-axis").first().innerText().catch(() => "(no axis)");
console.log("axis labels:", JSON.stringify(labels).slice(0, 300));
const data = await p.evaluate(async () => {
  const token = localStorage.getItem("pulse.session.access");
  const res = await fetch("/api/v1/metrics/timeseries?hours=6", { headers: { authorization: `Bearer ${token}` } });
  const json = await res.json();
  return json.points.slice(0, 3).map((p) => p.bucket);
});
console.log("buckets:", data, "parsed:", data.map((d) => Date.parse(d) / 1000));
await b.close();
