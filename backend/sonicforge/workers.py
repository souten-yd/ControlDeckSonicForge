from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import shlex
import signal
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

from .config import Settings

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[float, str], Awaitable[None]]
MAX_WORKER_OUTPUT_BYTES = 1024 * 1024 * 1024
MAX_STDERR_TAIL_BYTES = 32 * 1024

# 失敗の説明として残す長さ。
#
# 500 文字では ACE-Step のログ 1〜2 行で埋まってしまい、traceback が入らない。
# 記録に残すものなので、原因が読み切れる長さにする。
_FAILURE_MESSAGE_CHARS = 4000
_FAILURE_TAIL_CHARS = 3000


@dataclass
class WorkerResult:
    engine_id: str
    engine_version: str | None
    model_id: str | None
    model_revision: str | None
    model_license_id: str | None
    output_path: Path | None
    payload: dict


class WorkerError(RuntimeError):
    pass


# 選んだときだけ使う高品質の engine。既定の道（Qwen3-TTS・Stable Audio）は変えない。
IRODORI_ENGINE = "tts.irodori"  # tts_models.IRODORI_ENGINE と同じ
MOSS_SFX_ENGINE = "audio.moss-sfx"
# ACE Music v1 Flash。選んだときだけ使う音楽の engine（既定は ACE-Step のまま）。
ACEMUSIC_ENGINE = "music.acemusic-v1-flash"
ACEMUSIC_RUNTIME_ID = "music-acemusic-rocm"


def _runtime_python(settings: Settings, runtime_id: str) -> Path | None:
    path = settings.runtime_dir / runtime_id / "bin/python"
    return path if path.exists() and path.stat().st_size > 32 else None


def route(
    settings: Settings,
    task: str,
    language: str,
    routing_engine: str | None = None,
) -> tuple[str, Path, Path]:
    del language
    if settings.enable_fake_worker or routing_engine == "fake":
        return (
            "fake",
            Path(sys.executable),
            settings.repo_root / "worker_packs/fake/worker.py",
        )
    if task == "speech.tts.synthesize":
        if routing_engine == IRODORI_ENGINE:
            py = _runtime_python(settings, "tts-irodori-rocm")
            if not py:
                raise WorkerError("Irodori-TTS runtime is not installed (setup: tts-irodori)")
            return (
                IRODORI_ENGINE,
                py,
                settings.repo_root / "worker_packs/irodori_tts/worker.py",
            )
        if routing_engine == "tts.gpt-sovits":
            py = _runtime_python(settings, "speech-gpt-sovits-rocm")
            if not py:
                raise WorkerError("GPT-SoVITS runtime is not installed")
            return (
                "tts.gpt-sovits",
                py,
                settings.repo_root / "worker_packs/gpt_sovits/worker.py",
            )
        py = _runtime_python(settings, "speech-rocm") or _runtime_python(
            settings, "speech-cpu"
        )
        if not py:
            raise WorkerError("Speech Essentials is not installed")
        return (
            "tts.qwen3",
            py,
            settings.repo_root / "worker_packs/qwen_tts/worker.py",
        )
    if task == "speech.asr.transcribe":
        py = _runtime_python(settings, "speech-rocm") or _runtime_python(
            settings, "speech-cpu"
        )
        if not py:
            raise WorkerError("Speech Essentials is not installed")
        return (
            "asr.whisper",
            py,
            settings.repo_root / "worker_packs/whisper/worker.py",
        )
    if task.startswith("music.") and routing_engine == ACEMUSIC_ENGINE:
        py = _runtime_python(settings, ACEMUSIC_RUNTIME_ID)
        if not py:
            raise WorkerError("ACE Music runtime is not installed (setup: music-acemusic)")
        return (
            ACEMUSIC_ENGINE,
            py,
            settings.repo_root / "worker_packs/acemusic/worker.py",
        )
    if task.startswith("audio.") and routing_engine == MOSS_SFX_ENGINE:
        py = _runtime_python(settings, "sfx-moss-rocm")
        if not py:
            raise WorkerError("MOSS-SoundEffect runtime is not installed (setup: sfx-moss)")
        return (
            MOSS_SFX_ENGINE,
            py,
            settings.repo_root / "worker_packs/moss_sfx/worker.py",
        )
    if task.startswith("audio."):
        py = _runtime_python(settings, "game-audio-cpu")
        if py:
            return (
                "audio.stable-audio-3",
                py,
                settings.repo_root / "worker_packs/stable_audio3/worker.py",
            )
        env_name = "SONICFORGE_GAME_AUDIO_COMMAND"
    else:
        py = _runtime_python(settings, "music-rocm")
        if py:
            return (
                "music.ace-step-1.5",
                py,
                settings.repo_root / "worker_packs/acestep/worker.py",
            )
        # ACE-Step が入っていない機械で ACE Music だけ入っているなら、そちらで作る。ACE-Step が
        # あるときは従来どおり ACE-Step（既定は変えない）。
        py = _runtime_python(settings, ACEMUSIC_RUNTIME_ID)
        if py and not os.environ.get("SONICFORGE_MUSIC_COMMAND"):
            return (
                ACEMUSIC_ENGINE,
                py,
                settings.repo_root / "worker_packs/acemusic/worker.py",
            )
        env_name = "SONICFORGE_MUSIC_COMMAND"

    command = os.environ.get(env_name)
    if command:
        parts = shlex.split(command)
        if not parts:
            raise WorkerError(f"{env_name} is empty")
        # The stable worker contract sends the request as JSON on stdin. Keep the
        # override deliberately small: executable + optional script. Previously
        # extra arguments were silently discarded, which could run a materially
        # different command than the operator configured.
        if len(parts) > 2:
            raise WorkerError(
                f"{env_name} supports an executable plus one optional script only; "
                "wrap commands requiring additional arguments in a script"
            )
        return (
            "external",
            Path(parts[0]),
            Path(parts[1]) if len(parts) == 2 else Path(""),
        )
    raise WorkerError("Requested optional worker pack is not installed")


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=3)
    except TimeoutError:
        try:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()


