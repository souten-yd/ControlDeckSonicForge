import { useState, type FormEvent, type ReactNode } from "react";
import {
  Button, Card, Checkbox, Chips, createStore, ErrorNotice, ExpertHint, ExpertOnly, Field, getLocale,
  Row, Select, Stack, t, TextArea, TextInput, useExpert, useLocale,
} from "@forge/kit";
import { api, commonParts, defaultCommon, type CommonOptions, type TtsPreferences } from "./api";
import { AudioInput, emptySlot, type AudioSlot } from "./AudioInput";
import {
  BUILT_IN_SPEAKERS, GPT_SOVITS_ENGINE, IRODORI_COMPONENT, IRODORI_ENGINE, LANGUAGES, LYRIC_PRESETS, ACEMUSIC_COMPONENT, ACEMUSIC_ENGINE, ACEMUSIC_MODEL_URL, ACEMUSIC_SITE, ACE_STEP_ENGINE, MOSS_MAX_SEC, MOSS_MIN_SEC, MOSS_SFX_COMPONENT, MOSS_SFX_ENGINE,
  MUSIC_MAX_SEC, MUSIC_MIN_SEC, MUSIC_MOODS, QWEN_ENGINE, STABLE_AUDIO_SFX_ENGINE,
  SFX_KINDS, SFX_MAX_SEC, SFX_MIN_SEC, SPEECH_STYLES, VOCAL_LANGUAGES, type PurposeId,
} from "./constants";
import { CommonAdvanced, SetupGate, Stage, useGated } from "./shared";
import { app, submitTask } from "./state";
import { ReadingDictionaryPicker } from "./readings";
import { openVoiceSheet } from "./voices";

const JAPANESE = /[぀-ヿ㐀-鿿]/;
const languageChoices = () => LANGUAGES.map((id) => ({ value: id as string, label: id === "auto" ? t("fk.auto") : t(`language.${id}`) }));

/** 入力と結果を左右（携帯では上下）に並べる、作る画面の共通の形。 */
function CreateLayout({ purpose, onSubmit, submitLabel, disabled, error, children, timestamps, extra }:
  { purpose: PurposeId; onSubmit: () => Promise<void> | void; submitLabel: string; disabled?: boolean; error: unknown; children: ReactNode; timestamps?: boolean; extra?: ReactNode }) {
  const [sending, setSending] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (sending) return;
    setSending(true);
    try { await onSubmit(); } finally { setSending(false); }
  };
  return (
    <div className="fk-split">
      {/* 検証は submit 側で行う。ブラウザ既定の吹き出しは文言を持てず、携帯で見落としやすい。 */}
      <form noValidate onSubmit={(event) => void submit(event)} data-form={purpose}>
        <Card>
          <Stack>
            {children}
            <ErrorNotice error={error} />
            <Button type="submit" variant="primary" block disabled={disabled || sending} data-submit>{submitLabel}</Button>
          </Stack>
        </Card>
      </form>
      <Stage purpose={purpose} timestamps={timestamps}>{extra}</Stage>
    </div>
  );
}

/* ── 話す ───────────────────────────────────────────────────────────────── */
export const speakForm = createStore({
  text: "", voiceId: "", style: "auto", language: "auto", styleInstruction: "", speaker: "", readingDictionaries: [] as string[], speechCheck: "auto", common: defaultCommon(),
});

async function saveEngine(engineId: string): Promise<void> {
  const current = app.get().tts;
  const next = await api.put<TtsPreferences>("/tts/preferences", {
    engine_id: engineId,
    gpt_sovits_model_id: current?.gpt_sovits_model_id || null,
    gpt_sovits_voice_id: current?.gpt_sovits_voice_id || null,
  });
  app.set({ tts: next });
}

