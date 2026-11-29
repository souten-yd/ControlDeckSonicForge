import { connectHost, createPrefs, createRestTransport } from "@forge/kit";
import type { WaitInfo } from "@forge/kit";

export const host = connectHost({ title: "SonicForge" });
/** SonicForge は REST（/addon/v1）。キットの Transport の形に包んで使う。 */
export const api = createRestTransport({ prefix: "/addon/v1", host });

export interface Job {
  id: string;
  task: string;
  state: "queued" | "running" | "succeeded" | "failed" | "canceled";
  progress: number;
  result: {
    message?: string; wait?: WaitInfo; asset_id?: string; text?: string; language?: string;
    segments?: { start?: number; end?: number; start_ms?: number; end_ms?: number; text?: string }[];
    [key: string]: unknown;
  };
  error_code: string | null;
  error_message: string | null;
  cancel_requested: boolean;
  summary?: string;
  created_at: string | null;
  updated_at: string | null;
}
export interface Asset {
  id: string; kind: string; mime_type: string; size_bytes: number; sha256: string;
  duration_ms: number | null; sample_rate: number | null; channels: number | null;
  job_id: string | null; task?: string | null; title?: string; created_at: string | null;
  metadata?: Record<string, unknown>;
  provenance?: { operation?: string; engine_id?: string; model_id?: string; model_license_id?: string; parameters?: Record<string, any>; qa?: unknown } | null;
}
export interface Voice {
  id: string; name: string; source_type: string; languages: string[]; engine_id: string | null;
  recipe: Record<string, unknown>; rights_confirmed: boolean; created_at: string | null;
}
export interface Capability { id: string; state: string; reason?: string | null; reason_code?: string | null; features?: Record<string, unknown> }
export interface Capabilities { api_version?: string; service?: { id?: string; version?: string; state?: string }; capabilities: Capability[] }
export interface SetupStatus { state: string; components: { id: string; state: string }[] }
export interface ModelCatalog { tasks: { task: string; engine: string; installed: boolean; models: { id: string; installed: boolean }[]; engines?: { id: string; installed: boolean; models: { id: string }[] }[] }[] }
export interface TtsPreferences { engine_id: string; gpt_sovits_model_id: string | null; gpt_sovits_voice_id: string | null }
export interface TtsModel { id: string; name: string; license_id?: string; size_bytes?: number | null; built_in: boolean; active: boolean; has_reference?: boolean }
export interface TtsSample { id: string; name: string; language: string; source_url: string; terms_url: string; credit: string; reference_text: string; install_mode: "local_file" | "managed_download"; installed_voice_id: string | null }
export interface SetupPlan { profile: string; backend?: string; platform?: string; free_bytes?: number; required_bytes_estimate?: number; warnings?: string[]; blockers?: string[] }
export interface Credentials { huggingface_token_set: boolean; gated_models: { repo: string; component: string; url: string }[] }
export interface DeliveryProfile { id: string; label: string; extension: string; mime_type: string; purpose: string }

export interface UiPrefs { expert: boolean; purpose: string; locale: string; localization_batch: string }

/** 画面の好み。localStorage ではなくサーバーに置く（埋め込みの枠は不透明 origin で、ブラウザには何も残せない）。 */
export const prefs = createPrefs<UiPrefs>({
  defaults: { expert: false, purpose: "speak", locale: "", localization_batch: "" },
  load: async () => {
    await host.ready;
    return api.get<UiPrefs>("/ui/preferences");
  },
  save: (value) => api.put("/ui/preferences", value),
});

export const encodeId = (id: string): string => encodeURIComponent(id);
export const assetContentUrl = (id: string): string => api.url(`/assets/${encodeId(id)}/content`);

/** 共通の要求の形（/tasks）。詳細を触っていなければ既定値のまま送る。 */
export interface CommonOptions { quality: string; format: string; sampleRate: string; channels: string; seed: string; device: string; model: string; profile: string; projectGrant: string }
export const defaultCommon = (): CommonOptions => ({ quality: "balanced", format: "wav", sampleRate: "", channels: "", seed: "", device: "auto", model: "", profile: "", projectGrant: "" });

export function commonParts(options: CommonOptions, engine: string | null = null) {
  const number = (value: string) => (value !== "" && Number.isFinite(Number(value)) ? Number(value) : null);
  return {
    profile: options.profile.trim() || "default",
    quality: options.quality || "balanced",
    output: { format: options.format || "wav", sample_rate: number(options.sampleRate), channels: number(options.channels) },
    routing: { engine, model: options.model || null, device: options.device || "auto" },
    seed: number(options.seed),
    project_output_grant: options.projectGrant || null,
  };
}
