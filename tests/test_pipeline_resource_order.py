import asyncio
import time

import httpx
import pytest

from sonicforge.audio import write_tone_wav
from sonicforge.config import ensure_directories, load_settings
from sonicforge.db import Job, make_session_factory
from sonicforge.events import EventBus
from sonicforge.host.client import ControlDeckHostClient, HostIdentity
from sonicforge.jobs import HostedExecution, JobManager
from sonicforge.pipeline_runtime import PipelineRuntime
from sonicforge.pipeline_schema import PipelineRequest


@pytest.mark.parametrize("old_tts", ["tts.qwen3", "tts.gpt-sovits"])
@pytest.mark.asyncio
async def test_asr_ai_tts_releases_between_stages(env, monkeypatch, old_tts):
    wav = env / 'input.wav'
    write_tone_wav(wav)
    audio_bytes = wav.read_bytes()
    order = []

    async def handler(request):
        path = request.url.path
        if path.endswith('/gateway/capabilities'):
            return httpx.Response(200, json={
                'protocol_version': '1.0',
                'addon_id': 'sonic-forge',
                'control_plane': {
                    'jobs': {'write': True},
                    'resources': {'acquire': True},
                    'files': {'pick': True},
                    'ai': {
                        'inference': True,
                        'release': True,
                        'capabilities': {'text.generate': True, 'vision.analyze': False},
                    },
                },
                'transports': {'runtime_http': {'available': True}, 'device_session': {'available': False}},
            })
        if path.endswith('/grants/grant:audio'):
            return httpx.Response(200, json={
                'grant_id': 'grant:audio', 'kind': 'read', 'name': 'input.wav', 'size': len(audio_bytes)
            })
        if path.endswith('/grants/grant:audio/content'):
            return httpx.Response(200, content=audio_bytes)
        if path.endswith('/ai/complete'):
            order.append('ai.complete')
            return httpx.Response(200, json={'content': '日本語の返事です。', 'capability': 'text.generate'})
        if path.endswith('/ai/release'):
            order.append('ai.release')
            return httpx.Response(200, json={'released': True, 'reason': 'released', 'freed_bytes': 1})
        if '/jobs/' in path and request.method == 'PATCH':
            return httpx.Response(200, json={'ok': True})
        if path.endswith('/control'):
            return httpx.Response(200, json={'status': 'running', 'cancel_requested': False})
        return httpx.Response(404, json={'detail': 'missing'})

    settings = load_settings()
    ensure_directories(settings)
    factory = make_session_factory(settings)
    host = ControlDeckHostClient('http://127.0.0.1:8765', transport=httpx.MockTransport(handler))
    manager = JobManager(settings, factory, EventBus(), host_client=host)

    def gpu_required(request):
        if request["task"] == "speech.tts.synthesize":
            assert request["routing"]["engine"] == "tts.irodori"
            assert request["routing"].get("model") is None
        return True

    async def acquire(_job_id, request, _execution):
        order.append('acquire:' + request['task'])
        return None

    async def release(_execution):
        order.append('release')

    monkeypatch.setattr(manager, '_gpu_required', gpu_required)
    monkeypatch.setattr(manager, '_acquire_resource', acquire)
    monkeypatch.setattr(manager, '_release_resource', release)

    runtime = PipelineRuntime(jobs=manager, session_factory=factory, host_client=host)
    identity = HostIdentity(
        authorization='Bearer test',
        addon_id='sonic-forge',
        subject='job:host-test',
        expires_at=int(time.time()) + 300,
        granted_capabilities=frozenset({'jobs.write', 'resources.acquire', 'files.pick', 'ai.inference'}),
    )
    pipeline = PipelineRequest.model_validate({
        'pipeline': 'voice-agent-turn',
        'input': {'kind': 'audio_grant', 'grant_id': 'grant:audio'},
        'stages': [
            {'id': 'asr', 'kind': 'speech.asr', 'routing': {'engine': 'fake', 'model': None, 'device': 'auto'}},
            {'id': 'llm', 'kind': 'host.ai.text'},
            {'id': 'tts', 'kind': 'speech.tts', 'routing': {'engine': old_tts, 'model': 'obsolete-pack', 'device': 'auto'}},
        ],
        'delivery': {'mode': 'asset', 'profile': 'test'},
    })
    row = runtime.create(pipeline, hosted=HostedExecution(identity=identity, host_job_id='host-test'))

    for _ in range(150):
        await asyncio.sleep(0.03)
        with factory() as session:
            terminal = session.get(Job, row.id)
            if terminal is not None and terminal.state not in {'queued', 'running'}:
                state = terminal.state
                error = terminal.error_message
                break
    else:
        raise AssertionError('pipeline did not finish')

    assert state == 'succeeded', error
    assert order[:6] == [
        'acquire:speech.asr.transcribe',
        'release',
        'ai.complete',
        'ai.release',
        'acquire:speech.tts.synthesize',
        'release',
    ]
    await host.close()


