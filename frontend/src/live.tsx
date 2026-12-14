import { useEffect, useRef } from "react";
import {
  Badge, Button, Card, Checkbox, Chips, createStore, describeError, ErrorNotice, Field, formatClock, formatDateTime, List, ListItem,
  Notice, Row, Select, Sheet, Stack, t, TextArea, TextInput, useLocale,
} from "@forge/kit";
import { api, encodeId, host, isSpeakableVoice } from "./api";
import { encodeAudioFrame, FRAME_HEADER_BYTES, HOST_CAPTURE_RATE, hostCaptureAvailable, micErrorText, pcmToWav, startHostCapture, stopHostCapture } from "./audio";
import { LANGUAGES } from "./constants";
import { SetupGate } from "./shared";
import { app } from "./state";

const languageOptions = () => LANGUAGES.map((id) => ({ value: id as string, label: id === "auto" ? t("fk.auto") : t(`language.${id}`) }));
const voiceOptions = () => [{ value: "", label: t("speak.voiceAuto") }, ...app.get().voices.filter(isSpeakableVoice).map((item) => ({ value: item.id, label: item.name }))];

/* ── 会議 ─────────────────────────────────────────────────────────────────
   マイクの取得と PCM の送出はここで完結させる。edge_protocol の 18 byte ヘッダに
   合わせて 20ms ずつ送る。 */
const MEETING_RATE = 16000;
const MEETING_FRAME_SAMPLES = 320;

interface Segment { sequence: number; start_ms?: number; end_ms?: number; source_text: string; translated_text: string; message: string; language?: string; state: string }
interface PastMeeting { id: string; title: string; state: string; created_at: string | null; summary?: { markdown?: string } }
interface MeetingState {
  title: string; sourceLanguage: string; translate: boolean; targetLanguage: string; summarize: boolean; chunkSeconds: number;
  recording: boolean; connecting: boolean; segments: Segment[]; summary: string; pendingMinutes: boolean; past: PastMeeting[]; error: string; viewer: { title: string; text: string } | null;
}
const meeting = createStore<MeetingState>({
  title: "", sourceLanguage: "auto", translate: false, targetLanguage: "en",
  // 会議は「録りながら文字にして、終わりに議事録をもらう」ための画面なので、議事録は既定で作る。
  summarize: true, chunkSeconds: 6, recording: false, connecting: false, segments: [], summary: "", pendingMinutes: false, past: [], error: "", viewer: null,
});
const meetingRuntime: { socket: WebSocket | null; stream: MediaStream | null; audio: AudioContext | null; processor: ScriptProcessorNode | null; hostCapture: boolean; sequence: number; clock: number } = {
  socket: null, stream: null, audio: null, processor: null, hostCapture: false, sequence: 0, clock: 0,
};
const setLevel = (peak: number) => {
  const meter = document.getElementById("meeting-level");
  if (meter) meter.style.width = `${Math.round(Math.min(1, peak * 1.6) * 100)}%`;
};

async function loadMeetings(): Promise<void> {
  try { meeting.set({ past: (await api.get<{ meetings: PastMeeting[] }>("/meetings")).meetings || [] }); }
  catch { meeting.set({ past: [] }); }
}

function teardownMeetingCapture(): void {
  if (meetingRuntime.hostCapture) { meetingRuntime.hostCapture = false; void stopHostCapture(); }
  try { meetingRuntime.processor?.disconnect(); } catch { /* すでに切れている */ }
  try { void meetingRuntime.audio?.close(); } catch { /* すでに閉じている */ }
  for (const track of meetingRuntime.stream?.getTracks() || []) track.stop();
  meetingRuntime.processor = null;
  meetingRuntime.audio = null;
  meetingRuntime.stream = null;
  meeting.set({ recording: false, connecting: false });
}

