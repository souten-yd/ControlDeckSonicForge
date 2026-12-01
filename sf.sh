#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
PY="${PYTHON:-python3}"
ensure_core() {
  if [[ ! -x "$VENV/bin/python" ]]; then
    "$PY" -m venv "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -e "$ROOT[test]"
  fi
}
cmd="${1:-serve}"; shift || true
case "$cmd" in
  bootstrap) ensure_core ;;
  serve) ensure_core; exec "$VENV/bin/python" -m sonicforge serve "$@" ;;
  doctor) ensure_core; exec "$VENV/bin/python" -m sonicforge doctor "$@" ;;
  setup) ensure_core; exec "$VENV/bin/python" -m sonicforge setup "$@" ;;
  provision) ensure_core; exec "$VENV/bin/python" -m sonicforge provision "$@" ;;
  # 試験の管理（囲い・時間の上限・結果の台帳）。ControlDeck の tools/testharness を呼ぶだけ（道具は写さない）。
  # 道具の場所は TESTHARNESS_TOOL（既定: 常駐の ControlDeck の checkout）。例: ./sf.sh tests run --suite backend
  tests)
    TOOL="${TESTHARNESS_TOOL:-/data1tb/ControlDeck/app-strata/tools/testharness}"
    [[ -d "$TOOL" ]] || { echo "試験の道具が見つかりません: $TOOL（TESTHARNESS_TOOL で指定）" >&2; exit 1; }
    [[ -x "$VENV/bin/python" ]] || { echo "先に ./sf.sh test などで .venv を作ってください" >&2; exit 1; }
    cd "$ROOT"; exec "$VENV/bin/python" "$TOOL" --config "$ROOT/testharness.toml" "$@" ;;
  test) ensure_core; exec "$VENV/bin/python" -m pytest "$@" ;;
  # 画面のビルド。取得はしない（リポジトリ直下の node_modules を使う。ControlDeck の frontend/node_modules への symlink で足りる）。
  ui-build) exec node "$ROOT/frontend/build.mjs" "$@" ;;
  ui-check) exec node "$ROOT/frontend/build.mjs" --check "$@" ;;
  *) echo "usage: $0 {bootstrap|serve|doctor|setup|provision|test|tests|ui-build|ui-check}" >&2; exit 2 ;;
esac
