// 新しい画面の E2E と写し。
//
// 稼働中の Add-on には触らない。別ポートで fake worker の SonicForge を起こしておき、そこへ向ける:
//
//   SONICFORGE_ENABLE_FAKE=1 SONICFORGE_DATA_DIR=<空のフォルダ> SONICFORGE_PORT=19140 PYTHONPATH=backend python -m sonicforge serve
//   node scripts/ui_e2e.mjs --base http://127.0.0.1:19140/ --out <写しの置き場> [--host http://127.0.0.1:19141/host.html]
//
// playwright はリポジトリ直下の node_modules（ControlDeck の frontend/node_modules への symlink）から読み、
// ブラウザは PLAYWRIGHT_BROWSERS_PATH にあるものを使う。**`playwright install` はしない**（共有の置き場の他の版を消す）。
// --host は、ControlDeck の橋をまねる親ページ（scripts/ui_e2e_host.html を静的に配ったもの）。渡すと埋め込みの確認も行う。
import { mkdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const require = createRequire(join(root, "frontend/build.mjs"));
const { chromium } = require("playwright");

const arg = (name, fallback = "") => { const index = process.argv.indexOf(`--${name}`); return index >= 0 ? process.argv[index + 1] : fallback; };
const base = arg("base", "http://127.0.0.1:19140/");
const out = arg("out", join(root, "ui-e2e-shots"));
const hostPage = arg("host");
const only = arg("only"); // main / waits / matrix / host / voices のどれか 1 つだけ走らせる（作業中の確認用）
const run = (name) => !only || only === name;
mkdirSync(out, { recursive: true });

const failures = [];
const passes = [];
const check = (name, ok, detail = "") => { (ok ? passes : failures).push(name + (detail ? ` — ${detail}` : "")); if (!ok) console.log("FAIL", name, detail); };
const WAV = join(out, "fixture.wav");
{ // 文字起こしに渡す 0.5 秒の音。
  const { writeFileSync } = await import("node:fs");
  const rate = 16000, n = rate / 2, buffer = Buffer.alloc(44 + n * 2);
  buffer.write("RIFF", 0); buffer.writeUInt32LE(36 + n * 2, 4); buffer.write("WAVEfmt ", 8); buffer.writeUInt32LE(16, 16); buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22); buffer.writeUInt32LE(rate, 24); buffer.writeUInt32LE(rate * 2, 28); buffer.writeUInt16LE(2, 32); buffer.writeUInt16LE(16, 34);
  buffer.write("data", 36); buffer.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i += 1) buffer.writeInt16LE(Math.round(Math.sin(i / 8) * 8000), 44 + i * 2);
  writeFileSync(WAV, buffer);
}

const browser = await chromium.launch({ executablePath: arg("executable") || undefined });

async function open({ width, height, scheme, locale, url = base }) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, locale: locale === "en" ? "en-US" : "ja-JP" });
  const page = await context.newPage();
  const errors = [];
  page.on("console", (message) => { if (message.type() === "error" && !/Failed to load resource|WebSocket/.test(message.text())) errors.push(message.text().slice(0, 200)); });
  page.on("pageerror", (error) => errors.push(String(error).slice(0, 300)));
  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForSelector("#app[aria-busy='false']", { timeout: 10000 });
  await page.waitForTimeout(400);
  return { context, page, errors };
}

/** 横にはみ出していないか。ページ全体と、画面より広い要素の両方を見る。 */
async function fits(page, label) {
  const result = await page.evaluate(() => {
    const width = window.innerWidth;
    const wide = [...document.querySelectorAll("body *")].filter((node) => {
      const rect = node.getBoundingClientRect();
      if (!rect.width || !rect.height) return false;
      // 横へ送れる帯（入口の並び・表）の中身は、帯の外へ出ていなければよい。
      if (node.closest(".fk-purposes, .fk-table-wrap, .fk-tabs[data-scroll], .fk-segments, .fk-track")) return false;
      return rect.right > width + 1 || rect.left < -1;
    }).slice(0, 3).map((node) => `${node.tagName.toLowerCase()}.${String(node.className).slice(0, 40)}`);
    return { overflow: document.documentElement.scrollWidth - width, wide };
  });
  check(`はみ出しなし: ${label}`, result.overflow <= 0 && result.wide.length === 0, JSON.stringify(result));
}