function sendFrame(samples: Int16Array): void {
  const socket = meetingRuntime.socket;
  if (!meeting.get().recording || socket?.readyState !== WebSocket.OPEN) return;
  socket.send(encodeAudioFrame(meetingRuntime.sequence, meetingRuntime.clock, samples));
  meetingRuntime.sequence = (meetingRuntime.sequence + 1) >>> 0;
  meetingRuntime.clock = (meetingRuntime.clock + samples.length) >>> 0;
}

function startBrowserCapture(stream: MediaStream): void {
  const context = new AudioContext({ sampleRate: MEETING_RATE });
  meetingRuntime.audio = context;
  const source = context.createMediaStreamSource(stream);
  // AudioWorklet は blob URL のモジュールを要求する。不透明 origin の枠では読み込めないことがあるので、どこでも動く方を選ぶ。
  const processor = context.createScriptProcessor(4096, 1, 1);
  meetingRuntime.processor = processor;
  let pending = new Float32Array(0);
  processor.onaudioprocess = (event) => {
    const input = event.inputBuffer.getChannelData(0);
    const merged = new Float32Array(pending.length + input.length);
    merged.set(pending, 0);
    merged.set(input, pending.length);
    let peak = 0;
    for (let index = 0; index < input.length; index += 1) peak = Math.max(peak, Math.abs(input[index]));
    setLevel(peak);
    let offset = 0;
    while (merged.length - offset >= MEETING_FRAME_SAMPLES) {
      const samples = new Int16Array(MEETING_FRAME_SAMPLES);
      for (let index = 0; index < MEETING_FRAME_SAMPLES; index += 1) {
        const clamped = Math.max(-1, Math.min(1, merged[offset + index]));
        samples[index] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
      }
      sendFrame(samples);
      offset += MEETING_FRAME_SAMPLES;
    }
    pending = merged.slice(offset);
  };
  source.connect(processor);
  // ScriptProcessor は出力へ繋がないと呼ばれない実装がある。無音を出す。
  const silence = context.createGain();
  silence.gain.value = 0;
  processor.connect(silence);
  silence.connect(context.destination);
}

async function startMeeting(): Promise<void> {
  const value = meeting.get();
  if (value.recording || value.connecting) return;
  meeting.set({ error: "", segments: [], summary: "", pendingMinutes: false, connecting: true });
  // ControlDeck の中ではマイクを開けない。ホストに開いてもらい、PCM だけ受け取る。
  const viaHost = hostCaptureAvailable();
  let stream: MediaStream | null = null;
  if (!viaHost) {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) { meeting.set({ error: t("audio.recordUnsupported"), connecting: false }); return; }
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } }); }
    catch (error) { meeting.set({ error: micErrorText(error), connecting: false }); return; }
  }
  const target = api.socket("/addon/v1/meetings/ws");
  const socket = target.protocols ? new WebSocket(target.url, target.protocols) : new WebSocket(target.url);
  socket.binaryType = "arraybuffer";
  meetingRuntime.socket = socket;
  meetingRuntime.stream = stream;
  meetingRuntime.sequence = 0;
  meetingRuntime.clock = 0;
  socket.onopen = () => {
    socket.send(JSON.stringify({
      type: "hello",
      meeting: {
        title: value.title.trim() || t("meeting.defaultTitle"), source_language: value.sourceLanguage,
        target_language: value.translate ? value.targetLanguage : null, translate: value.translate, summarize: value.summarize,
        chunk_seconds: value.chunkSeconds, audio: { codec: "pcm_s16le", rate: MEETING_RATE, channels: 1, frame_ms: 20 },
      },
    }));
  };
  socket.onmessage = (event) => {
    let message: any;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === "ready") {
      meeting.set({ recording: true, connecting: false });
      if (viaHost) {
        meetingRuntime.hostCapture = true;
        startHostCapture((samples, peak) => { setLevel(peak); sendFrame(samples); }).catch((error) => {
          meetingRuntime.hostCapture = false;
          meeting.set({ error: micErrorText(error), recording: false });
          try { socket.close(); } catch { /* すでに閉じている */ }
        });
      } else if (stream) startBrowserCapture(stream);
    }
    /* 区切りは 受付 → 処理中 → 確定 の順で知らせが来る。確定だけを待つと、話してから何秒も画面が動かない。
       受け付けた時点で枠を出し、同じ枠を書き換えていく。 */
    if (typeof message.type === "string" && message.type.startsWith("meeting.segment.")) {
      const phase = message.type.slice("meeting.segment.".length);
      const segments = meeting.get().segments;
      const index = segments.findIndex((item) => item.sequence === message.sequence);
      const previous = index >= 0 ? segments[index] : undefined;
      const merged: Segment = {
        sequence: message.sequence,
        start_ms: message.start_ms ?? previous?.start_ms, end_ms: message.end_ms ?? previous?.end_ms,
        source_text: message.source_text ?? previous?.source_text ?? "", translated_text: message.translated_text ?? previous?.translated_text ?? "",
        message: message.message ?? "", language: message.language ?? previous?.language, state: phase === "error" ? "failed" : phase,
      };
      meeting.set({ segments: index < 0 ? [...segments, merged] : segments.map((item, at) => (at === index ? merged : item)) });
    }
    // サーバーは meeting.complete で終わりを告げ、議事録は summary.markdown に入っている。
    if (message.type === "meeting.complete") meeting.set({ summary: String(message.summary?.markdown || ""), pendingMinutes: false });
    if (message.type === "error") meeting.set({ error: describeError({ code: message.code, message: message.message }) });
  };
  socket.onerror = () => meeting.set({ error: t("fk.error.network") });
  socket.onclose = () => { teardownMeetingCapture(); meeting.set({ pendingMinutes: false }); void loadMeetings(); };
}

