"""画面の刷新（共通の UI キット + SonicForge の新しい画面）で足した・直したものの試験。

目的ごとに 1 つずつ。何を守るための試験かは各 docstring に書く。画面そのものの動き
（入口・エキスパート・待ちの表示・320px・日英）は scripts/ui_e2e.mjs が実ブラウザで見る。
"""
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from test_core import load_app

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"

# ControlDeck のブラウザ橋が知っている名前（backend/app/addons/bridge.py の METHOD_CAPABILITY）。
# ここに無い名前はホストが 422 method_not_supported で断る。
HOST_BRIDGE_METHODS = {
    "host.context.get", "host.theme.get", "host.route.open", "host.route.sync", "host.title.set",
    "host.file.pick", "host.file.export", "host.project.pick", "host.job.open", "host.job.subscribe",
    "host.notification.show", "host.permission.has", "host.busy.set",
    "host.audio.record.start", "host.audio.record.stop",
}


def _sources() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for folder in ("kit", "src") for path in sorted((FRONTEND / folder).glob("*.ts*")))


def test_frontend_calls_only_bridge_methods_the_host_knows():
    """画面が呼ぶ橋の名前は、ホストが知っているものだけであること。

    以前は書き出し先を `host.files.export`（複数形）で頼んでいた。ホストにあるのは
    `host.file.export` で、複数形は 422 で断られる——「ControlDeck のプロジェクトへ
    書き出す」は一度も通っていなかった。名前を文字列の存在で確かめるだけだと
    同じ誤りを見逃すので、ホストの表と突き合わせる。
    """
    sources = _sources()
    called = set(re.findall(r'call(?:<[^>]*>)?\(\s*"(host\.[a-z_.]+)"', sources))
    assert len(called) >= 6, "橋の呼び出しが見つからない（探し方が壊れている）"
    assert called <= HOST_BRIDGE_METHODS, f"ホストに無い名前: {sorted(called - HOST_BRIDGE_METHODS)}"
    assert "host.file.export" in called
    # キットが持つ名前の表も、ホストの表と同じであること。
    listed = re.search(r"HOST_METHODS = \[(.*?)\] as const", sources, re.S).group(1)
    assert set(re.findall(r'"(host\.[a-z_.]+)"', listed)) == HOST_BRIDGE_METHODS
    built = (FRONTEND / "vendor/forge-kit.js").read_text(encoding="utf-8") + (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert "host.files.export" not in built and "host.file.export" in built


def test_frontend_does_not_keep_state_in_browser_storage():
    """好みはサーバーに置くこと。埋め込みの枠は不透明 origin で、localStorage は例外になる。

    以前は try/catch で握りつぶしていたので、ControlDeck の中では「詳細」も最後の
    入口も毎回忘れていた。黙って効かない保存先を二度と使わない。
    """
    usage = r"\b(localStorage|sessionStorage)\s*[.\[]|\bindexedDB\s*\.|document\.cookie"
    assert not re.search(usage, _sources())
    assert not re.search(usage, (FRONTEND / "app.js").read_text(encoding="utf-8"))


def test_built_frontend_matches_the_recorded_kit():
    """vendor のキットが、記録した版・sha256 のものであること。

    キットは MediaForge にも同じものを写して使う。手で書き換えると 2 つの Add-on が
    ずれるので、成果物の指紋を持っておく。
    """
    record = json.loads((FRONTEND / "vendor/forge-kit.json").read_text(encoding="utf-8"))
    version = re.search(r'VERSION\s*=\s*"([^"]+)"', (FRONTEND / "kit/index.ts").read_text(encoding="utf-8")).group(1)
    assert record["version"] == version
    for name, digest in record["files"].items():
        assert hashlib.sha256((FRONTEND / "vendor" / name).read_bytes()).hexdigest() == digest, name
    for name in ("vendor/forge-kit.js", "app.js"):
        assert "</script" not in (FRONTEND / name).read_text(encoding="utf-8").lower(), name


def test_ui_preferences_round_trip_and_reject_unknown_fields(env):
    """画面の好み（エキスパート・最後の入口・言語）がサーバーに残ること。"""
    module = load_app()
    with TestClient(module.app) as client:
        assert client.get("/addon/v1/ui/preferences").json() == {"expert": False, "purpose": "speak", "locale": "", "localization_batch": ""}
        saved = client.put("/addon/v1/ui/preferences", json={"expert": True, "purpose": "music"})
        assert saved.status_code == 200 and saved.json()["expert"] is True
        # 送らなかった項目は消さない。
        client.put("/addon/v1/ui/preferences", json={"locale": "en"})
        assert client.get("/addon/v1/ui/preferences").json() == {"expert": True, "purpose": "music", "locale": "en", "localization_batch": ""}
        assert client.put("/addon/v1/ui/preferences", json={"anything": 1}).status_code == 422
        assert client.put("/addon/v1/ui/preferences", json={"locale": "fr"}).status_code == 422


def _make(client: TestClient, task: str, inp: dict) -> dict:
    created = client.post("/addon/v1/tasks", json={"task": task, "input": inp})
    assert created.status_code == 200, created.text
    for _ in range(200):
        job = client.get(f"/addon/v1/jobs/{created.json()['job_id']}").json()
        if job["state"] not in {"queued", "running"}:
            assert job["state"] == "succeeded", job
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_assets_say_what_they_are_and_can_be_deleted(env):
    """一覧の素材が「何を作ったか」を名乗り、消せること。

    以前はカードがどれも「音声」としか出ず、聞くまで見分けが付かなかった。消す口も
    無く、ライブラリは増える一方だった。
    """
    module = load_app()
    with TestClient(module.app) as client:
        first = _make(client, "speech.tts.synthesize", {"text": "こんにちは。今日はいい天気ですね。"})
        second = _make(client, "audio.sfx.generate", {"prompt": "door slam", "duration_sec": 2})
        third = _make(client, "music.generate", {"prompt": "calm synth", "duration_sec": 5, "instrumental": True})
        assert first["summary"].startswith("こんにちは")
        assets = client.get("/addon/v1/assets").json()["assets"]
        by_task = {asset["task"]: asset for asset in assets}
        assert by_task["speech.tts.synthesize"]["title"].startswith("こんにちは")
        assert by_task["audio.sfx.generate"]["title"] == "door slam"

        target = first["result"]["asset_id"]
        content = module.base.settings.data_dir
        from sonicforge.db import Asset
        with module.base.session_factory() as session:
            path = content / session.get(Asset, target).relative_path
        assert path.is_file()
        removed = client.delete(f"/addon/v1/assets/{target}")
        assert removed.status_code == 200 and removed.json()["deleted"] == [target]
        assert not path.exists()
        assert client.get(f"/addon/v1/assets/{target}").status_code == 404
        assert client.delete(f"/addon/v1/assets/{target}").status_code == 404

        batch = client.post("/addon/v1/assets/delete", json={"asset_ids": [second["result"]["asset_id"], third["result"]["asset_id"], "asset:missing"]})
        assert batch.status_code == 200
        assert sorted(batch.json()["deleted"]) == sorted([second["result"]["asset_id"], third["result"]["asset_id"]])
        assert batch.json()["missing"] == ["asset:missing"]
        assert client.get("/addon/v1/assets").json()["assets"] == []
        # 消した素材の job は履歴に残る（何を頼んだかの記録）。
        assert len(client.get("/addon/v1/jobs").json()["jobs"]) == 3


def test_host_client_uses_its_default_timeout_and_names_the_long_calls():
    """Host への要求が、既定の 10 秒で切れること。長くかかる要求だけ名指しで延ばすこと。

    以前は `_raw` が毎回 `timeout=None` を渡していた。httpx は明示の None を「制限
    なし」と読むので、constructor の 10 秒は一度も効いていなかった。Host が黙ると、
    1 秒おきの取消の確認も GPU の順番待ちも永久に待つ。
    """
    from sonicforge.host.client import ADMISSION_TIMEOUT_SEC, ControlDeckHostClient, HostIdentity

    seen: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen[f"{request.method} {request.url.path}"] = dict(request.extensions["timeout"])
        return httpx.Response(200, json={"request_id": "r1", "state": "waiting"})

    async def run() -> None:
        client = ControlDeckHostClient("http://127.0.0.1:8765", transport=httpx.MockTransport(handler))
        identity = HostIdentity("Bearer abc", subject="1", expires_at=int(time.time()) + 300)
        await client.job_control(identity, "job-1")
        await client.resource_status(identity, "r1")
        await client.request_resource(identity, {"job_id": "job-1"})
        await client.close()

    asyncio.run(run())
    control = next(value for key, value in seen.items() if key.endswith("/control"))
    status = seen["GET /api/v1/addon-runtime/sonic-forge/resources/requests/r1"]
    admission = seen["POST /api/v1/addon-runtime/sonic-forge/resources/requests"]
    assert control["read"] == 10.0 and status["read"] == 10.0
    assert admission["read"] == ADMISSION_TIMEOUT_SEC == 120.0


class _WaitingHost:
    """受理までに数回「待ち」を返す Resource Broker のまね。"""

    def __init__(self, statuses: list):
        self.statuses = list(statuses)
        self.activated: list[str] = []

    async def request_resource(self, identity, payload):
        return self._next()

    async def resource_status(self, identity, request_id):
        return self._next()

    def _next(self):
        value = self.statuses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    async def lease_action(self, identity, lease_id, action):
        self.activated.append(action)
        return {}

    async def cancel_resource(self, identity, request_id):
        return {}

    async def update_job(self, *args, **kwargs):
        return {}


def _manager(host):
    from sonicforge.config import ensure_directories, load_settings
    from sonicforge.db import Job, make_session_factory
    from sonicforge.events import EventBus
    from sonicforge.jobs import JobManager

    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    manager = JobManager(settings, factory, EventBus(), host_client=host)
    manager._gpu_required = lambda request: True  # fake worker でも broker の道を通す
    with factory() as session:
        session.add(Job(id="job:w", task="music.generate", state="running", request={"task": "music.generate"}))
        session.commit()
    return manager, factory


def _execution():
    from sonicforge.host.client import HostIdentity
    from sonicforge.jobs import HostedExecution

    identity = HostIdentity("Bearer abc", subject="1", expires_at=int(time.time()) + 3600, granted_capabilities=frozenset({"resources.acquire"}))
    return HostedExecution(identity=identity, host_job_id="host-1")


def test_waiting_for_the_gpu_reports_reason_position_and_estimate(env, monkeypatch):
    """GPU の順番待ちが、理由・順番・見込みを形のあるデータで運ぶこと。

    以前は result.message に `Waiting for GPU: <reason>` という英語の文を入れ、画面は
    それをそのまま出していた（reason はホストの enum、たとえば yield_thrash_cost）。
    画面の辞書が日本語にできるよう、enum と数字のまま渡す。
    並んでいる間の一時的な不達（Host が数秒黙る）で、順番待ちごと捨てないことも確かめる。
    """
    from sonicforge import jobs as jobs_module
    from sonicforge.db import Job
    from sonicforge.host.client import HostApiError

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(jobs_module.asyncio, "sleep", no_sleep)
    waiting = {"request_id": "r1", "state": "waiting", "reason": "yield_minimum_uptime", "queue_position": 2, "eta_sec": 95.0,
               "eta_confidence": "estimated", "blocking": [{"owner": "llm:gateway-main", "bytes": 1}, {"owner": "media-forge:job-9", "bytes": 2}]}
    host = _WaitingHost([waiting, HostApiError("host_unreachable", "down"), waiting, {"request_id": "r1", "state": "granted", "lease_id": "l1", "granted_bytes": 9 * 1024**3}])
    manager, factory = _manager(host)
    seen: list[dict] = []
    original = manager._set

    async def record(job_id, **values):
        seen.append(values)
        await original(job_id, **values)

    manager._set = record
    execution = _execution()

    async def run():
        renew = await manager._acquire_resource("job:w", {"task": "music.generate", "routing": {}}, execution)
        renew.cancel()

    asyncio.run(run())
    waits = [values["result"]["wait"] for values in seen if isinstance(values.get("result"), dict) and "wait" in values["result"]]
    assert waits and waits[0] == {"reason": "yield_minimum_uptime", "queue_position": 2, "eta_sec": 95, "eta_confidence": "estimated", "blocking": ["llm", "media-forge"]}
    # 画面にそのまま出る message に、理由の enum を混ぜない。
    assert all("yield_" not in str(values["result"].get("message", "")) for values in seen if isinstance(values.get("result"), dict))
    assert execution.lease_id == "l1" and host.activated == ["activate"]
    # 貸し出されたら、待ちの表示を消す。
    with factory() as session:
        assert "wait" not in (session.get(Job, "job:w").result or {})


@pytest.mark.parametrize("state, code", [("expired", "resource_wait_expired"), ("rejected", "resource_rejected")])
def test_a_wait_that_ends_without_a_lease_says_why(env, state, code):
    """順番待ちが貸し出しに至らず終わったとき、切れたのか断られたのかを符号で名乗ること。

    以前は `GPU resource request ended: expired` を worker_failed として残していた。
    画面からは「生成が失敗した」としか言えず、待てば通るのか直すべきなのかが分からない。
    """
    from sonicforge.jobs import ResourceWaitError

    manager, _factory = _manager(_WaitingHost([{"request_id": "r1", "state": state}]))

    async def run():
        await manager._acquire_resource("job:w", {"task": "music.generate", "routing": {}}, _execution())

    with pytest.raises(ResourceWaitError) as error:
        asyncio.run(run())
    assert error.value.code == code


def test_a_job_waiting_behind_another_job_says_so(env):
    """Add-on の中で前の仕事を待っている job が、待っていることと順番を名乗ること。

    重い worker は 1 本ずつ流す。以前は待っている job も state は running・進捗 1% の
    ままで、画面からは「動いているのに進まない」としか見えなかった。
    """
    from sonicforge.db import Job

    manager, factory = _manager(None)
    with factory() as session:
        session.add(Job(id="job:second", task="audio.sfx.generate", state="running", request={}))
        session.commit()
    observed: dict = {}

    async def run():
        release = asyncio.Event()

        async def first():
            async with manager.serialized("job:w"):
                await release.wait()

        async def second():
            async with manager.serialized("job:second"):
                with factory() as session:
                    observed["after"] = dict(session.get(Job, "job:second").result or {})

        one = asyncio.create_task(first())
        await asyncio.sleep(0.01)
        two = asyncio.create_task(second())
        await asyncio.sleep(0.05)
        with factory() as session:
            observed["while_waiting"] = dict(session.get(Job, "job:second").result or {})
            observed["running_job"] = dict(session.get(Job, "job:w").result or {})
        release.set()
        await asyncio.gather(one, two)

    asyncio.run(run())
    assert observed["while_waiting"] == {"wait": {"reason": "local_queue", "queue_position": 1}}
    assert "wait" not in observed["running_job"]  # 走っている側には付けない
    assert observed["after"] == {}  # 自分の番が来たら消す
    assert manager._local_queue == []


def test_an_unmeasured_task_is_not_treated_as_music(env):
    """知らない task を、測ってもいないのに「音楽（20 GiB・占有）」として申告しないこと。

    以前の判定は「speech. でも audio. でもないもの＝音楽」だった。新しい task を足した
    途端に LLM を降ろしに行く。音楽は名前で名指しし、知らないものは見積りが無いと断る。
    """
    from sonicforge.workers import WorkerError

    manager, _factory = _manager(None)
    assert manager._resource_estimate({"task": "music.generate"}, "j")["compute_mode"] == "exclusive-preferred"
    assert manager._resource_estimate({"task": "audio.sfx.generate"}, "j")["compute_mode"] == "shared-safe"
    with pytest.raises(WorkerError):
        manager._resource_estimate({"task": "video.generate"}, "j")


def test_the_sfx_length_contract_says_two_seconds_everywhere():
    """効果音の長さの説明が、実装（2〜120 秒）と同じことを言っていること。

    契約の説明だけが「0.1〜120 秒」と書いていて、エージェントが 0.5 秒を頼んで断られていた。
    """
    from sonicforge.schemas import DURATION_LIMITS

    assert DURATION_LIMITS["audio.sfx.generate"] == (2.0, 120.0)
    for name in ("generate-request.json", "generate-batch-request.json"):
        text = (ROOT / "schemas" / name).read_text(encoding="utf-8")
        assert "0.1〜120 秒で頼んだ長さちょうど" not in text and "2〜120 秒" in text, name
    constants = (FRONTEND / "src/constants.ts").read_text(encoding="utf-8")
    assert "SFX_MIN_SEC = 2" in constants and "SFX_MAX_SEC = 120" in constants
    # 種類ごとの既定の長さも、下限を割らない（UI の種類は以前 1 秒で、選ぶと必ず断られていた）。
    for seconds in re.findall(r'task: "audio\.[a-z.]+", seconds: ([0-9.]+)', constants):
        assert float(seconds) >= 2.0


# ── 画面のソースに対する不変条件 ────────────────────────────────────────
# 以前は tests/test_core.py が旧 app.js の文字列を見ていた。画面を作り直したので、同じ目的を
# 新しいソース（frontend/kit・frontend/src）に対して確かめ直す。動きそのものは ui_e2e.mjs が見る。

def _read(name: str) -> str:
    return (FRONTEND / name).read_text(encoding="utf-8")


def test_meeting_is_an_everyday_entry_and_expert_ones_are_marked():
    """会議はエキスパートに閉じ込めないこと。実験的・一括向けの入口だけがエキスパートであること。"""
    constants = _read("src/constants.ts")
    purposes = constants[constants.index("export const PURPOSES"):constants.index("export const isPurpose")]
    expert = set(re.findall(r'\{ id: "([a-z]+)", icon: "[a-z]+", expert: true', purposes))
    everyday = set(re.findall(r'\{ id: "([a-z]+)", icon: "[a-z]+", capability', purposes))
    assert expert == {"chat", "batch", "pipeline"}
    assert everyday == {"speak", "voices", "transcribe", "meeting", "sfx", "music"}
    # エキスパートの断片は hidden ではなく DOM から外す（見えないのに効く欄を作らない）。
    components = _read("kit/components.tsx")
    expert_only = components[components.index("export function ExpertOnly"):components.index("/* ── ボタン")]
    assert "if (!useExpert()) return null;" in expert_only


def test_recording_goes_through_the_host_inside_control_deck():
    """埋め込み枠ではマイクを開けないので、録音は host に頼ること。

    add-on frame は allow-same-origin なしの sandbox、つまり不透明 origin で動く。ブラウザは
    そこでの getUserMedia を SecurityError で拒む。録音・会議・会話のどれも、橋があるときは
    host が開いたマイクの PCM を受け取る経路を通る。
    """
    audio = _read("src/audio.ts")
    start = audio[audio.index("export async function startRecording"):]
    assert start.index("hostCaptureAvailable()") < start.index("getUserMedia")
    assert '"host.audio.record.start"' in audio and '"host.audio.record.stop"' in audio and '"audio.frame"' in audio
    live = _read("src/live.tsx")
    meeting = live[live.index("async function startMeeting"):live.index("function stopMeeting")]
    assert meeting.index("hostCaptureAvailable()") < meeting.index("getUserMedia")
    # host は 16kHz モノラルの Int16 を送る。会議の frame と同じ形にしておく。
    assert "HOST_CAPTURE_RATE = 16000" in audio and "MEETING_RATE = 16000" in live
    manifest = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))
    assert "audio.capture" in manifest["host_capabilities"]


