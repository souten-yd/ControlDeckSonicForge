import { createStore } from "./store";

export type Locale = "ja" | "en";
export type Messages = Record<string, string>;

const dictionaries: Record<Locale, Messages> = { ja: {}, en: {} };
const localeStore = createStore<{ locale: Locale; fromHost: boolean }>({
  locale: (typeof navigator !== "undefined" && (navigator.language || "ja").toLowerCase().startsWith("en")) ? "en" : "ja",
  fromHost: false,
});

/** 辞書を足す。Add-on は自分の言葉を、キットは `fk.` で始まる共通の言葉を登録する。 */
export function registerMessages(messages: { ja: Messages; en: Messages }): void {
  Object.assign(dictionaries.ja, messages.ja);
  Object.assign(dictionaries.en, messages.en);
}

/** 日本語にあって英語に無い（またはその逆の）キー。ビルドの検査と試験で使う。 */
export function missingMessages(): { ja: string[]; en: string[] } {
  const ja = Object.keys(dictionaries.ja);
  const en = Object.keys(dictionaries.en);
  return {
    ja: en.filter((key) => !(key in dictionaries.ja)),
    en: ja.filter((key) => !(key in dictionaries.en)),
  };
}

export function hasMessage(key: string): boolean {
  return key in dictionaries.ja || key in dictionaries.en;
}

/** `{name}` を vars で埋める。無いキーはキーそのものを返す（空欄にしない）。 */
export function t(key: string, vars?: Record<string, string | number>): string {
  const locale = localeStore.get().locale;
  let text = dictionaries[locale][key] ?? dictionaries.ja[key] ?? key;
  if (vars) {
    for (const [name, value] of Object.entries(vars)) text = text.split(`{${name}}`).join(String(value));
  }
  return text;
}

export function getLocale(): Locale { return localeStore.get().locale; }
export function localeFromHost(): boolean { return localeStore.get().fromHost; }

export function setLocale(locale: string, options: { fromHost?: boolean } = {}): void {
  const next: Locale = locale === "en" ? "en" : "ja";
  localeStore.set({ locale: next, fromHost: Boolean(options.fromHost) });
  if (typeof document !== "undefined") document.documentElement.lang = next;
}

/** 言語が変わったら描き直すための hook。値そのものも返す。 */
export function useLocale(): Locale { return localeStore.use((state) => state.locale); }
export function onLocaleChange(listener: () => void): () => void { return localeStore.subscribe(listener); }