function stopMeeting(): void {
  const socket = meetingRuntime.socket;
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "stop" }));
  // 停止しても、最後の区切りの文字起こしと議事録づくりが残っている。socket は meeting.complete を送ってから閉じるので、ここでは閉じない。
  const pendingMinutes = meeting.get().summarize;
  teardownMeetingCapture();
  meeting.set({ pendingMinutes });
}

async function openTranscript(item: PastMeeting): Promise<void> {
  try { meeting.set({ viewer: { title: item.title, text: await api.text(`/meetings/${encodeId(item.id)}/transcript.txt`) } }); }
  catch (error) { meeting.set({ error: describeError(error) }); }
}

const SEGMENT_FLAG: Record<string, string> = { ja: "\u{1F1EF}\u{1F1F5}", en: "\u{1F1FA}\u{1F1F8}" };

/** 話している間は最新を追う。過去を読み返しているときに引き戻さないよう、すでに下端にいるときだけ動かす。 */
function useFollowBottom(count: number) {
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useEffect(() => { const node = ref.current; if (node && stick.current) node.scrollTop = node.scrollHeight; }, [count]);
  const onScroll = () => { const node = ref.current; if (node) stick.current = node.scrollHeight - node.scrollTop - node.clientHeight <= 24; };
  return { ref, onScroll };
}

