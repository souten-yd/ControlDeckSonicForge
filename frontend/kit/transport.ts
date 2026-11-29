import type { HostBridge } from "./host";

/** 通信の失敗。Add-on ごとの方式（REST / WebSocket の RPC）の違いをここで 1 つの形にそろえる。 */
export class ForgeError extends Error {
  code: string;
  status: number;
  constructor(code: string, message: string, status = 0) {
    super(message);
    this.name = "ForgeError";
    this.code = code;
    this.status = status;
  }
}

/** 画面が通信に使う口。SonicForge は REST、MediaForge は WebSocket の RPC を同じ形で包む。 */
export interface Transport {
  request<T = any>(path: string, init?: { method?: string; json?: unknown; body?: BodyInit; signal?: AbortSignal }): Promise<T>;
  get<T = any>(path: string): Promise<T>;
  post<T = any>(path: string, json?: unknown): Promise<T>;
  put<T = any>(path: string, json?: unknown): Promise<T>;
  del<T = any>(path: string): Promise<T>;
  upload<T = any>(path: string, form: FormData): Promise<T>;
  text(path: string): Promise<string>;
  /** `<audio src>` やダウンロードのリンクに使う URL。 */
  url(path: string): string;
  /** WebSocket の URL と、ホストのプロキシを通るときのサブプロトコル。 */
  socket(path: string): { url: string; protocols?: string[] };
  /** ホストのプロキシの下にいて、まだ nonce が無い（繋げない）か。 */
  blocked(): boolean;
}

/** `/addon-frame/<id>/…` の下で開かれていれば、その 2 段を API の頭に付ける。 */
export function proxyRoot(): string {
  if (typeof location === "undefined") return "";
  return location.pathname.startsWith("/addon-frame/")
    ? "/" + location.pathname.split("/").filter(Boolean).slice(0, 2).join("/")
    : "";
}

function toError(status: number, data: any): ForgeError {
  const detail = data?.detail ?? data?.error ?? data;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    return new ForgeError(String(detail.code || `http_${status}`), String(detail.message || ""), status);
  }
  if (Array.isArray(detail)) {
    // FastAPI の 422。どの欄が悪いかだけを拾う。
    const first = detail[0] || {};
    const message = String(first.msg || "").replace(/^Value error, /, "");
    const matched = /^([a-z][a-z0-9_]{2,63}): (.+)$/s.exec(message);
    return new ForgeError(matched ? matched[1] : "invalid_request", matched ? matched[2] : message, status);
  }
  return new ForgeError(`http_${status}`, typeof detail === "string" ? detail : "", status);
}

export function createRestTransport(options: { prefix: string; host: HostBridge }): Transport {
  const root = proxyRoot();
  const base = `${root}${options.prefix}`;
  const headers = (extra?: Record<string, string>) => {
    const value = new Headers(extra);
    const nonce = options.host.nonce();
    if (root && nonce) value.set("X-Control-Deck-Bridge-Session", nonce);
    return value;
  };
  const send = async (path: string, init: { method?: string; json?: unknown; body?: BodyInit; signal?: AbortSignal } = {}) => {
    const request: RequestInit = { method: init.method || "GET", signal: init.signal };
    if (init.json !== undefined) {
      request.headers = headers({ "content-type": "application/json" });
      request.body = JSON.stringify(init.json);
    } else {
      request.headers = headers();
      if (init.body !== undefined) request.body = init.body;
    }
    if (root) request.credentials = "include";
    try {
      return await fetch(`${base}${path}`, request);
    } catch (error) {
      if ((error as Error)?.name === "AbortError") throw error;
      throw new ForgeError("network", "", 0);
    }
  };
  const transport: Transport = {
    async request(path, init) {
      const response = await send(path, init);
      const text = await response.text();
      let data: any = {};
      try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text.slice(0, 300) }; }
      if (!response.ok) throw toError(response.status, data);
      return data;
    },
    get: (path) => transport.request(path),
    post: (path, json) => transport.request(path, { method: "POST", json: json ?? {} }),
    put: (path, json) => transport.request(path, { method: "PUT", json: json ?? {} }),
    del: (path) => transport.request(path, { method: "DELETE" }),
    upload: (path, form) => transport.request(path, { method: "POST", body: form }),
    async text(path) {
      const response = await send(path);
      if (!response.ok) throw toError(response.status, {});
      return response.text();
    },
    url: (path) => `${base}${path}`,
    socket(path) {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const url = `${proto}://${location.host}${root}${path}`;
      const nonce = options.host.nonce();
      return root ? { url, protocols: [`control-deck-bridge.${nonce}`] } : { url };
    },
    blocked: () => Boolean(root) && !options.host.nonce(),
  };
  return transport;
}