export function SpeakForm() {
  useLocale();
  const form = speakForm.use((state) => state);
  const voices = app.use((state) => state.voices);
  const tts = app.use((state) => state.tts);
  const gptInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === "speech.tts.synthesize")?.engines?.find((item) => item.id === GPT_SOVITS_ENGINE)?.installed ?? false);
  const irodoriInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === "speech.tts.synthesize")?.engines?.find((item) => item.id === IRODORI_ENGINE)?.installed ?? false);
  const expert = useExpert();
  const [error, setError] = useState<unknown>(null);
  const [reference, setReference] = useState<AudioSlot>(emptySlot());
  const voice = voices.find((item) => item.id === form.voiceId) ?? null;
  // 声を選んでいれば、その声を作ったエンジンで話す。選んでいなければ既定のエンジン。
  const engine = voice?.engine_id || tts?.engine_id || QWEN_ENGINE;
  const gpt = engine === GPT_SOVITS_ENGINE;
  const irodori = engine === IRODORI_ENGINE;
  const gated = useGated("speech.tts.synthesize", irodori ? IRODORI_COMPONENT : undefined);

  const submit = async () => {
    setError(null);
    const text = form.text.trim();
    if (!text) { setError(t("speak.needText")); return; }
    const input: Record<string, unknown> = { text };
    if (voice) input.voice_id = voice.id;
    // 保存した声は自分の話者を持っているので上書きしない。
    if (!gpt && !irodori && !voice && expert && form.speaker) input.speaker = form.speaker;
    const preset = SPEECH_STYLES.find((item) => item.id === form.style) ?? SPEECH_STYLES[0];
    const instruction = (expert ? form.styleInstruction.trim() : "") || (irodori ? "" : preset.instruction);
    // Irodori は日本語の自然文を caption として読む（英語の preset は効かない）。input.style は送らない。
    if (irodori) {
      if (instruction) input.emotion = instruction;
      // 見本の音を渡すと、保存した声より優先してその声で読む（書き起こしは要らない）。
      if (expert && reference.uploadId) input.upload_id = reference.uploadId;
    }
    else if (!gpt && instruction) input.style = { preset: preset.id, instruction };
    // 辞書と検査は、触ったときだけ送る（既定は共通の辞書だけ・auto。サーバーの既定と同じ）。
    if (expert && form.readingDictionaries.length) input.reading_dictionaries = form.readingDictionaries;
    if (expert && form.speechCheck !== "auto") input.speech_check = form.speechCheck;
    try {
      await submitTask("speak", "/tasks", {
        ...commonParts(expert ? form.common : defaultCommon(), irodori ? IRODORI_ENGINE : null), task: "speech.tts.synthesize", input,
        content_language: irodori ? "ja" : form.language,
      });
    } catch (reason) { setError(reason); }
  };

  return (
    <CreateLayout purpose="speak" onSubmit={submit} submitLabel={t("speak.submit")} disabled={gated} error={error}>
      <SetupGate capability="speech.tts.synthesize" component={irodori ? IRODORI_COMPONENT : undefined} />
      <Field label={t("speak.text")} htmlFor="speak-text">
        <TextArea id="speak-text" rows={5} maxLength={8000} value={form.text} placeholder={t("speak.textPlaceholder")}
          onChange={(event) => speakForm.set({ text: event.target.value })} />
      </Field>
      <Field label={t("speak.voice")} htmlFor="speak-voice" hint={voice ? t(`voice.kind.${voice.source_type}.note`) : t("speak.voiceAutoHint")}
        action={<Button size="sm" variant="ghost" icon="plus" data-new-voice onClick={() => openVoiceSheet((created) => speakForm.set({ voiceId: created.id }))}>{t("voice.new")}</Button>}>
        <Select id="speak-voice" value={voice ? voice.id : ""} onChange={(voiceId) => speakForm.set({ voiceId })}
          options={[{ value: "", label: t("speak.voiceAuto") }, ...voices.map((item) => ({ value: item.id, label: `${item.name}（${t(`voice.kind.${item.source_type}`)}）` }))]} />
      </Field>
      {!gpt && !irodori && (
        <Field label={t("speak.style")}>
          <Chips label={t("speak.style")} value={form.style} onChange={(style) => speakForm.set({ style })}
            choices={SPEECH_STYLES.map((item) => ({ value: item.id as string, label: t(`style.${item.id}`) }))} />
        </Field>
      )}
      {!irodori && (
        <Field label={t("speak.language")}>
          <Chips label={t("speak.language")} value={form.language} onChange={(language) => speakForm.set({ language })} choices={languageChoices()} />
        </Field>
      )}
      <ExpertHint items={[t("speak.engine"), t("readings.pick"), t("check.mode"), t("adv.quality"), t("adv.format")]} />
      <ExpertOnly>
        <Field label={t("speak.engine")} hint={voice?.engine_id ? t("speak.engineFromVoice") : gpt ? t("speak.engineGptHint") : irodori ? t("speak.engineIrodoriHint") : t("speak.engineHint")}>
          <Chips label={t("speak.engine")} value={engine} disabled={Boolean(voice?.engine_id)}
            onChange={(id) => void saveEngine(id).catch((reason) => setError(reason))}
            choices={[
              { value: QWEN_ENGINE, label: t("engine.qwen") },
              { value: GPT_SOVITS_ENGINE, label: gptInstalled ? t("engine.gptSovits") : t("engine.gptSovitsMissing"), disabled: !gptInstalled && engine !== GPT_SOVITS_ENGINE },
              { value: IRODORI_ENGINE, label: irodoriInstalled ? t("engine.irodori") : t("engine.irodoriMissing") },
            ]} />
        </Field>
        {!gpt && (
          <Field label={irodori ? t("speak.emotion") : t("speak.styleInstruction")} htmlFor="speak-instruction" hint={irodori ? t("speak.emotionHint") : t("speak.styleInstructionHint")}>
            <TextArea id="speak-instruction" rows={2} maxLength={600} value={form.styleInstruction} placeholder={irodori ? t("speak.emotionPlaceholder") : t("speak.styleInstructionPlaceholder")}
              onChange={(event) => speakForm.set({ styleInstruction: event.target.value })} />
          </Field>
        )}
        {irodori && (
          <Field label={t("speak.irodoriReference")} hint={t("speak.irodoriReferenceHint")}>
            <AudioInput value={reference} onChange={setReference} />
          </Field>
        )}
        {!gpt && !irodori && !voice && (
          <Field label={t("speak.speaker")} htmlFor="speak-speaker">
            <Select id="speak-speaker" value={form.speaker} onChange={(speaker) => speakForm.set({ speaker })}
              options={[{ value: "", label: t("speak.speakerAuto") }, ...BUILT_IN_SPEAKERS.map((item) => ({ value: item.id, label: item.label }))]} />
          </Field>
        )}
        <ReadingDictionaryPicker value={form.readingDictionaries} onChange={(readingDictionaries) => speakForm.set({ readingDictionaries })} />
        <Field label={t("check.mode")} hint={t("check.modeHint")}>
          <Chips label={t("check.mode")} value={form.speechCheck} onChange={(speechCheck) => speakForm.set({ speechCheck })}
            choices={[{ value: "auto", label: t("check.mode.auto") }, { value: "report", label: t("check.mode.report") }, { value: "off", label: t("check.mode.off") }]} />
        </Field>
      </ExpertOnly>
      <CommonAdvanced value={form.common} onChange={(common) => speakForm.set({ common })} task="speech.tts.synthesize" />
    </CreateLayout>
  );
}