export function MeetingPanel() {
  useLocale();
  const value = meeting.use((state) => state);
  const follow = useFollowBottom(value.segments.length);
  useEffect(() => { void loadMeetings(); }, []);
  const locked = value.recording || value.connecting;
  /* 話し始めたら、読むもの（書き起こし）が先に来るようにする。会議名や区切りの長さは始める前に一度触るだけなので、
     その下に文字が流れると、読むために毎回スクロールすることになる（携帯では 1 列に並ぶ）。 */
  const transcriptFirst = value.segments.length > 0 || Boolean(value.summary);
  const controls = (
      <Stack key="controls">
        <SetupGate capability="speech.asr.transcribe" />
        <Card>
          <Stack>
            <Row justify="between">
              <h3 className="fk-h3">{t("meeting.title")}</h3>
              {value.recording && <Row><span className="fk-live-dot" /><span className="fk-hint">{t("meeting.recording")}</span></Row>}
            </Row>
            <p className="fk-hint">{t("meeting.hint")}</p>
            <Field label={t("meeting.name")} htmlFor="meeting-name">
              <TextInput id="meeting-name" maxLength={200} value={value.title} placeholder={t("meeting.defaultTitle")} disabled={locked} onChange={(event) => meeting.set({ title: event.target.value })} />
            </Field>
            <div className="fk-cols">
              <Field label={t("meeting.language")} htmlFor="meeting-source">
                <Select id="meeting-source" value={value.sourceLanguage} disabled={locked} onChange={(sourceLanguage) => meeting.set({ sourceLanguage })} options={languageOptions()} />
              </Field>
              <Field label={t("meeting.chunk")} htmlFor="meeting-chunk">
                <TextInput id="meeting-chunk" type="number" min={3} max={60} value={String(value.chunkSeconds)} disabled={locked}
                  onChange={(event) => meeting.set({ chunkSeconds: Math.min(60, Math.max(3, Number(event.target.value) || 6)) })} />
              </Field>
            </div>
            {/* 同時翻訳は会議中に一番触る操作なので、状態がそのまま読める切り替えにする。録音中は構成を変えられない。 */}
            <Field label={t("meeting.translate")}>
              <Chips label={t("meeting.translate")} disabled={locked} value={value.translate ? value.targetLanguage : "off"}
                onChange={(id) => meeting.set(id === "off" ? { translate: false } : { translate: true, targetLanguage: id })}
                choices={[{ value: "off", label: t("meeting.translateOff") }, { value: "ja", label: `→ ${t("language.ja")}` }, { value: "en", label: `→ ${t("language.en")}` }]} />
            </Field>
            <Checkbox checked={value.summarize} disabled={locked} onChange={(summarize) => meeting.set({ summarize })}>{t("meeting.minutesMake")}</Checkbox>
            {value.recording && <Field label={t("audio.level")}><div className="fk-meter"><i id="meeting-level" /></div></Field>}
            {value.error && <Notice tone="danger">{value.error}</Notice>}
            <Button variant={value.recording ? "danger" : "primary"} block icon={value.recording ? "stop" : "mic"} disabled={value.connecting} data-meeting-toggle
              onClick={() => (value.recording ? stopMeeting() : void startMeeting())}>
              {value.connecting ? t("live.connecting") : value.recording ? t("meeting.stop") : t("meeting.start")}
            </Button>
          </Stack>
        </Card>
      </Stack>
  );
  const reading = (
      <Stack key="reading">
        {(value.segments.length > 0 || value.summary) && (
          <Card>
            <Stack>
              <h3 className="fk-h3">{t("meeting.transcript")}</h3>
              <div className="fk-segments" ref={follow.ref} onScroll={follow.onScroll}>
                {value.segments.map((segment) => (
                  <div className="fk-segment" key={segment.sequence} data-state={segment.state}>
                    <div className="fk-segment-meta">
                      <span>{SEGMENT_FLAG[segment.language || value.sourceLanguage] || "\u{1F5E3}"}</span>
                      <span>{formatClock(segment.start_ms)} – {formatClock(segment.end_ms)}</span>
                      {segment.state !== "final" && <span>{t(`meeting.segment.${segment.state === "failed" ? "failed" : segment.state === "queued" ? "queued" : "progress"}`)}</span>}
                    </div>
                    {segment.source_text || segment.message
                      ? <div>{segment.source_text || t("meeting.segment.failed")}</div>
                      : <div className="fk-waiting">{t("live.waitingText")}</div>}
                    {segment.translated_text && <div className="fk-segment-sub">{segment.translated_text}</div>}
                  </div>
                ))}
              </div>
              {value.summary && <><h3 className="fk-h3">{t("meeting.minutes")}</h3><div className="fk-pre fk-prose">{value.summary}</div></>}
            </Stack>
          </Card>
        )}
        {value.pendingMinutes && !value.summary && <Notice>{t("meeting.minutesPending")}</Notice>}
        <Stack gap={2}>
          <h3 className="fk-h3" style={{ padding: "0 4px" }}>{t("meeting.past")}</h3>
          {value.past.length === 0 ? <p className="fk-hint" style={{ padding: "0 4px" }}>{t("meeting.pastEmpty")}</p> : (
            <List>
              {value.past.map((item) => (
                <ListItem key={item.id} title={item.title}
                  sub={<>{formatDateTime(item.created_at)}{item.state === "recording" ? <> · <Badge tone="warn">{t("meeting.recording")}</Badge></> : null}</>}
                  side={<>
                    <Button size="sm" onClick={() => void openTranscript(item)}>{t("meeting.transcript")}</Button>
                    {item.summary?.markdown && <Button size="sm" onClick={() => meeting.set({ viewer: { title: `${item.title} — ${t("meeting.minutes")}`, text: item.summary?.markdown || "" } })}>{t("meeting.minutes")}</Button>}
                  </>} />
              ))}
            </List>
          )}
        </Stack>
      </Stack>
  );
  return (
    <div className="fk-split">
      {transcriptFirst ? [reading, controls] : [controls, reading]}
      <Sheet open={value.viewer !== null} onClose={() => meeting.set({ viewer: null })} title={value.viewer?.title || ""} size="lg"
        footer={<Button variant="primary" onClick={() => meeting.set({ viewer: null })}>{t("fk.close")}</Button>}>
        <div className="fk-pre fk-prose" style={{ maxHeight: "none" }}>{value.viewer?.text || t("meeting.transcriptEmpty")}</div>
      </Sheet>
    </div>
  );
}

