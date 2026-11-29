import { setLocale } from "./i18n";
import { applySafeArea, applyTheme, type HostTheme } from "./theme";

/** ControlDeck のブラウザ橋（backend/app/addons/bridge.py の METHOD_CAPABILITY と同じ名前）。
 *  ここに無い名前はホストが 422 で断る。複数形の `host.files.export` は存在しない。 */
export const HOST_METHODS = [
  "host.context.get", "host.theme.get", "host.route.open", "host.route.sync", "host.title.set",
  "host.file.pick", "host.file.export", "host.project.pick", "host.job.open", "host.job.subscribe",
  "host.notification.show", "host.permission.has", "host.busy.set",
  "host.audio.record.start", "host.audio.record.stop",
] as const;
export type HostMethod = (typeof HOST_METHODS)[number];

export interface HostError { code: string; message?: string }
type Listener = (data: any) => void;

export interface HostBridge {
  /** 親の枠の中で開かれている（ホストの橋を待つ）か。単体表示なら false。 */
  readonly embedded: boolean;
  /** 橋が繋がっているか。 */
  isConnected(): boolean;
  /** 後続の通信に付ける session nonce（繋がるまでは空）。 */
  nonce(): string;
  /** 橋が繋がる（または単体表示と分かる）まで待つ。 */
  ready: Promise<boolean>;
  call<T = unknown>(method: HostMethod, params?: Record<string, unknown>): Promise<T>;
  /** ホストの知らせ（locale.changed / theme.changed / visibility.changed / session.updated / audio.frame …）と、
   *  キットが足す `connected`。 */
  on(event: string, listener: Listener): () => void;
  setBusy(busy: boolean): void;
  setTitle(title: string): void;
  syncRoute(path: string): void;
  /** 終端の知らせだけに使う（成功・失敗）。進捗には使わない。 */
  notify(message: string, level: "success" | "error" | "info", dedupeKey?: string): void;
  /** ControlDeck 側の書き出し先を選んでもらう。選ぶのをやめたら null。 */
  pickExportTarget(suggestedName: string, mimeType?: string): Promise<string | null>;
}

/** ピッカーを閉じただけの合図。失敗として見せない。 */
export function isPickerDismissal(error: unknown): boolean {
  const value = error as { code?: unknown; message?: unknown } | string | null;
  const text = typeof value === "string" ? value : `${value?.code ?? ""} ${value?.message ?? ""}`;
  return /cancel|dismiss|abort/i.test(text);
}

/** 書き出し先に渡す名前。ホストは空・`/`・`\` を断る。 */
export function safeExportName(name: string, fallback: string): string {
  const cleaned = String(name || "").replace(/[\\/\u0000-\u001f]/g, "_").trim().slice(0, 128);
  return cleaned && cleaned !== "." && cleaned !== ".." ? cleaned : fallback;
}

