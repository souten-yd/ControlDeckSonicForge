import { createEventSocket, createStore, describeError, t, toast, type JobView } from "@forge/kit";
import {
  api, encodeId, host,
  type Asset, type Capabilities, type Credentials, type Job, type ModelCatalog,
  type SetupStatus, type TtsModel, type TtsPreferences, type TtsSample, type Voice,
} from "./api";
import { CAPABILITY_COMPONENT, LIBRARY_FILTERS, LIBRARY_PAGE_SIZE, type PurposeId, type View } from "./constants";

export interface AppState {
  view: View;
  purpose: PurposeId;
  ready: boolean;
  socketOpen: boolean;
  capabilities: Capabilities | null;
  setup: SetupStatus | null;
  setupError: unknown;
  models: ModelCatalog | null;
  tts: TtsPreferences | null;
  ttsModels: TtsModel[];
  ttsSamples: TtsSample[];
  credentials: Credentials | null;
  voices: Voice[];
  voicesLoaded: boolean;
  jobs: Job[];
  jobsLoaded: boolean;
  jobsError: unknown;
  /** 作る画面の「最近作ったもの」。絞り込みに左右されない先頭の数件。 */
  recent: Asset[];
  assets: Asset[];
  assetsLoaded: boolean;
  assetsLoading: boolean;
  assetsError: unknown;
  libraryCursor: string | null;
  libraryFilter: string;
  /** 目的ごとの、最後にこの画面から頼んだ仕事。結果をその場に出すために持つ。 */
  stage: Partial<Record<PurposeId, string>>;
  exportAssetId: string;
  detailAssetId: string;
}

export const app = createStore<AppState>({
  view: "create", purpose: "speak", ready: false, socketOpen: false,
  capabilities: null, setup: null, setupError: null, models: null, tts: null, ttsModels: [], ttsSamples: [],
  credentials: null, voices: [], voicesLoaded: false, jobs: [], jobsLoaded: false, jobsError: null,
  recent: [], assets: [], assetsLoaded: false, assetsLoading: false, assetsError: null,
  libraryCursor: null, libraryFilter: "all", stage: {}, exportAssetId: "", detailAssetId: "",
});

export const isActive = (job: Pick<Job, "state">): boolean => job.state === "queued" || job.state === "running";

/* ── 言葉への写し ─────────────────────────────────────────────────────── */
const TASK_KEY: Record<string, string> = {
  "speech.tts.synthesize": "kind.speech",
  "speech.asr.transcribe": "kind.transcript",
  "speech.localization.batch": "kind.batch",
  "audio.sfx.generate": "kind.sfx",
  "audio.ambience.generate": "kind.ambience",
  "music.generate": "kind.music",
  "audio.export": "kind.export",
  "audio.process": "kind.process",
  "pipeline.execute": "kind.pipeline",
  "system.setup": "kind.setup",
};
export const taskLabel = (task: string | null | undefined): string => t(TASK_KEY[task || ""] || "kind.audio");

/* worker の進捗の文は決まった英語の小さな語彙。画面にそのまま出さず、こちらの言葉へ写す。 */
const PROGRESS_KEY: [RegExp, string][] = [
  [/^Loading /i, "progress.loading"],
  [/^Normalizing /i, "progress.preparing"],
  [/^Preparing/i, "progress.preparing"],
  [/^Designing voice/i, "progress.designing"],
  [/^Synthesizing/i, "progress.synthesizing"],
  [/^Transcribing/i, "progress.transcribing"],
  [/^Generating music/i, "progress.music"],
  [/^Generating/i, "progress.generating"],
  [/^Validating/i, "progress.validating"],
  [/^Processing audio/i, "progress.processing"],
  [/complete$/i, "progress.finishing"],
];
export function progressText(message: unknown): string {
  const text = String(message || "").replace(/^Pipeline [^:]+: /, "");
  if (!text) return "";
  const rendered = /^Rendered (\d+)\/(\d+)/.exec(text);
  if (rendered) return t("progress.rendered", { done: rendered[1], total: rendered[2] });
  for (const [pattern, key] of PROGRESS_KEY) if (pattern.test(text)) return t(key);
  return t("progress.working");
}

