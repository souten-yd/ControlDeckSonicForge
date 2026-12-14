import { useEffect, useRef, useState } from "react";
import {
  Badge, Button, Card, Checkbox, Chips, confirmDialog, createStore, EmptyState, ErrorNotice, ExpertHint, ExpertOnly,
  Field, formatBytes, List, ListItem, MenuButton, Notice, Row, Section, Select, Sheet, Stack, t, TextArea, TextInput, toast,
  ToggleChips, useExpert, useLocale,
} from "@forge/kit";
import { api, encodeId, type Job, type TtsPreferences, type TtsSample, type Voice } from "./api";
import { AudioInput, emptySlot, type AudioSlot } from "./AudioInput";
import { uploadAudio } from "./audio";
import { BUILT_IN_SPEAKERS, GPT_SOVITS_ENGINE, IRODORI_COMPONENT, IRODORI_ENGINE, QWEN_ENGINE } from "./constants";
import { speakForm } from "./forms";
import { SetupGate } from "./shared";
import { app, loadTts, loadVoices } from "./state";

/* 「声」は 1 つの概念にまとめる。
   以前は ①ボイス ②GPT-SoVITS モデル（ZIP）③GPT-SoVITS 参照サンプル の 3 つが
   スタジオと設定に分かれていた。利用者から見れば全部「話すときに選ぶ声」なので、
   作り方の違い（組み込み・言葉で作る・複製・配布サンプル）として 1 か所に並べる。 */
type VoiceMethod = "built-in" | "design" | "clone" | "sample";
const sheet = createStore<{ open: boolean; onCreated: ((voice: Voice) => void) | null }>({ open: false, onCreated: null });
export function openVoiceSheet(onCreated?: (voice: Voice) => void): void { sheet.set({ open: true, onCreated: onCreated ?? null }); }

async function waitForTranscript(jobId: string): Promise<string> {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    const job = await api.get<Job>(`/jobs/${encodeId(jobId)}`);
    if (job.state !== "queued" && job.state !== "running") return job.state === "succeeded" ? String(job.result?.text || "").trim() : "";
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  return "";
}