async function shot(page, name, { full = true } = {}) {
  await page.waitForTimeout(250);
  await page.screenshot({ path: join(out, `${name}.png`), fullPage: full });
}
const purpose = (page, id) => page.click(`[data-purpose="${id}"]`);
const nav = (page, id) => page.click(`[data-nav="${id}"]`);
const expertOn = async (page, on) => { if ((await page.getAttribute("[data-fk-expert]", "data-fk-expert")) !== (on ? "on" : "off")) await page.click("[data-fk-expert]"); await page.waitForTimeout(200); };
const waitResult = (page) => page.waitForSelector("[data-result]", { timeout: 20000 });
const api = async (path, init) => (await fetch(new URL(`addon/v1${path}`, base), init)).json();

/* ── 1. 単体表示・PC・日本語: 操作を通しで確かめる ───────────────────── */
if (run("main")) {
  await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, purpose: "speak", locale: "" }) });
  const { context, page, errors } = await open({ width: 1280, height: 860, scheme: "light", locale: "ja" });
  const tag = "pc-light-ja";
  check("入口は 6 つ（エキスパート切）", (await page.locator("[data-purpose]").count()) === 6);
  check("隠した入口の案内がある", (await page.locator("[data-fk-expert-more]").count()) === 1);
  await shot(page, `01-作る-話す-${tag}`);

  // 話す
  await page.getByRole("radio", { name: "日本語", exact: true }).click();
  await page.fill("#speak-text", "こんにちは。新しい画面から読み上げています。");
  const speakRequest = page.waitForRequest((request) => request.url().endsWith("/addon/v1/tasks") && request.method() === "POST");
  await page.click("[data-form='speak'] [data-submit]");
  const speakBody = (await speakRequest).postDataJSON();
  check("話す: Irodori へ日本語の読み上げを送る", speakBody.routing.engine === "tts.irodori" && speakBody.content_language === "ja" && speakBody.task === "speech.tts.synthesize");
  await waitResult(page);
  check("話す: 結果に再生とダウンロードが出る", (await page.locator("[data-result] audio").count()) === 1 && (await page.locator("[data-result] button").count()) >= 2);
  await shot(page, `02-作る-話す-結果-${tag}`);

  // 空の入力は送らない
  await page.fill("#speak-text", "");
  await page.click("[data-form='speak'] [data-submit]");
  check("話す: 空の文章は送らずに知らせる", (await page.locator("[data-form='speak'] [role='alert']").count()) === 1);

  // 声
  await purpose(page, "voices");
  await shot(page, `03-作る-声-${tag}`);
  await page.click("[data-new-voice]");
  await page.waitForSelector("dialog[open]");
  await shot(page, `04-声を作る-シート-${tag}`, { full: false });
  await page.fill("#voice-name", "ナレーター");
  await page.fill("#voice-instruction", "落ち着いた女性のナレーター");
  const voiceRequest = page.waitForRequest((request) => request.url().endsWith("/addon/v1/voices") && request.method() === "POST");
  await page.click("[data-voice-save]");
  const voiceBody = (await voiceRequest).postDataJSON();
  check("声: 日本語 Irodori のデザインだけを設定する", voiceBody.engine_id === "tts.irodori" && voiceBody.source_type === "design" && voiceBody.languages.join() === "ja");
  await page.waitForSelector("[data-use-voice]", { timeout: 10000 });
  check("声: 作った声が一覧に出る", (await page.locator("[data-use-voice]").count()) >= 1);
  await page.click("[data-use-voice]");
  check("声: 「この声で話す」で話す画面の声に入る", (await page.inputValue("#speak-voice")).startsWith("voice:"));
  await shot(page, `05-作る-話す-声を選択-${tag}`);
  await page.getByRole("radio", { name: "英語", exact: true }).click();
  await page.fill("#speak-text", "Hello. This is the built-in English voice.");
  const speakSubmit = page.locator("[data-form='speak'] [data-submit]");
  check("話す: 英語を選んでも既存の声は黙って変えない", (await page.inputValue("#speak-voice")).startsWith("voice:") && await speakSubmit.isDisabled());
  await page.getByRole("button", { name: "英語の内蔵の声に切り替える", exact: true }).click();
  check("話す: ユーザーが内蔵声を選んだ場合だけ解除", await page.inputValue("#speak-voice") === "");
  const englishRequest = page.waitForRequest((request) => request.url().endsWith("/addon/v1/tasks") && request.method() === "POST");
  await speakSubmit.click();
  const englishBody = (await englishRequest).postDataJSON();
  check("話す: Supertonic CPUへ英語と内蔵声の指定を送る", englishBody.routing.engine === "tts.supertonic" && englishBody.routing.device === "cpu" && englishBody.content_language === "en" && !englishBody.input.voice_id);
  await waitResult(page);


  // 文字起こし
  await purpose(page, "transcribe");
  await page.setInputFiles("[data-form='transcribe'] input[type=file]", WAV);
  await page.waitForFunction(() => document.querySelector("[data-audio-input] [role='status']")?.textContent?.includes("fixture"), null, { timeout: 10000 });
  await shot(page, `06-作る-文字起こし-${tag}`);
  await page.click("[data-form='transcribe'] [data-submit]");
  await page.waitForSelector("[data-result] [data-transcript]", { timeout: 20000 });
  check("文字起こし: 結果の文字が出る", ((await page.textContent("[data-transcript]")) || "").length > 0);
  await shot(page, `07-作る-文字起こし-結果-${tag}`);

  // 効果音: UI の種類は以前 1 秒を送って断られていた。2 秒以上で送る。
  await purpose(page, "sfx");
  await page.fill("#sfx-prompt", "決定ボタンを押した音");
  await page.click("[role='radio']:has-text('UI')");
  const sfxRequest = page.waitForRequest((request) => request.url().endsWith("/addon/v1/tasks") && request.method() === "POST");
  await page.click("[data-form='sfx'] [data-submit]");
  const sfxBody = (await sfxRequest).postDataJSON();
  check("効果音: 長さは 2 秒以上で送る", sfxBody.input.duration_sec >= 2, `duration_sec=${sfxBody.input.duration_sec}`);
  check("効果音: 種類の説明を同じ言語で足す", sfxBody.input.prompt.includes("ユーザーインターフェース"));
  await waitResult(page);
  await shot(page, `08-作る-効果音-結果-${tag}`);

  // 音楽: 歌ありで歌詞が空なら送らない
  await purpose(page, "music");
  await page.fill("#music-prompt", "夜の街を歩くような、落ち着いたシンセのBGM");
  await page.click("[role='radio']:has-text('歌あり')");
  await page.click("[data-form='music'] [data-submit]");
  check("音楽: 歌ありで歌詞が空なら送らずに知らせる", ((await page.textContent("[data-form='music'] [role='alert']")) || "").includes("歌詞"));
  await shot(page, `09-作る-音楽-歌詞が要る-${tag}`);
  await page.click("[role='radio']:has-text('歌なし')");
  await page.click("[data-form='music'] [data-submit]");
  await waitResult(page);

  // エキスパート: 入口が増え、細かい設定が出る。サーバーに覚える。
  await expertOn(page, true);
  check("エキスパート: 入口が 9 つになる", (await page.locator("[data-purpose]").count()) === 9);
  check("エキスパート: 細かい設定が DOM に出る", (await page.locator("[data-fk-expert-block]").count()) >= 1);
  await shot(page, `10-作る-音楽-エキスパート-${tag}`);
  await page.waitForTimeout(700);
  check("エキスパート: サーバー側の好みに保存される", (await api("/ui/preferences")).expert === true);
  for (const id of ["chat", "batch", "pipeline"]) {
    await purpose(page, id);
    await page.waitForTimeout(200);
    await shot(page, `11-作る-${id}-エキスパート-${tag}`);
  }
  await purpose(page, "speak");
  await shot(page, `12-作る-話す-エキスパート-${tag}`);
  await page.reload({ waitUntil: "networkidle" });
  await page.waitForSelector("#app[aria-busy='false']");
  await page.waitForTimeout(600);
  check("読み込み直してもエキスパートのまま（localStorage ではなくサーバーが覚える）", (await page.getAttribute("[data-fk-expert]", "data-fk-expert")) === "on");
  await expertOn(page, false);
  check("エキスパートを切ると細かい設定は DOM から外れる", (await page.locator("[data-fk-expert-block]").count()) === 0);

  // ライブラリ
  await nav(page, "library");
  await page.waitForSelector("[data-asset-id]");
  // 押されるまで <audio> そのものを作らない（preload="none" は iOS で守られないことがある）。
  check("ライブラリ: 一覧を開いただけでは音を取りに行かない", (await page.locator("[data-fk-asset-grid] audio").count()) === 0);
  await page.locator("[data-asset-id] [data-fk-play]").first().click();
  await page.waitForTimeout(300);
  check("ライブラリ: 再生を押したら、その 1 件だけ読み込む", (await page.locator("[data-fk-asset-grid] audio[src*='/content']").count()) === 1);
  const before = await page.locator("[data-asset-id]").count();
  await shot(page, `20-ライブラリ-${tag}`);
  check("ライブラリ: 何を作ったかが見出しに出る", ((await page.textContent("[data-asset-id] .fk-asset-title")) || "").length > 3);
  await page.locator("[data-asset-id] [aria-haspopup='menu']").first().click();
  await page.waitForSelector("[data-fk-menu]");
  const menuBox = await page.locator("[data-fk-menu]").boundingBox();
  const buttonBox = await page.locator("[data-asset-id] [aria-haspopup='menu']").first().boundingBox();
  check("メニューは押した場所に出る", Math.abs(menuBox.x - (buttonBox.x + buttonBox.width / 2)) < 320 && Math.abs(menuBox.y - (buttonBox.y + buttonBox.height / 2)) < 60, JSON.stringify({ menuBox, buttonBox }));
  await shot(page, `21-ライブラリ-メニュー-${tag}`, { full: false });
  await page.click("[data-menu-item='details']");
  await page.waitForSelector("dialog[open] .fk-facts");
  await shot(page, `22-詳細-シート-${tag}`, { full: false });
  await page.keyboard.press("Escape");
  await page.locator("[data-asset-id] [aria-haspopup='menu']").first().click();
  await page.click("[data-menu-item='export']");
  await page.waitForSelector("dialog[open] #export-profile");
  await shot(page, `23-書き出し-シート-${tag}`, { full: false });
  check("書き出し: 単体表示では ControlDeck のプロジェクトを選べない", await page.locator("dialog[open] [role='radio']").nth(1).isDisabled());
  await page.keyboard.press("Escape");
  // 削除（1 件・確認つき）
  await page.locator("[data-asset-id] [aria-haspopup='menu']").first().click();
  await page.click("[data-menu-item='delete']");
  await page.waitForSelector("dialog[open] [data-fk-confirm]");
  await shot(page, `24-削除の確認-${tag}`, { full: false });
  await page.click("[data-fk-confirm]");
  await page.waitForFunction((count) => document.querySelectorAll("[data-asset-id]").length === count - 1, before, { timeout: 10000 });
  check("ライブラリ: 1 件を削除できる", true);
  // まとめて選んで削除
  await page.click("[data-select-toggle]");
  await page.locator("[data-asset-id]").nth(0).click();
  await page.locator("[data-asset-id]").nth(1).click();
  await shot(page, `25-ライブラリ-選択-${tag}`);
  await page.click("[data-bulk-delete]");
  await page.click("[data-fk-confirm]");
  await page.waitForFunction((count) => document.querySelectorAll("[data-asset-id]").length === count - 3, before, { timeout: 10000 });
  check("ライブラリ: まとめて削除できる", true);

  // 状況
  await nav(page, "activity");
  await page.waitForTimeout(300);
  await shot(page, `30-状況-${tag}`);

  // 設定
  await nav(page, "settings");
  await page.waitForTimeout(400);
  await shot(page, `40-設定-${tag}`);
  await expertOn(page, true);
  await shot(page, `41-設定-エキスパート-${tag}`);
  await expertOn(page, false);
  await fits(page, tag);
  check(`コンソールの誤りなし: ${tag}`, errors.length === 0, errors.join(" | "));
  await context.close();
  // 後片付け: この試験で作った声を消す。
  for (const voice of (await api("/voices")).voices || []) {
    if (voice.name === "ナレーター") await fetch(new URL(`addon/v1/voices/${encodeURIComponent(voice.id)}`, base), { method: "DELETE" });
  }
}