def _close_process_transport(proc: asyncio.subprocess.Process) -> None:
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        transport.close()


def _worker_environment(
    settings: Settings, engine_id: str | None = None
) -> dict[str, str]:
    ace_project_root = settings.cache_dir / "ace-step"
    env = {
        **os.environ,
        "PYTHONPATH": str(settings.repo_root),
        "HF_HOME": str(settings.models_dir / "huggingface"),
        "ACESTEP_PROJECT_ROOT": str(ace_project_root),
        "ACESTEP_CHECKPOINTS_DIR": str(settings.models_dir / "ace-step"),
        "XDG_CACHE_HOME": str(settings.cache_dir),
        "SONICFORGE_GPT_SOVITS_ROOT": str(settings.models_dir / "gpt-sovits"),
    }
    if engine_id == "music.ace-step-1.5":
        # ACE-Step はカード全体の容量だけを見て構成を決める。31.86 GiB を見ると
        # 「独占できる」と判じ、オフロードも量子化も切って青天井で使う。他の
        # プロセスが載っていることは考慮されない。
        #
        # 実測（2026-09-06、R9700、GPU 単独占有、30 秒の生成）:
        #   未設定（tier=unlimited）  19,663 MiB / 2 分 46 秒
        #   MAX_CUDA_VRAM=20（tier6b）16,600 MiB / 1 分 40 秒
        #   MAX_CUDA_VRAM=16（tier6a）16,602 MiB ← INT8 量子化が入るが減らない
        # 16 は量子化のぶん音質を損なうだけで VRAM は 2 MiB しか変わらないので
        # 選ばない。20 は量子化なし（bf16 のまま）で約 3 GB 減り、速度も上がる。
        #
        # **ただしこれは GPU を独占できるときの話である。** ここは既定値であって、
        # 実際に使ってよい枠は要求ごとに違う。worker が枠（broker の貸出、または
        # 実測した空き）を見て、この値を上書きする。上書きしないままだと、LLM が
        # 22.9 GiB を持っていても ACE-Step は 20 GiB 使える前提で構成を組み、
        # 読み込みの途中で OOM する（実測 2026-09-15）。
        env["MAX_CUDA_VRAM"] = "20"
    if engine_id == ACEMUSIC_ENGINE:
        # service と曲の置き場・設定は SonicForge の cache の中に閉じる（利用者の ~/.config や
        # ~/.local/share を使わない）。models は setup が置いた場所。生成は cache のみで、
        # 取得（hub への接続）は整備の時点で済んでいる。
        home = settings.cache_dir / "acemusic"
        env.update({
            "SONICFORGE_ACEMUSIC_HOME": str(home),
            "SONICFORGE_ACEMUSIC_MODELS": str(settings.models_dir / "acemusic"),
            "XDG_CONFIG_HOME": str(home / "xdg-config"),
            "XDG_DATA_HOME": str(home / "xdg-data"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
        })
        # 他の engine 向けの値が service へ漏れないように。
        env.pop("ACEMUSIC_HOST", None)
    if engine_id in {"audio.stable-audio-3", "tts.gpt-sovits", IRODORI_ENGINE, MOSS_SFX_ENGINE}:
        # Provisioning downloads complete snapshots before atomic activation.
        # Generation is cache-only so metadata probes cannot turn an installed
        # pack into a network/authentication failure, and provisioning
        # credentials stay out of ordinary worker processes.
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
    return env


# 例外の出どころを示す行。ここから後ろを取れば、何が起きたのかが残る。
_TRACEBACK_MARK = "Traceback (most recent call last):"


def _failure_message(code: int, stderr: bytes) -> str:
    """worker が落ちた理由を、読める形にして返す。

    以前は stderr の末尾 1000 文字をそのまま返していた。ACE-Step は生成の間じゅう
    INFO を書き続けるので、**例外が出ていてもその後ろのログに押し出されて消える**。
    実測 2026-09-16: 音楽生成の失敗 12 件を調べたところ、記録に残っていたのは
    どれも「model を cpu へ読み込んだ」という INFO 行だけで、何が起きたのかは
    一行も分からなかった。直す側は毎回あてずっぽうになる。

    そこで二つ変える。

    1. traceback があれば **そこから後ろ** を返す。末尾ではなく原因を残す。
    2. 終了の仕方を必ず頭に付ける。signal で殺されたのなら traceback は出ない
       ——出ないこと自体が「例外ではなく殺された」という情報である。それが
       分からないと、無い例外を探し続けることになる。
    """
    text = stderr.decode(errors="replace")
    if code < 0:
        # 負の値は signal。SIGKILL なら OOM killer や外からの kill を疑う。
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = f"signal {-code}"
        head = f"worker was killed by {name}"
    elif code != 0:
        head = f"worker exited {code}"
    else:
        head = "worker ended without a result"
    mark = text.rfind(_TRACEBACK_MARK)
    detail = text[mark:] if mark >= 0 else text[-_FAILURE_TAIL_CHARS:]
    detail = detail.strip()
    return f"{head}: {detail}"[:_FAILURE_MESSAGE_CHARS] if detail else head


async def _stderr_tail(stream: asyncio.StreamReader | None) -> bytes:
    if stream is None:
        return b""
    tail = bytearray()
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            return bytes(tail)
        tail.extend(chunk)
        if len(tail) > MAX_STDERR_TAIL_BYTES:
            del tail[:-MAX_STDERR_TAIL_BYTES]



# モデルを載せたままの worker。engine ごとに 1 本だけ持つ。
#
# worker は _MODELS / _PIPELINES で読み込んだモデルを持ち続ける作りなのに、
# 呼び出し側が要求ごとに stdin を閉じてプロセスを捨てていたため、毎回読み直して
# いた。実測（2026-09-05、Qwen3-TTS 0.6B CustomVoice）: 生成そのものは温まって
# 11〜18 秒だが、プロセスを起こし直すと 40 秒級になる。
#
# 常駐させるのは speech（TTS / ASR）だけにする。音楽と効果音は 1 回が数分かかる
# 上に大きく、抱えたままにする利点が無い。
#
# 例外は ACE Music。service の起動に約 135 秒かかり（VRAM の山 27.8 GiB）、曲そのものは
# 45 秒の曲で約 19 秒。続けて頼まれるなら起動のほうが圧倒的に重いので、抱える。ただし常駐の
# 間は約 16 GiB を握るので、誰も使わない時間（WARM_IDLE_SEC）が続いたら降ろし、
# 場所が要るとき（release_idle_now）にも降ろす。降ろすときは worker が service を止める。
_WARM_ENGINES = frozenset({"tts.qwen3", "tts.gpt-sovits", "asr.whisper", IRODORI_ENGINE, ACEMUSIC_ENGINE})
# 枠を絞って走るときだけ、続けて作る間そのまま抱えておいてよい engine。
#
# 音楽をふだん抱えないのは、載せたままだと 31.9GiB のカードで画像や他の音楽の
# 枠を削るからである。int8 + 送り出しで走るときは事情が違う——重みは RAM に
# 置いて、実行する部品だけを VRAM へ送る形なので、生成の合間に VRAM を握って
# いない。2 本目からモデルを読み直す必要も無い（読み直すと 30 秒の曲で 40 秒
# 前後が丸々増える）。
_SMALL_BUDGET_WARM_ENGINES = frozenset({"music.ace-step-1.5"})
# batch のあいだだけ抱える engine。ここに載せてよいのは、1 要求 1 応答で次を待つ
# ように書かれた worker だけである。`external` は運用者が差し替える任意の
# コマンドで、次の要求を待つ保証が無いので入れない（待てば応答が来ないまま
# 止まる）。
_BATCH_WARM_ENGINES = frozenset({"audio.stable-audio-3", "music.ace-step-1.5", "fake", MOSS_SFX_ENGINE})
_warm: dict[tuple, asyncio.subprocess.Process] = {}
# 常駐を抱えたままにする長さ。過ぎたら降ろす。
#
# 常駐は続けて話させるときに効く（実測: 温まって 11〜18 秒、起こし直すと 40 秒）。
# 効くのは「続けて」の間だけで、そのあとも抱えていると 31.9GiB のカードでは
# 画像や音楽の枠を削るだけになる。実機で GPT-SoVITS が 2.2GB を抱えたまま、
# 画像生成が GPU を空けられず 21 件連続で落ちた（2026-09-08）。
#
# 時間で決めているのは「いつ降ろすか」であって「いつ諦めるか」ではない。誰も
# 使っていないものを抱え続ける理由が無いだけで、走っている処理は切らない。
WARM_IDLE_SEC = float(os.environ.get("SONICFORGE_WARM_IDLE_SEC", "180"))
_warm_used_at: dict[tuple, float] = {}
# いま要求を処理している常駐。**掃除はここに居るものを触らない。**
#
# 「使った時刻」は要求を送る前に一度押すだけだった。走っている間は更新されない
# ので、180 秒を超える処理は自分の worker を掃除機に殺される。音楽は 1 本が
# 180〜300 秒かかるので、ほぼ必ず当たる。殺され方は stdin を閉じてからの
# SIGTERM で、traceback は出ない——記録には ACE-Step のログ行だけが残り、
# 「なぜ落ちたのか分からない失敗」になる（実測 2026-09-16: 音楽の失敗 12 件が
# 生存 215.1 秒と 245.1 秒にきれいに分かれていた。差の 30 秒は掃除の周期）。
_warm_busy: set[tuple] = set()
_idle_sweeper: asyncio.Task | None = None
# batch のあいだだけ、使い捨ての engine も抱えておく回数券。
#
# 音楽と効果音を 1 回ずつ作るなら抱える利点は無いが、続けて何本も作ると分かって
# いる間は話が別で、1 本ごとにモデルを読み直すぶんがそのまま待ち時間になる。
_hold_all_warm = 0


@asynccontextmanager
async def keep_engines_warm() -> AsyncIterator[None]:
    """続けて作ると分かっている間、engine を降ろさない。

    普段は speech（TTS / ASR）だけを常駐させ、音楽と効果音は 1 件ごとに起こして
    捨てている。1 件が数分かかるうえモデルが大きいので、1 件だけなら抱える意味が
    無いからである。batch は「続きがある」と分かっているので、その間だけ全部を
    抱える。

    抜けるときは、batch のあいだだけ抱えていたぶんを自分で降ろす。抱えたまま
    「終わった」と言うと、次に来た要求は空いていない GPU を待つ——MediaForge で
    画像 worker が 19.4GB を抱えたまま残り、音楽生成が 300 秒待って期限切れに
    なったのと同じことが起きる。常駐が本業の speech はそのまま残す。
    """
    global _hold_all_warm
    _hold_all_warm += 1
    try:
        yield
    finally:
        _hold_all_warm = max(0, _hold_all_warm - 1)
        if _hold_all_warm == 0:
            await retire_transient_workers()


def _warm_key(engine_id: str, argv: list[str], env: dict[str, str]) -> tuple:
    return (engine_id, tuple(argv), json.dumps(sorted(env.items()), separators=(",", ":")))


async def _retire(keys: list[tuple]) -> None:
    for key in keys:
        proc = _warm.pop(key, None)
        if proc is None or proc.returncode is not None:
            continue
        try:
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=5)
        except (TimeoutError, asyncio.TimeoutError, ConnectionResetError, BrokenPipeError):
            await _terminate(proc)
        except Exception:  # noqa: BLE001 - 後片付けで job を落とさない
            await _terminate(proc)
        _close_process_transport(proc)


