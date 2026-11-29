import { t } from "@forge/kit";
import { api, host } from "./api";

/* 元の音は、ブラウザのマイクか端末のファイル選択から取る。
   埋め込みの枠は不透明 origin で動き、ブラウザはそこに getUserMedia を許さない
   （allow="microphone" を足しても SecurityError）。そこではホストがマイクを開き、
   PCM だけを橋の知らせ（audio.frame）で送ってくる。 */
export const HOST_CAPTURE_RATE = 16000;
export const FRAME_HEADER_BYTES = 18;

type FrameSink = (samples: Int16Array, peak: number) => void;
const capture: { recordingId: string; sink: FrameSink | null } = { recordingId: "", sink: null };

function decodePcm(encoded: unknown): Int16Array {
  const binary = atob(String(encoded || ""));
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return new Int16Array(bytes.buffer, 0, bytes.byteLength >> 1);
}

host.on("audio.frame", (data: { recording_id?: string; pcm?: string; peak?: number }) => {
  if (!capture.sink || !data || data.recording_id !== capture.recordingId) return;
  capture.sink(decodePcm(data.pcm), Number(data.peak) || 0);
});

export const hostCaptureAvailable = (): boolean => host.isConnected();

export async function startHostCapture(sink: FrameSink): Promise<void> {
  if (capture.recordingId) throw new Error(t("audio.alreadyRecording"));
  const started = await host.call<{ recording_id?: string }>("host.audio.record.start", {});
  capture.recordingId = String(started?.recording_id || "");
  capture.sink = sink;
}

export async function stopHostCapture(): Promise<void> {
  const id = capture.recordingId;
  capture.recordingId = "";
  capture.sink = null;
  if (id) await host.call("host.audio.record.stop", { recording_id: id }).catch(() => null);
}

/** 集めた PCM をそのまま WAV にする。worker は素の波形しか読まないので、容器を挟まないこの形が一番取り違えが少ない。 */
export function pcmToWav(chunks: Int16Array[], rate: number): Blob {
  let total = 0;
  for (const chunk of chunks) total += chunk.length;
  const buffer = new ArrayBuffer(44 + total * 2);
  const view = new DataView(buffer);
  const ascii = (offset: number, text: string) => { for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i)); };
  ascii(0, "RIFF"); view.setUint32(4, 36 + total * 2, true); ascii(8, "WAVE");
  ascii(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  ascii(36, "data"); view.setUint32(40, total * 2, true);
  let offset = 44;
  for (const chunk of chunks) {
    for (let index = 0; index < chunk.length; index += 1) { view.setInt16(offset, chunk[index], true); offset += 2; }
  }
  return new Blob([buffer], { type: "audio/wav" });
}

/** edge_protocol の 18 byte ヘッダ（SFA1）に包んだ PCM 1 フレーム。 */
export function encodeAudioFrame(sequence: number, clock: number, samples: Int16Array): ArrayBuffer {
  const buffer = new ArrayBuffer(FRAME_HEADER_BYTES + samples.byteLength);
  const view = new DataView(buffer);
  const magic = "SFA1";
  for (let index = 0; index < 4; index += 1) view.setUint8(index, magic.charCodeAt(index));
  view.setUint8(4, 1);
  view.setUint8(5, 1);
  view.setUint8(6, 0);
  view.setUint8(7, 0);
  view.setUint32(8, sequence >>> 0, false);
  view.setUint32(12, clock >>> 0, false);
  view.setUint16(16, samples.byteLength, false);
  new Uint8Array(buffer, FRAME_HEADER_BYTES).set(new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength));
  return buffer;
}

export const browserRecordingSupported = (): boolean =>
  Boolean(navigator.mediaDevices?.getUserMedia) && typeof MediaRecorder !== "undefined";
export const recordingSupported = (): boolean => hostCaptureAvailable() || browserRecordingSupported();

function recorderMimeType(): string {
  for (const candidate of ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (MediaRecorder.isTypeSupported?.(candidate)) return candidate;
  }
  return "";
}

export function micErrorText(error: unknown): string {
  const value = error as { name?: string; code?: string; message?: string };
  // こちらで投げた文（録音中・非対応）はそのまま出す。
  if (error instanceof Error && error.name === "Error" && error.message) return error.message;
  if (value?.name === "SecurityError") return t("audio.micBlockedInFrame");
  if (value?.code === "capability_not_granted") return t("audio.micNotGranted");
  return t("audio.micDenied");
}

export async function uploadAudio(blob: Blob, filename: string): Promise<{ upload_id: string; filename: string }> {
  const form = new FormData();
  form.append("file", blob, filename);
  // content-type は境界文字列を含むのでブラウザに決めさせる。
  return api.upload("/uploads", form);
}

/** 録音 1 回ぶん。start() で録り始め、stop() が録れた音（無ければ null）を返す。 */
export interface Recording { stop(): Promise<File | null> }

export async function startRecording(): Promise<Recording> {
  // ControlDeck の中ではマイクを開けないので、ホストに開いてもらって PCM を受け取る。
  if (hostCaptureAvailable()) {
    const chunks: Int16Array[] = [];
    await startHostCapture((frame) => chunks.push(frame));
    return {
      async stop() {
        await stopHostCapture();
        const blob = pcmToWav(chunks, HOST_CAPTURE_RATE);
        return blob.size > 44 ? new File([blob], "recording.wav", { type: "audio/wav" }) : null;
      },
    };
  }
  if (!browserRecordingSupported()) throw new Error(t("audio.recordUnsupported"));
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const mimeType = recorderMimeType();
  const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (event) => { if (event.data?.size) chunks.push(event.data); };
  recorder.start();
  return {
    stop: () => new Promise<File | null>((resolve) => {
      recorder.onstop = () => {
        for (const track of stream.getTracks()) track.stop();
        // 端末ごとの録音形式の違い（iOS は webm を吐かず mp4 を吐く）は、サーバーが WAV に整えて吸収する。
        const type = recorder.mimeType || mimeType || "audio/webm";
        const blob = new Blob(chunks, { type });
        resolve(blob.size ? new File([blob], `recording.${type.includes("mp4") ? "m4a" : "webm"}`, { type }) : null);
      };
      try { recorder.stop(); } catch { resolve(null); }
    }),
  };
}
