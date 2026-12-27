// Manual check of the live follow against a real file: node ui/tools/check_follow.cjs (needs playwright and a built shell).
const { chromium } = require("playwright");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const file = path.join(require("node:os").tmpdir(), `run-${Date.now()}.jsonl`);
const tools = __dirname;
const server = spawn("python3", [path.join(tools, "follow.py"), file, "--port", "8799", "--quiet", "4", "--stuck", "9", "--no-open"], { stdio: "inherit" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  fs.writeFileSync(file, "");
  await sleep(1500);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1200, height: 600 } });
  const errs = [];
  p.on("pageerror", (e) => errs.push(String(e)));
  await p.goto("http://127.0.0.1:8799/?follow=1&quiet=4&stuck=9");
  const writer = spawn("python3", [path.join(tools, "fake_run.py"), file, "--silent", "13"]);
  const seen = [];
  const t0 = Date.now();
  while (Date.now() - t0 < 20000) {
    const h = await p.evaluate(() => document.querySelector(".ys")?.getAttribute("data-health"));
    if (seen[seen.length - 1] !== h) seen.push(h);
    await sleep(500);
  }
  const text = await p.locator(".ys").innerText();
  await p.screenshot({ path: "/tmp/follow.png" });
  console.log("health seen:", JSON.stringify(seen));
  console.log("status:", text.replace(/\n/g, " | "));
  console.log("page errors:", errs);
  writer.kill(); server.kill(); await b.close(); fs.unlinkSync(file);
})();
