from __future__ import annotations

from sqlalchemy.orm import Session

from . import __version__
from .db import SetupComponent


# 音楽の実行環境。0.13.0 で ACE-Step（music-rocm）を消し、ACE Music v1 Flash だけになった。
MUSIC_RUNTIME_ID = "music-acemusic-rocm"


def effective_state(row: SetupComponent) -> str:
    """保存された状態を、いまのコードが使える物かで読み替える。

    0.12.x までに ACE-Step を入れた機械には「music = available」の行が残る。その行が指す
    実行環境（music-rocm）はもう使わない。そのまま available と数えると、画面は「作れる」と
    言ってジョブが落ちる。ACE Music の実行環境で入れたものだけを available とし、古い行は
    missing（入れ直しが要る）として扱う。
    """
    if row.id == "music" and row.state == "available":
        detail = row.detail if isinstance(row.detail, dict) else {}
        runtime = detail.get("runtime_id")
        if runtime is not None and runtime != MUSIC_RUNTIME_ID:
            return "missing"
    return row.state


def _state(session: Session, component: str) -> str:
    row = session.get(SetupComponent, component)
    return effective_state(row) if row else "missing"


def capability_document(session: Session, *, fake_enabled: bool = False) -> dict:
    speech = _state(session, "speech-essentials") == "available" or fake_enabled
    tts = _state(session, "tts-irodori") == "available" or fake_enabled
    english_tts = _state(session, "tts-supertonic") == "available" or fake_enabled
    tts_languages = {"ja": tts, "en": english_tts}
    game = _state(session, "game-audio") == "available" or fake_enabled
    # 音楽は ACE Music v1 Flash だけ（component "music"）。
    music = _state(session, "music") == "available" or fake_enabled
    def entry(cid: str, available: bool, features: dict, optional: bool = False) -> dict:
        return {
            "id": cid,
            "state": "available" if available else "setup_required",
            "quality_tier": "recommended" if available else "experimental",
            "reason_code": None if available else "component_not_installed",
            "reason": None if available else ("Optional pack is not installed" if optional else "Speech Essentials is not installed"),
            "features": features,
            "limits": {},
        }
    return {
        "api_version": "1",
        "service": {"id": "sonic-forge", "version": __version__, "state": "available" if speech else "setup_required"},
        "setup": {
            "state": "available" if speech else "setup_required",
            "profile": "speech-essentials" if speech else None,
            "components": [
                {"id":"core","state":"available"},
                {"id":"speech-essentials","state":"available" if speech else "setup_required"},
                {"id":"tts-irodori","state":"available" if tts else "setup_required"},
                {"id":"tts-supertonic","state":"available" if english_tts else "setup_required"},
                {"id":"game-audio","state":"available" if game else "setup_required"},
                {"id":"music","state":"available" if music else "setup_required"},
            ],
        },
        "capabilities": [
            entry("speech.tts.synthesize", tts or english_tts, {
                "languages": ["ja", "en"], "availability": tts_languages, "streaming": False,
                "voice_clone": True, "voice_clone_languages": ["ja"], "style_control": True,
                "style_control_languages": ["ja"], "english_voice": "built-in",
            }, optional=True),
            entry("speech.asr.transcribe", speech, {"languages":["ja","en"],"timestamps":["segment"],"streaming":False}),
            entry("speech.localization.batch", tts or english_tts, {"languages":["ja","en"],"availability":tts_languages,"paired_lines":True}, optional=True),
            # loop は input.loop で頼む。終わりを始まりへ重ねて渡すので、
            # 繋ぎ目が聞こえない代わりに重ねたぶん短くなる。
            entry("audio.sfx.generate", game, {"variations":True,"loop":True}, optional=True),
            entry("audio.ambience.generate", game, {"variations":True,"loop":True}, optional=True),
            entry("music.generate", music,
                  {"instrumental":True,"bpm_hint":True,"loop":True,
                   "lyrics":True,"vocal_language":True},
                  optional=True),
        ],
        "routing": {"default_language":"auto","default_quality":"balanced","advanced_engine_pinning":True},
        # 使う側は道具の一覧しか見ずに選ぶことがある。一覧に出るのは一行の説明だけ
        # なので、順番（声を作ってから喋らせる）と、声を作らないと台詞ごとに別人に
        # なることが読み取れない。迷ったら最初に叩かれるのがここなので、手順を置く。
        "character_voices": {
            "why": (
                "台詞ごとに sonic.generate を呼ぶと、そのたびに別の声で読まれうる。"
                "同じ人物が喋り続けるようにするには、先に声を作って voice_id を得る。"
            ),
            "steps": [
                "sonic.voice.list で、既にある声を見る",
                "無ければ sonic.voice.create でキャラクターの声を作り、voice_id を受け取る",
                "sonic.generate.batch の各項目に voice_id と emotion を渡して台詞をまとめて作る",
            ],
            "methods": {
                "design": (
                    "声を自然文で注文する。キャラクターごとに違う声が要るならこちら。"
                    "identity は注文文と見本の本文と seed の三つで決まり、三つを揃えれば"
                    "同じ声を作り直せる（三つとも sonic.voice.list に載る）。"
                    "感情は作るときに用意した見本から選ぶ形になる。"
                ),
                "clone": "手元の音声から複製する。権利の確認が必要です。書き起こしは不要です。",
            },
            "emotion": "保存した感情別の見本は emotion_choices から選べます。",
            "constraints": [
                "声の感情の見本は作るときに決まる。あとから足せないので、足すには作り直す",
                "design は声を作るときに一度だけ呼ぶ。呼び直すと別人になるので、以後は複製で喋る",
                "作り直すときは description と sample_text と seed を同じにする。一つでも違えば別人になる",
                "別の人物が欲しいだけなら seed を変える。注文文を書き換えるより声質が保たれる",
            ],
        },
    }