export function jobError(job: Job): { code: string; message: string } {
  const message = String(job.error_message || "");
  if (message.startsWith("terms_required")) return { code: "terms_required", message: "" };
  return { code: job.error_code || "worker_failed", message };
}

export function jobView(job: Job): JobView {
  const waiting = job.state === "running" && Boolean(job.result?.wait);
  return {
    id: job.id,
    title: taskLabel(job.task),
    subtitle: job.summary || undefined,
    state: waiting ? "waiting" : job.state,
    progress: Number(job.progress) > 0 ? Number(job.progress) : null,
    message: job.state === "running" && !waiting ? progressText(job.result?.message) : undefined,
    wait: waiting ? job.result.wait : null,
    error: job.state === "failed" ? jobError(job) : undefined,
    cancelRequested: job.cancel_requested,
  };
}

export function capabilityOf(state: AppState, id: string | undefined) {
  return id ? state.capabilities?.capabilities.find((item) => item.id === id) ?? null : null;
}
/** その機能に準備が要るか。要るなら、準備する部品の ID を返す。 */
export function setupNeededFor(state: AppState, capabilityId: string | undefined, engineComponent?: string): string | null {
  // 別の部品で動く engine を選んでいるときは、その部品だけで判定する（game-audio が無くても MOSS が入っていれば作れる）。
  if (engineComponent) {
    if (!state.setup) return null;
    return state.setup.components.find((item) => item.id === engineComponent)?.state === "available" ? null : engineComponent;
  }
  const capability = capabilityOf(state, capabilityId);
  if (!capability || capability.state === "available") return null;
  return CAPABILITY_COMPONENT[capability.id] || "speech-essentials";
}
export const setupRequired = (state: AppState): boolean =>
  (state.setup?.state || state.capabilities?.service?.state) === "setup_required";

/* ── 読み込み ─────────────────────────────────────────────────────────── */
export async function loadCapabilities(): Promise<void> {
  try { app.set({ capabilities: await api.get<Capabilities>("/capabilities") }); } catch { /* 次の再読込で取り直す */ }
}
export async function loadSetup(): Promise<void> {
  try { app.set({ setup: await api.get<SetupStatus>("/setup/status"), setupError: null }); }
  catch (error) { app.set({ setupError: error }); }
}
export async function loadModels(): Promise<void> {
  try { app.set({ models: await api.get<ModelCatalog>("/models") }); } catch { /* 詳細の選択肢が出ないだけ */ }
}
export async function loadTts(): Promise<void> {
  try {
    const [tts, models, samples] = await Promise.all([
      api.get<TtsPreferences>("/tts/preferences"), api.get<{ models: TtsModel[] }>("/tts/models"), api.get<{ samples: TtsSample[] }>("/tts/samples"),
    ]);
    app.set({ tts, ttsModels: models.models || [], ttsSamples: samples.samples || [] });
  } catch { /* 声の画面で改めて知らせる */ }
}
export async function loadVoices(): Promise<void> {
  try {
    const data = await api.get<{ voices: Voice[] }>("/voices");
    app.set({ voices: data.voices || [], voicesLoaded: true });
  } catch { /* 一覧が古いままになるだけ */ }
}
export async function loadCredentials(): Promise<void> {
  try { app.set({ credentials: await api.get<Credentials>("/setup/credentials") }); } catch { /* 設定で改めて読む */ }
}

let jobsRequest = 0;
export async function loadJobs(): Promise<void> {
  const ticket = ++jobsRequest;
  try {
    const data = await api.get<{ jobs: Job[] }>("/jobs?limit=100");
    if (ticket !== jobsRequest) return;
    const before = app.get().jobs;
    app.set({ jobs: data.jobs || [], jobsLoaded: true, jobsError: null });
    settleFinished(before, data.jobs || []);
  } catch (error) {
    if (ticket === jobsRequest) app.set({ jobsError: error });
  }
  schedulePoll();
}