/* ── 会話 ─────────────────────────────────────────────────────────────────
   パイプラインを毎ターン叩くと、そのたびに文字起こしと読み上げのモデルを読み込んで捨てる。
   sonic-live/2 は worker を会話の間ずっと常駐させたまま話し続けられるので、そちらへ繋ぐ。 */
interface Turn { role: "you" | "ai"; text: string; state: "progress" | "final" }
interface ChatState { connected: boolean; connecting: boolean; mode: "idle" | "listening" | "thinking" | "speaking"; error: string; speechNotice: string; turns: Turn[]; persona: string; voiceId: string }
const chat = createStore<ChatState>({ connected: false, connecting: false, mode: "idle", error: "", speechNotice: "", turns: [], persona: "", voiceId: "" });
const chatRuntime: {
  socket: WebSocket | null; hostCapture: boolean; sequence: number; clock: number; autoResume: boolean; turnToken: number;
  vad: { speechMs: number; silenceMs: number; heard: boolean }; audioChunk: { rate: number; parts: Int16Array[] } | null; playQueue: Promise<void>;
} = { socket: null, hostCapture: false, sequence: 0, clock: 0, autoResume: true, turnToken: 0, vad: { speechMs: 0, silenceMs: 0, heard: false }, audioChunk: null, playQueue: Promise.resolve() };

/* 会話の往復。マイクを開いたまま「話し終わり」を音で見つけて自分で区切り、返事を鳴らし終えたら聞き耳に戻る。 */
const VAD_SPEECH_PEAK = 0.06;   // これを超えたら声とみなす
const VAD_HANGOVER_MS = 900;    // 声が止まってから区切るまで
const VAD_MIN_SPEECH_MS = 300;  // これ未満は物音として捨てる

