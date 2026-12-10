#!/usr/bin/env node
/** Phase 5 portal smoke: Analytics, Caller Admin, Caller against refreshed stack. */
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import pw from "/tmp/node_modules/playwright-core/index.js";
const { chromium } = pw;
const CHROME =
  process.env.PLAYWRIGHT_CHROMIUM_PATH ||
  "/home/mayank/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome";

const ROOT = dirname(dirname(dirname(dirname(fileURLToPath(import.meta.url)))));
const PRIVATE = join(ROOT, ".phase5-private");
const REPORTS = join(ROOT, "reports/legacy-phase-5");
const settings = JSON.parse(readFileSync(join(PRIVATE, "settings.json"), "utf8"));
const { ports, users, password } = settings;
const FE = process.env.PHASE5_FE_BASE || `http://127.0.0.1:${ports.frontend}`;
const useDist = existsSync(join(PRIVATE, "frontend-dist/index.html"));
const base = useDist && process.env.PHASE5_FE_BASE ? process.env.PHASE5_FE_BASE : FE;

async function signIn(page, username) {
  await page.goto(`${base}/login`, { waitUntil: "networkidle", timeout: 60000 });
  await page.waitForSelector('input[name="username"], input#username, label:has-text("Username")', {
    timeout: 30000,
  });
  const user = page.locator('input[name="username"], input#username, input[type="text"]').first();
  const pass = page.locator('input[name="password"], input#password, input[type="password"]').first();
  await user.fill(username);
  await pass.fill(password);
  await page.getByRole("button", { name: /sign in|log in|login/i }).first().click();
  await page.waitForFunction(() => !/sign in|verifying session/i.test(document.body?.innerText || ""), {
    timeout: 45000,
  }).catch(() => {});
  await page.waitForTimeout(1500);
}

async function main() {
  mkdirSync(REPORTS, { recursive: true });
  const t0 = Date.now();
  const checks = [];
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));

  try {
    await signIn(page, users.analytics.username);
    await page.goto(`${base}/analytics`, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(3000);
    let text = await page.locator("body").innerText();
    let pass = /district|election|booth|turnout|constituenc|kpi|analytics/i.test(text);
    checks.push({ name: "analytics_portal", status: pass ? "PASS" : "FAIL", sample: text.slice(0, 180) });
    if (!pass) throw new Error("analytics portal smoke failed");

    await ctx.clearCookies();
    await page.evaluate(() => {
      try {
        sessionStorage.clear();
        localStorage.clear();
      } catch {}
    });
    await signIn(page, users.admin.username);
    await page.goto(`${base}/caller/admin`, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(3000);
    text = await page.locator("body").innerText();
    pass = /activity|contact|admin|caller|sampark|report/i.test(text);
    checks.push({ name: "caller_admin_portal", status: pass ? "PASS" : "FAIL", sample: text.slice(0, 180) });
    if (!pass) throw new Error("caller admin smoke failed");

    await ctx.clearCookies();
    await page.evaluate(() => {
      try {
        sessionStorage.clear();
        localStorage.clear();
      } catch {}
    });
    await signIn(page, users.caller.username);
    await page.goto(`${base}/caller/workspace`, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(3000);
    text = await page.locator("body").innerText();
    pass = /contact|call|workspace|directory|sampark|village|booth/i.test(text);
    checks.push({ name: "caller_workspace", status: pass ? "PASS" : "FAIL", sample: text.slice(0, 180) });
    if (!pass) throw new Error("caller workspace smoke failed");

    checks.push({
      name: "page_errors",
      status: errors.length === 0 ? "PASS" : "FAIL",
      detail: errors.slice(0, 8),
    });
    if (errors.length) throw new Error(errors[0]);
  } finally {
    await browser.close();
  }

  const out = {
    status: "PASS",
    seconds: (Date.now() - t0) / 1000,
    frontend: base,
    production_build_available: useDist,
    checks,
  };
  writeFileSync(join(REPORTS, "browser-smoke.json"), JSON.stringify(out, null, 2) + "\n");
  console.log(JSON.stringify(out));
}

main().catch((err) => {
  const out = { status: "FAIL", error: String(err).slice(0, 800) };
  writeFileSync(join(REPORTS, "browser-smoke.json"), JSON.stringify(out, null, 2) + "\n");
  console.error(JSON.stringify(out));
  process.exit(1);
});
