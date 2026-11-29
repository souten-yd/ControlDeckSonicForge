import { useEffect, useRef, useState } from "react";
import { Button, describeError, Icon, Notice, t, useLocale } from "@forge/kit";
import { micErrorText, recordingSupported, startRecording, uploadAudio, type Recording } from "./audio";

export interface AudioSlot { uploadId: string; name: string }
export const emptySlot = (): AudioSlot => ({ uploadId: "", name: "" });

/** 音の入力。録音するか、端末のファイルを選ぶ。取り込んだ音はサーバーが WAV に整える。 */
export function AudioInput({ value, onChange, onUploaded }:
  { value: AudioSlot; onChange: (slot: AudioSlot) => void; onUploaded?: (slot: AudioSlot) => void }) {
  useLocale();
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const session = useRef<Recording | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  // 画面を離れるときにマイクを開いたままにしない。
  useEffect(() => () => { void session.current?.stop(); session.current = null; }, []);

  const accept = async (file: File) => {
    setBusy(true);
    setError("");
    try {
      const created = await uploadAudio(file, file.name || "audio");
      const slot = { uploadId: created.upload_id, name: created.filename || file.name };
      onChange(slot);
      onUploaded?.(slot);
    } catch (reason) {
      onChange(emptySlot());
      setError(describeError(reason));
    } finally {
      setBusy(false);
    }
  };
  const toggle = async () => {
    setError("");
    if (recording) {
      setRecording(false);
      const current = session.current;
      session.current = null;
      const file = await current?.stop();
      if (file) await accept(file);
      return;
    }
    try {
      session.current = await startRecording();
      setRecording(true);
    } catch (reason) {
      setError(micErrorText(reason));
    }
  };
  const status = busy ? t("audio.uploading") : recording ? t("audio.recording") : value.uploadId ? t("audio.ready", { name: value.name }) : "";
  return (
    <div className="fk-stack" data-gap="2" data-audio-input>
      <div className="fk-audio-in">
        <Button icon={recording ? "stop" : "mic"} data-recording={recording ? "true" : undefined} disabled={busy || !recordingSupported()} onClick={() => void toggle()}>
          {recording ? t("audio.recordStop") : t("audio.recordStart")}
        </Button>
        <Button icon="file" disabled={busy || recording} onClick={() => fileRef.current?.click()}>
          {t("audio.chooseFile")}
        </Button>
        <input ref={fileRef} type="file" hidden accept="audio/*,video/mp4,.m4a,.wav,.mp3,.ogg,.webm,.flac"
          onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void accept(file); }} />
      </div>
      {status && (
        <div className="fk-row" data-justify="between" role="status">
          <span className="fk-hint" style={value.uploadId && !busy && !recording ? { color: "var(--fk-ok)", fontWeight: 600 } : undefined}>
            {recording && <span className="fk-live-dot" style={{ display: "inline-block", marginRight: 6 }} />}
            {value.uploadId && !busy && !recording && <Icon name="check" style={{ width: 14, height: 14, verticalAlign: -2, marginRight: 4 }} />}
            {status}
          </span>
          {value.uploadId && !busy && !recording && <Button size="sm" variant="ghost" onClick={() => onChange(emptySlot())}>{t("audio.remove")}</Button>}
        </div>
      )}
      {!recordingSupported() && <p className="fk-hint">{t("audio.recordUnsupported")}</p>}
      {error && <Notice tone="danger">{error}</Notice>}
    </div>
  );
}