def test_pipeline_ai_instruction_reaches_the_runtime():
    """パイプラインの自由文の指示が、runtime が読むキー（system_prompt）で届くこと。"""
    pipeline = _read("src/pipeline.tsx")
    assert "stage.instruction.trim()" in pipeline and "system_prompt: instruction" in pipeline
    assert "parameters.instruction" not in pipeline
    from sonicforge import pipeline_runtime
    assert 'stage.parameters.get("system_prompt")' in Path(pipeline_runtime.__file__).read_text(encoding="utf-8")


def test_models_are_chosen_by_name_and_unknown_ids_still_show():
    """モデルは名前で選ぶこと（自由入力にしない）。知らない id が来ても、消えずに id のまま並ぶこと。"""
    shared = _read("src/shared.tsx")
    assert "hasMessage(`model.${item.id}`) ? t(`model.${item.id}`) : item.id" in shared
    assert 'api.get<ModelCatalog>("/models")' in _read("src/state.ts")


def test_every_entry_has_a_picture_and_a_readable_name():
    """入口は絵だけにしないこと。名前を必ず添え、選んでいるものを読み上げにも伝えること。"""
    components = _read("kit/components.tsx")
    bar = components[components.index("export function PurposeBar"):components.index("/* ── 面・並べ方")]
    assert "<Icon name={item.icon} />" in bar and "<span>{item.label}</span>" in bar and "aria-pressed={item.id === value}" in bar
    messages = _read("src/messages.ts")
    for purpose in ("speak", "voices", "transcribe", "meeting", "sfx", "music", "chat", "batch", "pipeline"):
        assert f'"purpose.{purpose}"' in messages and f'"purpose.{purpose}.summary"' in messages


