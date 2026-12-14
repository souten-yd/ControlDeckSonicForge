import { useState } from "react";
import { Button, Card, Chips, createStore, describeError, ErrorNotice, Field, formatDuration, Notice, Row, Select, Stack, t, TextArea, TextInput, toast, useLocale } from "@forge/kit";
import { api, host, isSpeakableVoice } from "./api";
import { AudioInput, emptySlot, type AudioSlot } from "./AudioInput";
import { IRODORI_ENGINE, SUPERTONIC_ENGINE, LANGUAGES, PIPELINE_PRESETS, QUALITIES, STAGE_INPUT_TYPE } from "./constants";
import { assetTitle, Stage } from "./shared";
import { app, submitTask } from "./state";

/* つなげて実行（パイプライン）。文字起こし・ControlDeck の AI・読み上げを順につないで一度に実行する。 */
interface StageConfig { id: string; kind: string; language: string; quality: string; voice_id: string; instruction: string }
interface PipelineState { preset: string; inputKind: string; text: string; audio: AudioSlot; assetId: string; stages: StageConfig[]; startAt: string; stopAfter: string; delivery: string; filename: string; projectGrant: string }

const stagesOf = (presetId: string): StageConfig[] =>
  (PIPELINE_PRESETS.find((item) => item.id === presetId) ?? PIPELINE_PRESETS[0]).stages.map((stage) => ({ language: stage.kind === "speech.tts" ? "ja" : "auto", quality: "balanced", voice_id: "", instruction: "", ...stage }));
const initial = (presetId: string): PipelineState => {
  const preset = PIPELINE_PRESETS.find((item) => item.id === presetId) ?? PIPELINE_PRESETS[0];
  return { preset: preset.id, inputKind: preset.input, text: "", audio: emptySlot(), assetId: "", stages: stagesOf(preset.id), startAt: "", stopAfter: "", delivery: preset.delivery, filename: "", projectGrant: "" };
};
const pipeline = createStore<PipelineState>(initial("dub"));

/* 文章を渡したのに先頭が文字起こしだと、型が合わずに実行できない。要らない段は黙って飛ばす。 */
function autoStartIndex(value: PipelineState): number {
  const wanted = value.inputKind === "text" ? "text" : "audio";
  const index = value.stages.findIndex((stage) => STAGE_INPUT_TYPE[stage.kind] === wanted);
  return index < 0 ? 0 : index;
}

function requestBody(value: PipelineState): Record<string, unknown> {
  const input: Record<string, unknown> = { kind: value.inputKind };
  if (value.inputKind === "text") input.text = value.text.trim();
  if (value.inputKind === "audio_upload") input.upload_id = value.audio.uploadId;
  if (value.inputKind === "audio_asset") input.asset_id = value.assetId || app.get().recent[0]?.id || "";
  const delivery: Record<string, unknown> = { mode: value.delivery, profile: "default" };
  if (value.filename.trim()) delivery.filename = value.filename.trim();
  if (value.delivery === "project") delivery.project_output_grant = value.projectGrant || null;
  const english = value.stages.some((stage) => stage.kind === "speech.tts" && stage.language === "en");
  const body: Record<string, unknown> = {
    pipeline: value.preset, input, delivery,
    stages: value.stages.map((stage) => {
      const item: Record<string, unknown> = { id: stage.id, kind: stage.kind, language: stage.language, quality: stage.quality, routing: { engine: null, model: null, device: "auto" }, parameters: {} };
      if (stage.kind === "speech.tts") {
        item.language = stage.language;
        item.routing = { engine: stage.language === "en" ? SUPERTONIC_ENGINE : IRODORI_ENGINE, model: null, device: stage.language === "en" ? "cpu" : "auto" };
        if (app.get().voices.some((voice) => voice.id === stage.voice_id && isSpeakableVoice(voice))) item.voice_id = stage.voice_id;
      }
      // runtime は system_prompt を読む。instruction のままだと指示が捨てられる。
      if (stage.kind === "host.ai.text") {
        const instruction = stage.instruction.trim() || (value.preset === "dub" ? t(english ? "pipeline.englishInstruction" : "pipeline.instructionPlaceholder") : "");
        if (instruction) item.parameters = { system_prompt: instruction };
      }
      return item;
    }),
  };
  const start = value.startAt || value.stages[autoStartIndex(value)]?.id;
  if (start && start !== value.stages[0]?.id) body.start_at = start;
  if (value.stopAfter) body.stop_after = value.stopAfter;
  return body;
}