/* ── 文字起こし ─────────────────────────────────────────────────────────── */
export const transcribeForm = createStore<{ audio: AudioSlot; language: string; timestamps: boolean; common: CommonOptions }>({
  audio: emptySlot(), language: "auto", timestamps: true, common: defaultCommon(),
});

export function TranscribeForm() {
  useLocale();
  const form = transcribeForm.use((state) => state);
  const expert = useExpert();
  const gated = useGated("speech.asr.transcribe");
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    setError(null);
    if (!form.audio.uploadId) { setError(t("transcribe.needAudio")); return; }
    try {
      await submitTask("transcribe", "/tasks", {
        ...commonParts(expert ? form.common : defaultCommon()), task: "speech.asr.transcribe",
        input: { upload_id: form.audio.uploadId }, content_language: form.language,
      });
    } catch (reason) { setError(reason); }
  };
  return (
    <CreateLayout purpose="transcribe" onSubmit={submit} submitLabel={t("transcribe.submit")} disabled={gated} error={error} timestamps={expert ? form.timestamps : false}>
      <SetupGate capability="speech.asr.transcribe" />
      <Field label={t("transcribe.audio")} hint={t("transcribe.audioHint")}>
        <AudioInput value={form.audio} onChange={(audio) => transcribeForm.set({ audio })} />
      </Field>
      <Field label={t("transcribe.language")}>
        <Chips label={t("transcribe.language")} value={form.language} onChange={(language) => transcribeForm.set({ language })} choices={languageChoices()} />
      </Field>
      <ExpertHint items={[t("transcribe.timestamps"), t("adv.quality"), t("adv.model")]} />
      <ExpertOnly>
        <Checkbox checked={form.timestamps} onChange={(timestamps) => transcribeForm.set({ timestamps })}>{t("transcribe.timestampsLabel")}</Checkbox>
        <p className="fk-hint">{t("transcribe.timestampsHint")}</p>
      </ExpertOnly>
      <CommonAdvanced value={form.common} onChange={(common) => transcribeForm.set({ common })} task="speech.asr.transcribe" audioOutput={false} />
    </CreateLayout>
  );
}

