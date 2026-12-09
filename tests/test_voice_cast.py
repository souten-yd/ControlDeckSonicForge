"""人物の声づくり（voicecast）: 判定の部品・ワークフロー・道具（tools/voicecast）の通し。

目的:
- 判定（測り方・性別の食い違い・かなの誤り率と付け足しの比・関門・説明文の直し方）が決めどおりであること。
- /addon/v1/workflow/voice/cast が design / preset / cast / synth を回し、入口で不正な要求を断ること。
- tools/voicecast が fake の worker 相手に describe → design → score → preset → synth → review → apply まで通り、
  途中から再開でき、手元でない URL を断ること。

根拠: 2026-12-09 の依頼「あるゲームで作った Irodori の声づくりの流れを SonicForge の道具にする」。
本物の Irodori・ASR・GPU は使わない（fake worker と、speech-check の差し替えだけ）。実機の確認は
docs/voicecast.md の「まだ実機で確かめていない点」に書いた。
"""

from __future__ import annotations

import json
import math
import struct
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sonicforge import voice_cast as vc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "voicecast"))


def write_wave(path: Path, seconds: float = 5.0, f0: float = 120.0, rate: int = 16000, amp: float = 0.4,
               lead: float = 0.2) -> Path:
    """倍音を持つ周期波（F0 の測定の確認用）。先頭に無音を置く。"""
    frames = []
    for n in range(int(rate * (seconds + lead))):
        t = n / rate - lead
        if t < 0:
            frames.append(0)
            continue
        x = sum(math.sin(2 * math.pi * f0 * k * t) / k for k in (1, 2, 3)) / 1.8
        frames.append(int(max(-1, min(1, x * amp)) * 32767))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    return path


# ---------------------------------------------------------------- 判定の部品

def test_f0_and_measure_read_a_known_tone(tmp_path):
    low = write_wave(tmp_path / "low.wav", f0=110.0)
    high = write_wave(tmp_path / "high.wav", f0=260.0)
    samples, rate = vc.read_wav(low)
    m = vc.measure(samples, rate)
    assert m["sec"] == pytest.approx(5.2, abs=0.05) and m["lead_sec"] == pytest.approx(0.2, abs=0.05)
    assert m["clip_frac"] == 0.0
    assert vc.f0_median(samples, rate) == pytest.approx(110.0, rel=0.08)
    hs, hr = vc.read_wav(high)
    assert vc.f0_median(hs, hr) == pytest.approx(260.0, rel=0.08)


def test_gender_mismatch_only_when_the_caption_says_so_and_not_for_children():
    male = "43歳の男性。低い声。"
    assert vc.expected_gender(male) == "M"
    assert vc.gender_mismatch("M", 250.0, male) and not vc.gender_mismatch("M", 120.0, male)
    female = "30歳の女性。"
    assert vc.gender_mismatch("F", 120.0, female) and not vc.gender_mismatch("F", 200.0, female)
    child = "10歳の男の子。"
    assert not vc.gender_mismatch("M", 300.0, child)  # 子どもは高さを見ない
    assert vc.expected_gender("中性的な声。") is None
    assert vc.parse_gender_age("43歳の男性。低い声。") == ("男", 43)
    assert vc.parse_gender_age("20代の女性。") == ("女", 25)
    assert vc.parse_gender_age("年配の男性。") == ("男", 75)


def test_candidate_selection_prefers_fewer_violations_then_lower_error():
    caption = "30歳の男性。"
    good = {"sec": 6.0, "lead_sec": 0.1, "trail_sec": 0.1, "max_gap_sec": 0.2, "peak": 0.5, "clip_frac": 0.0, "rms_db": -20}
    short = {**good, "sec": 2.0}
    check = {"verdict": "ok", "expected_kana": "こんにちは", "heard_kana": "こんにちは", "asr_text": "こんにちは"}
    bad_check = {"verdict": "misread", "expected_kana": "こんにちは", "heard_kana": "こんばんは"}
    rows = [
        vc.candidate_row("a.wav", short, 120.0, caption, check),
        vc.candidate_row("b.wav", good, 120.0, caption, bad_check),
        vc.candidate_row("c.wav", good, 120.0, caption, check),
        vc.candidate_row("d.wav", good, 120.0, caption, None),
    ]
    assert rows[0]["violations"] == ["長さ"]
    assert rows[3]["checked"] is False and rows[3]["cer"] is None
    best = vc.pick_best(rows)
    assert best["file"] == "c.wav"
    assert vc.pick_best(rows[:1] + rows[3:])["file"] == "d.wav"  # 違反なし（未検査）が違反ありに勝つ
    assert "誤り率 0.0" in vc.why_chosen(best, 4)


