import { useEffect, useState } from "react";
import { Badge, Button, Card, Chips, createStore, ErrorNotice, Field, LazyAudio, Notice, Row, Select, Stack, t, TextArea, TextInput, useLocale } from "@forge/kit";
import { api, assetContentUrl, commonParts, defaultCommon, encodeId, isSpeakableVoice, prefs } from "./api";
import { IRODORI_COMPONENT, SUPERTONIC_COMPONENT } from "./constants";
import { SetupGate, useGated } from "./shared";
import { app, isActive, submitTask } from "./state";

/* セリフ一括（ローカライズ）。1 行ずつ設定を繰り返さずに、日本語と英語を言語別に作る。日本語だけ保存した声を使う。 */
interface Line { line_id: string; character: string | null; ja_text: string | null; en_text: string | null; voice_id?: string | null; status?: string; qa?: { state?: string; locales?: Record<string, { state?: string }> }; outputs?: Record<string, string> }
interface Batch { id: string; name: string; state: string; lines: Line[] }

const batch = createStore<{ name: string; filename: string; rows: string; language: "ja" | "en"; voices: Record<string, string>; batchId: string; current: Batch | null; error: unknown }>({
  name: "Dialogue", filename: "{line_id}_{locale}.wav", rows: "", language: "ja", voices: {}, batchId: "", current: null, error: null,
});

/* 「ID | キャラ | 日本語 | English」を基本に、CSV とタブ区切りも受ける。区切りを 1 つに強制すると、表計算から貼っただけで全部 1 列になる。 */
export function parseRows(value: string): Line[] {
  const seen = new Set<string>();
  return value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const parts = (line.includes("|") ? line.split("|") : line.split(/\t|,/)).map((part) => part.trim());
    return { line_id: parts[0] || "", character: parts[1] || null, ja_text: parts[2] || null, en_text: parts[3] || null };
  }).filter((row) => {
    if (!row.line_id || seen.has(row.line_id)) return false;
    if (!row.ja_text && !row.en_text) return false;
    seen.add(row.line_id);
    return true;
  });
}

async function openBatch(id: string): Promise<void> {
  if (!id) return;
  try {
    batch.set({ current: await api.get<Batch>(`/localization/batches/${encodeId(id)}`), batchId: id, error: null });
    prefs.set({ localization_batch: id });
  } catch (error) { batch.set({ current: null, error }); }
}

async function renderBatch(id: string, mode: string): Promise<void> {
  batch.set({ error: null });
  try {
    await submitTask("batch", "/tasks", {
      ...commonParts(defaultCommon()), task: "speech.localization.batch", profile: "localization-default",
      input: { batch_id: id, locales: [batch.get().language], mode, line_ids: [] }, content_language: "auto",
    });
  } catch (error) { batch.set({ error }); }
}

async function createBatch(): Promise<void> {
  const value = batch.get();
  const voices = new Set(app.get().voices.filter(isSpeakableVoice).map((voice) => voice.id));
  const lines = parseRows(value.rows).map((row) => {
    const voice = row.character ? value.voices[row.character] : "";
    return { ...row, voice_id: value.language === "ja" && voice && voices.has(voice) ? voice : null };
  });
  batch.set({ error: null });
  try {
    const created = await api.post<{ id: string }>("/localization/batches", { name: value.name || "Dialogue", profile: { filename: value.filename || "{line_id}_{locale}.wav" }, lines });
    await openBatch(created.id);
    await renderBatch(created.id, "pending");
  } catch (error) { batch.set({ error }); }
}

const STATUS_KEY: Record<string, string> = {
  pending: "batch.status.pending", queued: "batch.status.queued", running: "batch.status.rendering", rendering: "batch.status.rendering",
  succeeded: "batch.status.done", done: "batch.status.done", complete: "batch.status.done", completed: "batch.status.done",
  failed: "batch.status.failed", draft: "batch.status.draft", partial: "batch.status.partial", not_checked: "batch.status.notChecked", passed: "batch.status.checked",
};
const statusLabel = (value: string | undefined): string => t(STATUS_KEY[value || "pending"] || "batch.status.pending");

function LocaleCell({ line, locale }: { line: Line; locale: "ja" | "en" }) {
  const text = locale === "ja" ? line.ja_text : line.en_text;
  const state = line.qa?.locales?.[locale]?.state;
  const assetId = line.outputs?.[locale];
  return (
    <td data-label={locale === "ja" ? "日本語" : "English"}>
      <Stack gap={1}>
        <span>{text || "—"}</span>
        {state && <span className="fk-hint">{statusLabel(state)}</span>}
        {assetId && <LazyAudio src={assetContentUrl(assetId)} />}
      </Stack>
    </td>
  );
}