def test_meeting_shows_each_utterance_as_it_arrives_and_keeps_your_place():
    """会議の書き起こしは 1 発言 1 枚。確定を待たずに枠を出し、同じ枠を書き換えること。

    確定だけを待つと、区切りの長さぶん何も起きない。原文と訳は後続の知らせで消さない。
    過去を読み返している最中に最新へ引き戻さない。話し始めたら、読むものを先に置く。
    """
    live = _read("src/live.tsx")
    assert 'message.type.startsWith("meeting.segment.")' in live
    assert "item.sequence === message.sequence" in live
    assert "message.source_text ?? previous?.source_text" in live and "message.translated_text ?? previous?.translated_text" in live
    assert "fk-segment-meta" in live and 't("live.waitingText")' in live
    assert "stick.current" in live  # 下端にいるときだけ追う
    assert "{transcriptFirst ? [reading, controls] : [controls, reading]}" in live
    styles = _read("kit/kit.css")
    card = styles[styles.index(".fk-segment {"):styles.index(".fk-segment[data-role")]
    assert "border-radius" in card


def test_screens_with_their_own_flow_do_not_show_the_generation_stage():
    """会議・会話・セリフ一括では、生成用の結果欄（最近作ったもの等）を出さないこと。"""
    for name in ("src/live.tsx", "src/batch.tsx"):
        assert "<Stage" not in _read(name), name
    assert "<Stage" in _read("src/forms.tsx") and "<Stage" in _read("src/pipeline.tsx")