def test_kana_stats_separates_replacement_from_intrusion():
    same = vc.kana_stats("こんにちは", "こんにちは")
    assert same == {"cer": 0.0, "len_ratio": 1.0, "added_ratio": 1.0}
    replaced = vc.kana_stats("あかり", "ひ")  # 読みの置き換え。付け足しではない
    assert replaced["added_ratio"] <= 1.0 and replaced["cer"] > 0.5
    intruded = vc.kana_stats("はい", "はいわかりましたゆっくりやすんでください")  # 見本の文の混入
    assert intruded["added_ratio"] > 5


def test_line_gate_decisions():
    ok = {"verdict": "ok", "expected_kana": "ごめんなさい", "heard_kana": "ごめんなさい", "asr_text": "ごめんなさい"}
    assert vc.line_gate(ok, 1.2)["status"] == "ok"
    assert vc.line_gate({"verdict": "unavailable"}, 1.0)["status"] == "unchecked"
    assert vc.line_gate(None, 1.0)["status"] == "unchecked"
    intrusion = {**ok, "heard_kana": "ごめんなさいありがとうございますさようなら"}
    assert vc.line_gate(intrusion, 2.0)["status"] == "rejected"
    assert "混入" in vc.line_gate(intrusion, 2.0)["reason"]
    garbled = {**ok, "heard_kana": "ぱぴぷぺぽぱ"}
    assert "誤り率" in vc.line_gate(garbled, 1.0)["reason"]
    # 止まらない: 6 かなを超える台詞で 1 かな 0.7 秒を超える
    long_ok = {"verdict": "ok", "expected_kana": "あ" * 10, "heard_kana": "あ" * 10}
    assert "止まらない" in vc.line_gate(long_ok, 9.0)["reason"]
    # 短い台詞は 4 秒以内なら見ない
    assert vc.line_gate({"verdict": "ok", "expected_kana": "はい", "heard_kana": "はい"}, 1.8)["status"] == "ok"
    # 関門は引数で変えられる
    assert vc.line_gate(garbled, 1.0, {"max_cer": 1.5})["status"] == "ok"
    assert vc.better({"status": "ok", "cer": 0.3}, {"status": "rejected", "cer": 0.1})
    assert vc.better({"status": "ok", "cer": 0.1}, {"status": "ok", "cer": 0.3})
    assert not vc.better({"status": "rejected", "cer": 0.0}, {"status": "unchecked"})


def test_caption_retarget_keeps_the_voice_description():
    caption = "43歳の男性。低くかすれ気味のバリトン。落ち着いて短く言い切る。"
    fixed = vc.retarget_caption(caption, "女", 30)
    assert fixed == "30歳の女性。低くかすれ気味のバリトン。落ち着いて短く言い切る。"
    assert vc.retarget_caption("14歳の女の子。明るい声。", "男", 9).startswith("9歳の男の子。")
    assert vc.retarget_caption("年配の男性、元傭兵。渋い声。", "男", 70).startswith("70歳の男性、元傭兵。渋い声。")


def test_variants_and_readings():
    assert vc.punctuation_variant("行く、止まる。", 0) == "行く、止まる。"
    assert vc.punctuation_variant("行く、止まる。", 1) == "……行く、止まる。"
    assert vc.punctuation_variant("行く、止まる。", 2) == "行く。止まる。"
    assert len({vc.punctuation_variant("あ。", i) for i in range(6)}) >= 4
    # 同じ表記が重なるときは長い方から。置き換えた読みは再度当てない
    pairs = vc.load_readings({"灰の傭兵団": "はいのようへいだん", "傭兵": "ようへい"})
    assert vc.apply_readings("灰の傭兵団の傭兵", pairs) == "はいのようへいだんのようへい"
    assert vc.load_readings([{"term": "A", "reading": "え"}]) == [("A", "え")]
    assert vc.load_readings({"readings": [{"term": "B", "reading": "び", "note": "x"}], "symbols": {}}) == [("B", "び")]
    with pytest.raises(ValueError):
        vc.load_readings("x")


