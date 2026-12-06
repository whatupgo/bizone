// 원픽 카드뉴스 '조달 위클리' 렌더러 — template.html 을 Chrome(헤드리스)으로 열어 8장을 1080×1350 PNG 로 (2026-12-07)
//   node cards.js --data ..\shorts\out\<주>\_week.json --out <폴더>
// 업종별 입찰 팁은 nara\weekly.py 의 SECTORS 에서 읽음. 제N호 = 2026-11-30 주가 제1호
const fs = require("fs"), path = require("path");
const PW = path.join(process.env.LOCALAPPDATA, "Programs", "node", "node_modules", "@playwright", "cli", "node_modules", "playwright-core");
const { chromium } = require(PW);
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].find(p => fs.existsSync(p));

const arg = k => { const i = process.argv.indexOf("--" + k); return i > 0 ? process.argv[i + 1] : undefined; };
const dataFile = arg("data"), out = arg("out");
if (!dataFile || !out) { console.error("사용법: node cards.js --data week.json --out 폴더"); process.exit(2); }

function tips() {
  const src = fs.readFileSync(path.join(__dirname, "..", "..", "weekly.py"), "utf8");
  const t = {}, re = /"slug":\s*"([a-z]+)"[\s\S]*?"tip":\s*"([^"]+)"/g;
  let m; while ((m = re.exec(src))) t[m[1]] = m[2];
  return t;
}

(async () => {
  const raw = JSON.parse(fs.readFileSync(dataFile, "utf8"));
  const week = raw.week && raw.week.posts ? raw.week : raw;
  const ymd = s => new Date(s.slice(0, 4) + "-" + s.slice(4, 6) + "-" + s.slice(6) + "T00:00:00Z");
  const issue = Math.round((ymd(week.week) - ymd("20261130")) / (7 * 864e5)) + 1;
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await browser.newPage({ viewport: { width: 1080, height: 1350 }, deviceScaleFactor: 1 });
  await page.addInitScript(d => { window.DATA = d; }, { week, tips: tips(), issue });
  await page.goto("file:///" + path.join(__dirname, "template.html").replace(/\\/g, "/"), { waitUntil: "networkidle" });
  for (let n = 1; n <= 8; n++) {
    await page.evaluate(x => window.__page(x), n);
    await page.waitForTimeout(150);
    await page.screenshot({ path: path.join(out, `card-${String(n).padStart(2, "0")}.png`) });
  }
  await browser.close();
  console.log(`ok 제${issue}호 ${week.year}년 ${week.label} → ${out}`);
})().catch(e => { console.error(e); process.exit(1); });