function observeFrame(samples: Int16Array, peak: number): boolean {
  const frameMs = Math.round((samples.length / HOST_CAPTURE_RATE) * 1000);
  const vad = chatRuntime.vad;
  if (peak >= VAD_SPEECH_PEAK) {
    vad.speechMs += frameMs;
    vad.silenceMs = 0;
    if (vad.speechMs >= VAD_MIN_SPEECH_MS) vad.heard = true;
    return false;
  }
  vad.silenceMs += frameMs;
  return vad.heard && vad.silenceMs >= VAD_HANGOVER_MS;
}

/* 返事は生成しながら細切れで届く。届いた順に鳴らさないと言葉が前後するので、1 本の待ち行列につなぐ。 */
function playChatAudio(blob: Blob): void {
  if (blob.size <= 44) return;
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  chatRuntime.playQueue = chatRuntime.playQueue
    .then(() => audio.play())
    .then(() => new Promise<void>((resolve) => { audio.onended = () => resolve(); audio.onerror = () => resolve(); }))
    // 携帯は利用者の操作なしに音を出さないことがある。断られたときは黙らせない。
    .catch(() => { chat.set({ error: t("chat.playbackBlocked") }); })
    .finally(() => URL.revokeObjectURL(url));
}

function listenForSpeech(): void {
  const socket = chatRuntime.socket;
  if (!chat.get().connected || chat.get().mode === "listening" || socket?.readyState !== WebSocket.OPEN) return;
  chatRuntime.sequence = 0;
  chatRuntime.clock = 0;
  chatRuntime.vad = { speechMs: 0, silenceMs: 0, heard: false };
  chat.set({ mode: "listening" });
  socket.send(JSON.stringify({ type: "input.start" }));
}

/* 話し終わりを見つけたら、そこで区切って聞くのをやめる。返事の音を自分のマイクが拾って会話が自分に反応し続けるのを防ぐ。 */
function commitTurn(): void {
  if (chat.get().mode !== "listening") return;
  chat.set({ mode: "thinking", speechNotice: "" });
  if (chatRuntime.socket?.readyState === WebSocket.OPEN) chatRuntime.socket.send(JSON.stringify({ type: "input.commit" }));
}

function handleChatMessage(event: MessageEvent): void {
  if (typeof event.data !== "string") {
    // 音は WAV ではなく AudioFrame に包まれた生 PCM で届く。ヘッダを外してためておき、chunk の切れ目で 1 つの WAV にして鳴らす。
    const chunk = chatRuntime.audioChunk;
    const buffer = event.data as ArrayBuffer;
    if (!chunk || !buffer || buffer.byteLength <= FRAME_HEADER_BYTES) return;
    const body = buffer.slice(FRAME_HEADER_BYTES);
    chunk.parts.push(new Int16Array(body, 0, body.byteLength >> 1));
    return;
  }
  let message: any;
  try { message = JSON.parse(event.data); } catch { return; }
  const turns = chat.get().turns;
  const last = turns[turns.length - 1];
  if (message.type === "tts.chunk.ready") { chatRuntime.audioChunk = { rate: message.format?.rate || 24000, parts: [] }; return; }
  if (message.type === "tts.chunk.end") {
    const chunk = chatRuntime.audioChunk;
    chatRuntime.audioChunk = null;
    if (chunk?.parts.length) playChatAudio(pcmToWav(chunk.parts, chunk.rate));
    return;
  }
  if (message.type === "ready") chat.set({ connected: true, connecting: false });
  else if (message.type === "asr.final") chat.set({ turns: [...turns, { role: "you", text: message.text || "", state: "final" }] });
  else if (message.type === "llm.chunk" || message.type === "reply.chunk") {
    if (last && last.role === "ai" && last.state !== "final") chat.set({ turns: [...turns.slice(0, -1), { ...last, text: last.text + (message.text || "") }] });
    else chat.set({ turns: [...turns, { role: "ai", text: message.text || "", state: "progress" }] });
  } else if (message.type === "llm.final" || message.type === "reply.final") {
    if (last && last.role === "ai") chat.set({ turns: [...turns.slice(0, -1), { role: "ai", text: message.text || last.text, state: "final" }] });
    else chat.set({ turns: [...turns, { role: "ai", text: message.text || "", state: "final" }] });
  } else if (message.type === "speech.skipped") {
    const key = message.reason === "english_saved_voice_unavailable" ? "chat.textSavedVoice"
      : message.reason === "supertonic_unavailable" ? "chat.textNeedsEnglish" : "chat.textLanguage";
    chat.set({ speechNotice: t(key) });
  } else if (message.type === "turn.complete") {
    /* 返事の音は生成しながら届くので、turn.complete の時点ではまだ鳴り終わっていない。鳴り終わってから
       聞き耳に戻さないと、自分の返事を自分で拾って会話が止まらなくなる。 */
    chat.set({ mode: "speaking" });
    const generation = ++chatRuntime.turnToken;
    chatRuntime.playQueue = chatRuntime.playQueue.then(() => {
      if (chatRuntime.turnToken !== generation || !chatRuntime.autoResume || !chat.get().connected) {
        if (chat.get().mode === "speaking") chat.set({ mode: "idle" });
        return;
      }
      listenForSpeech();
    });
  } else if (message.type === "turn.error" || message.type === "error") {
    chat.set({ error: describeError({ code: message.code, message: message.message }), mode: "idle" });
  }
}