# ---------------------------------------------------------------- ワークフロー

CHAR = {"id": "mina", "name": "ミナ", "caption": "28歳の女性。明るく通る声。", "ref_text": "こんにちは。今日もよろしくお願いします。"}


@pytest.fixture
def client(env, monkeypatch):
    import importlib
    import sonicforge.app as module

    module = importlib.reload(module)
    with TestClient(module.app) as c:
        c.module = module
        yield c


def cast(client, **body):
    return client.post("/addon/v1/workflow/voice/cast", json=body)


def test_workflow_is_declared_with_schemas():
    manifest = json.loads((ROOT / "addon.json").read_text())
    entry = {e["id"]: e for e in manifest["contributions"]["workflow_executors"]}["sonic.voice.cast"]
    assert entry["endpoint"] == "/addon/v1/workflow/voice/cast" and entry["permission"] == "workflows.run"
    for key in ("input_schema_path", "output_schema_path"):
        assert (ROOT / entry[key].lstrip("/")).is_file()


def test_workflow_rejects_bad_requests(client):
    assert cast(client, stage="nope").json()["detail"]["code"] == "invalid_voice_cast"
    assert cast(client, stage="design").status_code == 422
    english = cast(client, stage="design", character={"id": "x", "caption": "a man", "ref_text": "hello"})
    assert english.json()["detail"]["code"] == "unsupported_language"
    bad_id = cast(client, stage="design", character={**CHAR, "id": "../x"})
    assert bad_id.status_code == 422
    assert cast(client, stage="design", character=CHAR, candidates=99).status_code == 422
    assert cast(client, stage="synth", voice_id="voice:nope", lines=[{"key": "a", "text": "あ"}]).json()["detail"]["code"] == "voice_not_found"


def test_cast_runs_design_score_preset_with_the_fake_worker(client):
    reply = cast(client, stage="cast", character=CHAR, candidates=2)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert [c["status"] for c in body["candidates"]] == ["ok", "ok"] and body["chosen"] in ("cand-1.wav", "cand-2.wav")
    assert body["candidates"][0]["seed"] == 1101 and body["candidates"][1]["seed"] == 2202
    # fake の音は 0.35 秒の純音。長さの違反と、検査が無いこと（未検査）が正直に出る
    assert "長さ" in body["violations"] and body["candidates"][0]["checked"] is False
    preset = body["preset"]
    assert preset["id"] == "mina" and preset["gender"] == "女" and preset["age"] == 28
    voices = client.post("/addon/v1/agent/voice/list", json={}).json()["voices"]
    voice = next(v for v in voices if v["voice_id"] == preset["voice_id"])
    assert voice["engine"] == "tts.irodori" and voice["name"] == "voicecast-mina" and voice["method"] == "clone"


def test_design_does_not_register_a_voice_and_preset_does(client):
    designed = cast(client, stage="design", character=CHAR, candidates=1).json()
    assert "preset" not in designed
    assert client.post("/addon/v1/agent/voice/list", json={}).json()["voices"] == []
    registered = cast(client, stage="preset", character=CHAR, asset_id=designed["chosen_asset_id"], voice_name="v1", seed=1101).json()
    assert registered["preset"]["voice_name"] == "v1" and registered["voice_id"].startswith("voice:")


def _fake_check(monkeypatch, verdicts):
    """speech-check を差し替える。verdicts を 1 回ずつ消費して返す（最後の値は使い回す）。"""
    from sonicforge import speech_check

    calls = []
    monkeypatch.setattr(speech_check, "runtime_python", lambda settings: Path("/bin/true"))

    async def check(settings, audio, expected, references=None, trim_to=None):
        import re

        calls.append(expected)
        heard = verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]
        kana = re.sub(r"[、。…！？]", "", expected)  # 本物の speech-check も句読点を落としてかなにそろえる
        return {"verdict": "ok", "similarity": 1.0, "length_ratio": 1.0, "asr_text": heard, "expected_kana": kana, "heard_kana": heard}

    monkeypatch.setattr(speech_check, "check", check)
    return calls