/* ── 効果音・音楽に共通 ─────────────────────────────────────────────────── */
/* 種類・雰囲気の指定は、利用者が書いた説明と同じ言語で足す。訳しながら足すと
   サーバー側の正規化が二重にかかって、意図が薄まる。 */
function composePrompt(base: string, descriptor: { ja: string; en: string } | undefined): string {
  const text = base.trim();
  const japanese = JAPANESE.test(text);
  const extra = descriptor ? (japanese ? descriptor.ja : descriptor.en) : "";
  if (!text || !extra) return text;
  return japanese ? `${text}。${extra}` : `${text}, ${extra}`;
}
function clampSeconds(value: string, low: number, high: number, fallback: number): number {
  const number = Number(value);
  if (!Number.isFinite(number) || value.trim() === "") return fallback;
  return Math.min(high, Math.max(low, number));
}
const secondsLabel = (seconds: number): string =>
  seconds >= 60 ? t("length.minutes", { n: seconds / 60 }) : t("fk.seconds", { n: seconds });

function PromptPreview({ base, composed }: { base: string; composed: string }) {
  if (!composed || composed === base.trim()) return null;
  // 種類・雰囲気を足した結果は、隠さずに書いた欄のすぐ下へ出す。
  return <p className="fk-hint" role="status">{t("prompt.preview", { prompt: composed })}</p>;
}

/* ── 効果音 ─────────────────────────────────────────────────────────────── */
export const sfxForm = createStore({ prompt: "", kind: "custom", seconds: 3, loop: false, engine: STABLE_AUDIO_SFX_ENGINE, common: defaultCommon() });

