from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import audio_loop, readings, speech_check

# 音楽が「枠を絞ってでも動く」ときに要る VRAM。
#
# 実測 2026-09-14（AMD Radeon AI PRO R9700、LLM が 22.9 GiB 常駐のまま）:
# DiT を int8 にし、部品を順に送る形（offload）で 8.47 GiB。30 秒の曲が
# 132 秒で完成した。占有で作れば 80 秒なので、待たない代わりに 1.6 倍遅い。
#
# 10 GiB と申告していたが、これは実測 8.47 GiB に 1.5 GiB 余らせた値で、
# 余らせ過ぎだった。LLM が 22.9 GiB を持つと空きは 9.91 GiB になる——申告が
# 10 GiB だと、動ける大きさなのに 0.09 GiB 足りずに弾かれる。実測 2026-09-15、
# その状態で頼んだ曲は 5 分 35 秒待たされ、LLM が退いてからようやく動いた。
# 下限は「動ける最小」であって「快適な大きさ」ではない。
#
# 9 GiB でもまだ際どい。**下限が空きを超えると、broker は LLM に退去を頼む。**
# 27B の LLM は載せ直しに時間がかかるうえ、その間は利用者の会話そのものが
# 止まるので、音楽 1 本のために降ろす価値は無い。
#
#   カード 31.86 GiB − LLM 22.8 GiB = 空き 9.06 GiB
#   下限 9 GiB では余裕が 0.06 GiB しかなく、少し揺れれば頼みに行く
#   実測の音楽は 7.4 GiB（2026-09-16、MAX_CUDA_VRAM を枠に合わせた状態）
#
# 8 GiB にすると実測に 0.6 GiB 足した値になり、空きに 1 GiB 余る。これで音楽の
# ために LLM が降りることは無くなる。
# 失敗の説明として残す長さ。
#
# 500 文字で切っていたため、ACE-Step のログ 1〜2 行で埋まり、traceback が
# 一度も残らなかった。実測 2026-09-16: 音楽生成の失敗 12 件を調べても、
# 何が起きたのかは一行も分からなかった。列は Text なので長さの制約は無い。
FAILURE_MESSAGE_CHARS = 4000

# 高品質の engine が GPU に要る量（測り方は docs/19-hq-audio-models.md）。
# Irodori: 2026-12-08 の実測で torch の割り当ての山は 1.5〜1.9 GiB（9 行・bf16）。
# process 全体（キャッシュ・codec を含む）は測っていないので、余裕を見て 4 GiB のままにする。
IRODORI_PEAK_BYTES = 4 * 1024**3
# MOSS は 2026-12-07 の実測で、VAE の復号の途中に process 全体で 16.5 GB を
# 握っていた（rocm-smi）。復号の畳み込みは MIOpen が最大 2.58 GB の作業域を
# 求める。仮の 10 GiB では他の生成と並べて落ちるので、18 GiB で借りる。
MOSS_SFX_PEAK_BYTES = 18 * 1024**3
# ACE Music v1 Flash（vLLM bf16 + PyTorch の DiT・decoder）。2026-12-12 の実測（R9700）で、service の
# 起動中（モデルを載せて温める約 135 秒）の山が 27.8 GiB、起動後の生成中は 16.4 GiB。
# 起動の山を借りないと、起動の途中で他の仕事に取られて落ちる。小さい枠へ落とす道（offload）は無い。
# minimum_bytes は山と同じ値で申告する（下限＝山なので、28 GiB が空くまでは貸されない）。申告しないと、
# broker は「下限の無い exclusive-preferred」を device に誰か居るだけで通さない。LLM が退いたあとも
# 常駐の小さな部品（埋め込み・reranker・約 1 GiB）が残るので、空きが 30 GiB あっても永遠に待った
# （2026-12-12 本番の実測。ControlDeck 経由の音楽の依頼が 10 分以上「Waiting for GPU」のまま）。
ACEMUSIC_PEAK_BYTES = 28 * 1024**3
RESOURCE_WAIT_GRACE_SEC = 60.0      # Host の max_wait_sec に足す余裕（Host の期限切れを先に待つ）
from .audio import inspect_wav
from .config import Settings
from . import voice_catalog
from .db import Asset, Job, LocalizationBatch, LocalizationLine, Provenance, Voice
from .events import EventBus
from .host.client import ControlDeckHostClient, HostApiError, HostIdentity
from .host.files import commit_file
from .workers import (
    ACEMUSIC_ENGINE,
    IRODORI_ENGINE,
    MOSS_SFX_ENGINE,
    WorkerError,
    WorkerResult,
    execute,
    execute_many,
    route,
)
from . import tts_models