export function VoiceSheet() {
  useLocale();
  const open = sheet.use((state) => state.open);
  const expert = useExpert();
  const samples = app.use((state) => state.ttsSamples);
  const gptInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === "speech.tts.synthesize")?.engines?.find((item) => item.id === GPT_SOVITS_ENGINE)?.installed ?? false);
  const irodoriInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === "speech.tts.synthesize")?.engines?.find((item) => item.id === IRODORI_ENGINE)?.installed ?? false);
  const [method, setMethod] = useState<VoiceMethod>("built-in");
  const [name, setName] = useState("");
  const [languages, setLanguages] = useState<string[]>(["ja", "en"]);
  const [speaker, setSpeaker] = useState(BUILT_IN_SPEAKERS[0].id);
  const [instruction, setInstruction] = useState("");
  const [seed, setSeed] = useState("");
  const [reference, setReference] = useState<AudioSlot>(emptySlot());
  const [transcript, setTranscript] = useState("");
  const [transcribing, setTranscribing] = useState("");
  const [rights, setRights] = useState(false);
  const [engine, setEngine] = useState(QWEN_ENGINE);
  const [sampleId, setSampleId] = useState("");
  const [sampleFile, setSampleFile] = useState<File | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const sample = samples.find((item) => item.id === sampleId) ?? null;

  useEffect(() => {
    if (!open) return;
    setMethod("built-in"); setName(""); setLanguages(["ja", "en"]); setInstruction(""); setSeed(""); setReference(emptySlot());
    setTranscript(""); setTranscribing(""); setRights(false); setEngine(QWEN_ENGINE); setSampleId(""); setSampleFile(null); setError(null);
  }, [open]);
  const close = () => sheet.set({ open: false, onCreated: null });

  /* 複製は参照音声の書き起こしを要求する。利用者に打ち直させる理由はないので、取り込んだ音をそのまま文字起こしに回す。 */
  const autoTranscribe = async (slot: AudioSlot) => {
    setTranscribing(t("voice.autoTranscribing"));
    try {
      const created = await api.post<{ job_id: string }>("/tasks", {
        task: "speech.asr.transcribe", input: { upload_id: slot.uploadId }, profile: "voice-reference", quality: "fast", content_language: "auto",
        output: { format: "wav", sample_rate: null, channels: null }, routing: { engine: null, model: null, device: "auto" }, seed: null, project_output_grant: null,
      });
      const text = await waitForTranscript(created.job_id);
      if (text) { setTranscript(text); setTranscribing(t("voice.autoTranscribed")); }
      else setTranscribing(t("voice.autoTranscribeFailed"));
    } catch { setTranscribing(t("voice.autoTranscribeFailed")); }
  };

  const pickSample = (id: string) => {
    setSampleId(id);
    const picked = samples.find((item) => item.id === id);
    if (picked) { setName(picked.name); setLanguages([picked.language]); setTranscript(picked.reference_text); }
  };

  const createFromSample = async (picked: TtsSample): Promise<Voice | { id: string }> => {
    if (picked.installed_voice_id) return { id: picked.installed_voice_id };
    if (picked.install_mode === "managed_download") {
      const before = app.get().tts;
      const voice = await api.post<Voice>(`/tts/samples/${encodeId(picked.id)}/install`, { accepted_terms: true });
      // 取り込みは既定のエンジンと声まで書き換える。「おまかせ」がこの声に変わると分かりにくいので、既定は元へ戻す
      // （この声を選べば、声のエンジンで話す）。
      if (before) app.set({ tts: await api.put<TtsPreferences>("/tts/preferences", { engine_id: before.engine_id, gpt_sovits_model_id: before.gpt_sovits_model_id, gpt_sovits_voice_id: before.gpt_sovits_voice_id }) });
      return voice;
    }
    if (!sampleFile) throw new Error(t("voice.needSampleFile"));
    const uploaded = await uploadAudio(sampleFile, sampleFile.name);
    return api.post<Voice>("/voices", {
      name: name.trim() || picked.name, source_type: "clone", languages: [picked.language], engine_id: GPT_SOVITS_ENGINE,
      recipe: { reference_upload: uploaded.upload_id, reference_text: transcript.trim() || picked.reference_text, catalog_id: picked.id, source_url: picked.source_url, terms_url: picked.terms_url, credit: picked.credit },
      rights_confirmed: true,
    });
  };

  const save = async () => {
    setError(null);
    const title = name.trim();
    if (method !== "sample" && !title) { setError(t("voice.needName")); return; }
    const recipe: Record<string, unknown> = {};
    let body: Record<string, unknown> | null = null;
    if (method === "built-in") {
      recipe.speaker = speaker;
      body = { name: title, source_type: "built-in", languages, engine_id: QWEN_ENGINE, recipe, rights_confirmed: false };
    } else if (method === "design") {
      if (!instruction.trim()) { setError(t("voice.needInstruction")); return; }
      recipe.design_instruction = instruction.trim();
      // seed は空なら送らない。既定値を置くのはサーバー側の仕事で、ここで 0 を送ると「0 を指定した」ことになる。
      if (expert && seed.trim()) recipe.seed = Number(seed);
      // Irodori は日本語専用。説明文（日本語）から見本を作って保存する（サーバー側で作る）。
      const useIrodori = expert && engine === IRODORI_ENGINE;
      body = { name: title, source_type: "design", languages: useIrodori ? ["ja"] : languages, engine_id: useIrodori ? IRODORI_ENGINE : null, recipe, rights_confirmed: false };
    } else if (method === "clone") {
      if (!reference.uploadId) { setError(t("voice.needReference")); return; }
      if (!rights) { setError(t("voice.needRights")); return; }
      recipe.reference_upload = reference.uploadId;
      recipe.reference_text = transcript.trim();
      const useGpt = expert && engine === GPT_SOVITS_ENGINE;
      const useIrodori = expert && engine === IRODORI_ENGINE;
      if (useGpt && !transcript.trim()) { setError(t("voice.needTranscript")); return; }
      body = {
        name: title, source_type: "clone", languages: useIrodori ? ["ja"] : languages,
        engine_id: useGpt ? GPT_SOVITS_ENGINE : useIrodori ? IRODORI_ENGINE : null, recipe, rights_confirmed: true,
      };
    } else {
      if (!sample) { setError(t("voice.needSample")); return; }
      if (!sample.installed_voice_id && !rights) { setError(t("voice.needTerms")); return; }
    }
    setSaving(true);
    try {
      const created = body ? await api.post<Voice>("/voices", body) : await createFromSample(sample!);
      await Promise.all([loadVoices(), loadTts()]);
      const voice = app.get().voices.find((item) => item.id === created.id);
      toast(t("voice.saved"));
      const callback = sheet.get().onCreated;
      close();
      if (voice) callback?.(voice);
    } catch (reason) {
      setError(reason);
    } finally {
      setSaving(false);
    }
  };

  const methods: { value: VoiceMethod; label: string }[] = [
    { value: "built-in", label: t("voice.kind.built-in") },
    { value: "design", label: t("voice.kind.design") },
    { value: "clone", label: t("voice.kind.clone") },
  ];
  if (expert && samples.length) methods.push({ value: "sample", label: t("voice.kind.sample") });

  return (
    <Sheet open={open} onClose={close} title={t("voice.newTitle")} dismissible={!saving}
      footer={<>
        <Button onClick={close} disabled={saving}>{t("fk.back")}</Button>
        <Button variant="primary" disabled={saving} data-voice-save onClick={() => void save()}>{sample?.installed_voice_id && method === "sample" ? t("voice.useSample") : t("fk.save")}</Button>
      </>}>
      <Field label={t("voice.method")} hint={t(`voice.kind.${method}.hint`)}>
        <Chips label={t("voice.method")} value={method} onChange={(value) => { setMethod(value); setError(null); }} choices={methods} />
      </Field>
      {method === "sample" && (
        <Field label={t("voice.sample")} htmlFor="voice-sample">
          <Select id="voice-sample" value={sampleId} onChange={pickSample}
            options={[{ value: "", label: t("voice.samplePick") }, ...samples.map((item) => ({ value: item.id, label: item.name }))]} />
        </Field>
      )}
      {method === "sample" && sample && (
        <Notice>
          <div>{t(sample.install_mode === "managed_download" ? "voice.sampleManaged" : "voice.sampleLocal")}</div>
          <div className="fk-hint">{sample.credit}</div>
          <Row wrap>
            <a href={sample.source_url} target="_blank" rel="noreferrer noopener">{t("voice.sampleSource")}</a>
            <a href={sample.terms_url} target="_blank" rel="noreferrer noopener">{t("voice.sampleTerms")}</a>
          </Row>
        </Notice>
      )}
      {(method !== "sample" || (sample && !sample.installed_voice_id && sample.install_mode === "local_file")) && (
        <Field label={t("voice.name")} htmlFor="voice-name">
          <TextInput id="voice-name" maxLength={120} value={name} placeholder={t("voice.namePlaceholder")} onChange={(event) => setName(event.target.value)} />
        </Field>
      )}
      {method === "built-in" && (
        <Field label={t("voice.speaker")} htmlFor="voice-speaker">
          <Select id="voice-speaker" value={speaker} onChange={setSpeaker} options={BUILT_IN_SPEAKERS.map((item) => ({ value: item.id, label: item.label }))} />
        </Field>
      )}
      {method === "design" && (
        <Field label={t("voice.instruction")} htmlFor="voice-instruction">
          <TextArea id="voice-instruction" rows={3} maxLength={600} value={instruction} placeholder={t("voice.instructionPlaceholder")} onChange={(event) => setInstruction(event.target.value)} />
        </Field>
      )}
      {method === "design" && (
        <ExpertOnly>
          <Field label={t("speak.engine")} hint={t("voice.designEngineHint")}>
            <Chips label={t("speak.engine")} value={engine} onChange={setEngine}
              choices={[{ value: QWEN_ENGINE, label: t("engine.qwen") }, { value: IRODORI_ENGINE, label: irodoriInstalled ? t("engine.irodori") : t("engine.irodoriMissing") }]} />
          </Field>
          {engine === IRODORI_ENGINE && <SetupGate capability="speech.tts.synthesize" component={IRODORI_COMPONENT} />}
          <Field label={t("adv.seed")} htmlFor="voice-seed" hint={t("voice.seedHint")}>
            <TextInput id="voice-seed" inputMode="numeric" value={seed} placeholder={t("adv.unset")} onChange={(event) => setSeed(event.target.value.replace(/[^0-9]/g, "").slice(0, 10))} />
          </Field>
        </ExpertOnly>
      )}
      {method === "clone" && (
        <>
          <Field label={t("voice.reference")} hint={t("voice.referenceHint")}>
            <AudioInput value={reference} onChange={setReference} onUploaded={(slot) => void autoTranscribe(slot)} />
          </Field>
          <Field label={t("voice.referenceText")} htmlFor="voice-transcript" hint={transcribing || t("voice.referenceTextHint")}>
            <TextArea id="voice-transcript" rows={2} maxLength={2000} value={transcript} onChange={(event) => setTranscript(event.target.value)} />
          </Field>
          <ExpertOnly>
            <Field label={t("speak.engine")} hint={t("voice.cloneEngineHint")}>
              <Chips label={t("speak.engine")} value={engine} onChange={setEngine}
                choices={[{ value: QWEN_ENGINE, label: t("engine.qwen") }, { value: GPT_SOVITS_ENGINE, label: gptInstalled ? t("engine.gptSovits") : t("engine.gptSovitsMissing"), disabled: !gptInstalled }, { value: IRODORI_ENGINE, label: irodoriInstalled ? t("engine.irodori") : t("engine.irodoriMissing") }]} />
            </Field>
          </ExpertOnly>
          <Checkbox checked={rights} onChange={setRights}>{t("voice.rights")}</Checkbox>
        </>
      )}
      {method === "sample" && sample && !sample.installed_voice_id && (
        <>
          {sample.install_mode === "local_file" && (
            <Field label={t("voice.sampleFile")} hint={sampleFile ? sampleFile.name : t("voice.sampleFileHint")}>
              <Row>
                <Button icon="file" onClick={() => fileRef.current?.click()}>{t("audio.chooseFile")}</Button>
                <input ref={fileRef} type="file" hidden accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg,.webm" onChange={(event) => setSampleFile(event.target.files?.[0] ?? null)} />
              </Row>
            </Field>
          )}
          <Checkbox checked={rights} onChange={setRights}>{t("voice.sampleAccept")}</Checkbox>
        </>
      )}
      {method !== "sample" && (
        <Field label={t("voice.languages")}>
          <ToggleChips label={t("voice.languages")} values={languages} onChange={setLanguages} min={1}
            choices={[{ value: "ja", label: t("language.ja") }, { value: "en", label: t("language.en") }]} />
        </Field>
      )}
      <ErrorNotice error={error} />
    </Sheet>
  );
}

