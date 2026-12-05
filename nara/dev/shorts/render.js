// Bizone 쇼츠 렌더러 — template.html 을 Chrome(헤드리스)으로 열어 __setTime(초) 로 한 장씩 찍고 ffmpeg 로 mp4 (2026-12-05)
//   node render.js --data <주간 JSON> --slug it --out out.mp4 [--fps 30] [--bgm 음악.mp3]
//   node render.js --data <주간 JSON> --slug it --still 1,6,10,22,26 --out 미리보기폴더   (장면 확인용 PNG)
// playwright-core 는 playwright-cli 에 딸린 것을 쓰고, 브라우저는 PC 에 깔린 Chrome
const fs = require("fs"), path = require("path"), { spawn } = require("child_process");
const PW = path.join(process.env.LOCALAPPDATA, "Programs", "node", "node_modules", "@playwright", "cli", "node_modules", "playwright-core");
const { chromium } = require(PW);
const FFMPEG = path.join(process.env.LOCALAPPDATA, "Programs", "ffmpeg", "bin", "ffmpeg.exe");
const CHROME = ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"].find(p => fs.existsSync(p));

const arg = k => { const i = process.argv.indexOf("--" + k); return i > 0 ? process.argv[i + 1] : undefined; };
const dataFile = arg("data"), slug = arg("slug"), out = arg("out"), fps = +(arg("fps") || 30), still = arg("still"), bgm = arg("bgm");
const tpl = arg("template") || "template.html";   // template.html(카드형) · template-news.html(뉴스형)
if (!dataFile || !slug || !out) { console.error("사용법: node render.js --data week.json --slug it --out out.mp4"); process.exit(2); }

(async () => {
  const raw = JSON.parse(fs.readFileSync(dataFile, "utf8"));
  const week = raw.week && raw.week.posts ? raw.week : raw;
  const post = week.posts.find(p => p.slug === slug);
  if (!post) { console.error("업종 없음: " + slug); process.exit(2); }
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 }, deviceScaleFactor: 1 });
  await page.addInitScript(d => { window.DATA = d; }, { week: { week: week.week, label: week.label, year: week.year, period: week.period }, post });
  await page.goto("file:///" + path.join(__dirname, tpl).replace(/\\/g, "/"), { waitUntil: "networkidle" });
  await page.evaluate(() => window.__ready);
  const total = await page.evaluate(() => window.__total);

  if (still) {   // 장면 확인용 PNG
    fs.mkdirSync(out, { recursive: true });
    for (const t of still.split(",").map(Number)) {
      await page.evaluate(x => window.__setTime(x), t);
      await page.screenshot({ path: path.join(out, `${slug}-${String(t).replace(".", "_")}.png`) });
    }
    await browser.close();
    console.log("still ok " + total.toFixed(1) + "s");
    return;
  }

  const n = Math.ceil(total * fps);
  const tmp = out + ".part.mp4";
  const a = ["-y", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(fps), "-i", "-"];
  if (bgm && fs.existsSync(bgm)) a.push("-i", bgm, "-filter_complex", `[1:a]volume=0.35,afade=t=out:st=${(total - 1.5).toFixed(2)}:d=1.5[a]`, "-map", "0:v", "-map", "[a]", "-shortest", "-c:a", "aac", "-b:a", "160k");
  a.push("-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", String(fps), "-movflags", "+faststart", tmp);
  const ff = spawn(FFMPEG, a, { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((res, rej) => ff.on("close", c => c === 0 ? res() : rej(new Error("ffmpeg 종료코드 " + c))));
  const started = Date.now();
  for (let i = 0; i < n; i++) {
    await page.evaluate(x => window.__setTime(x), i / fps);
    const buf = await page.screenshot({ type: "jpeg", quality: 92 });
    if (!ff.stdin.write(buf)) await new Promise(r => ff.stdin.once("drain", r));
  }
  ff.stdin.end();
  await done;
  await browser.close();
  fs.renameSync(tmp, out);
  console.log(`ok ${path.basename(out)} ${total.toFixed(1)}s ${n}프레임 ${((Date.now() - started) / 1000).toFixed(0)}초 걸림`);
})().catch(e => { console.error("실패: " + (e && e.message || e)); process.exit(1); });