def test_every_public_capability_is_reachable_from_the_screen():
    """画面から到達できる先が、公開 API の機能を取りこぼしていないこと。"""
    sources = _sources()
    for path in ("/pipelines/compile", '"/pipelines"', "/delivery/audio/profiles", "/devices/pairings", "/meetings", "/setup/plan",
                 '"/voices"', "/localization/batches", "/setup/credentials", "/assets/delete"):
        assert path in sources, path
    for retired in ("/tts/samples/", "/tts/models/upload", "/tts/preferences"):
        assert retired not in sources, retired
    for task in ("speech.tts.synthesize", "speech.asr.transcribe", "audio.sfx.generate", "audio.ambience.generate", "music.generate", "speech.localization.batch"):
        assert task in sources, task


def test_lists_do_not_fetch_audio_until_play_is_pressed():
    """一覧を開いただけで音を取りに行かないこと。

    preload="none" は「取らない」の保証にならない（iOS の Safari は守らないことがある）。
    押されるまで <audio> そのものを作らなければ、どのブラウザでも取りようがない。
    """
    components = _read("kit/components.tsx")
    lazy = components[components.index("export function LazyAudio"):components.index("export interface AssetView")]
    assert lazy.index("if (!on) return <Button") < lazy.index("<audio")
    views = _read("src/views.tsx")
    library = views[views.index("export function LibraryView"):views.index("export function ActivityView")]
    assert "<LazyAudio" in library and "<audio" not in library
    assert "<audio" not in _read("src/batch.tsx")


