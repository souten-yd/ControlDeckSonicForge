import { getLocale, hasMessage, t } from "./i18n";

/** サーバー・ホストの失敗を、利用者の言葉 1 文にする。
 *
 *  符号（code）に辞書があればその文。無ければ、サーバーの文が画面の言語で書かれているときだけ
 *  そのまま出す。機械向けの英語・内部の例外文は出さず、汎用の文に符号を添える。
 *  Add-on は `error.<code>` を、キットは `fk.error.<code>` を登録する（Add-on 側が優先）。 */
const JAPANESE = /[぀-ヿ㐀-鿿]/;

const STATUS_CODE: Record<number, string> = { 404: "not_found", 409: "conflict", 413: "too_large", 422: "invalid_request" };

export function errorCode(error: unknown): string {
  if (!error) return "";
  if (typeof error === "string") return "";
  const value = error as { code?: unknown; status?: unknown };
  const code = typeof value.code === "string" ? value.code : "";
  if (code && !/^http_\d+$/.test(code)) return code;
  const status = Number(value.status);
  return STATUS_CODE[status] || code;
}

/** 中身を言わない符号。サーバーの文が画面の言語で書かれていれば、そちらのほうが役に立つ。 */
const VAGUE = new Set(["worker_failed", "internal_error", "invalid_request", "setup_failed", "conflict"]);

function readableMessage(error: unknown): string {
  const message = String((error as { message?: unknown })?.message || "").trim();
  if (!message || message.length > 300) return "";
  if (/traceback|exception|errno|\/[a-z_]+\/[a-z_]/i.test(message)) return "";
  return getLocale() === "en" ? (JAPANESE.test(message) ? "" : message) : (JAPANESE.test(message) ? message : "");
}

export function describeError(error: unknown): string {
  if (typeof error === "string") return error || t("fk.error.generic");
  const code = errorCode(error);
  const head = code.split(":")[0];
  const readable = readableMessage(error);
  if (readable && (!code || VAGUE.has(head))) return readable;
  for (const key of [`error.${code}`, `error.${head}`, `fk.error.${code}`, `fk.error.${head}`]) {
    if (code && hasMessage(key)) return t(key);
  }
  if (readable) return readable;
  return t("fk.error.generic") + (code ? t("fk.error.code", { code: head }) : "");
}

/** 利用者向けの 1 文とは別に、調べるための生の記録（エキスパートで見せる）。 */
export function errorDetail(error: unknown): string {
  if (!error || typeof error === "string") return "";
  const value = error as { code?: unknown; message?: unknown };
  return [value.code, value.message].filter((item) => typeof item === "string" && item).join(": ");
}