async def retire_warm_workers() -> None:
    """常駐している worker を終わらせる。stdin を閉じれば main() の loop が抜ける。"""
    await _retire(list(_warm))


# 抱えている engine が GPU に置いている量の目安（バイト）。
#
# worker は別の process なので、こちらから正確な量は見えない。ここにあるのは
# 実測から置いた目安で、**「誰に退いてくれと頼むか」を決めるためだけ** に使う。
# 空きの判断そのものは ControlDeck が device を直接見て決めており（観測値と
# 申告値の大きい方を使う）、目安が外れても受け入れが甘くなることはない。
#
# 実測:
#   music  2026-09-15  int8 + offload で 7.4 GiB（LLM 常駐のまま完走）
#   tts    2026-09-05  Qwen3-TTS 0.6B CustomVoice で 1.5〜2 GiB
#   sfx    2026-09-14  Stable Audio 3 small で約 3 GiB
_ENGINE_VRAM_ESTIMATE: dict[str, int] = {
    "music.ace-step-1.5": 8 * 1024**3,
    # 2026-12-12 実測（R9700）: service が温まった状態で約 16.4 GiB（起動中の山は 27.8 GiB）。
    ACEMUSIC_ENGINE: 17 * 1024**3,
    "tts.qwen3": 2 * 1024**3,
    "tts.gpt-sovits": 3 * 1024**3,
    "tts.style-bert-vits2": 2 * 1024**3,
    "audio.stable-audio-3": 3 * 1024**3,
    "asr.whisper": 2 * 1024**3,
}