def test_speech_engines_match_language_and_moss_is_selected_explicitly():
    """日本語は Irodori、英語は Supertonic、効果音は選択時に MOSS を使う。"""
    constants = _read("src/constants.ts")
    forms = _read("src/forms.tsx")
    messages = _read("src/messages.ts")
    assert 'IRODORI_ENGINE = "tts.irodori"' in constants and 'MOSS_SFX_ENGINE = "audio.moss-sfx"' in constants
    assert "MOSS_MIN_SEC = 0.5" in constants and "MOSS_MAX_SEC = 30" in constants
    assert '{ id: "sfx-moss", profile: "sfx-moss", expert: true }' in constants
    assert '{ id: "tts-irodori", profile: "tts-irodori" }' in constants
    assert '"hq-audio"' in constants
    assert "moss ? MOSS_SFX_ENGINE : null" in forms
    assert 'SUPERTONIC_ENGINE = "tts.supertonic"' in constants
    assert 'const engine = english ? SUPERTONIC_ENGINE : japanese ? IRODORI_ENGINE : null' in forms
    assert "input.emotion = instruction" in forms and "content_language: form.language" in forms
    assert "disabled={gated || blocked}" in forms and "useEnglishBuiltin" in forms
    assert 'useGated(kind.task, moss ? MOSS_SFX_COMPONENT : undefined)' in forms
    assert "tts.qwen3" not in constants and "tts.gpt-sovits" not in constants
    # 日英の文言は読み上げ言語とは別に維持する。
    for key in ("component.sfx-moss", "component.tts-irodori", "component.tts-supertonic", "setup.termsSupertonic", "speak.irodoriOnly", "sfx.engine", "speak.emotion",
                "model.OpenMOSS-Team/MOSS-SoundEffect-v2.0", "model.Aratako/Irodori-TTS-v4.1-Small", "setup.profile.hq-audio"):
        assert messages.count(f'"{key}"') == 2, key


