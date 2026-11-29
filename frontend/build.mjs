// フロントのビルド。キット（vendor/forge-kit.*）と SonicForge の画面（app.js / app.css）を作る。
//
// 取得はしない。esbuild・react・typescript はリポジトリ直下の node_modules から読む
// （ControlDeck 本体の frontend/node_modules への symlink で足りる）。成果物はコミットする。
//
//   node frontend/build.mjs            作る
//   node frontend/build.mjs --check    型と辞書（日英のキーの過不足）を確かめてから作り、コミット済みの成果物と同じか比べる
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const here = dirname(fileURLToPath(import.meta.url));
const require = createRequire(join(here, "build.mjs"));
let esbuild;
try { esbuild = require("esbuild"); }
catch {
  console.error("esbuild が見つかりません。リポジトリ直下に node_modules を置いてください（ControlDeck の frontend/node_modules への symlink で足ります。取得は不要です）。");
  process.exit(2);
}
const check = process.argv.includes("--check");
const outputs = ["vendor/forge-kit.js", "vendor/forge-kit.css", "vendor/forge-kit.json", "app.js", "app.css"];
const before = Object.fromEntries(outputs.map((name) => [name, existsSync(join(here, name)) ? readFileSync(join(here, name), "utf8") : null]));

if (check) {
  const tsc = spawnSync(process.execPath, [require.resolve("typescript/bin/tsc"), "-p", join(here, "tsconfig.json")], { stdio: "inherit" });
  if (tsc.status !== 0) process.exit(tsc.status ?? 1);
}

const common = {
  bundle: true, minify: true, legalComments: "none", target: ["es2021", "safari15"], charset: "utf8",
  logLevel: "warning", define: { "process.env.NODE_ENV": '"production"' }, jsx: "automatic",
};
mkdirSync(join(here, "vendor"), { recursive: true });

// 1) キット。React ごと 1 枚にして、グローバル ForgeKit に出す。
await esbuild.build({ ...common, entryPoints: [join(here, "kit/index.ts")], format: "iife", globalName: "ForgeKit", outfile: join(here, "vendor/forge-kit.js") });
await esbuild.build({ ...common, entryPoints: [join(here, "kit/kit.css")], outfile: join(here, "vendor/forge-kit.css") });

// 2) 画面。React とキットはバンドルに入れず、ForgeKit から受け取る。
const fromKit = {
  name: "forge-kit-globals",
  setup(build) {
    const map = { "react": "ForgeKit.React", "react-dom/client": "ForgeKit.ReactDOMClient", "react/jsx-runtime": "ForgeKit.ReactJsxRuntime", "@forge/kit": "ForgeKit" };
    build.onResolve({ filter: /^(react|react-dom\/client|react\/jsx-runtime|@forge\/kit)$/ }, (args) => ({ path: args.path, namespace: "forge-kit" }));
    build.onLoad({ filter: /.*/, namespace: "forge-kit" }, (args) => ({ contents: `module.exports = ${map[args.path]};`, loader: "js" }));
  },
};
await esbuild.build({ ...common, entryPoints: [join(here, "src/main.tsx")], format: "iife", plugins: [fromKit], outfile: join(here, "app.js") });
await esbuild.build({ ...common, entryPoints: [join(here, "src/app.css")], outfile: join(here, "app.css") });

// サーバーは <script> / <style> の中へそのまま差し込む。閉じタグが混ざると HTML が壊れる。
for (const name of ["vendor/forge-kit.js", "app.js"]) {
  if (/<\/script|<!--/i.test(readFileSync(join(here, name), "utf8"))) { console.error(`${name} に </script か <!-- が含まれています`); process.exit(1); }
}
for (const name of ["vendor/forge-kit.css", "app.css"]) {
  if (/<\/style/i.test(readFileSync(join(here, name), "utf8"))) { console.error(`${name} に </style が含まれています`); process.exit(1); }
}

const version = /VERSION\s*=\s*"([^"]+)"/.exec(readFileSync(join(here, "kit/index.ts"), "utf8"))?.[1] ?? "0";
const sha = (name) => createHash("sha256").update(readFileSync(join(here, name))).digest("hex");
writeFileSync(join(here, "vendor/forge-kit.json"), JSON.stringify({
  name: "forge-kit", version, source: "ControlDeckSonicForge/frontend/kit",
  files: { "forge-kit.js": sha("vendor/forge-kit.js"), "forge-kit.css": sha("vendor/forge-kit.css") },
}, null, 2) + "\n");

if (check) {
  // 辞書の検査。キットと画面を実際に読み込んで、登録されたキーを調べる。
  //  1) 日本語にあって英語に無い（またはその逆）キー
  //  2) 画面が文字列で直接使っているのに辞書に無いキー（組み立てるキーは実画面の試験で見る）
  const { readdirSync, mkdtempSync, rmSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const used = new Set();
  for (const dir of ["kit", "src"]) for (const name of readdirSync(join(here, dir))) {
    if (!/\.tsx?$/.test(name)) continue;
    for (const match of readFileSync(join(here, dir, name), "utf8").matchAll(/\bt\(\s*"([^"]+)"/g)) used.add(match[1]);
  }
  const probe = `globalThis.fetch=()=>Promise.reject(new Error("no network in the dictionary probe"));\n` +
    readFileSync(join(here, "vendor/forge-kit.js"), "utf8") + "\n;" + readFileSync(join(here, "app.js"), "utf8") +
    `\n;setTimeout(()=>process.exit(0),0);const m=ForgeKit.missingMessages();if(m.ja.length||m.en.length){console.error("辞書の過不足",JSON.stringify(m));process.exit(1)}` +
    `const miss=${JSON.stringify([...used])}.filter((k)=>!ForgeKit.hasMessage(k));if(miss.length){console.error("辞書に無いキー: "+miss.join(", "));process.exit(1)}`;
  const scratch = mkdtempSync(join(tmpdir(), "forge-kit-check-"));
  writeFileSync(join(scratch, "probe.cjs"), probe);
  const run = spawnSync(process.execPath, [join(scratch, "probe.cjs")], { stdio: "inherit" });
  rmSync(scratch, { recursive: true, force: true });
  if (run.status !== 0) process.exit(run.status ?? 1);
  const stale = outputs.filter((name) => before[name] !== readFileSync(join(here, name), "utf8"));
  if (stale.length) { console.error(`コミット済みの成果物がソースと合っていません: ${stale.join(", ")}（node frontend/build.mjs を実行してコミットしてください）`); process.exit(1); }
}
for (const name of outputs) console.log(`${name}\t${readFileSync(join(here, name)).length} bytes`);
