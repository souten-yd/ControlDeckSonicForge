import { useSyncExternalStore } from "react";

/** 小さな外部ストア。画面の外（通信・ホストの知らせ）からも書けるようにするため React の state に置かない。 */
export interface Store<T> {
  get(): T;
  set(next: Partial<T> | ((current: T) => Partial<T>)): void;
  subscribe(listener: () => void): () => void;
  /** 選んだ値が変わったときだけ描き直す。selector は同じ入力に同じ参照を返すこと。 */
  use<S>(selector: (state: T) => S): S;
}

export function createStore<T extends object>(initial: T): Store<T> {
  let state = initial;
  const listeners = new Set<() => void>();
  const get = () => state;
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  };
  return {
    get,
    subscribe,
    set(next) {
      const patch = typeof next === "function" ? next(state) : next;
      let changed = false;
      for (const key of Object.keys(patch) as (keyof T)[]) {
        if (!Object.is(state[key], patch[key])) { changed = true; break; }
      }
      if (!changed) return;
      state = { ...state, ...patch };
      for (const listener of [...listeners]) listener();
    },
    use(selector) {
      return useSyncExternalStore(subscribe, () => selector(state), () => selector(state));
    },
  };
}