/** 1 件だけ取り直す。知らせ（WebSocket）が来るたびに全件を取り直さない。 */
async function refreshJob(id: string): Promise<void> {
  let job: Job;
  try { job = await api.get<Job>(`/jobs/${encodeId(id)}`); } catch { return; }
  const before = app.get().jobs;
  const known = before.some((item) => item.id === id);
  const jobs = known ? before.map((item) => (item.id === id ? job : item)) : [job, ...before];
  app.set({ jobs });
  settleFinished(before, jobs);
  schedulePoll();
}

/* 終わった仕事の後始末。素材を取り直し、終端だけを知らせる（進捗は知らせない）。 */
const announced = new Set<string>();
function settleFinished(before: Job[], after: Job[]): void {
  const wasActive = new Set(before.filter(isActive).map((job) => job.id));
  let finished = false;
  for (const job of after) {
    if (isActive(job) || !wasActive.has(job.id) || announced.has(job.id)) continue;
    announced.add(job.id);
    finished = true;
    if (job.state === "canceled") continue;
    const text = job.state === "succeeded"
      ? t("notify.done", { kind: taskLabel(job.task) })
      : `${taskLabel(job.task)}: ${describeError(jobError(job))}`;
    // ホストの中ではホストの通知に任せる（見ている画面の仕事は知らせない決まりはホストが持つ）。
    if (host.isConnected()) host.notify(text, job.state === "succeeded" ? "success" : "error", job.id);
    else if (document.hidden || app.get().view !== "create") toast(text, job.state === "succeeded" ? undefined : "danger");
    if (job.task === "system.setup") { void loadSetup(); void loadCapabilities(); void loadModels(); void loadTts(); }
  }
  if (finished) { void loadRecent(); if (app.get().assetsLoaded) void loadAssets(); }
}

/* 知らせが届かない間（WebSocket が切れている・ホストのプロキシが通さない）は、動いている仕事がある限り自分で確かめる。 */
let pollTimer = 0;
function schedulePoll(): void {
  window.clearTimeout(pollTimer);
  if (!app.get().jobs.some(isActive)) return;
  pollTimer = window.setTimeout(() => { void loadJobs(); }, app.get().socketOpen ? 6000 : 2000);
}

export async function loadRecent(): Promise<void> {
  try {
    const data = await api.get<{ assets: Asset[] }>("/assets?limit=6");
    app.set({ recent: data.assets || [] });
  } catch { /* 作る画面の下の一覧が古いままになるだけ */ }
}

export async function loadAssets(options: { append?: boolean } = {}): Promise<void> {
  const state = app.get();
  if (state.assetsLoading) return;
  const params = new URLSearchParams({ limit: String(LIBRARY_PAGE_SIZE) });
  // 絞り込みはサーバーへ渡す。手元にある分だけ絞ると、続きに該当があっても 0 件に見える。
  const query = LIBRARY_FILTERS.find((item) => item.id === state.libraryFilter)?.query;
  if (query) params.set("task", query);
  if (options.append && state.libraryCursor) params.set("before", state.libraryCursor);
  app.set({ assetsLoading: true });
  try {
    const data = await api.get<{ assets: Asset[]; next_before: string | null }>(`/assets?${params}`);
    app.set({
      assets: options.append ? [...app.get().assets, ...(data.assets || [])] : (data.assets || []),
      libraryCursor: data.next_before || null, assetsLoaded: true, assetsError: null, assetsLoading: false,
    });
  } catch (error) {
    app.set({ assetsError: error, assetsLoading: false });
  }
}

export async function reloadAll(): Promise<void> {
  const work = [loadSetup(), loadCapabilities(), loadModels(), loadTts(), loadVoices(), loadJobs(), loadRecent()];
  if (app.get().assetsLoaded || app.get().view === "library") work.push(loadAssets());
  await Promise.allSettled(work);
  app.set({ ready: true });
}