def test_synth_gate_retries_with_punctuation_and_keeps_the_best(client, monkeypatch):
    voice_id = cast(client, stage="cast", character=CHAR, candidates=1).json()["voice_id"]
    # 1 回目は混入、2 回目は通る
    calls = _fake_check(monkeypatch, ["はいわかりましたありがとうございますさようなら", "はい"])
    body = cast(client, stage="synth", voice_id=voice_id, lines=[{"key": "k1", "text": "はい"}], attempts=3).json()
    line = body["lines"][0]
    assert line["status"] == "ok" and len(line["attempts"]) == 2 and body["ok_count"] == 1
    assert [a["tts_text"] for a in line["attempts"]] == ["はい", "……はい"]
    assert line["attempts"][0]["status"] == "rejected" and "混入" in line["attempts"][0]["reason"]
    assert len(calls) == 2


def test_synth_marks_a_line_rejected_when_no_attempt_passes(client, monkeypatch):
    voice_id = cast(client, stage="cast", character=CHAR, candidates=1).json()["voice_id"]
    _fake_check(monkeypatch, ["はいわかりましたありがとうございますさようなら"])
    body = cast(client, stage="synth", voice_id=voice_id, lines=[{"key": "k1", "text": "はい"}], attempts=2).json()
    assert body["lines"][0]["status"] == "rejected" and body["rejected_count"] == 1 and body["partial"] is True
    assert len(body["lines"][0]["attempts"]) == 2


def test_synth_without_speech_check_is_marked_unchecked_not_ok(client):
    voice_id = cast(client, stage="cast", character=CHAR, candidates=1).json()["voice_id"]
    body = cast(client, stage="synth", voice_id=voice_id, lines=[{"key": "k1", "text": "はい"}]).json()
    assert body["lines"][0]["status"] == "unchecked" and len(body["lines"][0]["attempts"]) == 1


def test_design_uses_the_asr_check_when_available(client, monkeypatch):
    _fake_check(monkeypatch, ["こんにちはきょうもよろしくおねがいします"])
    rows = cast(client, stage="design", character={**CHAR, "ref_text": "こんにちは"}, candidates=1).json()["candidates"]
    assert rows[0]["checked"] is True and rows[0]["cer"] is not None


# ---------------------------------------------------------------- 道具

class InProcessClient:
    """tools/voicecast の SonicClient を、TestClient（同じプロセスの SonicForge）へつなぐ。"""

    @staticmethod
    def make(test_client):
        from vc_common import SonicClient

        class Local(SonicClient):
            def _send(self, method, path, body, headers):
                response = test_client.request(method, path, content=body, headers=headers)
                return response.status_code, response.content

        return Local("http://127.0.0.1:1", token="")


def test_tool_refuses_non_local_urls(monkeypatch):
    from vc_common import SonicClient, VoicecastError, is_local_url

    assert is_local_url("http://127.0.0.1:9140") and is_local_url("http://192.168.1.5:80") and is_local_url("http://nas.local/")
    assert is_local_url("http://[::1]:8000") and is_local_url("http://100.88.1.2:1") and is_local_url("http://gateway/v1")
    assert not is_local_url("https://api.openai.com/v1") and not is_local_url("http://8.8.8.8/") and not is_local_url("ftp://x")
    monkeypatch.delenv("VOICECAST_SONIC_URL", raising=False)
    with pytest.raises(VoicecastError, match="未設定"):
        SonicClient()
    with pytest.raises(VoicecastError, match="手元"):
        SonicClient("https://example.com")


def test_describe_builds_the_prompt_and_fixes_gender_and_age(tmp_path, monkeypatch):
    import vc_describe

    portrait = tmp_path / "p.png"
    portrait.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    chars = tmp_path / "characters.json"
    chars.write_text(json.dumps([
        {"id": "mina", "name": "ミナ", "gender": "女", "age": 28, "personality": "明るい", "portrait": "p.png"},
        {"id": "bob", "name": "ボブ", "gender": "男", "age": 50, "ref_text": "任せてくれ。"},
    ]), encoding="utf-8")
    seen = []

    def llm(messages):
        seen.append(messages)
        return '```json\n{"caption": "45歳の男性。落ち着いた声。", "ref_text": "こんにちは。"}\n```'

    out = tmp_path / "captions.json"
    result = vc_describe.run(str(chars), str(out), llm=llm)
    assert result == {"made": 2, "skipped": 0}
    captions = json.loads(out.read_text())
    assert captions["mina"]["caption"].startswith("28歳の女性。")  # 設定が正（LLM の「45歳の男性」を直す）
    assert captions["bob"]["ref_text"] == "任せてくれ。"
    content = seen[0][1]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,") and len(seen[1][1]["content"]) == 1
    # 再開: 済みは飛ばす
    assert vc_describe.run(str(chars), str(out), llm=llm) == {"made": 0, "skipped": 2}
    with pytest.raises(Exception):
        vc_describe.parse_reply("JSON ではない")