function ModelPacks() {
  useLocale();
  const models = app.use((state) => state.ttsModels);
  const [error, setError] = useState<unknown>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const upload = async (file: File) => {
    const form = new FormData();
    form.append("file", file, file.name);
    try { await api.upload("/tts/models/upload", form); setError(null); await loadTts(); }
    catch (reason) { setError(reason); }
  };
  const activate = async (id: string) => {
    try { await api.request(`/tts/models/${encodeId(id)}/activate`, { method: "PUT" }); setError(null); await loadTts(); }
    catch (reason) { setError(reason); }
  };
  const remove = async (id: string, name: string) => {
    if (!(await confirmDialog({ title: t("voice.modelDeleteTitle", { name }), body: t("voice.modelDeleteBody") }))) return;
    try { await api.del(`/tts/models/${encodeId(id)}`); await loadTts(); }
    catch (reason) { setError(reason); }
  };
  return (
    <Section title={t("voice.models")} hint={t("voice.modelsHint")}
      action={<>
        <Button size="sm" icon="plus" onClick={() => fileRef.current?.click()}>{t("voice.modelUpload")}</Button>
        <input ref={fileRef} type="file" hidden accept="application/zip,.zip" onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void upload(file); }} />
      </>}>
      <List>
        {models.map((model) => (
          <ListItem key={model.id} title={model.name}
            sub={[model.id, model.license_id, model.size_bytes ? formatBytes(model.size_bytes) : null].filter(Boolean).join(" · ")}
            side={<>
              {model.active ? <Badge tone="ok">{t("voice.modelActive")}</Badge> : <Button size="sm" onClick={() => void activate(model.id)}>{t("voice.modelActivate")}</Button>}
              {!model.built_in && <Button size="sm" variant="danger" disabled={model.active} title={model.active ? t("voice.modelDeleteActive") : undefined} onClick={() => void remove(model.id, model.name)}>{t("fk.delete")}</Button>}
            </>} />
        ))}
      </List>
      <ErrorNotice error={error} />
      <details className="fk-hint">
        <summary>{t("voice.modelFormat")}</summary>
        <pre className="fk-pre">{`{
  "id": "my-voice",
  "name": "My voice",
  "version": "v2ProPlus",
  "license_id": "SPDX-or-license-name",
  "source": "https://source.example/model",
  "rights_confirmed": true,
  "languages": ["ja"],
  "t2s_weights": "weights/model.ckpt",
  "vits_weights": "weights/model.pth",
  "reference_audio": "reference.wav",
  "reference_text": "音声の正確な書き起こし"
}`}</pre>
      </details>
    </Section>
  );
}

