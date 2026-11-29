import { createStore, type Store } from "./store";

/** 画面の好み（エキスパート・最後の画面など）の保存。
 *
 *  埋め込みの枠は不透明 origin で動くので localStorage は例外になり、何も覚えない。
 *  保存先は Add-on のサーバー（SonicForge は REST、MediaForge は preferences.get/set）で、
 *  ここは「読む・書く」の 2 つの関数だけを受け取る。読めない・書けないときも画面は既定値で動く。 */
export interface Prefs<T extends object> extends Store<T> {
  /** 最初の読み込みが済むまで待つ（失敗しても解決する）。 */
  ready: Promise<void>;
  /** サーバーに保存できているか。false なら「この画面を開いている間だけ」。 */
  persistent(): boolean;
  /** サーバーから読み直す（橋が後から繋がったときなど）。 */
  reload(): Promise<void>;
}

export function createPrefs<T extends object>(options: {
  defaults: T;
  load: () => Promise<Partial<T> | null | undefined>;
  save: (value: T) => Promise<unknown>;
  debounceMs?: number;
}): Prefs<T> {
  const store = createStore<T>({ ...options.defaults });
  let persistent = true;
  let timer = 0;
  let loaded = false;
  const dirty = new Set<keyof T>();

  const pull = async () => {
    try {
      const value = await options.load();
      if (value && typeof value === "object") {
        const patch: Partial<T> = {};
        for (const key of Object.keys(options.defaults) as (keyof T)[]) {
          // 読み込みを待つ間に触った項目は、触った値を優先する。
          if (dirty.has(key)) continue;
          const incoming = (value as Partial<T>)[key];
          if (incoming !== undefined && typeof incoming === typeof options.defaults[key]) patch[key] = incoming;
        }
        baseSet(patch);
      }
      persistent = true;
    } catch {
      persistent = false;
    }
    loaded = true;
    if (dirty.size) flushSoon();
  };

  const flush = async () => {
    dirty.clear();
    try { await options.save(store.get()); persistent = true; }
    catch { persistent = false; }
  };
  const flushSoon = () => {
    clearTimeout(timer);
    timer = setTimeout(() => { void flush(); }, options.debounceMs ?? 400) as unknown as number;
  };

  const baseSet = store.set;
  const prefs: Prefs<T> = {
    ...store,
    set(next) {
      const patch = typeof next === "function" ? next(store.get()) : next;
      for (const key of Object.keys(patch) as (keyof T)[]) dirty.add(key);
      baseSet(patch);
      if (loaded) flushSoon();
    },
    ready: Promise.resolve(),
    persistent: () => persistent,
    reload: pull,
  };
  prefs.ready = pull();
  return prefs;
}