class ResourceWaitError(WorkerError):
    """GPU の順番待ちが、貸し出しに至らずに終わった。

    以前は `GPU resource request ended: expired` という英語の文を
    worker_failed として残していたので、画面には「生成が失敗した」としか
    出せなかった。待ちが切れたのか断られたのかを符号で運ぶ。
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# 待ちの間、Host へ問い合わせが続けて失敗してもよい回数。
#
# 1 回の時間切れで失敗にすると、Host が別の仕事（LLM の退避など）で数秒
# 返事を返せないだけで、順番待ちそのものが捨てられる。1 秒おきに尋ねるので
# 30 回で約 30 秒。それを超えて届かないなら Host が落ちている。
RESOURCE_POLL_FAILURE_LIMIT = 30


def wait_info(status: dict[str, Any]) -> dict[str, Any]:
    """Resource Broker の返事から、画面に出す「待ち」を取り出す。

    理由は enum のまま運ぶ。日本語・英語の文は画面の辞書が持つ（生の英語を
    result.message に入れると、そのまま画面に出てしまう）。場所をふさいでいる
    相手は owner の名前だけを渡し、量や内部の ID は出さない。
    """
    info: dict[str, Any] = {"reason": str(status.get("reason") or "queue_position")}
    position = status.get("queue_position")
    if isinstance(position, int) and position >= 1:
        info["queue_position"] = position
    eta = status.get("eta_sec")
    if isinstance(eta, (int, float)) and eta >= 0:
        info["eta_sec"] = int(eta)
        confidence = status.get("eta_confidence")
        if confidence in {"measured", "estimated", "low"}:
            info["eta_confidence"] = confidence
    blocking = status.get("blocking")
    if isinstance(blocking, list):
        owners = []
        for item in blocking[:8]:
            owner = item.get("owner") if isinstance(item, dict) else None
            if isinstance(owner, str) and owner:
                owners.append(owner.split(":", 1)[0][:64])
        if owners:
            info["blocking"] = sorted(set(owners))
    return info


# Host が進捗を受け取る条件。2Hz を超えず、後戻りしないこと。
HOST_PROGRESS_INTERVAL_SEC = 0.65


@dataclass
class ProgressGate:
    """Host へ送ってよいかを決める門。

    Host は間隔と単調増加を要求する。既定では job ごとに 1 つ持つが、batch は
    N 件を 1 つの Host Job にぶら下げるので、件ごとに持つと前の件の最後の報告と
    次の件の最初の報告が同じ 0.5 秒に入り、間隔制限に掛かる。batch は 1 つを
    共有する。
    """

    last_progress: float = 0.0
    last_sent_at: float = 0.0

    def accept(self, progress: float, *, terminal: bool, now: float) -> bool:
        if progress < self.last_progress:
            return False
        if not terminal and now - self.last_sent_at < HOST_PROGRESS_INTERVAL_SEC:
            return False
        self.last_progress = progress
        self.last_sent_at = now
        return True


@dataclass
class HostedExecution:
    identity: HostIdentity
    host_job_id: str
    # その Host Job を自分が作ったか。ぶら下がっただけなら終端は名乗らない。
    #
    # agent tool の job へぶら下がったとき、こちらが「succeeded」を送ると tool
    # 呼び出しそのものが終わったことになり、結果も上書きされる（実機で MCP の
    # 応答が Add-on の返した形ではなく job の result になっていた）。終わりを
    # 決めるのは、その Host Job を作った側である。
    owns_terminal: bool = True
    resource_request_id: str | None = None
    lease_id: str | None = None
    # broker が実際に貸してくれた VRAM。全部載る枠より小さいことがあるので、
    # worker はこれを見て載せ方を決める（int8 + 部品ごとの送り出しへ落とす）。
    granted_vram_bytes: int | None = None
    # 進捗の門。batch は全件で 1 つを共有する。
    gate: ProgressGate = field(default_factory=ProgressGate)
    # この job が Host Job 全体のどこを占めるか。batch の N 件目は
    # (index/N, 1/N) を受け取り、0〜1 の進捗をその区間へ写して報告する。
    # 件ごとに 0 から報告し直すと後戻りになり、門に弾かれる。
    progress_offset: float = 0.0
    progress_span: float = 1.0

    def scaled(self, progress: float) -> float:
        return min(1.0, self.progress_offset + self.progress_span * max(0.0, min(1.0, progress)))


@dataclass
class _PendingSpeech:
    job_id: str
    request: dict
    work_dir: Path
    future: asyncio.Future


def tts_batch_max() -> int:
    """同じ声の読み上げを 1 回の生成に束ねる最大の行数。1 は束ねない（既定）。

    SonicForge は重い仕事を 1 本ずつ流すので、同時に頼んでも行/時間は増えない
    （音の班の実測 2026-12-07: 1・2・3 本同時でどれも約 315 行/時）。上流の
    Qwen3-TTS は文のリストを 1 回で作れるので、順番待ちの同じ声の行を束ねる。
    行/時間と声の同一性・読みの誤りを測ってから既定を上げる。
    """
    try:
        return max(1, min(16, int(os.environ.get("SONICFORGE_TTS_BATCH_MAX", "1"))))
    except ValueError:
        return 1


def _vary_punctuation(text: str) -> str:
    """作り直しの 2 回目から、読みを変えずに句読点だけ少し変える（間の取り方が変わる）。"""
    varied = text.replace("……", "、").replace("…", "、").replace("――", "、")
    if varied == text:
        varied = text.replace("、", "。", 1) if "、" in text else text.rstrip("。") + "。"
    return varied


class JobManager:
    def __init__(
        self,
        settings: Settings,
        session_factory,
        events: EventBus,
        *,
        host_client: ControlDeckHostClient | None = None,
    ):
        self.settings = settings
        self.session_factory = session_factory
        self.events = events
        self.host_client = host_client
        self.tasks: dict[str, asyncio.Task] = {}
        self.hosted: dict[str, HostedExecution] = {}
        # Heavy workers are intentionally serialized in the first production baseline.
        # Cross-application admission still belongs to ControlDeck Resource Broker.
        self.process_lock = asyncio.Semaphore(1)
        # process_lock を待っている job。画面に「何番目か」を出すために持つ。
        self._local_queue: list[str] = []
        # 束ねて作るのを待っている読み上げ（同じ声の複製）。鍵ごとに、来た順。
        self._tts_pending: dict[tuple, list[_PendingSpeech]] = {}

    @asynccontextmanager
    async def serialized(self, job_id: str):
        """重い worker を 1 本ずつ流す。待つあいだは、待っていることを job に書く。

        以前は `async with process_lock` だけで、前の仕事を待っている job も
        state は running・進捗は 1% のままだった。画面からは「動いているのに
        進まない」としか見えない。待ちの理由と順番を result.wait に載せる。
        """
        waited = False
        if self.process_lock.locked():
            waited = True
            self._local_queue.append(job_id)
            await self._publish_local_queue()
        try:
            await self.process_lock.acquire()
        finally:
            if waited:
                if job_id in self._local_queue:
                    self._local_queue.remove(job_id)
        try:
            if waited:
                await self._set(job_id, result={})
                await self._publish_local_queue()
            yield
        finally:
            self.process_lock.release()

    async def _publish_local_queue(self) -> None:
        for index, waiting in enumerate(list(self._local_queue), start=1):
            await self._set(
                waiting,
                result={"wait": {"reason": "local_queue", "queue_position": index}},
            )

    def create(self, request: dict, *, hosted: HostedExecution | None = None) -> Job:
        request = self._apply_tts_preferences(request)
        job = Job(
            id=f"job:{uuid.uuid4()}",
            task=request["task"],
            state="queued",
            request=request,
        )
        with self.session_factory() as session:
            session.add(job)
            session.commit()
            session.refresh(job)
        if hosted is not None:
            self.hosted[job.id] = hosted
        self.tasks[job.id] = asyncio.create_task(
            self._run(job.id), name=f"sonicforge-job-{job.id}"
        )
        return job

    def _apply_tts_preferences(self, request: dict) -> dict:
        if request.get("task") != "speech.tts.synthesize":
            return request
        request = dict(request)
        routing = dict(request.get("routing") or {})
        with self.session_factory() as session:
            selected = tts_models.preferences(session)
            # 声を指名しているなら、その声を作った engine で喋る。声は engine ごとに
            # 作り方が違い、別の engine には渡せない。画面の既定は画面の都合で
            # 決まっているので、それに引きずられると、MCP から作った声が既定の
            # engine に回されて「その engine では作れない声だ」と断られる。
            voice_engine = None
            voice_model = None
            voice_id = (request.get("input") or {}).get("voice_id")
            if isinstance(voice_id, str) and voice_id.startswith("voice:"):
                voice = session.get(Voice, voice_id)
                if voice is not None:
                    voice_engine = voice.engine_id
                    # Irodori で作った声は、作った型で読む（型が変わると声が変わる）。
                    voice_model = (voice.recipe or {}).get("irodori_model")
            engine = routing.get("engine") or voice_engine or selected["engine_id"]
            routing["engine"] = engine
            if (
                engine == tts_models.IRODORI_ENGINE
                and not routing.get("model")
                and voice_model
            ):
                routing["model"] = voice_model
            if engine == tts_models.GPT_SOVITS_ENGINE:
                model_id = routing.get("model") or selected["gpt_sovits_model_id"]
                routing["model"] = model_id
                inp = dict(request.get("input") or {})
                if not inp.get("voice_id") and selected["gpt_sovits_voice_id"]:
                    inp["voice_id"] = selected["gpt_sovits_voice_id"]
                # GPT-SoVITS は複製する声か model pack のどちらかが要る。基本
                # モデルには pack が無いので、声が決まっていなければ必ず失敗する
                # ——画面で engine だけ選んで見本の声を選ばなかったときに起きる。
                #
                # 断るのではなく、内蔵話者を持つ Qwen3 に回す。頼まれたのは
                # 「喋らせること」であって「GPT-SoVITS で喋らせること」ではない。
                # どちらが喋ったかは結果の engine_id に出る。
                if not inp.get("voice_id") and not self._has_gpt_sovits_pack(session, model_id):
                    engine = tts_models.QWEN_ENGINE
                    routing["engine"] = engine
                    routing.pop("model", None)
                request["input"] = inp
        request["routing"] = routing
        return request

    def _has_gpt_sovits_pack(self, session, model_id: str) -> bool:
        """その model で GPT-SoVITS が声無しに喋れるか。

        pack が見つからないのも「喋れない」に含める。ここで確かめておかないと、
        worker まで進んでから失敗する。
        """
        try:
            return tts_models.worker_pack(self.settings, session, model_id) is not None
        except tts_models.ModelPackError:
            return False

    async def wait(self, job_id: str, *, poll_sec: float = 0.05) -> Job | None:
        """job が終わるまで待つ。時計では切らない。

        MCP から呼ぶ側にとって、投げっぱなしは楽ではない。状態を見るたびに
        往復が要り、その往復ごとに Host は言語モデルを降ろして載せ直し、会話の
        文脈を読み直す（実測で 40〜350 秒）。実際 20 秒の音楽 1 曲に 30 回の
        確認が要っていた。ここで待てば往復は 1 回で済む。

        待ちの上限をここに置かないのは、上限を決めるのが呼び出し側と Host だ
        からである。Host は「進捗が止まったら」で打ち切り、進んでいる限り待つ。
        job 自身の失敗は job が名乗る。
        """
        task = self.tasks.get(job_id)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        while True:
            with self.session_factory() as session:
                job = session.get(Job, job_id)
                if job is None:
                    return None
                if job.state not in {"queued", "running"}:
                    session.expunge(job)
                    return job
            await asyncio.sleep(poll_sec)

    async def cancel(self, job_id: str) -> bool:
        with self.session_factory() as session:
            job = session.get(Job, job_id)
            if not job or job.state in {"succeeded", "failed", "canceled"}:
                return False
            job.cancel_requested = True
            if job.state == "queued":
                job.state = "canceled"
                session.commit()
                task = self.tasks.get(job_id)
                if task:
                    task.cancel()
                await self.events.publish(
                    {"type": "job", "job_id": job_id, "state": "canceled"}
                )
                return True
            session.commit()
        execution = self.hosted.get(job_id)
        if (
            execution
            and self.host_client
            and execution.resource_request_id
            and not execution.lease_id
        ):
            try:
                await self.host_client.cancel_resource(
                    execution.identity, execution.resource_request_id
                )
            except HostApiError:
                pass
        task = self.tasks.get(job_id)
        if task:
            task.cancel()
        return True

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.hosted.clear()

    async def _set(self, job_id: str, **values) -> None:
        with self.session_factory() as session:
            job = session.get(Job, job_id)
            if not job:
                return
            for key, value in values.items():
                setattr(job, key, value)
            session.commit()
        await self.events.publish({"type": "job", "job_id": job_id, **values})
        await self._report_host(job_id, values)

    async def _report_host(self, job_id: str, values: dict[str, Any]) -> None:
        execution = self.hosted.get(job_id)
        if execution is None or self.host_client is None:
            return
        raw = values.get("progress")
        progress = execution.scaled(float(raw)) if raw is not None else execution.gate.last_progress
        now = time.monotonic()
        state = values.get("state")
        terminal = state in {"succeeded", "failed", "canceled"}
        # batch の途中の件が終わっても Host Job は終わらない。門から見れば
        # 「区間の終わり」でしかないので、間隔の免除は最後の件にだけ与える。
        final = terminal and execution.progress_offset + execution.progress_span >= 1.0
        if not execution.gate.accept(progress, terminal=final, now=now):
            return
        progress = execution.gate.last_progress
        payload: dict[str, Any] = {
            # batch の途中の件が終わっても Host Job は終わっていない。そこで
            # 「complete」と名乗ると、次の件が始まった途端に phase が戻る。
            "phase": self._phase(values, None if terminal and not final else state),
            "progress": {"completed": round(progress * 1000), "total": 1000},
        }
        result = values.get("result")
        message = result.get("message") if isinstance(result, dict) else None
        if message:
            payload["message"] = str(message)[:300]
        if terminal and not execution.owns_terminal:
            # 進捗だけ伝えて終わりは名乗らない。作った側が終わらせる。
            payload["progress"] = {
                "completed": round(execution.scaled(1.0) * 1000),
                "total": 1000,
            }
        elif terminal:
            payload["status"] = {
                "succeeded": "succeeded",
                "failed": "failed",
                "canceled": "canceled",
            }[str(state)]
            if state == "succeeded":
                bounded: dict[str, Any] = {}
                if isinstance(result, dict):
                    for key in (
                        "asset_id",
                        "batch_id",
                        "generated",
                        "failed",
                        "partial",
                        "language",
                        "text",
                        "segments",
                        "output",
                    ):
                        if key in result:
                            bounded[key] = result[key]
                payload["result"] = bounded
            elif values.get("error_message"):
                payload["error"] = str(values["error_message"])[:2000]
        try:
            await self.host_client.update_job(
                execution.identity, execution.host_job_id, payload
            )
        except HostApiError as exc:
            if exc.status_code not in {409, 429}:
                raise

    @staticmethod
    def _phase(values: dict[str, Any], state: Any) -> str:
        if state == "queued":
            return "queued"
        if state == "succeeded":
            return "complete"
        if state in {"failed", "canceled"}:
            return str(state)
        return (
            "generating"
            if isinstance(values.get("result"), dict)
            and values["result"].get("message")
            else "running"
        )

    def _resource_estimate(
        self, request: dict, host_job_id: str
    ) -> dict[str, Any]:
        # 申告は実測（2026-09-05、gfx1201 / R9700、GPU 占有で測定）。多めに言うと、
        # LLM が載っている間は空きがあっても弾かれる。実測+余裕にとどめる。
        task = request["task"]
        engine = request.get("routing", {}).get("engine")
        # 音楽だけが GPU を占有する。他は同居する。
        #
        # 以前は「speech. でも audio. でもないもの」を音楽としていた。それだと
        # 新しい task を足した途端に、測ってもいないのに 20 GiB・占有で申告される。
        # 音楽は名前で名指しし、知らない task は見積りが無いと言って断る。
        is_music = task.startswith("music.")
        if task == "speech.tts.synthesize" and engine == "tts.gpt-sovits":
            # 実測 1,612,531,200 bytes（R9700 / gfx1201、3 回目）。
            peak = 1_612_531_200
            runtime = 120
            residency = "sonicforge:gpt-sovits"
        elif task == "speech.tts.synthesize" and engine == IRODORI_ENGINE:
            peak = IRODORI_PEAK_BYTES
            runtime = 120
            residency = "sonicforge:irodori-tts"
        elif task.startswith("audio.") and engine == MOSS_SFX_ENGINE:
            peak = MOSS_SFX_PEAK_BYTES
            runtime = 300
            residency = "sonicforge:moss-sfx"
        elif task in {"speech.tts.synthesize", "speech.localization.batch"}:
            peak = 4 * 1024**3          # 実測 2.49 GiB（bfloat16）
            runtime = 120 if task == "speech.tts.synthesize" else 1800
            residency = "sonicforge:qwen3-tts"
        elif task == "speech.asr.transcribe":
            peak = 3 * 1024**3          # 実測 1.84 GiB
            runtime = 180
            residency = "sonicforge:whisper"
        elif task.startswith("audio."):
            peak = 4 * 1024**3          # CPU 経路なので lease は取らない
            runtime = 180
            residency = "sonicforge:stable-audio-3"
        elif is_music:
            # ACE Music v1 Flash だけ（0.13.0 で ACE-Step を消した）。
            peak = ACEMUSIC_PEAK_BYTES
            # 起動 約 135 秒 + 曲（45 秒の曲で約 19 秒）。温まっていれば後者だけ。
            runtime = 420
            residency = "sonicforge:acemusic"
        else:
            raise WorkerError(
                f"no measured GPU estimate for task {task}; add one before routing it to the GPU"
            )
        return {
            "job_id": host_job_id,
            "device": request.get("routing", {}).get("device") or "auto",
            "vram": {
                "resident_bytes": 0,
                "execution_peak_bytes": peak,
                "cold_load_peak_bytes": peak,
                "headroom_bytes": 512 * 1024**2,
                "confidence": "low",
                **({"minimum_bytes": peak} if is_music else {}),
            },
            # 音楽だけ device を占有する。20 GiB を要るので、LLM が載ったままでは
            # そもそも同居できない。以前 exclusive を諦めて shared-safe にしていたのは、
            # broker が exclusive で塞がれた要求を「置けない」と数えず、常駐の LLM へ
            # 退去を頼まないまま待たせていたためである（ControlDeck 側で修正済み）。
            # いまは頼みが届き、使っていない LLM は降りる。使用中なら断られて待つ。
            #
            # 音声（ASR / TTS）は 1.5〜4 GiB で LLM と無理なく同居できる。こちらまで
            # 占有にすると、文字起こしのたびに LLM を降ろすことになって割に合わない。
            "compute_mode": "exclusive-preferred" if is_music else "shared-safe",
            "priority": 20,
            "class": "interactive",
            "residency_key": residency,
            "estimated_runtime_sec": runtime,
            "max_wait_sec": 300,
            "on_insufficient": "queue",
        }

    def _gpu_required(self, request: dict) -> bool:
        if self.settings.enable_fake_worker or request.get("routing", {}).get("engine") == "fake":
            return False
        if request.get("task") == "speech.localization.batch":
            return (self.settings.runtime_dir / "speech-rocm" / "bin/python").exists()
        try:
            _engine, python, _script = route(
                self.settings,
                request["task"],
                request.get("content_language", "auto"),
                request.get("routing", {}).get("engine"),
            )
        except WorkerError:
            return False
        return "rocm" in str(python).lower()

    async def _watch_host_cancel(
        self, job_id: str, execution: HostedExecution
    ) -> None:
        if self.host_client is None:
            return
        while True:
            await asyncio.sleep(1.0)
            try:
                control = await self.host_client.job_control(
                    execution.identity, execution.host_job_id
                )
            except HostApiError as exc:
                if exc.status_code in {401, 403, 409}:
                    return
                continue
            if control.get("cancel_requested") or control.get("status") == "canceled":
                task = self.tasks.get(job_id)
                if task and not task.done():
                    task.cancel()
                return

    async def _acquire_resource(
        self, job_id: str, request: dict, execution: HostedExecution
    ) -> asyncio.Task | None:
        if not self._gpu_required(request):
            return None
        if self.host_client is None:
            raise WorkerError("ControlDeck Resource Broker is not configured")
        if "resources.acquire" not in execution.identity.granted_capabilities:
            raise WorkerError(
                "ControlDeck resources.acquire capability is required for GPU work"
            )
        status = await self.host_client.request_resource(
            execution.identity,
            self._resource_estimate(request, execution.host_job_id),
        )
        request_id = status.get("request_id")
        if not isinstance(request_id, str):
            raise WorkerError("ControlDeck did not return a resource request ID")
        execution.resource_request_id = request_id
        failures = 0
        # Host が max_wait_sec で期限切れを返さないことがある（2026-12-12 本番: 10 分以上 queued のまま）。
        # こちらでも上限を持ち、越えたら失敗にする（後片付けで申し出を取り消し、借りていた LLM が戻る）。
        max_wait = float(self._resource_estimate(request, execution.host_job_id).get("max_wait_sec") or 300)
        deadline = time.monotonic() + max_wait + RESOURCE_WAIT_GRACE_SEC
        while True:
            if status.get("state") != "granted" and time.monotonic() > deadline:
                raise ResourceWaitError(
                    "resource_wait_expired",
                    "The wait for a GPU lease timed out before it was granted",
                )
            if status.get("state") == "granted":
                lease_id = status.get("lease_id")
                if not isinstance(lease_id, str):
                    raise WorkerError(
                        "ControlDeck granted resource without a lease ID"
                    )
                execution.lease_id = lease_id
                granted = status.get("granted_bytes")
                if isinstance(granted, int) and granted > 0:
                    execution.granted_vram_bytes = granted
                await self.host_client.lease_action(
                    execution.identity, lease_id, "activate"
                )
                # 待ちの表示を消す。残すと、貸し出されたあとも最初の進捗が
                # 来るまで画面は「順番待ち」のままになる。
                await self._set(job_id, progress=0.03, result={})
                return asyncio.create_task(
                    self._renew_lease(execution),
                    name=f"sonicforge-lease-{job_id}",
                )
            if status.get("state") == "canceled":
                raise asyncio.CancelledError
            if status.get("state") == "expired":
                raise ResourceWaitError(
                    "resource_wait_expired",
                    "The wait for a GPU lease timed out before it was granted",
                )
            if status.get("state") == "rejected":
                raise ResourceWaitError(
                    "resource_rejected", "ControlDeck rejected the GPU request"
                )
            await self._set(
                job_id,
                progress=0.02,
                # message は Host の Jobs 画面向け。理由の enum は入れない
                # （そのまま画面に出るため）。こちらの画面は wait を読む。
                result={"message": "Waiting for GPU", "wait": wait_info(status)},
            )
            await asyncio.sleep(1.0)
            try:
                status = await self.host_client.resource_status(
                    execution.identity, request_id
                )
                failures = 0
            except HostApiError as exc:
                # 並んでいる間の一時的な不達で、順番待ちごと捨てない。
                transient = exc.code == "host_unreachable" or exc.status_code >= 500
                failures += 1
                if not transient or failures >= RESOURCE_POLL_FAILURE_LIMIT:
                    raise

    async def _renew_lease(self, execution: HostedExecution) -> None:
        assert self.host_client is not None
        while execution.lease_id:
            await asyncio.sleep(10)
            try:
                if execution.identity.expires_at - int(time.time()) < 120:
                    execution.identity = (
                        await self.host_client.refresh_lease_identity(
                            execution.identity, execution.lease_id
                        )
                    )
                await self.host_client.lease_action(
                    execution.identity, execution.lease_id, "renew"
                )
            except HostApiError:
                return

    async def _release_resource(self, execution: HostedExecution) -> None:
        if self.host_client is None:
            return
        if execution.lease_id:
            try:
                await self.host_client.lease_action(
                    execution.identity, execution.lease_id, "release"
                )
            except HostApiError:
                pass
            execution.lease_id = None
        elif execution.resource_request_id:
            try:
                await self.host_client.cancel_resource(
                    execution.identity, execution.resource_request_id
                )
            except HostApiError:
                pass

    def _resolve_voice(self, request: dict) -> dict:
        request = dict(request)
        inp = dict(request.get("input") or {})
        routing = request.get("routing") or {}
        if routing.get("engine") == tts_models.GPT_SOVITS_ENGINE:
            model_id = routing.get("model") or tts_models.BASE_GPT_MODEL
            with self.session_factory() as session:
                pack = tts_models.worker_pack(self.settings, session, model_id)
            if pack is not None:
                inp["_internal_model_pack"] = pack
        voice_id = inp.get("voice_id")
        if not (isinstance(voice_id, str) and voice_id.startswith("voice:")):
            request["input"] = inp
            return request
        with self.session_factory() as session:
            voice = session.get(Voice, voice_id)
            if voice is None:
                raise WorkerError("Selected logical voice does not exist")
            recipe = dict(voice.recipe or {})
            reference = recipe.get("reference_audio")
            if isinstance(reference, str):
                candidate = (self.settings.data_dir / reference).resolve()
                voices_root = (self.settings.data_dir / "voices").resolve()
                if (
                    not candidate.is_relative_to(voices_root)
                    or not candidate.is_file()
                ):
                    raise WorkerError(
                        "Voice reference audio is missing or outside SonicForge storage"
                    )
                recipe["reference_audio"] = str(candidate)
            # 感情ごとの見本も同じ確認を通す。data_dir からの相対で持っているので、
            # worker に渡す前に絶対パスへ直し、SonicForge の持ち物の中かを見る。
            references = recipe.get("references")
            if isinstance(references, dict):
                resolved: dict[str, dict] = {}
                voices_root = (self.settings.data_dir / "voices").resolve()
                for label, entry in references.items():
                    if not isinstance(entry, dict):
                        continue
                    candidate = (self.settings.data_dir / str(entry.get("audio") or "")).resolve()
                    if not candidate.is_relative_to(voices_root) or not candidate.is_file():
                        raise WorkerError(
                            "Voice reference audio is missing or outside SonicForge storage"
                        )
                    resolved[str(label)] = {**entry, "audio": str(candidate)}
                recipe["references"] = resolved
                # 書かれた言い方を、持っている見本の名前に寄せる。当たらなければ
                # 平静で読む——黙って別の感情を出すより素直である。
                inp["_internal_emotion_label"] = voice_catalog.normalize_emotion(
                    inp.get("emotion") or inp.get("style"), sorted(resolved)
                )
            inp["_internal_voice"] = {
                "id": voice.id,
                "name": voice.name,
                "source_type": voice.source_type,
                "languages": voice.languages or [],
                "engine_id": voice.engine_id,
                "recipe": recipe,
                "rights_confirmed": bool(voice.rights_confirmed),
            }
        request["input"] = inp
        return request

    async def _run_bounded(self, argv: list[str], *, expect_success: bool = False) -> str:
        """ffmpeg を argv のまま走らせ、stderr を返す。shell は通さない。"""
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=os.name != "nt",
        )
        try:
            _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=180.0)
        except (asyncio.CancelledError, TimeoutError):
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            raise WorkerError("building the loop timed out") from None
        text = stderr.decode("utf-8", "replace")
        if expect_success and proc.returncode != 0:
            raise WorkerError("building the loop failed: " + text[-300:])
        return text

    @staticmethod
    def _with_vram_budget(request: dict, execution: "HostedExecution | None") -> dict:
        """借りられた枠を要求へ載せる。worker はこれを見て載せ方を決める。

        全部載る枠を貸してもらえたなら何も足さない——従来どおり、そのまま
        GPU へ載せて最速で作る。枠が小さいときだけ、worker が DiT を int8 に
        して部品ごとに送り出す形へ落とす。実測 2026-09-14: その形なら LLM が
        22.9 GiB を持ったままでも 8.47 GiB で作れる（占有より 1.6 倍遅い）。
        """
        if execution is None or execution.granted_vram_bytes is None:
            return request
        updated = dict(request)
        updated["_internal_granted_vram_bytes"] = int(execution.granted_vram_bytes)
        return updated

    async def _apply_loop(self, request: dict, result: WorkerResult) -> WorkerResult:
        """頼まれていれば、繋ぎ目の分からないループ素材に作り替える。

        繰り返し流す前提のものを、そのまま繰り返すと毎周「ブツッ」と鳴る。
        終わりを始まりへ重ねて渡すと切れ目が聞こえなくなる代わりに、
        重ねたぶんだけ短くなる。何秒になったかは結果に残す——頼んだ長さと
        違うものが返っているのに黙っていると、ここでも「頼んだとおりに
        作られなかった」に見える。
        """
        if not request.get("input", {}).get("loop"):
            return result
        source = result.output_path
        if source is None:
            return result
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise WorkerError("ffmpeg is required to build a seamless loop")
        # inspect_wav が返すのは duration_ms である。duration_sec を読むと常に
        # 0 秒と判じ、どんな長さの素材でも「短すぎる」と断ってしまう。
        meta = inspect_wav(source)
        duration = float(meta["duration_ms"]) / 1000.0
        # 端の無音を先に見つける。フェードで始まりフェードで終わる素材を
        # そのまま重ねると、無音どうしが重なって継ぎ目に穴が残る。
        scan = await self._run_bounded(audio_loop.silence_scan_argv(ffmpeg, source))
        content = audio_loop.content_range(scan, duration)
        target = source.with_name(f"{source.stem}-loop.wav")
        argv = audio_loop.loop_argv(ffmpeg, source, target, duration, content=content)
        stderr = await self._run_bounded(argv, expect_success=True)
        if not target.is_file():
            raise WorkerError("building the loop failed: " + stderr[-300:])
        source.unlink(missing_ok=True)
        looped = inspect_wav(target)
        payload = dict(result.payload or {})
        payload["loop"] = True
        payload["loop_crossfade_sec"] = round(
            audio_loop.crossfade_seconds(content[1] - content[0]), 3
        )
        # 端の無音を落としたぶんも縮む。何をしたのかが分かるように残す。
        payload["loop_trimmed_sec"] = round(duration - (content[1] - content[0]), 3)
        # 重ねたぶん短くなる。頼んだ長さとの差はここで分かるようにする。
        payload["duration_sec"] = round(float(looped["duration_ms"]) / 1000.0, 3)
        return replace(result, output_path=target, payload=payload)

    def _persist_audio_result(
        self,
        job_id: str,
        request: dict,
        result: WorkerResult,
        *,
        metadata_extra: dict[str, Any] | None = None,
    ) -> tuple[str, Path, dict[str, Any]]:
        if result.output_path is None:
            raise WorkerError("audio generation returned no output")
        meta = inspect_wav(result.output_path)
        prov_id = f"prov:{uuid.uuid4()}"
        asset_id = f"asset:{uuid.uuid4()}"
        target = self.settings.assets_dir / f"{asset_id.split(':', 1)[1]}.wav"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(result.output_path), target)
        relative = str(target.relative_to(self.settings.data_dir))
        metadata = dict(result.payload or {})
        if metadata_extra:
            metadata.update(metadata_extra)
        with self.session_factory() as session:
            provenance = Provenance(
                id=prov_id,
                operation=request["task"],
                engine_id=result.engine_id,
                engine_version=result.engine_version,
                model_id=result.model_id,
                model_revision=result.model_revision,
                model_license_id=result.model_license_id,
                parameters={
                    "profile": request.get("profile"),
                    "quality": request.get("quality"),
                    "content_language": request.get("content_language"),
                    "seed": request.get("seed"),
                },
                qa=meta["qa"],
            )
            asset = Asset(
                id=asset_id,
                kind="audio",
                mime_type=meta["mime_type"],
                relative_path=relative,
                size_bytes=meta["size_bytes"],
                sha256=meta["sha256"],
                duration_ms=meta["duration_ms"],
                sample_rate=meta["sample_rate"],
                channels=meta["channels"],
                job_id=job_id,
                provenance_id=prov_id,
                metadata_json=metadata,
            )
            session.add_all([provenance, asset])
            session.commit()
        return asset_id, target, meta

    @staticmethod
    def _localization_hash(
        *,
        text: str,
        locale: str,
        voice_id: str | None,
        request: dict,
    ) -> str:
        material = {
            "text": text,
            "locale": locale,
            "voice_id": voice_id,
            "profile": request.get("profile"),
            "quality": request.get("quality"),
            "routing": request.get("routing"),
            "seed": request.get("seed"),
        }
        return hashlib.sha256(
            json.dumps(
                material,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode()
        ).hexdigest()

    async def _run_localization_batch(
        self,
        job_id: str,
        request: dict,
        work_dir: Path,
        progress,
    ) -> dict[str, Any]:
        inp = request.get("input") or {}
        batch_id = str(inp["batch_id"])
        locales = list(inp.get("locales") or ["ja", "en"])
        mode = str(inp.get("mode") or "pending")
        requested_line_ids = set(inp.get("line_ids") or [])
        with self.session_factory() as session:
            batch = session.get(LocalizationBatch, batch_id)
            if batch is None:
                raise WorkerError("Localization batch does not exist")
            batch.state = "rendering"
            snapshot = []
            for line in batch.lines:
                if requested_line_ids and line.line_id not in requested_line_ids:
                    continue
                outputs = dict(line.outputs or {})
                qa = dict(line.qa or {})
                locale_states = dict(qa.get("locales") or {})
                input_hashes = dict(qa.get("input_hashes") or {})
                for locale in locales:
                    text = line.ja_text if locale == "ja" else line.en_text
                    if not text:
                        continue
                    current_hash = self._localization_hash(
                        text=text,
                        locale=locale,
                        voice_id=line.voice_id,
                        request=request,
                    )
                    previous_state = (
                        locale_states.get(locale, {}).get("state")
                        if isinstance(locale_states.get(locale), dict)
                        else None
                    )
                    previous_hash = input_hashes.get(locale)
                    has_output = bool(outputs.get(locale))
                    should_render = (
                        mode == "all"
                        or (mode == "failed" and previous_state == "failed")
                        or (
                            mode == "changed"
                            and (not has_output or previous_hash != current_hash)
                        )
                        or (
                            mode == "pending"
                            and (not has_output or previous_state != "succeeded")
                        )
                    )
                    if should_render:
                        snapshot.append(
                            {
                                "row_id": line.id,
                                "line_id": line.line_id,
                                "locale": locale,
                                "text": text,
                                "voice_id": line.voice_id,
                                "input_hash": current_hash,
                            }
                        )
            session.commit()

        generated = 0
        failed = 0
        total = len(snapshot)
        for index, item in enumerate(snapshot):
            line_dir = work_dir / f"{item['row_id']}-{item['locale']}"
            child_request = {
                **request,
                "task": "speech.tts.synthesize",
                "content_language": item["locale"],
                "project_output_grant": None,
                "input": {
                    "text": item["text"],
                    "voice_id": item["voice_id"],
                },
            }
            child_request = self._apply_tts_preferences(child_request)
            child_request = self._resolve_voice(child_request)
            # 読みの辞書は一括でもかける（共通はいつも。プロジェクトの辞書は一括の要求の
            # input.reading_dictionaries）。検査と作り直しは 1 本の読み上げだけ（一括は行数が多い）。
            child_request["input"]["reading_dictionaries"] = (request.get("input") or {}).get("reading_dictionaries")
            child_request, _hits = self._apply_readings(child_request)

            async def child_progress(value: float, message: str) -> None:
                base = index / max(total, 1)
                span = 1.0 / max(total, 1)
                await progress(
                    min(0.98, base + span * max(0.0, min(1.0, value))),
                    f"{item['line_id']} [{item['locale']}]: {message}",
                )

            try:
                result = await execute(
                    self.settings,
                    child_request,
                    line_dir,
                    child_progress,
                )
                asset_id, _target, meta = self._persist_audio_result(
                    job_id,
                    child_request,
                    result,
                    metadata_extra={
                        "localization_batch_id": batch_id,
                        "line_id": item["line_id"],
                        "locale": item["locale"],
                    },
                )
                with self.session_factory() as session:
                    line = session.get(LocalizationLine, item["row_id"])
                    if line is None:
                        raise WorkerError(
                            "Localization line disappeared during rendering"
                        )
                    outputs = dict(line.outputs or {})
                    outputs[item["locale"]] = asset_id
                    qa = dict(line.qa or {})
                    locale_states = dict(qa.get("locales") or {})
                    input_hashes = dict(qa.get("input_hashes") or {})
                    locale_states[item["locale"]] = {
                        "state": "succeeded",
                        "asset_id": asset_id,
                        "decode": meta["qa"].get("decode", "not_checked"),
                        "semantic": "not_checked",
                    }
                    input_hashes[item["locale"]] = item["input_hash"]
                    qa["locales"] = locale_states
                    qa["input_hashes"] = input_hashes
                    qa["state"] = (
                        "failed"
                        if any(
                            isinstance(value, dict)
                            and value.get("state") == "failed"
                            for value in locale_states.values()
                        )
                        else "passed"
                    )
                    line.outputs = outputs
                    line.qa = qa
                    line.status = (
                        "failed" if qa["state"] == "failed" else "succeeded"
                    )
                    session.commit()
                generated += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                with self.session_factory() as session:
                    line = session.get(LocalizationLine, item["row_id"])
                    if line is not None:
                        qa = dict(line.qa or {})
                        locale_states = dict(qa.get("locales") or {})
                        input_hashes = dict(qa.get("input_hashes") or {})
                        locale_states[item["locale"]] = {
                            "state": "failed",
                            "error": str(exc)[:300],
                            "semantic": "not_checked",
                        }
                        input_hashes[item["locale"]] = item["input_hash"]
                        qa["locales"] = locale_states
                        qa["input_hashes"] = input_hashes
                        qa["state"] = "failed"
                        line.qa = qa
                        line.status = "failed"
                        session.commit()
                failed += 1
            await progress(
                (index + 1) / max(total, 1),
                f"Rendered {index + 1}/{total}",
            )

        with self.session_factory() as session:
            batch = session.get(LocalizationBatch, batch_id)
            if batch is None:
                raise WorkerError("Localization batch disappeared")
            any_failed = any(
                (line.qa or {}).get("state") == "failed" for line in batch.lines
            )
            batch.state = "partial" if any_failed else "complete"
            session.commit()
        return {
            "batch_id": batch_id,
            "mode": mode,
            "locales": locales,
            "generated": generated,
            "failed": failed,
            "skipped": max(0, total - generated - failed),
            "partial": failed > 0,
        }

    def _speech_batch_key(self, request: dict) -> tuple | None:
        """束ねて作れる読み上げなら鍵を返す。Qwen3-TTS の声の複製だけ。"""
        if tts_batch_max() < 2:
            return None
        routing = request.get("routing") or {}
        if routing.get("engine") not in (None, "tts.qwen3"):
            return None
        inp = request.get("input") or {}
        voice = inp.get("_internal_voice")
        if not isinstance(voice, dict) or voice.get("source_type") != "clone":
            return None
        return (
            voice.get("id"), inp.get("_internal_emotion_label"), request.get("content_language"),
            routing.get("model"), request.get("output", {}).get("format") if isinstance(request.get("output"), dict) else None,
        )

    def _register_speech(self, job_id: str, request: dict, work_dir: Path) -> _PendingSpeech | None:
        key = self._speech_batch_key(request)
        if key is None:
            return None
        entry = _PendingSpeech(job_id, request, work_dir, asyncio.get_running_loop().create_future())
        self._tts_pending.setdefault(key, []).append(entry)
        return entry

    def _unregister_speech(self, entry: _PendingSpeech) -> None:
        for key, entries in list(self._tts_pending.items()):
            if entry in entries:
                entries.remove(entry)
            if not entries:
                self._tts_pending.pop(key, None)

    async def _run_speech_batch(self, entry: _PendingSpeech, progress, execution) -> WorkerResult:
        """順番が来た読み上げ。前の束で作られていればそれを使い、無ければ同じ声の待ちを束ねて作る。"""
        if not entry.future.done():
            key = self._speech_batch_key(entry.request)
            waiting = [item for item in self._tts_pending.get(key, []) if not item.future.done() and item is not entry]
            group = [entry, *waiting[: tts_batch_max() - 1]]
            try:
                if len(group) == 1:
                    results = [await execute(
                        self.settings, self._with_vram_budget(entry.request, execution), entry.work_dir, progress
                    )]
                else:
                    await progress(0.3, f"Synthesizing {len(group)} lines of the same voice together")
                    results = await execute_many(
                        self.settings,
                        [(self._with_vram_budget(item.request, execution), item.work_dir) for item in group],
                        progress,
                    )
            except asyncio.CancelledError:
                for item in group[1:]:
                    if not item.future.done():
                        item.future.set_result(None)
                raise
            except Exception:
                # 束が落ちたら、束ねられていた行は各自の順番で 1 行ずつ作る。
                for item in group[1:]:
                    if not item.future.done():
                        item.future.set_result(None)
                raise
            for item, result in zip(group, results):
                if not item.future.done():
                    item.future.set_result(result)
        result = entry.future.result()
        if result is None:
            result = await execute(
                self.settings, self._with_vram_budget(entry.request, execution), entry.work_dir, progress
            )
        return result

    def _apply_readings(self, request: dict) -> tuple[dict, list[dict]]:
        """読みの辞書を読み上げる文にかける。元の文は `_internal_original_text` に残す。"""
        inp = dict(request.get("input") or {})
        ids = readings.resolve_ids(inp.get("reading_dictionaries"))
        text = str(inp.get("text") or "")
        spoken, hits = readings.apply(self.settings.data_dir, text, ids)
        if spoken != text:
            inp["_internal_original_text"] = text
            inp["text"] = spoken
        return {**request, "input": inp}, hits

    async def _check_speech(
        self,
        request: dict,
        result: WorkerResult,
        work_dir: Path,
        progress,
        execution: "HostedExecution | None",
    ) -> WorkerResult:
        """読み上げた音を書き起こして台本と比べ、混入・暴走・読み落としは作り直す。"""
        inp = request.get("input") or {}
        opts = speech_check.options(inp)
        spoken = str(inp.get("text") or "")
        if opts["mode"] == "off" or not speech_check.applies_to(spoken):
            return result
        if speech_check.runtime_python(self.settings) is None:
            result.payload["speech_check"] = {"verdict": "unavailable", "reason": "speech-check is not installed"}
            return result
        attempts: list[dict] = []
        best: tuple[WorkerResult, dict] | None = None
        current = result
        retry = 0
        while True:
            await progress(0.9, "Checking the reading")
            try:
                source = Path(str(current.output_path))
                checked = await speech_check.check(
                    self.settings, source, spoken,
                    speech_check.reference_texts(request),
                    trim_to=source.with_name(f"{source.stem}.trimmed{source.suffix}"),
                )
                if checked.get("trimmed_path") and Path(checked["trimmed_path"]).is_file():
                    # 頭に混ざった声の見本の文を切った音に差し替える（作り直すより確か）
                    current.output_path = Path(checked["trimmed_path"])
                    current.payload["trimmed_head_sec"] = checked.get("trimmed_head_sec")
            except speech_check.CheckUnavailable as exc:
                target = best[0] if best else current
                target.payload["speech_check"] = {
                    "verdict": "unavailable", "reason": str(exc)[:300], "attempts": attempts,
                }
                return target
            attempts.append({
                "seed": current.payload.get("seed", request.get("seed") if retry == 0 else None),
                "verdict": checked.get("verdict"),
                "similarity": checked.get("similarity"),
                "length_ratio": checked.get("length_ratio"),
                "asr_text": checked.get("asr_text"),
                "duration_sec": checked.get("duration_sec"),
                "runaway": bool(checked.get("runaway")),
                "trimmed_head_sec": checked.get("trimmed_head_sec"),
            })
            if best is None or speech_check.score(checked) > speech_check.score(best[1]):
                best = (current, checked)
            if checked.get("verdict") not in speech_check.RETRY_VERDICTS or retry >= opts["max_retries"]:
                break
            retry += 1
            seed = int.from_bytes(os.urandom(4), "little") & 0x7FFFFFFF
            attempts[-1]["retried_with_seed"] = seed
            await progress(0.5, f"Regenerating ({checked.get('verdict')})")
            # seed は要求の seed（Irodori・GPT-SoVITS が読む）と、声に固定された seed を
            # 上書きする内部の項目（Qwen3-TTS の声の複製が読む）の両方で替える。
            # 2 回目からは句読点も少し変える（同じ seed の癖から外すため）。
            retry_input = {**(request.get("input") or {}), "_internal_retry_seed": seed}
            if retry >= 2:
                retry_input["text"] = _vary_punctuation(str(retry_input.get("text") or ""))
            current = await execute(
                self.settings,
                self._with_vram_budget({**request, "seed": seed, "input": retry_input}, execution),
                work_dir / f"retry-{retry}",
                progress,
            )
            current.payload.setdefault("seed", seed)
        chosen, checked = best
        chosen.payload["speech_check"] = speech_check.summary(checked, attempts)
        return chosen

    async def _run(self, job_id: str) -> None:
        await self._set(job_id, state="running", progress=0.01)
        with self.session_factory() as session:
            job = session.get(Job, job_id)
            if job is None:
                return
            request = dict(job.request)
        if request.get("task") != "speech.localization.batch":
            request = self._resolve_voice(request)

        work_dir = self.settings.data_dir / "tmp" / job_id.replace(":", "_")
        execution = self.hosted.get(job_id)
        lease_renew: asyncio.Task | None = None
        control_watch: asyncio.Task | None = None

        async def progress(value: float, message: str):
            await self._set(
                job_id,
                progress=max(0.0, min(0.98, value)),
                result={"message": message},
            )

        try:
            if execution is not None:
                control_watch = asyncio.create_task(
                    self._watch_host_cancel(job_id, execution),
                    name=f"sonicforge-host-control-{job_id}",
                )
            if execution is not None:
                lease_renew = await self._acquire_resource(
                    job_id, request, execution
                )

            if request.get("task") == "speech.localization.batch":
                async with self.serialized(job_id):
                    batch_result = await self._run_localization_batch(
                        job_id, request, work_dir, progress
                    )
                if batch_result["generated"] == 0 and batch_result["failed"] > 0:
                    raise WorkerError(
                        f"Localization batch failed for {batch_result['failed']} render(s)"
                    )
                await self._set(
                    job_id,
                    state="succeeded",
                    progress=1.0,
                    result=batch_result,
                )
                return

            tts = request.get("task") == "speech.tts.synthesize"
            readings_hits: list[dict] = []
            if tts:
                request, readings_hits = self._apply_readings(request)
            pending = self._register_speech(job_id, request, work_dir) if tts else None
            try:
                async with self.serialized(job_id):
                    if pending is not None:
                        result = await self._run_speech_batch(pending, progress, execution)
                    else:
                        result = await execute(
                            self.settings,
                            self._with_vram_budget(request, execution),
                            work_dir,
                            progress,
                        )
                    if tts and result.output_path:
                        # 作り直しも同じ順番・同じ GPU の貸し出しのうちで行う。
                        result = await self._check_speech(
                            request, result, work_dir, progress, execution
                        )
            finally:
                if pending is not None:
                    self._unregister_speech(pending)
            if tts:
                result.payload["readings_applied"] = readings_hits
                if readings_hits:
                    result.payload["spoken_text"] = request["input"]["text"]
            output_asset = None
            output_commit = None
            if result.output_path:
                result = await self._apply_loop(request, result)
                output_asset, target, meta = self._persist_audio_result(
                    job_id, request, result
                )
                grant_id = request.get("project_output_grant")
                if grant_id:
                    if execution is None or self.host_client is None:
                        raise WorkerError(
                            "project output grants require a ControlDeck-managed execution"
                        )
                    output_commit = await commit_file(
                        self.host_client,
                        execution.identity,
                        host_job_id=execution.host_job_id,
                        grant_id=str(grant_id),
                        source=target,
                        filename=str(
                            result.payload.get("filename") or target.name
                        ),
                        mime_type=meta["mime_type"],
                        sha256=meta["sha256"],
                    )
            final_result = {"asset_id": output_asset, **result.payload}
            if output_commit is not None:
                final_result["output"] = output_commit
            await self._set(
                job_id,
                state="succeeded",
                progress=1.0,
                result=final_result,
            )
        except asyncio.CancelledError:
            await self._set(
                job_id,
                state="canceled",
                progress=1.0,
                error_code="canceled",
                error_message="Canceled",
            )
        except WorkerError as exc:
            await self._set(
                job_id,
                state="failed",
                progress=1.0,
                error_code=getattr(exc, "code", None) or "worker_failed",
                error_message=str(exc)[:FAILURE_MESSAGE_CHARS],
            )
        except HostApiError as exc:
            await self._set(
                job_id,
                state="failed",
                progress=1.0,
                error_code=exc.code,
                error_message=str(exc)[:FAILURE_MESSAGE_CHARS],
            )
        except Exception as exc:
            await self._set(
                job_id,
                state="failed",
                progress=1.0,
                error_code="internal_error",
                error_message=str(exc)[:FAILURE_MESSAGE_CHARS],
            )
        finally:
            for task in (lease_renew, control_watch):
                if task is not None:
                    task.cancel()
            await asyncio.gather(
                *[
                    task
                    for task in (lease_renew, control_watch)
                    if task is not None
                ],
                return_exceptions=True,
            )
            if execution is not None:
                await self._release_resource(execution)
            inp = request.get("input", {}) if "request" in locals() else {}
            for key in (
                "_internal_staged_input",
                "_internal_reference_audio",
            ):
                staged = inp.get(key)
                if staged:
                    try:
                        Path(staged).unlink(missing_ok=True)
                    except OSError:
                        pass
            shutil.rmtree(work_dir, ignore_errors=True)
            self.tasks.pop(job_id, None)
            self.hosted.pop(job_id, None)