def held_engines() -> dict[str, int]:
    """いま抱えている engine と、その目安の量。走っているものも含む。

    ControlDeck はこれを見て「この add-on に頼めば場所が空くか」を判断する。
    抱えていないなら何も返さない——空でない申告をしておきながら何も空けられない
    と、頼む相手を探す側が空回りする。
    """
    held: dict[str, int] = {}
    for key in _warm:
        engine_id = key[0]
        held[engine_id] = held.get(engine_id, 0) + _ENGINE_VRAM_ESTIMATE.get(engine_id, 0)
    return held


async def release_idle_now() -> tuple[list[str], int]:
    """頼まれたので、いま使っていない engine を降ろす。降ろした engine と目安の量を返す。

    時計を待たない。遊休の掃除（WARM_IDLE_SEC）は「誰も欲しがっていない間に
    片付ける」ためのもので、こちらは「他の誰かが場所を欲しがっている」ときの道で
    ある。引き金が違うだけで、判断は同じ——**走っている処理は切らない。**

    切らないので、頼まれても空けられないことがある。そのときは空で返す。頼んだ
    側は待ち直す。使用中のものを取り上げると、取り上げられた側が落ちるだけで、
    GPU の取り合いが解決しない。
    """
    if _hold_all_warm:
        # 続きがあると宣言されている最中。ここで降ろすと、次の 1 件がまた読み直す。
        return [], 0
    idle = [key for key in _warm if key not in _warm_busy]
    if not idle:
        return [], 0
    freed = sum(_ENGINE_VRAM_ESTIMATE.get(key[0], 0) for key in idle)
    await _retire(idle)
    for key in idle:
        _warm_used_at.pop(key, None)
    return sorted({key[0] for key in idle}), freed