/* ── 2. 待ち・失敗の見せ方（サーバーの返事を差し替えて確かめる） ──────── */
if (run("waits")) {
  const now = new Date().toISOString();
  const fake = [
    { id: "job:wait-gpu", task: "music.generate", state: "running", progress: 0.02, summary: "夜の街を歩くような、落ち着いたシンセのBGM", cancel_requested: false, error_code: null, error_message: null, created_at: now, updated_at: now,
      result: { message: "Waiting for GPU", wait: { reason: "yield_minimum_uptime", queue_position: 2, eta_sec: 95, eta_confidence: "estimated", blocking: ["llm", "media-forge"] } } },
    { id: "job:wait-local", task: "audio.sfx.generate", state: "running", progress: 0.01, summary: "金属の扉が重く閉まる", cancel_requested: false, error_code: null, error_message: null, created_at: now, updated_at: now,
      result: { wait: { reason: "local_queue", queue_position: 1 } } },
    { id: "job:run", task: "speech.tts.synthesize", state: "running", progress: 0.55, summary: "こんにちは。今日はいい天気ですね。", cancel_requested: false, error_code: null, error_message: null, created_at: now, updated_at: now, result: { message: "Synthesizing" } },
    { id: "job:expired", task: "music.generate", state: "failed", progress: 1, summary: "壮大なオーケストラ", cancel_requested: false, error_code: "resource_wait_expired", error_message: "The wait for a GPU lease timed out before it was granted", created_at: now, updated_at: now, result: {} },
    { id: "job:worker", task: "audio.sfx.generate", state: "failed", progress: 1, summary: "雨の音", cancel_requested: false, error_code: "worker_failed", error_message: "RuntimeError: CUDA out of memory at /opt/x/y.py", created_at: now, updated_at: now, result: {} },
    { id: "job:unreach", task: "speech.asr.transcribe", state: "failed", progress: 1, summary: "", cancel_requested: false, error_code: "host_unreachable", error_message: "ControlDeck Host API is unreachable", created_at: now, updated_at: now, result: {} },
  ];
  for (const [locale, scheme, width, height] of [["ja", "light", 1280, 860], ["ja", "dark", 320, 700], ["en", "light", 1280, 860]]) {
    await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, locale: "" }) });
    const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, locale: locale === "en" ? "en-US" : "ja-JP" });
    const page = await context.newPage();
    await page.route("**/addon/v1/jobs?**", (route) => route.fulfill({ json: { jobs: fake } }));
    await page.route("**/addon/v1/jobs/job%3A**", (route) => { const id = decodeURIComponent(route.request().url().split("/jobs/")[1]); route.fulfill({ json: fake.find((job) => job.id === id) || fake[0] }); });
    await page.goto(base, { waitUntil: "networkidle" });
    await page.waitForSelector("#app[aria-busy='false']");
    await page.waitForSelector("[data-fk-mini]");
    const tag = `${width === 320 ? "320" : "pc"}-${scheme}-${locale}`;
    await shot(page, `50-待ち-下の帯-${tag}`, { full: false });
    await nav(page, "activity");
    await page.waitForSelector("[data-fk-wait]");
    const text = await page.textContent("main");
    check(`待ち: 生の英語・enum を出さない (${tag})`, !/Waiting for GPU|yield_minimum_uptime|local_queue|queue_position|device_busy/.test(text));
    check(`待ち: 理由・順番・見込み・使用中の相手が出る (${tag})`, locale === "ja"
      ? /最低常駐時間/.test(text) && /順番: 2 番目/.test(text) && /見込み/.test(text) && /言語モデル/.test(text) && /MediaForge/.test(text)
      : /minimum resident time/.test(text) && /Position: 2/.test(text) && /Estimated/.test(text));
    check(`待ち: Add-on の中の順番待ちを区別して出す (${tag})`, locale === "ja" ? /この Add-on の前の処理/.test(text) : /previous job/.test(text));
    check(`失敗: 順番待ちの時間切れを「届かない」と区別する (${tag})`, locale === "ja" ? /順番待ちが時間切れ/.test(text) : /timed out/.test(text));
    check(`失敗: 内部の例外文を出さない (${tag})`, !/CUDA out of memory|\/opt\/x/.test(text));
    check(`進捗: worker の英語をそのまま出さない (${tag})`, !/Synthesizing(?!\s*speech)/.test(text) || locale === "en");
    await fits(page, `待ち ${tag}`);
    await shot(page, `51-待ちと失敗-状況-${tag}`);
    await context.close();
  }
}