def test_a_job_shares_the_device_with_a_resident_llm(env):
    """exclusive だと、LLM が載っている間は VRAM の空きに関係なく断られる。

    broker の受理は `exclusive and (leases or providers)` で落ちる。LLM は
    provider 予約として常駐するので、空き容量を見る前に弾かれていた。実測
    （2026-09-05、31.86GiB のカードに 21.42GiB の LLM、空き 10.4GiB）:

        exclusive-preferred → 通らない
        shared-safe         → 通る

    バイトの勘定は broker の admitted_free_bytes が見ているので、共有にしても
    容量を超えて受理されることはない。
    """
    settings = load_settings()
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    for task in ("speech.tts.synthesize", "speech.asr.transcribe", "audio.master"):
        estimate = manager._resource_estimate({"task": task}, "job_1")
        assert estimate["compute_mode"] == "shared-safe", task

    # 音楽だけは別。20 GiB を要るので LLM と同居できず、単独で走る。
    # broker が exclusive で塞がれた要求を「置けない」と数えるようになったので、
    # 常駐の LLM へ退去を頼めるようになった（使用中なら断られて待つ）。
    music = manager._resource_estimate({"task": "music.compose"}, "job_1")
    assert music["compute_mode"] == "exclusive-preferred"


def test_the_declared_vram_matches_what_the_engines_measured(env):
    """多めに言うと、LLM が載っている間は空きがあっても弾かれる。

    実測（2026-09-05、gfx1201 / R9700、GPU 占有）:

        speech.asr.transcribe   1.84 GiB   whisper-large-v3-turbo、5 秒の音声
        speech.tts.synthesize   2.49 GiB   Qwen3-TTS CustomVoice、bfloat16
        music.*                27.8 GiB   ACE Music の起動の山（2026-12-12 の実測。ACE-Step は 0.13.0 で消した）

    音楽は 2026-09-06 に測り直した。GPU を単独で占有し、30 秒の生成で
    ピーク 19,663 MiB（MAX_CUDA_VRAM=20 を渡すと 16,600 MiB）。DiT の読み込みだけを
    見ていた 11.78 GiB は約 7 GB 過小で、broker は「入る」と判じて部分的な予算を
    貸していた。ACE-Step は貸された枠を見ずに読み込むので、そのまま OOM で落ちる。

    LLM 21.42 GiB が載っているときの残りは 10.44 GiB なので、実測値なら ASR も
    TTS も共存できる。以前の申告（5 / 8 / 18 GB）では全部弾かれていた。
    """
    from sonicforge.config import load_settings
    from sonicforge.db import make_session_factory
    from sonicforge.events import EventBus
    from sonicforge.jobs import JobManager

    settings = load_settings()
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    expected = {
        "speech.asr.transcribe": 3 * 1024**3,
        "speech.tts.synthesize": 4 * 1024**3,
        "music.compose": 28 * 1024**3,  # ACE Music の起動の山（実測 27.8 GiB）
    }
    for task, peak in expected.items():
        estimate = manager._resource_estimate({"task": task}, "job_1")
        assert estimate["vram"]["execution_peak_bytes"] == peak, task

    tts = manager._resource_estimate({"task": "speech.tts.synthesize"}, "job_tts")
    assert tts["vram"]["execution_peak_bytes"] == 4 * 1024**3
    assert tts["residency_key"] == "sonicforge:irodori-tts"


def test_speech_runs_in_bfloat16():
    """float16 は指数部が狭く、logits が溢れると確率に NaN が入る。

    その NaN を torch.multinomial が踏むと、ROCm では assert カーネルが HIP 719
    （unspecified launch failure）で落ちる。2026-09-05 に単体で再現した:

        正常な確率  語彙 20 万でも通る
        NaN 混入    at::native::_assert_async_cuda_kernel が HIP 719 で落ちる

    ASR は貪欲デコードなので今は multinomial を通らないが、同じ桁溢れの上に
    乗っている。bfloat16 は指数部が fp32 と同じ幅なので溢れない。実測でも
    bfloat16 の方が速かった（ASR 5 秒の音声で 4.29 → 3.66 秒）。
    """
    from pathlib import Path

    root = Path(__file__).parents[1] / "worker_packs"
    for path in (root / "whisper" / "worker.py", root / "whisper" / "live_worker.py"):
        source = path.read_text(encoding="utf-8")
        assert "torch.bfloat16" in source, path.name
        assert "torch.float16" not in source, path.name
    irodori = (root / "irodori_tts" / "worker.py").read_text(encoding="utf-8")
    assert 'precision = "bf16" if device != "cpu" else "fp32"' in irodori