def test_irodori_can_be_installed_from_where_it_is_chosen_and_used_two_ways():
    """Irodori を選ぶ所（読み上げ・声づくり）から、部品（重みの取得を含む）をそのまま入れられ、
    進み具合が見えること。説明文で作る声・見本の音で読む入口があること。

    根拠: 2026-12-08 の依頼「モデルのダウンロードを機能ページにつけて」。以前は未準備だと
    選べず（無効）、設定を開かないと入れられなかった。
    """
    shared = _read("src/shared.tsx")
    forms = _read("src/forms.tsx")
    voices = _read("src/voices.tsx")
    built = _read("app.js")
    # 入れるボタンと、進行中のジョブの表示（同意が要る部品は設定へ送る）
    assert 'data-install={component}' in shared and 'startSetup("apply"' in shared
    assert 'item.task === "system.setup"' in shared and "JobCard" in shared
    assert 'component === "tts-irodori"' in shared
    # 読み上げも声づくりも、準備していない場合は誘導を出して送信を止める。
    assert 'useGated("speech.tts.synthesize", component)' in forms
    assert '<SetupGate capability="speech.tts.synthesize" component={component} />' in forms
    assert 'useGated("speech.tts.synthesize", IRODORI_COMPONENT)' in voices
    assert '<SetupGate capability="speech.tts.synthesize" component={IRODORI_COMPONENT} />' in voices
    assert "disabled={gated || blocked}" in forms and "disabled={saving || gated}" in voices
    assert "input.upload_id = reference.uploadId" in forms
    assert 'languages: ["ja"], engine_id: IRODORI_ENGINE' in voices
    assert 'type VoiceMethod = "design" | "clone"' in voices
    assert "recipe.reference_upload = reference.uploadId" in voices
    assert "isSpeakableVoice" in voices and "data-voice-bulk-delete" in voices
    # 成果物（コミットする app.js）にも入っていること
    assert "data-install" in built and "upload_id" in built
    messages = _read("src/messages.ts")
    for key in ("gate.install", "speak.irodoriReference", "speak.irodoriOnly",
                "model.Aratako/Irodori-TTS-600M-v3-VoiceDesign"):
        assert messages.count(f'"{key}"') == 2, key


def test_reading_dictionary_and_speech_check_reach_the_built_screen():
    """読みの辞書の画面・読み上げの要求の新しい項目・検査結果の描画が、成果物に入っていること。"""
    built = _read("app.js")
    assert "/readings" in built and "/entries/delete" in built and "/import" in built
    assert "reading_dictionaries" in built and "speech_check" in built
    assert "dictionary_candidates" in built and "data-candidate-add" in built
    # 辞書と検査はエキスパートの項目。既定（auto・辞書なし）のときは何も送らない。
    forms = _read("src/forms.tsx")
    assert "expert && !english && form.readingDictionaries.length" in forms and 'form.speechCheck !== "auto"' in forms