/* ── 3. 幅・配色・言語の組み合わせで主な画面を写す ───────────────────── */
for (const [width, height, scheme, locale] of !run("matrix") ? [] : [[320, 700, "light", "ja"], [320, 700, "dark", "ja"], [1280, 860, "dark", "ja"], [1280, 860, "light", "en"], [320, 700, "light", "en"], [390, 844, "dark", "en"]]) {
  await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, purpose: "speak", locale: "" }) });
  const { context, page, errors } = await open({ width, height, scheme, locale });
  const tag = `${width === 1280 ? "pc" : width}-${scheme}-${locale}`;
  const small = width < 720;
  for (const id of ["speak", "voices", "transcribe", "meeting", "sfx", "music"]) {
    await purpose(page, id);
    await page.waitForTimeout(150);
    await fits(page, `${id} ${tag}`);
    await shot(page, `60-作る-${id}-${tag}`, { full: !small });
    if (small) { await page.evaluate(() => window.scrollTo(0, 520)); await shot(page, `60-作る-${id}-${tag}-下`, { full: false }); await page.evaluate(() => window.scrollTo(0, 0)); }
  }
  await purpose(page, "voices");
  await page.click("[data-new-voice]");
  await page.waitForSelector("dialog[open]");
  await page.click("dialog[open] [role='radio'] >> nth=1");
  await fits(page, `声のシート ${tag}`);
  await shot(page, `61-声を作る-複製-${tag}`, { full: false });
  await page.keyboard.press("Escape");
  await expertOn(page, true);
  for (const id of ["speak", "music", "chat", "batch", "pipeline"]) {
    await purpose(page, id);
    await page.waitForTimeout(150);
    await fits(page, `${id} エキスパート ${tag}`);
    await shot(page, `62-作る-${id}-エキスパート-${tag}`, { full: !small });
  }
  await expertOn(page, false);
  await nav(page, "library");
  await page.waitForTimeout(400);
  await fits(page, `ライブラリ ${tag}`);
  await shot(page, `63-ライブラリ-${tag}`, { full: !small });
  if ((await page.locator("[data-asset-id] [aria-haspopup='menu']").count()) > 0) {
    await page.locator("[data-asset-id] [aria-haspopup='menu']").first().click();
    await page.click("[data-menu-item='export']");
    await page.waitForSelector("dialog[open] #export-profile");
    await fits(page, `書き出し ${tag}`);
    await shot(page, `64-書き出し-${tag}`, { full: false });
    await page.keyboard.press("Escape");
  }
  await nav(page, "activity");
  await page.waitForTimeout(300);
  await fits(page, `状況 ${tag}`);
  await shot(page, `65-状況-${tag}`, { full: !small });
  await nav(page, "settings");
  await page.waitForTimeout(400);
  await fits(page, `設定 ${tag}`);
  await shot(page, `66-設定-${tag}`, { full: !small });
  await expertOn(page, true);
  await fits(page, `設定 エキスパート ${tag}`);
  await shot(page, `67-設定-エキスパート-${tag}`);
  await expertOn(page, false);
  if (locale === "en") check(`英語: 日本語が残っていない（設定） ${tag}`, !/[぀-ヿ]/.test((await page.textContent("main")).replace("日本語", "")));
  check(`コンソールの誤りなし: ${tag}`, errors.length === 0, errors.join(" | "));
  await context.close();
}