def test_speech_workers_read_one_line_at_a_time():
    """`for raw in sys.stdin` は先読みバッファが埋まるか EOF まで 1 行目を返さない。

    stdin を開いたまま次の要求を待つ使い方（モデルを載せたままの常駐）では、
    その形だと最初の要求で止まる。MediaForge で同じ罠を踏んだ。
    """
    from pathlib import Path

    root = Path(__file__).parents[1] / "worker_packs"
    for path in (root / "irodori_tts" / "worker.py", root / "whisper" / "worker.py"):
        # コメントで言及することはあるので、実行される行だけを見る。
        code = [line for line in path.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")]
        source = "\n".join(code)
        assert "sys.stdin.readline()" in source, path.name
        assert "for raw in sys.stdin" not in source, path.name


def test_only_speech_engines_are_kept_loaded():
    """音楽と効果音は 1 回が数分かかる上に大きい。抱えたままにする利点が無い。

    例外は ACE Music v1 Flash 1 つだけ（2026-12-12）。service の起動が約 135 秒（山 27.8 GiB）で、
    曲そのもの（45 秒の曲で約 19 秒）より圧倒的に重い。遊休・「退いてくれ」で降ろす
    （tests/test_acemusic.py）。
    """
    from sonicforge.workers import _WARM_ENGINES

    assert _WARM_ENGINES == {
        "asr.whisper", "tts.irodori", "tts.supertonic", "music.acemusic-v1-flash",
    }


def test_music_declares_its_floor_so_small_residents_do_not_block_it(env):
    """目的: 音楽（ACE Music）は下限＝山（28 GiB）を申告する。下限の無い exclusive-preferred は、device に誰か居るだけで broker に通されない。
    根拠: 2026-12-12 本番。LLM が退いたあとも常駐の小さな部品（埋め込み・reranker・約 1 GiB）が残り、空き 30 GiB でも 10 分以上「Waiting for GPU」のままだった。"""
    from sonicforge.config import load_settings
    from sonicforge.db import make_session_factory
    from sonicforge.events import EventBus
    from sonicforge.jobs import ACEMUSIC_PEAK_BYTES, JobManager

    settings = load_settings()
    ensure_directories(settings)
    manager = JobManager(settings, make_session_factory(settings), EventBus())
    music = manager._resource_estimate({"task": "music.generate"}, "job_1")
    assert music["compute_mode"] == "exclusive-preferred"
    assert music["vram"]["minimum_bytes"] == music["vram"]["execution_peak_bytes"] == ACEMUSIC_PEAK_BYTES
    tts = manager._resource_estimate({"task": "speech.tts.synthesize"}, "job_2")
    assert "minimum_bytes" not in tts["vram"]


def test_gpu_wait_gives_up_on_its_own_when_the_host_never_expires_it(env, monkeypatch):
    """目的: Host が max_wait_sec で期限切れを返さなくても、こちらの上限で待ちを打ち切り、失敗にする（後片付けで申し出を取り消す）。
    根拠: 2026-12-12 本番。Host が queued を返し続け、仕事が「実行中」のまま残って後ろの音楽の依頼を塞いだ。"""
    import asyncio
    import pytest
    from sonicforge import jobs as jobs_mod
    from sonicforge.config import load_settings
    from sonicforge.db import make_session_factory
    from sonicforge.events import EventBus
    from sonicforge.host.client import HostIdentity

    settings = load_settings()
    ensure_directories(settings)
    manager = jobs_mod.JobManager(settings, make_session_factory(settings), EventBus())

    class Host:
        asked = 0

        async def request_resource(self, identity, payload):
            return {"request_id": "req-1", "state": "queued"}

        async def resource_status(self, identity, request_id):
            Host.asked += 1
            return {"request_id": request_id, "state": "queued"}

    manager.host_client = Host()
    monkeypatch.setattr(manager, "_gpu_required", lambda request: True)
    monkeypatch.setattr(manager, "_resource_estimate", lambda request, job: {"max_wait_sec": 0.01})   # 0 は既定の 300 秒に読み替わる
    monkeypatch.setattr(jobs_mod, "RESOURCE_WAIT_GRACE_SEC", 0.0)

    async def no_set(job_id, **values):
        return None

    monkeypatch.setattr(manager, "_set", no_set)
    execution = jobs_mod.HostedExecution(identity=HostIdentity(authorization="x", granted_capabilities=frozenset({"resources.acquire"})), host_job_id="j")
    with pytest.raises(jobs_mod.ResourceWaitError):
        asyncio.run(manager._acquire_resource("job:1", {"task": "music.generate"}, execution))
    assert execution.resource_request_id == "req-1"      # 後片付けが取り消す相手が残っている
