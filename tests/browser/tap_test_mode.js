// Browser check of the tap page (run by tests/test_tap_browser.py). Usage: node tap_test_mode.js BASE_URL
// Prints one JSON line with what it saw. Uses the preinstalled Playwright and Chromium; no network beyond BASE_URL.
const { chromium } = require("playwright");

(async () => {
  const base = process.argv[2];
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const out = {};
  await page.goto(base + "/tap");
  await page.waitForSelector("#startform:not(.hidden)");
  out.before_text = await page.evaluate(() => document.body.innerText);
  out.before_has_scorebar = await page.evaluate(() => !!document.querySelector(".scorebar, #sh, #sclock, #lastplay"));
  out.test_default = await page.isChecked("#mode-test");
  await page.click("#startform button[type=submit]");
  await page.waitForSelector("#session", { state: "visible" });
  await page.waitForTimeout(2500);                       // at least one state poll
  out.test_text = await page.evaluate(() => document.body.innerText);
  out.test_html = await page.evaluate(() => document.body.innerHTML);
  out.test_has_scorebar = await page.evaluate(() => !!document.querySelector(".scorebar, #sh, #sclock, #lastplay"));
  await page.click("#sync");
  await page.waitForFunction(() => document.getElementById("syncmsg").textContent.includes("Sync logged"));
  out.after_sync_text = await page.evaluate(() => document.body.innerText);
  await page.click("#b-home");
  await page.waitForSelector("#locked:not(.hidden)");
  out.locked = await page.textContent("#locked");
  out.chips = await page.$$eval("#chips button", (bs) => bs.map((b) => b.textContent));
  await page.click("#end");
  // practice session shows the score bar
  await page.check("#mode-practice");
  await page.click("#startform button[type=submit]");
  await page.waitForSelector("#sh", { timeout: 6000 });
  out.practice_has_scorebar = true;
  out.practice_score = await page.textContent("#sh");
  await page.click("#end");
  console.log(JSON.stringify(out));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