def test_describe_refuses_a_cloud_llm(monkeypatch, tmp_path):
    import vc_describe
    from vc_common import VoicecastError

    chars = tmp_path / "c.json"
    chars.write_text("[]")
    monkeypatch.setenv("VOICECAST_LLM_URL", "https://api.example.com/v1")
    with pytest.raises(VoicecastError, match="手元"):
        vc_describe.run(str(chars), str(tmp_path / "o.json"))


def test_tool_pipeline_end_to_end_and_resume(client, tmp_path, monkeypatch):
    import voicecast

    sonic = InProcessClient.make(client)
    work = tmp_path / "work"
    captions = tmp_path / "captions.json"
    captions.write_text(json.dumps({
        "mina": {"name": "ミナ", "caption": CHAR["caption"], "ref_text": CHAR["ref_text"], "gender": "女", "age": 28},
        "gon": {"name": "ゴン", "caption": "50歳の男性。低い声。", "ref_text": "任せてくれ。", "gender": "男", "age": 50},
    }, ensure_ascii=False), encoding="utf-8")
    run = lambda *a: voicecast.main(list(a), client=sonic)  # noqa: E731

    assert run("design", str(captions), "--out", str(work), "--n", "2") == 0
    assert sorted(p.name for p in (work / "mina").glob("cand-*.wav")) == ["cand-1.wav", "cand-2.wav"]
    gen = json.loads((work / "mina" / "gen.json").read_text())
    assert gen["1"]["seed"] == 1101 and gen["1"]["status"] == "ok"
    # 再開: 済みの候補は作らない（job が増えない）
    before = len(client.get("/addon/v1/jobs").json()["jobs"])
    assert run("design", str(captions), "--out", str(work), "--n", "2") == 0
    assert len(client.get("/addon/v1/jobs").json()["jobs"]) == before
    # 本数を増やすと足りない分だけ作る
    assert run("design", str(captions), "--out", str(work), "--n", "3", "--only", "mina") == 0
    assert (work / "mina" / "cand-3.wav").exists() and not (work / "gon" / "cand-3.wav").exists()

    assert run("score", str(captions), "--out", str(work)) == 0
    index = json.loads((work / "index.json").read_text())
    assert index["mina"]["chosen"].startswith("cand-") and (work / "mina" / "chosen.wav").exists()
    assert "長さ" in index["mina"]["candidates"][0]["violations"]  # fake の 0.35 秒

    assert run("preset", str(captions), "--out", str(work)) == 0
    preset = json.loads((work / "presets" / "mina.json").read_text())
    assert preset["voice_id"].startswith("voice:") and preset["age"] == 28 and preset["gender"] == "女"
    assert preset["reference_audio"] == "mina/chosen.wav"
    # 再実行は何もしない。プリセットを消すと同名の声があるので止まる（既定では消さない）
    assert run("preset", str(captions), "--out", str(work)) == 0
    (work / "presets" / "mina.json").unlink()
    assert run("preset", str(captions), "--out", str(work), "--only", "mina") == 2
    assert run("preset", str(captions), "--out", str(work), "--only", "mina", "--replace") == 0
    names = [v["name"] for v in client.post("/addon/v1/agent/voice/list", json={}).json()["voices"]]
    assert sorted(names) == ["voicecast-gon", "voicecast-mina"]

    lines = tmp_path / "lines.json"
    lines.write_text(json.dumps([{"key": "a/1", "speaker": "mina", "text": "灰の傭兵団が来た。"}, {"key": "a/2", "speaker": "gon", "text": "行くぞ。"},
                                 {"key": "a/3", "speaker": "nobody", "text": "あ"}], ensure_ascii=False), encoding="utf-8")
    readings = tmp_path / "readings.json"
    readings.write_text(json.dumps({"灰": "はい"}), encoding="utf-8")
    assert run("synth", str(lines), "--out", str(work), "--readings", str(readings)) == 0
    log = {r["key"]: r for r in (json.loads(l) for l in (work / "log.jsonl").read_text().splitlines())}
    assert log["a/1"]["status"] == "unchecked" and log["a/1"]["spoken_text"] == "はいの傭兵団が来た。" and log["a/1"]["text"] == "灰の傭兵団が来た。"
    assert (work / "wav" / "a__1.wav").exists()
    assert log["a/3"]["status"] == "error"
    # 再開: 済みの行は作らない
    count = len((work / "log.jsonl").read_text().splitlines())
    assert run("synth", str(lines), "--out", str(work), "--only", "mina", "gon") == 0
    assert len((work / "log.jsonl").read_text().splitlines()) == count

    # 見直し: ページを作る（配らない）→ 声を直す人だけ caption が直る
    assert run("review", str(captions), "--out", str(work), "--no-serve") == 0
    data = json.loads((work / "review" / "data.json").read_text())
    mina = next(i for i in data["items"] if i["id"] == "mina")
    assert mina["voiced"] and mina["voiceGender"] == "女" and mina["voiceAge"] == 28 and mina["lines"]
    assert (work / "review" / "index.html").exists() and (work / "review" / mina["ref"]).exists()
    saved = tmp_path / "latest.json"
    saved.write_text(json.dumps({"version": 1, "items": [
        {"id": "mina", "gender": "男", "age": 35, "fix": "voice", "note": "もっと低く"},
        {"id": "gon", "gender": "女", "age": 20, "fix": "image", "note": ""},
    ]}), encoding="utf-8")
    assert run("apply", str(saved), str(captions), "--out", str(work)) == 0
    after = json.loads(captions.read_text())
    assert after["mina"]["caption"].startswith("35歳の男性。") and after["mina"]["redo"] is True
    assert after["gon"]["caption"] == "50歳の男性。低い声。"  # 画像を直す人の声は触らない
    assert not (work / "mina").exists() and not (work / "presets" / "mina.json").exists() and list((work / "_previous").iterdir())
    # 作り直し: design → score → preset（redo の声は自動で置き換わる）
    assert run("design", str(captions), "--out", str(work), "--n", "1", "--only", "mina") == 0
    assert run("score", str(captions), "--out", str(work), "--only", "mina") == 0
    assert run("preset", str(captions), "--out", str(work), "--only", "mina") == 0
    assert "redo" not in json.loads(captions.read_text())["mina"]
    assert json.loads((work / "presets" / "mina.json").read_text())["gender"] == "男"