/** 作る → 声。保存した声の一覧と、新しい声を作る入口。 */
export function VoicesPanel({ onUse }: { onUse: () => void }) {
  useLocale();
  const voices = app.use((state) => state.voices);
  const loaded = app.use((state) => state.voicesLoaded);
  const expert = useExpert();
  const [error, setError] = useState<unknown>(null);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [bulkFailure, setBulkFailure] = useState<{ deleted: number; failed: number } | null>(null);
  const chosen = voices.filter((voice) => selected.has(voice.id));
  const stopSelecting = () => { setSelecting(false); setSelected(new Set()); setBulkFailure(null); };
  const setChecked = (id: string, checked: boolean) => setSelected((current) => {
    const next = new Set(current);
    if (checked) next.add(id);
    else next.delete(id);
    return next;
  });
  const deleteVoice = async (id: string) => {
    await api.del(`/voices/${encodeId(id)}`);
    if (speakForm.get().voiceId === id) speakForm.set({ voiceId: "" });
    // A failed refresh must not bring a successfully deleted voice back into the visible list.
    app.set((state) => ({ voices: state.voices.filter((voice) => voice.id !== id) }));
  };
  const remove = async (voice: Voice) => {
    if (!(await confirmDialog({ title: t("voice.deleteTitle", { name: voice.name }), body: t("voice.deleteBody") }))) return;
    setError(null);
    try {
      await deleteVoice(voice.id);
      await Promise.all([loadVoices(), loadTts()]);
      toast(t("voice.deleted"));
    } catch (reason) { setError(reason); }
  };
  const removeChosen = async () => {
    if (busy || chosen.length === 0) return;
    const ids = chosen.map((voice) => voice.id);
    if (!(await confirmDialog({ title: t("voice.bulkTitle", { n: ids.length }), body: t("voice.bulkBody") }))) return;
    setBusy(true);
    setBulkFailure(null);
    let deleted = 0;
    try {
      const failed = new Set<string>();
      for (const id of ids) {
        try { await deleteVoice(id); deleted += 1; }
        catch { failed.add(id); }
      }
      await Promise.all([loadVoices(), loadTts()]);
      if (failed.size > 0) {
        setSelected(failed);
        setBulkFailure({ deleted, failed: failed.size });
      } else {
        stopSelecting();
        toast(t("voice.bulkDeleted", { n: deleted }));
      }
    } finally { setBusy(false); }
  };
  const use = (voice: Voice) => { speakForm.set({ voiceId: voice.id }); onUse(); };
  return (
    <Stack gap={5}>
      <SetupGate capability="speech.tts.synthesize" />
      <Section title={t("voice.title")} hint={t("voice.hint")}
        action={<Row wrap>
          {(selecting || voices.length > 0) && <Button size="sm" aria-pressed={selecting} disabled={busy} data-voice-select
            onClick={() => { setError(null); if (selecting) stopSelecting(); else setSelecting(true); }}>
            {selecting ? t("voice.cancelSelection") : t("fk.select")}
          </Button>}
          <Button variant="primary" icon="plus" size="sm" data-new-voice disabled={selecting} onClick={() => openVoiceSheet()}>{t("voice.new")}</Button>
        </Row>}>
        {selecting && <Row wrap justify="end">
          <Button size="sm" icon="trash" variant="danger" disabled={busy || chosen.length === 0} data-voice-bulk-delete onClick={() => void removeChosen()}>
            {busy ? t("voice.bulkWorking") : t("voice.bulkAction", { n: chosen.length })}
          </Button>
        </Row>}
        {bulkFailure && <Notice tone="danger">{t("voice.bulkFailure", bulkFailure)}</Notice>}
        {voices.length === 0 ? (
          <EmptyState action={<Button variant="primary" icon="plus" onClick={() => openVoiceSheet()}>{t("voice.new")}</Button>}>
            {loaded ? t("voice.empty") : t("fk.loading")}
          </EmptyState>
        ) : (
          <List>
            {voices.map((voice) => (
              <ListItem key={voice.id} title={selecting ? <Checkbox checked={selected.has(voice.id)} disabled={busy}
                onChange={(checked) => setChecked(voice.id, checked)}><span style={{ overflowWrap: "anywhere" }}>{voice.name}</span></Checkbox> : voice.name}
                sub={<>
                  {t(`voice.kind.${voice.source_type}`)} · {(voice.languages || []).map((id) => (id === "ja" || id === "en" ? t(`language.${id}`) : id)).join(" / ")}
                  {expert && voice.engine_id ? ` · ${voice.engine_id === GPT_SOVITS_ENGINE ? "GPT-SoVITS" : voice.engine_id === IRODORI_ENGINE ? "Irodori" : "Qwen3-TTS"}` : ""}
                </>}
                side={selecting ? undefined : <>
                  <Button size="sm" icon="speak" data-use-voice={voice.id} onClick={() => use(voice)}>{t("voice.use")}</Button>
                  <MenuButton label={t("fk.more")} items={[{ id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", onSelect: () => void remove(voice) }]} />
                </>} />
            ))}
          </List>
        )}
        <ErrorNotice error={error} />
      </Section>
      <ExpertHint items={[t("voice.kind.sample"), t("voice.models")]} />
      <ExpertOnly><ModelPacks /></ExpertOnly>
      <Card tone="sunk"><p className="fk-hint">{t("voice.rightsNote")}</p></Card>
    </Stack>
  );
}