export interface EventSocket {
  isOpen(): boolean;
  /** 画面へ戻ったとき・nonce が変わったときに呼ぶ。死んだ接続を捨てて張り直す。 */
  revive(force?: boolean): void;
  close(): void;
}

/** サーバの知らせを受ける WebSocket。切れたら間隔を伸ばしながら張り直す。
 *  判断と間隔は ControlDeck 本体の src/lib/liveConnection.ts に合わせてある。 */
export function createEventSocket(options: {
  transport: Transport;
  path: string;
  onMessage: (value: any) => void;
  onOpen?: () => void;
  onState?: (open: boolean) => void;
}): EventSocket {
  const RETURN_GRACE_MS = 11_000;
  const REVIVE_THROTTLE_MS = 3_000;
  let socket: WebSocket | null = null;
  let timer = 0;
  let attempt = 0;
  let lastMessageAt = Date.now();
  let lastReviveAt = 0;
  let closed = false;

  const delay = (count: number) => (count <= 0 ? 300 : Math.min(8000, 1000 * 2 ** (count - 1)));
  const schedule = () => {
    window.clearTimeout(timer);
    if (closed || document.hidden) return;
    timer = window.setTimeout(connect, delay(attempt++));
  };
  const drop = () => {
    if (!socket) return;
    socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null;
    try { socket.close(); } catch { /* 既に閉じている */ }
    socket = null;
    options.onState?.(false);
  };
  function connect() {
    if (closed) return;
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return;
    if (options.transport.blocked()) return;
    window.clearTimeout(timer);
    const target = options.transport.socket(options.path);
    let next: WebSocket;
    try { next = target.protocols ? new WebSocket(target.url, target.protocols) : new WebSocket(target.url); }
    catch { schedule(); return; }
    socket = next;
    next.onopen = () => { attempt = 0; lastMessageAt = Date.now(); options.onState?.(true); options.onOpen?.(); };
    next.onmessage = (event) => {
      lastMessageAt = Date.now();
      if (typeof event.data !== "string") return;
      let value: unknown;
      try { value = JSON.parse(event.data); } catch { return; }
      options.onMessage(value);
    };
    next.onerror = () => {};
    next.onclose = () => { if (socket === next) { socket = null; options.onState?.(false); schedule(); } };
  }
  const revive = (force = false) => {
    if (closed || document.visibilityState !== "visible") return;
    if (options.transport.blocked()) return;
    const now = Date.now();
    if (!force && now - lastReviveAt < REVIVE_THROTTLE_MS) return;
    lastReviveAt = now;
    if (!force && socket && socket.readyState === WebSocket.CONNECTING) return;
    // 別のアプリから戻ると、OS が経路を切っても OPEN のまま残る。しばらく何も届いていなければ捨てる。
    if (!force && socket && socket.readyState === WebSocket.OPEN && now - lastMessageAt < RETURN_GRACE_MS) return;
    drop();
    window.clearTimeout(timer);
    attempt = 0;
    connect();
  };
  const onSignal = () => revive();
  document.addEventListener("visibilitychange", onSignal);
  window.addEventListener("pageshow", onSignal);
  window.addEventListener("online", onSignal);
  window.addEventListener("focus", onSignal);
  connect();
  return {
    isOpen: () => socket !== null && socket.readyState === WebSocket.OPEN,
    revive,
    close() {
      closed = true;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onSignal);
      window.removeEventListener("pageshow", onSignal);
      window.removeEventListener("online", onSignal);
      window.removeEventListener("focus", onSignal);
      drop();
    },
  };
}