def test_stop_file_stops_before_the_next_item(client, tmp_path):
    import voicecast

    sonic = InProcessClient.make(client)
    work = tmp_path / "w"
    work.mkdir()
    (work / "STOP").write_text("")
    captions = tmp_path / "c.json"
    captions.write_text(json.dumps({"a": {"caption": CHAR["caption"], "ref_text": CHAR["ref_text"]}}, ensure_ascii=False))
    assert voicecast.main(["design", str(captions), "--out", str(work)], client=sonic) == 0
    assert not (work / "a").exists()


def test_review_server_saves_and_refuses_bad_posts(tmp_path):
    import threading
    import urllib.request
    import http.server

    import vc_review

    review_dir = tmp_path / "r"
    review_dir.mkdir()
    (review_dir / "index.html").write_text("ok")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), vc_review.make_handler(review_dir))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        req = urllib.request.Request(base + "/save", json.dumps({"items": [{"id": "a"}]}).encode(), {"content-type": "application/json"})
        assert json.load(urllib.request.urlopen(req))["ok"] is True
        assert json.loads((review_dir / "saves" / "latest.json").read_text())["items"][0]["id"] == "a"
        for body in (b"not json", json.dumps({"x": 1}).encode()):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(base + "/save", body))
            assert error.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(urllib.request.Request(base + "/other", b"{}"))
        assert error.value.code == 404
    finally:
        server.shutdown()


def test_workflow_accepts_the_controldeck_envelope(client):
    """目的: ControlDeck の workflow executor は {input, correlation} で包んで呼ぶ。包みを開かずに読み、
    本番の Project Lab「声と立ち絵」から呼ぶと必ず invalid_voice_cast になった（2026-12-09）。"""
    wrapped = {"input": {"stage": "design", "character": CHAR, "candidates": 1},
               "correlation": {"execution_id": None, "node_id": None}}
    reply = client.post("/addon/v1/workflow/voice/cast", json=wrapped)
    assert reply.status_code == 200, reply.text
    assert reply.json()["stage"] == "design" and len(reply.json()["candidates"]) == 1