/* ── 4. ControlDeck の中（橋をまねた親ページ） ───────────────────────── */
if (hostPage && run("host")) {
  await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, purpose: "speak", locale: "" }) });
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, colorScheme: "light", locale: "ja-JP" });
  const outer = await context.newPage();
  const target = `${hostPage}?scheme=dark&accent=%23f97316&locale=ja&radius_md=6&radius_sm=4&density=compact&motion=reduce&unit=3&src=${encodeURIComponent(base)}`;
  await outer.goto(target, { waitUntil: "networkidle" });
  const page = outer.frames().find((frame) => frame.url().startsWith(base));
  await page.waitForSelector("#app[aria-busy='false']");
  await outer.waitForTimeout(500);
  const tokens = await page.evaluate(() => {
    const style = getComputedStyle(document.documentElement);
    return { accent: style.getPropertyValue("--fk-accent").trim(), bg: style.getPropertyValue("--fk-bg").trim(), radius: style.getPropertyValue("--fk-radius").trim(), radiusSm: style.getPropertyValue("--fk-radius-sm").trim(),
      unit: style.getPropertyValue("--fk-unit").trim(), control: style.getPropertyValue("--fk-control").trim(), motion: style.getPropertyValue("--fk-motion").trim(),
      scheme: document.documentElement.dataset.fkScheme, density: document.documentElement.dataset.fkDensity, bridge: document.documentElement.dataset.bridge };
  });
  check("ホストのテーマ: 6 色・radius・radius_sm・spacing_unit・density・motion を全部使う",
    tokens.accent === "#f97316" && tokens.bg === "#09090b" && tokens.radius === "6px" && tokens.radiusSm === "4px" && tokens.unit === "3px" && tokens.control === "36px" && tokens.motion === "0ms" && tokens.scheme === "dark" && tokens.bridge === "ready", JSON.stringify(tokens));
  await outer.screenshot({ path: join(out, "70-ControlDeckの中-ダーク-橙-compact.png") });
  const calls = () => outer.evaluate(() => window.__calls);
  check("橋: タイトルを伝える", (await calls()).some((call) => call.method === "host.title.set"));

  // ホストのマイク（不透明 origin では自分で開けない）で録って文字起こしへ
  await page.click("[data-purpose='transcribe']");
  await page.click("[data-audio-input] button >> nth=0");
  await outer.waitForTimeout(700);
  await page.click("[data-audio-input] button >> nth=0");
  await page.waitForFunction(() => document.querySelector("[data-audio-input] [role='status']")?.textContent?.includes("recording"), null, { timeout: 10000 });
  check("橋: 録音はホストのマイクを使う", (await calls()).some((call) => call.method === "host.audio.record.start") && (await calls()).some((call) => call.method === "host.audio.record.stop"));

  // 書き出し先を ControlDeck で選ぶ: 名前は単数形の host.file.export、suggested_name は空にしない
  // 本編の削除で資産が空になっているので、ここで 1 件作ってから開く。
  await page.click("[data-purpose='speak']");
  await page.fill("#speak-text", "書き出し先の確認用です。");
  await page.click("[data-form='speak'] [data-submit]");
  await waitResult(page);
  await page.click("[data-nav='library']");
  await page.waitForSelector("[data-asset-id]");
  await page.locator("[data-asset-id] [aria-haspopup='menu']").first().click();
  await page.click("[data-menu-item='export']");
  await page.waitForSelector("dialog[open] #export-profile");
  await page.click("dialog[open] [role='radio'] >> nth=1");
  await outer.screenshot({ path: join(out, "71-ControlDeckの中-書き出し先を選ぶ.png") });
  const exportRequest = outer.waitForRequest((request) => /\/assets\/.+\/export$/.test(request.url()) && request.method() === "POST");
  await page.click("[data-export-confirm]");
  const exportBody = (await exportRequest).postDataJSON();
  const exportCalls = (await calls()).filter((call) => call.method.includes("export"));
  check("橋: 書き出しは host.file.export（単数形）で呼ぶ", exportCalls.length === 1 && exportCalls[0].method === "host.file.export", JSON.stringify(exportCalls));
  check("橋: suggested_name を空で送らない", typeof exportCalls[0]?.params?.suggested_name === "string" && exportCalls[0].params.suggested_name.length > 0);
  check("書き出し: 選んだ先の grant をサーバーへ渡す", exportBody.project_output_grant === "grant:harness-export");
  await outer.waitForTimeout(500);
  await outer.keyboard.press("Escape").catch(() => {});

  // 言語: ControlDeck が変えたら従う。自分で選んだら保つ。
  await outer.evaluate(() => window.__event("locale.changed", { locale: "en" }));
  await outer.waitForTimeout(300);
  check("言語: ControlDeck の変更に従う", (await page.textContent("[data-nav='library']")).includes("Library"));
  await outer.evaluate(() => window.__event("theme.changed", { color_scheme: "light", bg: "#fafafa", surface: "#ffffff", text: "#18181b", border: "#e4e4e7", muted: "#71717a", accent: "#e11d48", radius_md: 12, radius_sm: 8, spacing_unit: 4, density: "comfortable", motion_reduced: false }));
  await outer.waitForTimeout(300);
  check("テーマ: 途中の変更に従う", (await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--fk-accent").trim())) === "#e11d48");
  await outer.screenshot({ path: join(out, "72-ControlDeckの中-ライト-英語-rose.png") });

  // エキスパートの会議: ホストのマイクで録る導線が出る
  await page.click("[data-fk-expert]");
  await page.click("[data-nav='create']");
  await page.click("[data-purpose='chat']");
  await outer.waitForTimeout(200);
  check("会話: ControlDeck の中では始められる", !(await page.locator("button:has-text('Start chat')").isDisabled()));
  await outer.screenshot({ path: join(out, "73-ControlDeckの中-会話.png") });
  await page.click("[data-fk-expert]");
  await context.close();
  await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, purpose: "speak", locale: "" }) });
}

