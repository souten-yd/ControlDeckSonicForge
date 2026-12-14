import { useState, type ReactNode } from "react";
import {
  Button, Card, Chips, confirmDialog, describeError, ErrorNotice, errorDetail, ExpertOnly, Field, formatDateTime, formatDuration, hasMessage,
  JobCard, LazyAudio, MenuButton, Notice, Row, Select, Stack, t, TextInput, toast, useExpert, useLocale,
  type MenuItem,
} from "@forge/kit";
import { assetContentUrl, host, type Asset, type CommonOptions, type Job } from "./api";
import { AppliedReadings, SpeechCheckView, type SpeechCheck } from "./readings";
import { QUALITIES, type PurposeId } from "./constants";
import { app, cancelJob, deleteAssets, downloadAssets, isActive, jobView, navigate, setupNeededFor, startSetup, taskLabel } from "./state";

/** 素材 1 件に対する操作。ライブラリ・結果・最近作ったもの、どこでも同じ並びで出す。 */
export function assetMenu(asset: Pick<Asset, "id">, after?: () => void): MenuItem[] {
  return [
    { id: "download", label: t("fk.download"), icon: "download", onSelect: () => downloadAssets([asset.id]) },
    { id: "export", label: t("export.open"), icon: "export", onSelect: () => app.set({ exportAssetId: asset.id }) },
    { id: "details", label: t("fk.details"), icon: "info", onSelect: () => app.set({ detailAssetId: asset.id }) },
    { id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", onSelect: () => void confirmDeleteAssets([asset.id]).then((done) => { if (done) after?.(); }) },
  ];
}

export async function confirmDeleteAssets(ids: string[]): Promise<boolean> {
  const ok = await confirmDialog({
    title: t(ids.length === 1 ? "library.deleteTitle" : "library.deleteManyTitle", { n: ids.length }),
    body: t("library.deleteBody"),
  });
  if (!ok) return false;
  try {
    const count = await deleteAssets(ids);
    toast(t("library.deleted", { n: count }));
    return true;
  } catch (error) {
    toast(describeError(error), "danger");
    return false;
  }
}

export const assetTitle = (asset: Asset): string => asset.title || taskLabel(asset.task);
export function assetTags(asset: Asset): string[] {
  const tags = [taskLabel(asset.task)];
  const duration = formatDuration(asset.duration_ms);
  if (duration !== "—") tags.push(duration);
  const created = formatDateTime(asset.created_at);
  if (created) tags.push(created);
  return tags;
}

/** 準備が済んでいない機能の前に出す。出口（設定を開く）を必ず添える。 */
export function SetupGate({ capability, component: engineComponent }: { capability: string | undefined; component?: string }) {
  useLocale();
  const component = app.use((state) => setupNeededFor(state, capability, engineComponent));
  const job = app.use((state) => state.jobs.find((item) => item.task === "system.setup" && isActive(item)) ?? null);
  const [error, setError] = useState<unknown>(null);
  if (!component) return null;
  // 同意の手続きが要らない追加の部品は、ここからそのまま入れられる（重みの取得を含む）。
  // 同意が要る部品（game-audio）と、入れ方を選ぶ部品は設定へ送る。
  const direct = component === "tts-irodori" || component === "sfx-moss";
  const start = async () => {
    setError(null);
    try { await startSetup("apply", { profile: component, components: [], accepted_terms: [] }); }
    catch (reason) { setError(reason); }
  };
  return (
    <Notice tone="warn" actions={<>
      {direct && <Button size="sm" variant="primary" data-install={component} disabled={Boolean(job)} onClick={() => void start()}>{t("gate.install")}</Button>}
      <Button size="sm" variant={direct ? "ghost" : "primary"} data-open-setup onClick={() => navigate("settings")}>{t("fk.openSettings")}</Button>
    </>}>
      <b>{t("gate.title", { name: t(`component.${component}`) })}</b>
      <div className="fk-hint">{t(`component.${component}.detail`)}</div>
      {job && <div style={{ marginTop: 8 }}><JobCard job={jobView(job)} onCancel={(id) => void cancelJob(id)} /></div>}
      <ErrorNotice error={error} />
    </Notice>
  );
}
export const useGated = (capability: string | undefined, engineComponent?: string): boolean => app.use((state) => setupNeededFor(state, capability, engineComponent) !== null);

/** 区切りごとの時刻は、返ってきたときだけ添える。無い経路で嘘の時刻は出さない。 */
export function transcriptText(result: Job["result"], timestamps: boolean): string {
  const segments = Array.isArray(result?.segments) ? result.segments : [];
  if (!segments.length || !timestamps) return String(result?.text || "");
  return segments.map((segment) => {
    const start = Number(segment.start ?? (segment.start_ms ?? 0) / 1000);
    const end = Number(segment.end ?? (segment.end_ms ?? 0) / 1000);
    return `[${start.toFixed(1)}-${end.toFixed(1)}] ${String(segment.text || "").trim()}`;
  }).join("\n");
}

async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    toast(t("result.copied"));
  } catch {
    // 埋め込みの枠ではクリップボードに書けないことがある。選べる状態にして任せる。
    toast(t("result.copyBlocked"), "danger");
  }
}