async def retire_transient_workers() -> None:
    """batch のあいだだけ抱えていた engine を降ろす。常駐が本業のものは残す。

    枠を絞って走っている音楽は残す。VRAM を握っていないので、他の仕事の邪魔を
    しない。使われなくなれば WARM_IDLE_SEC の掃除が降ろす。
    """
    keep = _WARM_ENGINES | _SMALL_BUDGET_WARM_ENGINES
    await _retire([key for key in _warm if key[0] not in keep])


async def retire_idle_workers(now: float | None = None) -> list[str]:
    """しばらく使われていない常駐を降ろす。降ろした engine を返す。

    batch の最中は触らない。続きがあると宣言されている間は、間が空いていても
    抱えたままにする。
    """
    if _hold_all_warm:
        return []
    current = time.monotonic() if now is None else now
    stale = [
        key for key in _warm
        if key not in _warm_busy
        and current - _warm_used_at.get(key, current) >= WARM_IDLE_SEC
    ]
    if stale:
        await _retire(stale)
        for key in stale:
            _warm_used_at.pop(key, None)
    return [key[0] for key in stale]


async def _idle_loop() -> None:
    while True:
        await asyncio.sleep(min(30.0, max(5.0, WARM_IDLE_SEC / 4)))
        try:
            retired = await retire_idle_workers()
        except Exception:  # noqa: BLE001 - 後片付けで service を落とさない
            continue
        if retired:
            logger.info("idle worker retired: %s", ", ".join(sorted(set(retired))))


