import { createRequire } from "node:module";
import assert from "node:assert/strict";
const { chromium } = createRequire(import.meta.url)("playwright");
const base = process.env.ATLAS_URL || "http://127.0.0.1:8766";
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
const errors = [];
try {
  for (const [name, width, height] of [
    ["desktop", 1440, 960],
    ["tablet", 820, 1180],
  ]) {
    const touch = name === "tablet";
    const page = await browser.newPage({
      viewport: { width, height },
      hasTouch: touch,
      permissions: ["clipboard-read", "clipboard-write"],
    });
    page.setDefaultTimeout(5000);
    page.on("pageerror", (e) => errors.push(String(e)));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });
    await page.route("**/*", (route) => {
      if (new URL(route.request().url()).origin === base)
        return route.continue();
      errors.push(route.request().url());
      return route.abort();
    });
    await page.goto(base + "/pythia");
    await page
      .getByText("7 Cluster lokal · 13.531 im damaligen GT-Lauf")
      .waitFor();
    await page.getByText("7 Treffer").waitFor();
    assert.equal(await page.locator("#results tr").count(), 7);
    if (!touch)
      await page.screenshot({
        path: "docs/pythia/desktop.png",
        fullPage: true,
      });
    await page.fill("#q", "stop");
    await page.press("#q", "Enter");
    await page.getByText("2 Treffer").waitFor();
    assert.deepEqual(await page.locator("#results a").allTextContents(), [
      "C3958",
      "C13301",
    ]);
    await page.locator(".token").first().click();
    assert.equal(
      await page.evaluate(() => navigator.clipboard.readText()),
      " stop",
    );
    for (const id of [3958, 13301]) {
      const cb = page.getByLabel("C" + id + " vergleichen");
      if (touch) await cb.tap();
      else await cb.press("Space");
    }
    await page.locator("article").nth(1).waitFor();
    await page.reload();
    await page.locator("article").nth(1).waitFor();
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    if (touch)
      await page.screenshot({ path: "docs/pythia/tablet.png", fullPage: true });
    await page.click("#md");
    assert.match(
      await page.evaluate(() => navigator.clipboard.readText()),
      /C3958.*134\/158/,
    );
    const download = page.waitForEvent("download");
    await page.selectOption("#download", "CSV");
    assert.equal((await download).suggestedFilename(), "pythia.csv");
    await page.emulateMedia({ media: "print" });
    assert.equal(await page.locator("#filters").isVisible(), false);
    await page.emulateMedia({ media: "screen" });
    await page.click("#lab");
    await page.locator("#experiment").waitFor();
    await page.close();
    console.log(name, "OK");
  }
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
