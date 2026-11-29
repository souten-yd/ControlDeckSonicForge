import { getLocale, t } from "./i18n";

export function formatBytes(value: unknown): string {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  let size = bytes;
  while (size >= 1024 && index < units.length - 1) { size /= 1024; index += 1; }
  return `${size >= 10 || index === 0 ? Math.round(size) : size.toFixed(1)} ${units[index]}`;
}

/** 長さ。1 分未満は「3.5秒」、それ以上は「1:05」。 */
export function formatDuration(ms: unknown): string {
  const value = Number(ms);
  if (!Number.isFinite(value) || value <= 0) return "—";
  const seconds = value / 1000;
  if (seconds < 60) return t("fk.seconds", { n: seconds < 10 ? Math.round(seconds * 10) / 10 : Math.round(seconds) });
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

export function formatClock(ms: unknown): string {
  const total = Math.max(0, Math.floor(Number(ms || 0) / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(getLocale() === "ja" ? "ja-JP" : "en-US", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

/** 待ち時間の見込み。秒は丸めて「約 40 秒」「約 3 分」。 */
export function formatEta(seconds: unknown): string {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value < 0) return "";
  if (value < 90) return t("fk.etaSeconds", { n: Math.max(5, Math.round(value / 5) * 5) });
  return t("fk.etaMinutes", { n: Math.round(value / 60) });
}