export function PipelinePanel() {
  useLocale();
  const value = pipeline.use((state) => state);
  const voices = app.use((state) => state.voices);
  const recent = app.use((state) => state.recent);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState("");
  const ids = value.stages.map((stage) => stage.id);
  const startIndex = value.startAt ? Math.max(0, ids.indexOf(value.startAt)) : autoStartIndex(value);
  const stopIndex = value.stopAfter ? ids.indexOf(value.stopAfter) : value.stages.length - 1;
  const english = value.stages.some((stage) => stage.kind === "speech.tts" && stage.language === "en");
  const blocked = value.stages.some((stage, index) => stage.kind === "speech.tts" && stage.language === "en" && stage.voice_id && index >= startIndex && index <= stopIndex);
  const needsAi = value.stages.some((stage, index) => stage.kind === "host.ai.text" && index >= startIndex && index <= stopIndex);
  const setStage = (index: number, patch: Partial<StageConfig>) => pipeline.set({ stages: value.stages.map((stage, at) => (at === index ? { ...stage, ...patch } : stage)) });
  const stageOptions = [{ value: "", label: t("fk.auto") }, ...value.stages.map((stage) => ({ value: stage.id, label: t(`stage.${stage.kind}`) }))];

  const validate = async () => {
    setError(null); setNote("");
    if (blocked) { setError(t("speak.englishVoiceConflict")); return; }
    try {
      const result = await api.post<{ output_type?: string }>("/pipelines/compile", requestBody(value));
      setNote(`${t("pipeline.valid")} · ${t(result.output_type === "text" ? "pipeline.outputText" : "pipeline.outputAudio")}`);
    } catch (reason) { setError(reason); }
  };
  const run = async () => {
    setError(null); setNote("");
    if (blocked) { setError(t("speak.englishVoiceConflict")); return; }
    if (value.inputKind === "text" && !value.text.trim()) { setError(t("speak.needText")); return; }
    if (value.inputKind === "audio_upload" && !value.audio.uploadId) { setError(t("transcribe.needAudio")); return; }
    try { await submitTask("pipeline", "/pipelines", requestBody(value)); }
    catch (reason) { setError(reason); }
  };
  const pickProject = async () => {
    try {
      const grant = await host.pickExportTarget(value.filename.trim() || "sonicforge.wav");
      if (grant) pipeline.set({ projectGrant: grant });
    } catch (reason) { toast(describeError(reason), "danger"); }
  };

  return (
    <div className="fk-split">
      <Card>
        <Stack>
          <h3 className="fk-h3">{t("pipeline.title")}</h3>
          <p className="fk-hint">{t("pipeline.hint")}</p>
          <Field label={t("pipeline.preset")}>
            <Chips label={t("pipeline.preset")} value={value.preset} onChange={(id) => pipeline.set({ ...initial(id), text: value.text, audio: value.audio, assetId: value.assetId })}
              choices={PIPELINE_PRESETS.map((item) => ({ value: item.id as string, label: t(`pipeline.preset.${item.id}`) }))} />
          </Field>
          <div className="fk-flow" aria-label={t("pipeline.stages")}>
            {value.stages.map((stage, index) => (
              <span key={stage.id} style={{ display: "contents" }}>
                {index > 0 && <span>→</span>}
                <b data-active={String(index >= startIndex && index <= stopIndex)}>{t(`stage.${stage.kind}`)}</b>
              </span>
            ))}
          </div>
          {needsAi && !host.isConnected() && <Notice tone="warn">{t("pipeline.needsHost")}</Notice>}
          <Field label={t("pipeline.input")}>
            <Chips label={t("pipeline.input")} value={value.inputKind} onChange={(inputKind) => pipeline.set({ inputKind })}
              choices={[{ value: "text", label: t("pipeline.inputText") }, { value: "audio_upload", label: t("pipeline.inputFile") }, { value: "audio_asset", label: t("pipeline.inputAsset") }]} />
          </Field>
          {value.inputKind === "text" && <TextArea rows={4} maxLength={20000} value={value.text} aria-label={t("pipeline.inputText")} placeholder={t("pipeline.textPlaceholder")} onChange={(event) => pipeline.set({ text: event.target.value })} />}
          {value.inputKind === "audio_upload" && <AudioInput value={value.audio} onChange={(audio) => pipeline.set({ audio })} />}
          {value.inputKind === "audio_asset" && (
            recent.length === 0 ? <p className="fk-hint">{t("recent.empty")}</p> : (
              <Select value={value.assetId || recent[0].id} aria-label={t("pipeline.inputAsset")} onChange={(assetId) => pipeline.set({ assetId })}
                options={recent.map((asset) => ({ value: asset.id, label: `${assetTitle(asset)} · ${formatDuration(asset.duration_ms)}` }))} />
            )
          )}
          {value.stages.map((stage, index) => (
            <Card key={stage.id} tone="sunk" style={index < startIndex || index > stopIndex ? { opacity: 0.5 } : undefined}>
              <Stack gap={2}>
                <b style={{ fontSize: 13 }}>{index + 1}. {t(`stage.${stage.kind}`)}</b>
                <div className="fk-cols">
                  <Field label={t("pipeline.language")}>
                    <Select aria-label={t(stage.kind === "speech.tts" ? "speak.language" : "pipeline.language")} value={stage.language}
                      onChange={(language) => setStage(index, { language })} options={LANGUAGES.filter((id) => stage.kind !== "speech.tts" || id !== "auto").map((id) => ({ value: id as string, label: id === "auto" ? t("fk.auto") : t(`language.${id}`) }))} />
                  </Field>
                  <Field label={t("adv.quality")}>
                    <Select value={stage.quality} onChange={(quality) => setStage(index, { quality })} options={QUALITIES.map((id) => ({ value: id as string, label: t(`quality.${id}`) }))} />
                  </Field>
                </div>
                {stage.kind === "speech.tts" && (
                  <Field label={t("speak.voice")} hint={stage.language === "en" ? t("speak.englishBuiltin") : undefined}>
                    <Select value={stage.voice_id} onChange={(voice_id) => setStage(index, { voice_id })} options={[{ value: "", label: t(stage.language === "en" ? "speak.englishBuiltin" : "speak.voiceAuto") }, ...voices.filter(isSpeakableVoice).map((item) => ({ value: item.id, label: item.name }))]} />
                  </Field>
                )}
                {stage.kind === "host.ai.text" && (
                  <Field label={t("pipeline.instruction")}>
                    <TextArea rows={2} maxLength={2000} value={stage.instruction} placeholder={t(english ? "pipeline.englishInstruction" : "pipeline.instructionPlaceholder")} onChange={(event) => setStage(index, { instruction: event.target.value })} />
                  </Field>
                )}
              </Stack>
            </Card>
          ))}
          <div className="fk-cols">
            <Field label={t("pipeline.startAt")}><Select value={value.startAt} onChange={(startAt) => pipeline.set({ startAt })} options={stageOptions} /></Field>
            <Field label={t("pipeline.stopAfter")}><Select value={value.stopAfter} onChange={(stopAfter) => pipeline.set({ stopAfter })} options={stageOptions} /></Field>
            <Field label={t("pipeline.delivery")}>
              <Select value={value.delivery} onChange={(delivery) => pipeline.set({ delivery })}
                options={[{ value: "text", label: t("pipeline.deliveryText") }, { value: "asset", label: t("pipeline.deliveryAsset") }, { value: "project", label: t("pipeline.deliveryProject") }]} />
            </Field>
            <Field label={t("export.filename")}><TextInput maxLength={240} value={value.filename} placeholder="dialogue.wav" onChange={(event) => pipeline.set({ filename: event.target.value })} /></Field>
          </div>
          {value.delivery === "project" && (
            <Row wrap>
              <Button icon="folder" disabled={!host.isConnected()} onClick={() => void pickProject()}>{value.projectGrant ? t("adv.projectOutputSelected") : t("adv.projectOutputPick")}</Button>
              {!host.isConnected() && <span className="fk-hint">{t("fk.error.bridge_unavailable")}</span>}
            </Row>
          )}
          {note && <Notice tone="ok">{note}</Notice>}
          {blocked && <Notice tone="warn">{t("speak.englishVoiceConflict")}</Notice>}
          <ErrorNotice error={error} />
          <Row>
            <Button onClick={() => void validate()}>{t("pipeline.validate")}</Button>
            <Button variant="primary" data-submit disabled={blocked} style={{ flex: "1 1 auto" }} onClick={() => void run()}>{t("pipeline.run")}</Button>
          </Row>
        </Stack>
      </Card>
      <Stage purpose="pipeline" />
    </div>
  );
}