function startChat(): void {
  const value = chat.get();
  if (value.connected || value.connecting) return;
  // 必要なのは ControlDeck の LLM であって、特定の URL ではない。橋が繋がっているかで判断する。
  if (!host.isConnected()) { chat.set({ error: t("chat.needsHost") }); return; }
  chat.set({ error: "", speechNotice: "", connecting: true, turns: [] });
  const target = api.socket("/addon/v2/live/ws");
  const socket = target.protocols ? new WebSocket(target.url, target.protocols) : new WebSocket(target.url);
  socket.binaryType = "arraybuffer";
  chatRuntime.socket = socket;
  socket.onopen = () => socket.send(JSON.stringify({
    type: "hello",
    session: { preset: "voice-chat", source_language: "auto", response_language: "auto", tts_enabled: true, voice_id: app.get().voices.some((voice) => voice.id === value.voiceId && isSpeakableVoice(voice)) ? value.voiceId : null, system_prompt: value.persona.trim() || t("chat.personaDefault") },
  }));
  socket.onmessage = handleChatMessage;
  socket.onerror = () => chat.set({ error: t("fk.error.network") });
  socket.onclose = () => {
    chatRuntime.socket = null;
    if (chatRuntime.hostCapture) { chatRuntime.hostCapture = false; void stopHostCapture(); }
    chat.set({ connected: false, connecting: false, mode: "idle" });
  };
}

async function beginTurn(): Promise<void> {
  if (!chat.get().connected) return;
  chatRuntime.autoResume = true;
  // 取り込みは会話の間つなぎっぱなしにする。開き直すたびにホストへ要求が飛んで、往復のたびに間が空く。
  if (!chatRuntime.hostCapture) {
    try {
      await startHostCapture((samples, peak) => {
        const socket = chatRuntime.socket;
        if (chat.get().mode !== "listening" || socket?.readyState !== WebSocket.OPEN) return;
        socket.send(encodeAudioFrame(chatRuntime.sequence, chatRuntime.clock, samples));
        chatRuntime.sequence = (chatRuntime.sequence + 1) >>> 0;
        chatRuntime.clock = (chatRuntime.clock + samples.length) >>> 0;
        if (observeFrame(samples, peak)) commitTurn();
      });
      chatRuntime.hostCapture = true;
    } catch (error) { chat.set({ error: micErrorText(error) }); return; }
  }
  listenForSpeech();
}

