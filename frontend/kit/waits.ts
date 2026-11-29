import { hasMessage, t } from "./i18n";
import { formatEta } from "./format";

/** GPU などの順番待ち。ホストの Resource Broker が返す形（RequestStatus）と、
 *  Add-on の中の待ち（`local_queue`）を同じ形で受ける。生の英語や enum は画面に出さない。 */
export interface WaitInfo {
  reason?: string | null;
  queue_position?: number | null;
  eta_sec?: number | null;
  eta_confidence?: "measured" | "estimated" | "low" | null;
  /** 場所をふさいでいる相手（owner の文字列）。 */
  blocking?: string[] | null;
}

function ownerLabel(owner: string): string {
  const value = owner.toLowerCase();
  if (/media-?forge/.test(value)) return t("fk.owner.media");
  if (/sonic-?forge/.test(value)) return t("fk.owner.sonic");
  if (/llm|llama|ollama|gateway|model|strata|radiance|maya/.test(value)) return t("fk.owner.llm");
  return t("fk.owner.other");
}

export function describeWait(wait: WaitInfo): { reason: string; lines: string[] } {
  const key = `fk.wait.${wait.reason || "unknown"}`;
  const reason = hasMessage(key) ? t(key) : t("fk.wait.unknown");
  const lines: string[] = [];
  if (typeof wait.queue_position === "number" && wait.queue_position >= 1) {
    lines.push(t("fk.wait.position", { n: wait.queue_position }));
  }
  if (typeof wait.eta_sec === "number" && wait.eta_sec >= 0) {
    const eta = formatEta(wait.eta_sec);
    lines.push(t(wait.eta_confidence === "measured" ? "fk.wait.eta" : "fk.wait.etaRough", { eta }));
  }
  const owners = [...new Set((wait.blocking || []).map(ownerLabel))];
  if (owners.length) lines.push(t("fk.wait.blocking", { owners: owners.join(getSeparator()) }));
  return { reason, lines };
}

function getSeparator(): string { return t("fk.owner.other") === "another job" ? ", " : "・"; }
