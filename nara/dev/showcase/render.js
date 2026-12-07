// 원픽 홍보 이미지 렌더러 (2026-12-07) — 낙찰 축하 카드(congrats.html)·월간 조달시장 동향(monthly.html)
//   node render.js --template congrats.html --data data.json --out <폴더> [--prefix card]
// 템플릿은 window.DATA 를 읽고 window.PAGES(장 수)·window.SIZE([가로,세로])·window.__page(n) 을 만든다.
const fs = require("fs"), path = require("path");
const PW = path.join(process.env.LOCALAPPDATA, "Programs", "node", "node_modules", "@playwright", "cli", "node_modules", "playwright-core");
const { chromium } = require(PW);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].find(p => fs.existsSync(p));

const arg = k => { const i = process.argv.indexOf("--" + k); return i > 0 ? process.argv[i + 1] : undefined; };
const tpl = arg("template"), dataFile = arg("data"), out = arg("out"), prefix = arg("prefix") || "card";
if (!tpl || !dataFile || !out) { console.error("사용법: node render.js --template x.html --data d.json --out 폴더"); process.exit(2); }

(async () => {
  const raw = JSON.parse(fs.readFileSync(dataFile, "utf8").replace(/^\uFEFF/, ""));
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await browser.newPage({ viewport: { width: 1080, height: 1350 }, deviceScaleFactor: 1 });
  await page.addInitScript(d => { window.DATA = d; }, raw);
  await page.goto("file:///" + path.join(__dirname, tpl).replace(/\\/g, "/"), { waitUntil: "networkidle" });
  const [w, h] = await page.evaluate(() => window.SIZE || [1080, 1350]);
  await page.setViewportSize({ width: w, height: h });
  const n = await page.evaluate(() => window.PAGES);
  const files = [];
  for (let i = 1; i <= n; i++) {
    await page.evaluate(x => window.__page(x), i);
    await page.waitForTimeout(200);
    const f = n === 1 ? `${prefix}.png` : `${prefix}-${String(i).padStart(2, "0")}.png`;
    await page.screenshot({ path: path.join(out, f) });
    files.push(f);
  }
  await browser.close();
  console.log(`ok ${files.length}장 → ${out}`);
})().catch(e => { console.error(e); process.exit(1); });