export function BatchPanel() {
  useLocale();
  const value = batch.use((state) => state);
  const voices = app.use((state) => state.voices);
  const job = app.use((state) => state.jobs.find((item) => item.id === state.stage.batch) ?? null);
  const component = value.language === "en" ? SUPERTONIC_COMPONENT : IRODORI_COMPONENT;
  const gated = useGated("speech.localization.batch", component);
  const oldEnglishVoice = value.language === "en" && Boolean(value.current?.lines.some((line) => line.en_text && line.voice_id));
  const [reopenId, setReopenId] = useState("");
  const rows = parseRows(value.rows);
  const characters = [...new Set(rows.map((row) => row.character).filter((item): item is string => Boolean(item)))];
  const running = job !== null && isActive(job);
  // 前回のバッチ ID はサーバー側の好みに覚えてある（localStorage は埋め込みの枠で効かない）。
  useEffect(() => { void prefs.ready.then(() => { const saved = prefs.get().localization_batch; if (saved && !batch.get().current) { setReopenId(saved); void openBatch(saved); } }); }, []);
  // 生成が終わるたびに表を引き直す。
  useEffect(() => { if (job && !isActive(job) && batch.get().batchId) void openBatch(batch.get().batchId); }, [job?.state]);
  return (
    <Stack gap={5}>
      <SetupGate capability="speech.localization.batch" component={component} />
      <div className="fk-split">
        <Card>
          <Stack>
            <h3 className="fk-h3">{t("batch.title")}</h3>
            <p className="fk-hint">{t("batch.hint")}</p>
            <div className="fk-cols">
              <Field label={t("batch.name")} htmlFor="batch-name"><TextInput id="batch-name" maxLength={160} value={value.name} onChange={(event) => batch.set({ name: event.target.value })} /></Field>
              <Field label={t("batch.filename")} htmlFor="batch-filename"><TextInput id="batch-filename" maxLength={240} value={value.filename} onChange={(event) => batch.set({ filename: event.target.value })} /></Field>
            </div>
            <Field label={t("batch.rows")} htmlFor="batch-rows" hint={t("batch.parsed", { n: rows.length })}>
              <TextArea id="batch-rows" rows={8} value={value.rows} placeholder={t("batch.rowsPlaceholder")} onChange={(event) => batch.set({ rows: event.target.value })} />
            </Field>
            <Field label={t("batch.locales")} hint={t("batch.speechLanguages")}>
              <Chips label={t("batch.locales")} value={value.language} onChange={(language) => batch.set({ language })}
                choices={[{ value: "ja", label: t("language.ja") }, { value: "en", label: t("language.en") }]} />
            </Field>
            {/* 行に出てきたキャラクターにだけ声を割り当てる。何百行あっても設定を繰り返さずに済むのが、この画面の存在意義。 */}
            {value.language === "ja" && characters.length > 0 && (
              <Field label={t("batch.voices")} hint={t("batch.voicesHint")}>
                <Stack gap={2}>
                  {characters.map((character) => (
                    <Row key={character}>
                      <span style={{ flex: "0 0 30%", minWidth: 0, fontSize: 13 }}>{character}</span>
                      <Select value={value.voices[character] || ""} onChange={(voiceId) => batch.set({ voices: { ...value.voices, [character]: voiceId } })}
                        options={[{ value: "", label: t("speak.voiceAuto") }, ...voices.filter(isSpeakableVoice).map((item) => ({ value: item.id, label: item.name }))]} />
                    </Row>
                  ))}
                </Stack>
              </Field>
            )}
            <ErrorNotice error={value.error} />
            <Button variant="primary" block disabled={!rows.some((row) => value.language === "en" ? row.en_text : row.ja_text) || gated || running} data-submit onClick={() => void createBatch()}>{t("batch.create")}</Button>
          </Stack>
        </Card>
        <Card>
          <Stack>
            <h3 className="fk-h3">{t("batch.reopen")}</h3>
            <p className="fk-hint">{t("batch.reopenHint")}</p>
            <Row>
              <TextInput value={reopenId} maxLength={200} placeholder="loc:…" aria-label={t("batch.id")} onChange={(event) => setReopenId(event.target.value.trim())} />
              <Button disabled={!reopenId} onClick={() => void openBatch(reopenId)}>{t("batch.open")}</Button>
            </Row>
          </Stack>
        </Card>
      </div>
      {value.current && (
        <Card>
          <Stack>
            <Row justify="between" wrap>
              <h3 className="fk-h3">{value.current.name} <Badge tone={value.current.state === "complete" ? "ok" : value.current.state === "partial" ? "warn" : undefined}>{statusLabel(value.current.state)}</Badge></h3>
              <span className="fk-hint fk-mono">{value.current.id}</span>
            </Row>
            {oldEnglishVoice && <Notice tone="warn">{t("batch.legacyEnglishVoice")}</Notice>}
            <Row wrap>
              {(["pending", "failed", "changed", "all"] as const).map((mode) => (
                <Button key={mode} size="sm" variant={mode === "pending" ? "primary" : "default"} disabled={running || gated || oldEnglishVoice} onClick={() => void renderBatch(value.current!.id, mode)}>{t(`batch.render.${mode}`)}</Button>
              ))}
              {running && <span className="fk-hint" role="status">{t("batch.rendering")}</span>}
            </Row>
            {value.current.lines.length === 0 ? <p className="fk-hint">{t("batch.noLines")}</p> : (
              <div className="fk-table-wrap">
                <table className="fk-table">
                  <thead><tr><th>{t("batch.lineId")}</th><th>{t("batch.character")}</th><th>{t("batch.status")}</th><th>日本語</th><th>English</th></tr></thead>
                  <tbody>
                    {value.current.lines.map((line) => (
                      <tr key={line.line_id}>
                        <td data-label={t("batch.lineId")} className="fk-mono">{line.line_id}</td>
                        <td data-label={t("batch.character")}>{line.character || "—"}</td>
                        <td data-label={t("batch.status")}>{statusLabel(line.status)}</td>
                        <LocaleCell line={line} locale="ja" />
                        <LocaleCell line={line} locale="en" />
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Stack>
        </Card>
      )}
    </Stack>
  );
}