export function SfxForm() {
  useLocale();
  const form = sfxForm.use((state) => state);
  const expert = useExpert();
  const kind = SFX_KINDS.find((item) => item.id === form.kind) ?? SFX_KINDS[0];
  const moss = form.engine === MOSS_SFX_ENGINE;
  const [minSec, maxSec] = moss ? [MOSS_MIN_SEC, MOSS_MAX_SEC] : [SFX_MIN_SEC, SFX_MAX_SEC];
  const mossInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === kind.task)?.engines?.find((item) => item.id === MOSS_SFX_ENGINE)?.installed ?? false);
  // MOSS を選んでいるときは game-audio ではなく sfx-moss の部品で判定する。
  const gated = useGated(kind.task, moss ? MOSS_SFX_COMPONENT : undefined);
  const [error, setError] = useState<unknown>(null);
  const composed = composePrompt(form.prompt, kind);
  const submit = async () => {
    setError(null);
    if (!composed) { setError(t("sound.needPrompt")); return; }
    const input: Record<string, unknown> = { prompt: composed, duration_sec: Math.min(maxSec, Math.max(minSec, form.seconds)) };
    if (form.loop) input.loop = true;
    try {
      await submitTask("sfx", "/tasks", { ...commonParts(expert ? form.common : defaultCommon(), moss ? MOSS_SFX_ENGINE : null), task: kind.task, input, content_language: "auto" });
    } catch (reason) { setError(reason); }
  };
  return (
    <CreateLayout purpose="sfx" onSubmit={submit} submitLabel={t("fk.create")} disabled={gated} error={error}>
      <SetupGate capability={kind.task} component={moss ? MOSS_SFX_COMPONENT : undefined} />
      <Field label={t("sfx.prompt")} htmlFor="sfx-prompt">
        <TextArea id="sfx-prompt" rows={3} maxLength={2000} value={form.prompt} placeholder={t("sfx.promptPlaceholder")}
          onChange={(event) => sfxForm.set({ prompt: event.target.value })} />
        <PromptPreview base={form.prompt} composed={composed} />
      </Field>
      <Field label={t("sfx.kind")} hint={form.kind === "ambience" ? t("sfx.ambienceHint") : undefined}>
        <Chips label={t("sfx.kind")} value={form.kind} onChange={(id) => sfxForm.set({ kind: id, seconds: SFX_KINDS.find((item) => item.id === id)?.seconds ?? 3 })}
          choices={SFX_KINDS.map((item) => ({ value: item.id as string, label: t(`sfx.kind.${item.id}`) }))} />
      </Field>
      <Field label={t("length.label")} hint={moss ? t("sfx.lengthHintMoss", { min: minSec, max: maxSec }) : t("sfx.lengthHint", { min: minSec, max: maxSec })}>
        <Chips label={t("length.label")} value={form.seconds} onChange={(seconds) => sfxForm.set({ seconds })}
          choices={[2, 3, 5, 10, 30].filter((seconds) => seconds <= maxSec).map((seconds) => ({ value: seconds, label: secondsLabel(seconds) }))} />
      </Field>
      <Checkbox checked={form.loop} onChange={(loop) => sfxForm.set({ loop })}>{t("sound.loop")}</Checkbox>
      {form.loop && <p className="fk-hint">{t("sound.loopHint")}</p>}
      <ExpertHint items={[t("sfx.engine"), t("length.exact"), t("adv.quality"), t("adv.format")]} />
      <ExpertOnly>
        <Field label={t("sfx.engine")} hint={moss ? t("sfx.engineMossHint") : t("sfx.engineHint")}>
          <Chips label={t("sfx.engine")} value={form.engine}
            onChange={(engine) => sfxForm.set({ engine, seconds: Math.min(form.seconds, engine === MOSS_SFX_ENGINE ? MOSS_MAX_SEC : SFX_MAX_SEC) })}
            choices={[
              { value: STABLE_AUDIO_SFX_ENGINE, label: t("engine.stableAudioSfx") },
              { value: MOSS_SFX_ENGINE, label: mossInstalled ? t("engine.mossSfx") : t("engine.mossSfxMissing"), disabled: !mossInstalled && !moss },
            ]} />
        </Field>
        <Field label={t("sfx.lengthExact", { min: minSec, max: maxSec })} htmlFor="sfx-seconds" hint={t("sfx.lengthExactHint")}>
          <TextInput id="sfx-seconds" type="number" inputMode="decimal" min={minSec} max={maxSec} step={0.1} value={String(form.seconds)}
            onChange={(event) => sfxForm.set({ seconds: clampSeconds(event.target.value, 0, maxSec, form.seconds) })}
            onBlur={() => sfxForm.set({ seconds: clampSeconds(String(form.seconds), minSec, maxSec, 3) })} />
        </Field>
      </ExpertOnly>
      <CommonAdvanced value={form.common} onChange={(common) => sfxForm.set({ common })} task={kind.task} />
    </CreateLayout>
  );
}

/* ── 音楽 ───────────────────────────────────────────────────────────────── */
export const musicForm = createStore({
  prompt: "", mood: "auto", seconds: 30, vocal: "off", lyrics: "", loop: false, bpm: "", vocalLanguage: "auto", engine: ACE_STEP_ENGINE, common: defaultCommon(),
});

/* ACE Music v1 Flash の出所。ライセンス第 3 節: 使う画面に "ACE Music" を acemusic.ai へのリンクで、
   通常の補足文字より小さくせず、ホバーでだけ出さず、常に見える形で出す。 */