export function connectHost(options: { title: string; standaloneGraceMs?: number }): HostBridge {
  const dom = typeof window !== "undefined" && typeof document !== "undefined";
  const embedded = dom && window.parent !== window;
  const listeners = new Map<string, Set<Listener>>();
  const pending = new Map<string, { resolve: (value: any) => void; reject: (error: HostError) => void }>();
  let port: MessagePort | null = null;
  let nonce = "";
  let sequence = 0;
  let busy = false;
  let lastRoute = "";
  let settle: (value: boolean) => void = () => {};
  const ready = new Promise<boolean>((resolve) => { settle = resolve; });

  const emit = (event: string, data: unknown) => {
    for (const listener of [...(listeners.get(event) ?? [])]) {
      try { listener(data); } catch (error) { console.error("[forge-kit] host listener failed", event, error); }
    }
  };

  const call = <T,>(method: HostMethod, params: Record<string, unknown> = {}): Promise<T> => {
    if (!port) return Promise.reject({ code: "bridge_unavailable" } satisfies HostError);
    const id = `forge-${++sequence}`;
    return new Promise<T>((resolve, reject) => {
      pending.set(id, { resolve, reject });
      port!.postMessage({ id, method, params, session_nonce: nonce });
    });
  };

  const bridge: HostBridge = {
    embedded,
    isConnected: () => port !== null,
    nonce: () => nonce,
    ready,
    call,
    on(event, listener) {
      if (!listeners.has(event)) listeners.set(event, new Set());
      listeners.get(event)!.add(listener);
      return () => { listeners.get(event)?.delete(listener); };
    },
    setBusy(value) {
      if (busy === value || !port) return;
      busy = value;
      void call("host.busy.set", { busy: value }).catch(() => { busy = !value; });
    },
    setTitle(title) { if (port) void call("host.title.set", { title: title.slice(0, 80) }).catch(() => {}); },
    syncRoute(path) {
      if (!port || path === lastRoute) return;
      lastRoute = path;
      void call("host.route.sync", { path }).catch(() => {});
    },
    notify(message, level, dedupeKey) {
      if (!port) return;
      const params: Record<string, unknown> = { title: options.title.slice(0, 80), message: message.slice(0, 300), level };
      if (dedupeKey) params.dedupe_key = dedupeKey;
      void call("host.notification.show", params).catch(() => {});
    },
    async pickExportTarget(suggestedName, mimeType) {
      const params: Record<string, unknown> = { suggested_name: safeExportName(suggestedName, "export") };
      if (mimeType) params.mime_type = mimeType;
      try {
        const grant = await call<{ grant_id?: string; export_grant_id?: string }>("host.file.export", params);
        return grant?.grant_id || grant?.export_grant_id || null;
      } catch (error) {
        if (isPickerDismissal(error)) return null;
        throw error;
      }
    },
  };

  if (!dom) { settle(false); return bridge; }

  window.addEventListener("message", (event: MessageEvent) => {
    let expected = location.origin;
    try { if (document.referrer) expected = new URL(document.referrer).origin; } catch { /* 単体表示 */ }
    if (event.source !== window.parent || event.origin !== expected) return;
    if (event.data?.type !== "control-deck-host.connected" || !event.ports[0]) return;
    port?.close();
    port = event.ports[0];
    nonce = String(event.data.session_nonce || "");
    const theme = (event.data.theme || {}) as HostTheme;
    applyTheme(theme);
    if (theme.locale === "ja" || theme.locale === "en") setLocale(theme.locale, { fromHost: true });
    port.onmessage = (message: MessageEvent) => {
      const value = message.data;
      if (value?.type === "response" && typeof value.id === "string") {
        const waiter = pending.get(value.id);
        if (!waiter) return;
        pending.delete(value.id);
        if (value.ok) waiter.resolve(value.result);
        else waiter.reject(value.error || { code: "bridge_error" });
        return;
      }
      if (value?.type !== "event") return;
      const data = value.data || {};
      if (value.event === "locale.changed" && (data.locale === "ja" || data.locale === "en")) setLocale(data.locale, { fromHost: true });
      if (value.event === "theme.changed") {
        applyTheme(data as HostTheme);
        if (data.locale === "ja" || data.locale === "en") setLocale(data.locale, { fromHost: true });
      }
      if (value.event === "safe_area.changed") applySafeArea(data);
      if (value.event === "session.updated" && typeof data.session_nonce === "string") nonce = data.session_nonce;
      emit(String(value.event), data);
    };
    port.start?.();
    document.documentElement.dataset.bridge = "ready";
    bridge.setTitle(options.title);
    settle(true);
    emit("connected", { theme });
  });

  if (embedded) {
    window.parent.postMessage({ type: "control-deck-addon.connect", bridge_version: "1.0" }, "*");
    // ホストのプロキシの下でなければ（検証用の枠など）、橋を少し待ってから単体として進む。
    // プロキシの下では nonce が無いと通信できないので、橋が来るまで待ち続ける。
    if (!location.pathname.startsWith("/addon-frame/")) {
      setTimeout(() => settle(port !== null), options.standaloneGraceMs ?? 1200);
    }
  } else {
    document.documentElement.dataset.bridge = "standalone";
    settle(false);
  }
  return bridge;
}