/* もう一度押されたら聞くのをやめる。会話そのものは繋いだままにして、次に押したときすぐ再開できるようにする。 */
function pauseChat(): void {
  chatRuntime.autoResume = false;
  if (chat.get().mode === "listening" && chatRuntime.socket?.readyState === WebSocket.OPEN) {
    // 話しかけた分は捨てずに通す。取りやめではなく、区切りである。
    chatRuntime.socket.send(JSON.stringify({ type: "input.commit" }));
    chat.set({ mode: "thinking" });
  } else chat.set({ mode: "idle" });
}

function stopChat(): void {
  chatRuntime.autoResume = false;
  if (chatRuntime.hostCapture) { chatRuntime.hostCapture = false; void stopHostCapture(); }
  try { chatRuntime.socket?.send(JSON.stringify({ type: "close" })); } catch { /* すでに閉じている */ }
  try { chatRuntime.socket?.close(); } catch { /* すでに閉じている */ }
  chatRuntime.socket = null;
  chat.set({ connected: false, mode: "idle" });
}

export function ChatPanel() {
  useLocale();
  const value = chat.use((state) => state);
  app.use((state) => state.voices);
  const follow = useFollowBottom(value.turns.length + (value.turns[value.turns.length - 1]?.text.length ?? 0));
  const talkLabel = value.mode === "listening" ? t("chat.listening") : value.mode === "thinking" ? t("chat.thinking") : value.mode === "speaking" ? t("chat.speaking") : t("chat.talk");
  return (
    <div className="fk-split">
      <Stack>
        <SetupGate capability="speech.asr.transcribe" />
        <Card>
          <Stack>
            <h3 className="fk-h3">{t("chat.title")}</h3>
            <p className="fk-hint">{value.connected ? t("chat.turnHint") : t("chat.hint")}</p>
            <p className="fk-hint">{t("chat.speechLanguages")}</p>
            {value.speechNotice && <p className="fk-hint" role="status">{value.speechNotice}</p>}
            {!host.isConnected() && <Notice tone="warn">{t("chat.needsHost")}</Notice>}
            {!value.connected && (
              <>
                <Field label={t("chat.voice")} htmlFor="chat-voice">
                  <Select id="chat-voice" value={value.voiceId} onChange={(voiceId) => chat.set({ voiceId })} options={voiceOptions()} />
                </Field>
                <Field label={t("chat.persona")} htmlFor="chat-persona">
                  <TextArea id="chat-persona" rows={2} maxLength={2000} value={value.persona} placeholder={t("chat.personaDefault")} onChange={(event) => chat.set({ persona: event.target.value })} />
                </Field>
              </>
            )}
            {value.connected && (
              <Button variant="primary" block icon="mic" data-recording={value.mode === "listening" ? "true" : undefined} data-chat-talk
                onClick={() => (value.mode === "idle" ? void beginTurn() : pauseChat())}>{talkLabel}</Button>
            )}
            {value.error && <ErrorNotice error={value.error} />}
            {value.connected
              ? <Button block onClick={stopChat}>{t("chat.stop")}</Button>
              : <Button variant="primary" block disabled={value.connecting || !host.isConnected()} onClick={startChat}>{value.connecting ? t("live.connecting") : t("chat.start")}</Button>}
          </Stack>
        </Card>
      </Stack>
      <Card>
        <Stack>
          <h3 className="fk-h3">{t("chat.log")}</h3>
          {value.turns.length === 0 ? <p className="fk-hint">{value.connected ? t("chat.ready") : t("chat.empty")}</p> : (
            <div className="fk-segments" ref={follow.ref} onScroll={follow.onScroll}>
              {value.turns.map((turn, index) => (
                <div className="fk-segment" key={index} data-role={turn.role} data-state={turn.state}>
                  <div className="fk-segment-meta"><span>{turn.role === "you" ? t("chat.you") : t("chat.ai")}</span></div>
                  {turn.text ? <div>{turn.text}</div> : <div className="fk-waiting">{t("live.waitingText")}</div>}
                </div>
              ))}
            </div>
          )}
        </Stack>
      </Card>
    </div>
  );
}