export function AceMusicCredit() {
  useLocale();
  return (
    <p className="fk-hint" data-credit="acemusic">
      {t("credit.acemusic.lead")}
      <a href={ACEMUSIC_SITE} target="_blank" rel="noreferrer noopener">ACE Music</a>
      {t("credit.acemusic.tail")}
      {" "}
      <a href={ACEMUSIC_MODEL_URL} target="_blank" rel="noreferrer noopener">{t("credit.acemusic.model")}</a>
    </p>
  );
}

export function MusicForm() {
  useLocale();
  const form = musicForm.use((state) => state);
  const expert = useExpert();
  const aceMusic = form.engine === ACEMUSIC_ENGINE;
  const aceMusicInstalled = app.use((state) => state.models?.tasks.find((item) => item.task === "music.generate")?.engines?.find((item) => item.id === ACEMUSIC_ENGINE)?.installed ?? false);
  // ACE Music を選んでいるときは、ACE-Step の部品ではなく music-acemusic の部品で判定する。
  const gated = useGated("music.generate", aceMusic ? ACEMUSIC_COMPONENT : undefined);
  const [error, setError] = useState<unknown>(null);
  const mood = MUSIC_MOODS.find((item) => item.id === form.mood);
  const composed = composePrompt(form.prompt, mood);
  const vocal = form.vocal === "on";
  const submit = async () => {
    setError(null);
    if (!composed) { setError(t("sound.needPrompt")); return; }
    const lyrics = form.lyrics.trim();
    // 歌ありで歌詞が空だと、作れてしまったうえで歌っていないものが返る。送る前に止めて、足りないものを名指しする。
    if (vocal && !lyrics) { setError(t("music.needLyrics")); return; }
    const bpm = expert && form.bpm ? Number(form.bpm) : null;
    const input: Record<string, unknown> = {
      prompt: composed, duration_sec: Math.min(MUSIC_MAX_SEC, Math.max(MUSIC_MIN_SEC, form.seconds)),
      bpm: bpm && Number.isFinite(bpm) ? bpm : null, instrumental: !vocal,
    };
    if (form.loop) input.loop = true;
    if (vocal) {
      input.lyrics = lyrics;
      if (expert && form.vocalLanguage !== "auto") input.vocal_language = form.vocalLanguage;
    }
    try {
      await submitTask("music", "/tasks", { ...commonParts(expert ? form.common : defaultCommon(), aceMusic ? ACEMUSIC_ENGINE : null), task: "music.generate", input, content_language: "auto" });
    } catch (reason) { setError(reason); }
  };
  return (
    <CreateLayout purpose="music" onSubmit={submit} submitLabel={t("fk.create")} disabled={gated} error={error}>
      <SetupGate capability="music.generate" component={aceMusic ? ACEMUSIC_COMPONENT : undefined} />
      {aceMusic && <AceMusicCredit />}
      <Field label={t("music.prompt")} htmlFor="music-prompt">
        <TextArea id="music-prompt" rows={3} maxLength={2000} value={form.prompt} placeholder={t("music.promptPlaceholder")}
          onChange={(event) => musicForm.set({ prompt: event.target.value })} />
        <PromptPreview base={form.prompt} composed={composed} />
      </Field>
      <Field label={t("music.mood")}>
        <Chips label={t("music.mood")} value={form.mood} onChange={(id) => musicForm.set({ mood: id })}
          choices={MUSIC_MOODS.map((item) => ({ value: item.id as string, label: item.id === "auto" ? t("fk.auto") : t(`music.mood.${item.id}`) }))} />
      </Field>
      <Field label={t("length.label")}>
        <Chips label={t("length.label")} value={form.seconds} onChange={(seconds) => musicForm.set({ seconds })}
          choices={[15, 30, 60, 120, 300, 600].map((seconds) => ({ value: seconds, label: secondsLabel(seconds) }))} />
      </Field>
      <Field label={t("music.vocal")} hint={vocal ? t("music.vocalHint") : undefined}>
        <Chips label={t("music.vocal")} value={form.vocal} onChange={(value) => musicForm.set({ vocal: value })}
          choices={[{ value: "off", label: t("music.vocalOff") }, { value: "on", label: t("music.vocalOn") }]} />
      </Field>
      {vocal && (
        <Field label={t("music.lyrics")} htmlFor="music-lyrics" hint={t("music.lyricsHint")}
          action={<Row>{LYRIC_PRESETS.map((preset) => (
            <Button key={preset.id} size="sm" variant="ghost" onClick={() => musicForm.set({ lyrics: getLocale() === "ja" ? preset.ja : preset.en })}>{t(`music.lyricsPreset.${preset.id}`)}</Button>
          ))}</Row>}>
          <TextArea id="music-lyrics" rows={6} maxLength={4096} value={form.lyrics} placeholder={t("music.lyricsPlaceholder")}
            onChange={(event) => musicForm.set({ lyrics: event.target.value })} />
        </Field>
      )}
      <Checkbox checked={form.loop} onChange={(loop) => musicForm.set({ loop })}>{t("sound.loop")}</Checkbox>
      {form.loop && <p className="fk-hint">{t("sound.loopHint")}</p>}
      <ExpertHint items={[t("music.engine"), t("length.exact"), t("music.bpm"), t("adv.quality")]} />
      <ExpertOnly>
        <Field label={t("music.engine")} hint={aceMusic ? t("music.engineAceMusicHint") : t("music.engineHint")}>
          <Chips label={t("music.engine")} value={form.engine} onChange={(engine) => musicForm.set({ engine })}
            choices={[
              { value: ACE_STEP_ENGINE, label: t("engine.aceStep") },
              { value: ACEMUSIC_ENGINE, label: aceMusicInstalled ? t("engine.aceMusic") : t("engine.aceMusicMissing"), disabled: !aceMusicInstalled && !aceMusic },
            ]} />
        </Field>
        <div className="fk-cols">
          <Field label={t("music.lengthExact", { min: MUSIC_MIN_SEC, max: MUSIC_MAX_SEC })} htmlFor="music-seconds">
            <TextInput id="music-seconds" type="number" inputMode="decimal" min={MUSIC_MIN_SEC} max={MUSIC_MAX_SEC} step={0.2} value={String(form.seconds)}
              onChange={(event) => musicForm.set({ seconds: clampSeconds(event.target.value, 0, MUSIC_MAX_SEC, form.seconds) })}
              onBlur={() => musicForm.set({ seconds: clampSeconds(String(form.seconds), MUSIC_MIN_SEC, MUSIC_MAX_SEC, 30) })} />
          </Field>
          <Field label={t("music.bpm")} htmlFor="music-bpm">
            <TextInput id="music-bpm" type="number" inputMode="numeric" min={30} max={300} step={1} value={form.bpm} placeholder={t("adv.unset")}
              onChange={(event) => musicForm.set({ bpm: event.target.value.replace(/[^0-9]/g, "").slice(0, 3) })} />
          </Field>
        </div>
        <p className="fk-hint">{t("music.lengthExactHint")}</p>
        <Chips label={t("music.bpm")} value={form.bpm} onChange={(bpm) => musicForm.set({ bpm })}
          choices={[{ value: "", label: t("adv.unset") }, { value: "80", label: t("music.bpmSlow") }, { value: "110", label: t("music.bpmMedium") }, { value: "140", label: t("music.bpmFast") }]} />
        {vocal && !aceMusic && (
          <Field label={t("music.vocalLanguage")} htmlFor="music-vocal-language" hint={t("music.vocalLanguageHint")}>
            <Select id="music-vocal-language" value={form.vocalLanguage} onChange={(vocalLanguage) => musicForm.set({ vocalLanguage })}
              options={VOCAL_LANGUAGES.map((item) => ({ value: item.id, label: item.text ?? (item.id === "auto" ? t("music.vocalLanguageAuto") : t(`language.${item.id}`)) }))} />
          </Field>
        )}
      </ExpertOnly>
      <CommonAdvanced value={form.common} onChange={(common) => musicForm.set({ common })} task="music.generate" />
    </CreateLayout>
  );
}

