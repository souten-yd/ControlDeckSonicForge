#!/usr/bin/env python3
"""voicecast: 登場人物の声を Irodori-TTS（SonicForge 経由）で作る道具。使い方は docs/voicecast.md。

  describe  立ち絵と設定 → 声の説明文（caption）と見本の文（ref_text）   （手元の VLM）
  design    caption → 見本の声の候補を N 本                          （SonicForge）
  score     候補を測って 1 本選ぶ（ASR の誤り率・F0 の性別・長さ・無音・音割れ）
  preset    選んだ声を SonicForge の声として登録し、人物のプリセット JSON を書く
  synth     台詞をプリセットの声で読み上げ、ASR の関門を通す（通らない行は rejected）
  review    見直しページを作って配る
  apply     見直しの JSON のうち「声」を直す人の caption を直す

環境変数: VOICECAST_SONIC_URL（必須）/ VOICECAST_SONIC_TOKEN / VOICECAST_LLM_URL / VOICECAST_LLM_KEY / VOICECAST_LLM_MODEL
生成物は --out（リポジトリの外のフォルダ）。出力フォルダに STOP というファイルを置くと次の 1 件の前で止まる。
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from vc_common import SonicClient, VoicecastError  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="voicecast", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("describe", help="立ち絵と設定から caption / ref_text を作る")
    d.add_argument("characters", help="characters.json（人物の設定の配列）")
    d.add_argument("--out", required=True, help="captions.json の出力先")
    d.add_argument("--portraits", help="立ち絵のフォルダ（characters.json の portrait の基準）")
    d.add_argument("--redo", action="store_true", help="済みの人物も作り直す")
    d.add_argument("--only", nargs="+", metavar="ID", help="この人物だけ")

    for name, text in (("design", "caption から見本の声の候補を作る"), ("score", "候補を測って 1 本選ぶ"),
                       ("preset", "選んだ声を登録してプリセットを書く")):
        s = sub.add_parser(name, help=text)
        s.add_argument("captions", help="captions.json")
        s.add_argument("--out", required=True, help="出力フォルダ（リポジトリの外）")
        s.add_argument("--only", nargs="+", metavar="ID", help="この人物だけ")
        if name == "design":
            s.add_argument("--n", type=int, default=3, help="候補の本数（seed 違い。1〜6）")
        if name == "preset":
            s.add_argument("--prefix", default="voicecast", help="声の名前の頭（<prefix>-<id>）")
            s.add_argument("--replace", action="store_true", help="同名の声があれば消して作り直す")

    y = sub.add_parser("synth", help="台詞を読み上げて ASR の関門を通す")
    y.add_argument("lines", help="lines.json（{key, speaker, text} の配列）")
    y.add_argument("--out", required=True)
    y.add_argument("--presets", help="プリセットのフォルダ（既定 <out>/presets）")
    y.add_argument("--readings", help="読み替えの辞書 JSON（{表記: 読み} か [{term, reading}]）")
    y.add_argument("--attempts", type=int, default=3, help="1 行あたりの最大試行（2 回目から句読点だけ変える）")
    y.add_argument("--redo-rejected", action="store_true", help="rejected の行も作り直す")
    y.add_argument("--max-cer", type=float, help="かなの誤り率の上限（既定 0.4）")
    y.add_argument("--max-added", type=float, help="付け足しの比の上限（既定 1.12）")
    y.add_argument("--only", nargs="+", metavar="ID", help="この話者だけ")

    r = sub.add_parser("review", help="見直しページを作って配る")
    r.add_argument("captions")
    r.add_argument("--out", required=True)
    r.add_argument("--characters", help="characters.json（名前・グループ・立場・見た目を載せる）")
    r.add_argument("--portraits")
    r.add_argument("--title", default="声と立ち絵の見直し")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8803)
    r.add_argument("--no-serve", action="store_true", help="ページを作るだけで配らない")

    a = sub.add_parser("apply", help="見直しの JSON で caption を直す")
    a.add_argument("review", help="saves/latest.json など、見直しの JSON")
    a.add_argument("captions")
    a.add_argument("--out", required=True)
    return p


def main(argv: list[str] | None = None, client: SonicClient | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        import vc_stages as stages
        out = pathlib.Path(args.out)
        only = getattr(args, "only", None) or None
        if args.cmd == "describe":
            import vc_describe as describe
            print(describe.run(args.characters, args.out, portraits=args.portraits, only=only, redo=args.redo))
        elif args.cmd == "design":
            print(stages.design(client or SonicClient(), args.captions, out, n=args.n, only=only))
        elif args.cmd == "score":
            print(stages.score(args.captions, out, only=only))
        elif args.cmd == "preset":
            print(stages.preset(client or SonicClient(), args.captions, out, only=only, prefix=args.prefix, replace=args.replace))
        elif args.cmd == "synth":
            gate = {k: v for k, v in (("max_cer", args.max_cer), ("max_added", args.max_added)) if v is not None}
            result = stages.synth(client or SonicClient(), args.lines, out, presets=pathlib.Path(args.presets) if args.presets else None,
                                  readings_path=args.readings, attempts=args.attempts, only=only,
                                  redo_rejected=args.redo_rejected, gate=gate or None)
            print(result)
        elif args.cmd == "review":
            import vc_review as review
            print("注意: 見直しページは ControlDeck の Project Lab「声と立ち絵」へ移りました（docs/voicecast.md 0 章）。"
                  "このページは ControlDeck の外で使う人のために残してあります。", file=sys.stderr)
            review_dir = out / "review"
            print(review.build(args.captions, out, review_dir, characters_path=args.characters, portraits=args.portraits, title=args.title))
            if not args.no_serve:
                review.serve(review_dir, args.host, args.port)
        elif args.cmd == "apply":
            print(stages.apply_review(args.review, args.captions, out))
    except VoicecastError as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