/* ── 操作 ─────────────────────────────────────────────────────────────── */
export async function submitTask(purpose: PurposeId, path: string, body: unknown): Promise<Job | null> {
  host.setBusy(true);
  try {
    const created = await api.post<{ job_id: string }>(path, body);
    app.set((state) => ({ stage: { ...state.stage, [purpose]: created.job_id } }));
    await refreshJob(created.job_id);
    return app.get().jobs.find((job) => job.id === created.job_id) ?? null;
  } finally {
    host.setBusy(false);
  }
}

/** 準備（セットアップ）を始める。進み具合は設定と状況に出す。 */
export async function startSetup(endpoint: string, body: unknown): Promise<void> {
  const created = await api.post<{ job_id: string }>(`/setup/${endpoint}`, body);
  await refreshJob(created.job_id);
}

export async function cancelJob(id: string): Promise<void> {
  try { await api.del(`/jobs/${encodeId(id)}`); }
  catch (error) { toast(describeError(error), "danger"); }
  await refreshJob(id);
}

export async function deleteAssets(ids: string[]): Promise<number> {
  const result = ids.length === 1
    ? await api.del<{ deleted: string[] }>(`/assets/${encodeId(ids[0])}`)
    : await api.post<{ deleted: string[] }>("/assets/delete", { asset_ids: ids });
  const gone = new Set(result.deleted || []);
  app.set((state) => ({
    assets: state.assets.filter((asset) => !gone.has(asset.id)),
    recent: state.recent.filter((asset) => !gone.has(asset.id)),
  }));
  void loadRecent();
  return gone.size;
}

/** 落とす操作は await を挟まない。待つ間に利用者の操作との繋がりが切れ、iOS の Safari はダウンロードとして扱わないことがある。 */
export function downloadAssets(ids: string[]): void {
  if (!ids.length) return;
  const url = ids.length === 1
    ? api.url(`/assets/${encodeId(ids[0])}/download`)
    : api.url(`/assets-download?${ids.map((id) => `asset_id=${encodeId(id)}`).join("&")}`);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "";
  anchor.rel = "noopener";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  toast(t(ids.length === 1 ? "library.downloadStarted" : "library.downloadZipping"));
}

export function navigate(view: View): void {
  app.set({ view });
  host.syncRoute(view === "create" ? "/" : `/${view}`);
  if (view === "library") void loadAssets();
  if (view === "activity") void loadJobs();
  if (view === "settings") { void loadSetup(); void loadCredentials(); void loadCapabilities(); }
  window.scrollTo({ top: 0 });
}

/* ── サーバーの知らせ ─────────────────────────────────────────────────── */
export function startEvents(): void {
  const socket = createEventSocket({
    transport: api,
    path: "/addon/v1/events",
    onState: (open) => app.set({ socketOpen: open }),
    onOpen: () => { void reloadAll(); },
    onMessage: (value: { type?: string; job_id?: string; state?: Job["state"]; progress?: number; result?: Job["result"] }) => {
      if (value.type === "setup") { void loadSetup(); void loadCapabilities(); }
      if ((value.type !== "job" && value.type !== "setup") || !value.job_id) return;
      const known = app.get().jobs.find((job) => job.id === value.job_id);
      const terminal = value.state !== undefined && value.state !== "queued" && value.state !== "running";
      // 進捗の知らせは中身を持っているので、そのまま当てる。終わり・知らない仕事だけ取り直す。
      if (!known || terminal || !isActive(known)) { void refreshJob(value.job_id); return; }
      const patch: Partial<Job> = {};
      if (value.state) patch.state = value.state;
      if (typeof value.progress === "number") patch.progress = value.progress;
      if (value.result && typeof value.result === "object") patch.result = value.result;
      app.set((state) => ({ jobs: state.jobs.map((job) => (job.id === value.job_id ? { ...job, ...patch } : job)) }));
    },
  });
  host.on("session.updated", () => socket.revive(true));
  host.on("connected", () => { socket.revive(true); void reloadAll(); });
  host.on("visibility.changed", (data: { visible?: boolean }) => { if (data?.visible) { socket.revive(); void reloadAll(); } });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !api.blocked()) void reloadAll(); });
  window.addEventListener("pageshow", () => { if (!api.blocked()) void reloadAll(); });
}