def start_idle_sweeper() -> None:
    """使われなくなった常駐を降ろす見張りを起こす。"""
    global _idle_sweeper
    if _idle_sweeper is None or _idle_sweeper.done():
        _idle_sweeper = asyncio.create_task(_idle_loop(), name="sonicforge-warm-idle")


async def stop_idle_sweeper() -> None:
    global _idle_sweeper
    task, _idle_sweeper = _idle_sweeper, None
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def execute(
    settings: Settings,
    request: dict,
    work_dir: Path,
    progress: ProgressCallback,
) -> WorkerResult:
    engine_id, python, script = route(
        settings,
        request["task"],
        request.get("content_language", "auto"),
        request.get("routing", {}).get("engine"),
    )
    work_dir.mkdir(parents=True, exist_ok=True)
    work_root = work_dir.resolve()
    payload = {"request": request, "work_dir": str(work_root)}
    if engine_id == "external":
        argv = [str(python)] + ([str(script)] if str(script) else [])
    else:
        argv = [str(python), str(script)]
    env = _worker_environment(settings, engine_id)
    key = _warm_key(engine_id, argv, env)
    small_budget = bool(request.get("_internal_granted_vram_bytes"))
    keep = (
        engine_id in _WARM_ENGINES
        or (_hold_all_warm > 0 and engine_id in _BATCH_WARM_ENGINES)
        or (small_budget and engine_id in _SMALL_BUDGET_WARM_ENGINES)
    )
    proc = _warm.get(key) if keep else None
    if proc is not None and proc.returncode is not None:
        _warm.pop(key, None)
        proc = None
    if proc is None:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=os.name != "nt",
        )
        if keep:
            _warm[key] = proc
    if keep:
        _warm_used_at[key] = time.monotonic()
        # 走っている間は掃除の対象から外す。時間で決めているのは「いつ降ろすか」
        # であって「いつ諦めるか」ではない。
        _warm_busy.add(key)
    assert proc.stdin and proc.stdout
    stderr_task = asyncio.create_task(
        _stderr_tail(proc.stderr), name=f"sonicforge-worker-stderr-{proc.pid}"
    )
    try:
        proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        await proc.stdin.drain()
        if not keep:
            # 使い捨ての engine は従来どおり stdin を閉じて EOF で終わらせる。
            proc.stdin.close()
            await proc.stdin.wait_closed()
        final = None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            if len(line) > 1024 * 1024:
                raise WorkerError("worker emitted an oversized protocol event")
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise WorkerError("worker emitted invalid JSON protocol data") from exc
            if event.get("type") == "progress":
                await progress(
                    float(event.get("progress", 0)),
                    str(event.get("message", ""))[:300],
                )
            elif event.get("type") == "result":
                final = event
            elif event.get("type") == "error":
                # 失敗した worker は状態が分からないので使い回さない。
                _warm.pop(key, None)
                raise WorkerError(str(event.get("message", "worker failed"))[:1000])
            if keep and final is not None:
                # 常駐は EOF を待たない。1 要求 1 結果で切り上げ、次の要求へ残す。
                break
        if keep and final is not None:
            stderr_task.cancel()
            await asyncio.gather(stderr_task, return_exceptions=True)
            code, stderr = 0, b""
        else:
            _warm.pop(key, None)
            code = await proc.wait()
            stderr = await stderr_task
            _close_process_transport(proc)
        if code != 0 or final is None:
            raise WorkerError(_failure_message(code, stderr))
    except asyncio.CancelledError:
        _warm.pop(key, None)
        await _terminate(proc)
        stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
        _close_process_transport(proc)
        raise
    except BaseException:
        _warm.pop(key, None)
        await _terminate(proc)
        stderr_task.cancel()
        await asyncio.gather(stderr_task, return_exceptions=True)
        _close_process_transport(proc)
        raise
    finally:
        # 処理が終わったら（成功でも失敗でも）掃除の対象へ戻す。遊休の時計は
        # ここから始める——送った時刻から数えると、長い処理の最中に満了する。
        if keep:
            _warm_busy.discard(key)
            if key in _warm:
                _warm_used_at[key] = time.monotonic()

    output = Path(final["output_path"]).resolve() if final.get("output_path") else None
    if output is not None:
        if not output.is_relative_to(work_root) or not output.is_file():
            raise WorkerError("worker output escaped its private work directory")
        if output.stat().st_size > MAX_WORKER_OUTPUT_BYTES:
            raise WorkerError("worker output exceeds the 1 GiB bound")
    result_payload = final.get("payload", {})
    if not isinstance(result_payload, dict):
        raise WorkerError("worker result payload must be an object")
    return WorkerResult(
        engine_id=str(final.get("engine_id", engine_id)),
        engine_version=final.get("engine_version"),
        model_id=final.get("model_id"),
        model_revision=final.get("model_revision"),
        model_license_id=final.get("model_license_id"),
        output_path=output,
        payload=result_payload,
    )