/* ── 保存した声: fixture だけを実際の音声設定 API で削除する ────────────────── */
if (run("voices")) {
  for (const [width, height, scheme, locale] of [
    [1280, 860, "light", "ja"], [320, 700, "dark", "ja"],
    [1280, 860, "dark", "en"], [320, 700, "light", "en"],
  ]) {
    const tag = `voices-${width}-${scheme}-${locale}`;
    const { context, page, errors } = await open({ width, height, scheme, locale });
    const names = ["First", "Second", "Keep"].map((name) => `${tag} ${name}`);
    const form = new FormData();
    form.append("file", new Blob([readFileSync(WAV)], { type: "audio/wav" }), "fixture.wav");
    const { upload_id } = await api("/uploads", { method: "POST", body: form });
    if (!upload_id) throw new Error("could not upload isolated fixture");
    const [first, second, keep] = await Promise.all(names.map((name) => api("/voices", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ name, source_type: "clone", languages: ["ja"], engine_id: "tts.irodori", recipe: { reference_upload: upload_id }, rights_confirmed: true }),
    })));
    if (![first, second, keep].every((voice) => voice.id)) throw new Error("could not create isolated voice fixtures");
    let rejectSecond = true;
    const attempted = [];
    // Read-only fixture for a retained legacy preset. Its ID is never sent for deletion.
    const retained = { ...keep, id: "voice:retired-preset-fixture", name: `${tag} Retained`, source_type: "built-in",
      engine_id: "tts.qwen3", tts_available: false, playback_engine: null };
    await page.route("**/addon/v1/voices", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const data = await response.json();
      await route.fulfill({ response, json: { ...data, voices: [...data.voices, retained] } });
    });

    await page.route("**/addon/v1/voices/**", async (route) => {
      if (route.request().method() !== "DELETE") return route.continue();
      const id = decodeURIComponent(new URL(route.request().url()).pathname.split("/").pop());
      if (![first.id, second.id, keep.id].includes(id)) return route.abort();
      attempted.push(id);
      if (id === second.id && rejectSecond) return route.fulfill({ status: 500, json: { detail: "test fixture deletion failed" } });
      return route.continue();
    });
    await page.reload({ waitUntil: "networkidle" });
    await purpose(page, "voices");
    await page.waitForSelector("[data-voice-select]");
    const select = page.locator("[data-voice-select]");
    const deleteSelected = page.locator("[data-voice-bulk-delete]");
    const checkVoice = (voice) => page.getByRole("checkbox", { name: voice.name, exact: true });
    const firstSpeak = page.locator(`[data-use-voice="${first.id}"]`);
    check(`${tag}: usual row actions visible`, await firstSpeak.isVisible());
    check(`${tag}: retired preset remains visible but cannot synthesize`, await page.getByText(retained.name, { exact: true }).isVisible() &&
      await page.locator("[data-retired-voice]").isVisible() && await page.locator(`[data-use-voice="${retained.id}"]`).count() === 0);
    await purpose(page, "speak");
    check(`${tag}: only compatible voices can be selected in Speak`, await page.locator(`#speak-voice option[value="${first.id}"]`).count() === 1 &&
      await page.locator(`#speak-voice option[value="${retained.id}"]`).count() === 0);
    await purpose(page, "voices");

    await select.click();
    check(`${tag}: no selection, no deletion`, await deleteSelected.isDisabled());
    await checkVoice(first).focus();
    await page.keyboard.press("Space");
    check(`${tag}: keyboard checkbox selection`, await checkVoice(first).isChecked());
    await select.click();
    check(`${tag}: cancel selection restores normal view`, await firstSpeak.isVisible() && !(await deleteSelected.isVisible()));
    await select.click();
    check(`${tag}: cancel cleared previous selection`, !(await checkVoice(first).isChecked()));
    await checkVoice(first).check();
    await checkVoice(second).check();
    check(`${tag}: selected count`, /2/.test(await deleteSelected.innerText()));
    await fits(page, `${tag} selections`);
    await deleteSelected.click();
    await page.waitForSelector("dialog[open] [data-fk-confirm]");
    const confirmTitle = await page.locator("dialog[open] h2").innerText();
    check(`${tag}: confirmation names the selected count`, /2/.test(confirmTitle));
    await page.keyboard.press("Escape");
    check(`${tag}: dismissing confirmation deletes nothing`, attempted.length === 0 && await checkVoice(first).isChecked());
    await deleteSelected.click();
    await page.click("[data-fk-confirm]");
    await page.waitForSelector(".fk-notice[data-tone='danger']");
    check(`${tag}: failed subset stays selected; no false success`, await checkVoice(second).isChecked() && await checkVoice(first).count() === 0 && await page.locator(".fk-toast").count() === 0);
    rejectSecond = false;
    await deleteSelected.click();
    await page.click("[data-fk-confirm]");
    await page.waitForFunction(() => !document.querySelector("[data-voice-bulk-delete]"));
    const actual = (await api("/voices")).voices.map((voice) => voice.id);
    check(`${tag}: persisted deletion, unselected voice remains`, attempted.length === 3 && !actual.includes(first.id) && !actual.includes(second.id) && actual.includes(keep.id));
    check(`${tag}: no browser errors`, errors.length === 0, errors.join(" | "));
    await fetch(new URL(`addon/v1/voices/${encodeURIComponent(keep.id)}`, base), { method: "DELETE" });
    await context.close();
  }
  await api("/ui/preferences", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ expert: false, purpose: "speak", locale: "" }) });
}

await browser.close();
console.log(`\n合格 ${passes.length} / 不合格 ${failures.length}`);
for (const item of failures) console.log(" ✗", item);
process.exit(failures.length ? 1 : 0);