function FailureDetail({ job }: { job: Job }) {
  useLocale();
  const detail = errorDetail({ code: job.error_code, message: job.error_message });
  if (!useExpert() || !detail) return null;
  return <details className="fk-hint"><summary>{t("result.rawError")}</summary><pre className="fk-pre">{detail}</pre></details>;
}

/** 作る画面の右側（携帯では下）。いま頼んだ仕事の進み具合と、できあがったもの。 */
export function Stage({ purpose, timestamps = true, children }: { purpose: PurposeId; timestamps?: boolean; children?: ReactNode }) {
  useLocale();
  const job = app.use((state) => state.jobs.find((item) => item.id === state.stage[purpose]) ?? null);
  const recent = app.use((state) => state.recent);
  return (
    <Stack data-stage={purpose}>
      {job && (isActive(job) || job.state === "failed" || job.state === "canceled") && (
        <Card>
          <JobCard job={jobView(job)} onCancel={(id) => void cancelJob(id)}
            actions={job.state === "failed" && (job.error_message || "").startsWith("terms_required")
              ? <Button size="sm" onClick={() => navigate("settings")}>{t("fk.openSettings")}</Button> : undefined} />
          {job.state === "failed" && <FailureDetail job={job} />}
        </Card>
      )}
      {job && job.state === "succeeded" && <ResultCard job={job} timestamps={timestamps} />}
      {children}
      <Stack gap={2}>
        <h3 className="fk-h3" style={{ padding: "0 4px" }}>{t("recent.title")}</h3>
        {recent.length === 0
          ? <p className="fk-hint" style={{ padding: "0 4px" }}>{t("recent.empty")}</p>
          : (
            <Card pad="none">
              <div className="fk-list">
                {recent.slice(0, 5).map((asset) => (
                  <div className="fk-list-item" key={asset.id} data-recent={asset.id}>
                    <div className="fk-list-body">
                      <div className="fk-list-title sf-clamp">{assetTitle(asset)}</div>
                      <div className="fk-tags">{assetTags(asset).map((tag) => <span key={tag}>{tag}</span>)}</div>
                      <RecentPlayer asset={asset} />
                    </div>
                    <div className="fk-list-side"><MenuButton label={t("fk.more")} items={assetMenu(asset)} /></div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        {recent.length > 0 && <Row justify="end"><Button size="sm" variant="ghost" onClick={() => navigate("library")}>{t("recent.all")}</Button></Row>}
      </Stack>
    </Stack>
  );
}

function RecentPlayer({ asset }: { asset: Asset }) {
  if (!asset.mime_type?.startsWith("audio/")) return null;
  return <div style={{ marginTop: 6 }}><LazyAudio src={assetContentUrl(asset.id)} /></div>;
}

function ResultCard({ job, timestamps }: { job: Job; timestamps: boolean }) {
  const assetId = typeof job.result?.asset_id === "string" ? job.result.asset_id : "";
  const text = typeof job.result?.text === "string" ? transcriptText(job.result, timestamps) : "";
  const [gone, setGone] = useState(false);
  if (gone) return null;
  return (
    <Card data-result={job.id}>
      <Stack>
        <Row justify="between">
          <h3 className="fk-h3">{t("result.done", { kind: taskLabel(job.task) })}</h3>
          {assetId && <MenuButton label={t("fk.more")} items={assetMenu({ id: assetId }, () => setGone(true)).filter((item) => item.id !== "download" && item.id !== "export")} />}
        </Row>
        {job.summary && <p className="fk-hint sf-clamp">{job.summary}</p>}
        {assetId && <audio className="fk-audio" controls preload="metadata" src={assetContentUrl(assetId)} />}
        <SpeechCheckView check={job.result?.speech_check as SpeechCheck | undefined} />
        <AppliedReadings applied={job.result?.readings_applied} />
        {text && <div className="fk-pre fk-prose" data-transcript>{text}</div>}
        {job.result?.language && text ? <p className="fk-hint">{t("result.language", { language: String(job.result.language) })}</p> : null}
        <Row wrap>
          {assetId && <Button variant="primary" icon="download" onClick={() => downloadAssets([assetId])}>{t("fk.download")}</Button>}
          {assetId && <Button icon="export" onClick={() => app.set({ exportAssetId: assetId })}>{t("export.open")}</Button>}
          {text && <Button icon="file" onClick={() => void copyText(text)}>{t("result.copy")}</Button>}
        </Row>
      </Stack>
    </Card>
  );
}

/** どの「作る」にも共通の細かい設定。エキスパートのときだけ出す。 */
export function CommonAdvanced({ value, onChange, task, audioOutput = true, showModel = true, fixedCpu = false }:
  { value: CommonOptions; onChange: (value: CommonOptions) => void; task: string; audioOutput?: boolean; showModel?: boolean; fixedCpu?: boolean }) {
  useLocale();
  const models = app.use((state) => state.models?.tasks.find((item) => item.task === task)?.models ?? null);
  const set = (patch: Partial<CommonOptions>) => onChange({ ...value, ...patch });
  const pickTarget = async () => {
    try {
      const grant = await host.pickExportTarget(`sonicforge.${value.format || "wav"}`);
      if (grant) set({ projectGrant: grant });
    } catch (error) { toast(describeError(error), "danger"); }
  };
  return (
    <ExpertOnly mark={false}>
      <Field label={t("adv.quality")}>
        <Chips label={t("adv.quality")} value={value.quality} onChange={(quality) => set({ quality })}
          choices={QUALITIES.map((id) => ({ value: id as string, label: t(`quality.${id}`) }))} />
      </Field>
      {audioOutput && (
        <div className="fk-cols">
          <Field label={t("adv.format")}>
            <Select value={value.format} onChange={(format) => set({ format })} options={["wav", "flac", "mp3", "ogg"].map((id) => ({ value: id, label: t(`format.${id}`) }))} />
          </Field>
          <Field label={t("adv.sampleRate")}>
            <Select value={value.sampleRate} onChange={(sampleRate) => set({ sampleRate })}
              options={[{ value: "", label: t("fk.auto") }, ...["48000", "44100", "24000", "16000"].map((id) => ({ value: id, label: t(`rate.${id}`) }))]} />
          </Field>
          <Field label={t("adv.channels")}>
            <Select value={value.channels} onChange={(channels) => set({ channels })}
              options={[{ value: "", label: t("fk.auto") }, { value: "1", label: t("adv.mono") }, { value: "2", label: t("adv.stereo") }]} />
          </Field>
          <Field label={t("adv.seed")} hint={t("adv.seedHint")}>
            <TextInput inputMode="numeric" value={value.seed} placeholder={t("adv.unset")} onChange={(event) => set({ seed: event.target.value.replace(/[^0-9]/g, "") })} />
          </Field>
        </div>
      )}
      <div className="fk-cols">
        {showModel && models && models.length > 1 && (
          <Field label={t("adv.model")} hint={t("adv.modelHint")}>
            <Select value={value.model} onChange={(model) => set({ model })}
              options={[{ value: "", label: t("fk.auto") }, ...models.map((item) => ({ value: item.id, label: hasMessage(`model.${item.id}`) ? t(`model.${item.id}`) : item.id }))]} />
          </Field>
        )}
        <Field label={t("adv.device")}>
          {fixedCpu ? <p className="fk-hint">CPU</p> : <Select value={value.device} onChange={(device) => set({ device })}
            options={[{ value: "auto", label: t("fk.auto") }, { value: "cpu", label: "CPU" }, { value: "cuda", label: "GPU" }]} />}
        </Field>
      </div>
      {audioOutput && (
        <Field label={t("adv.projectOutput")} hint={host.isConnected() ? t("adv.projectOutputHint") : t("fk.error.bridge_unavailable")}>
          <Row wrap>
            <Button icon="folder" disabled={!host.isConnected()} onClick={() => void pickTarget()}>
              {value.projectGrant ? t("adv.projectOutputSelected") : t("adv.projectOutputPick")}
            </Button>
            {value.projectGrant && <Button variant="ghost" size="sm" onClick={() => set({ projectGrant: "" })}>{t("adv.projectOutputClear")}</Button>}
          </Row>
        </Field>
      )}
    </ExpertOnly>
  );
}
