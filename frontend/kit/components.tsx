import {
  useCallback, useEffect, useId, useLayoutEffect, useRef, useState,
  type ButtonHTMLAttributes, type InputHTMLAttributes, type MouseEvent as ReactMouseEvent,
  type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes,
} from "react";
import { describeError } from "./errors";
import { t, useLocale } from "./i18n";
import { Icon, type IconName } from "./icons";
import { createStore } from "./store";
import { describeWait, type WaitInfo } from "./waits";

/* ── エキスパート ─────────────────────────────────────────────────────────
   普段は使うものだけを見せ、細かい設定と実験的な機能はここで開く。
   保存は Add-on が prefs とつなぐ（`expertStore` を購読して書き、読んだ値を set する）。 */
export const expertStore = createStore<{ on: boolean }>({ on: false });
export const useExpert = (): boolean => expertStore.use((state) => state.on);
export const setExpert = (on: boolean): void => expertStore.set({ on });

export function ExpertSwitch({ compact = false }: { compact?: boolean }) {
  useLocale();
  const on = useExpert();
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={t("fk.expert")} title={t("fk.expertTitle")}
      className="fk-switch" data-fk-expert={on ? "on" : "off"} onClick={() => setExpert(!on)}>
      <span className="fk-switch-track" />
      {!compact && <span>{t("fk.expert")}</span>}
    </button>
  );
}

/** エキスパートが切のとき、隠している項目の名前を 1 行で知らせ、その場で開けるようにする。 */
export function ExpertHint({ items }: { items: string[] }) {
  const locale = useLocale();
  const on = useExpert();
  if (on || items.length === 0) return null;
  return (
    <div className="fk-expert-hint" data-fk-expert-hint>
      <p>{t("fk.expertHidden", { items: items.join(locale === "ja" ? "・" : ", ") })}</p>
      <Button variant="ghost" size="sm" onClick={() => setExpert(true)}>{t("fk.expertOpen")}</Button>
    </div>
  );
}

/** エキスパートのときだけ DOM に出す（切のときは hidden ではなく外す）。 */
export function ExpertOnly({ children, mark = true }: { children: ReactNode; mark?: boolean }) {
  useLocale();
  if (!useExpert()) return null;
  return (
    <div className="fk-expert-block fk-stack" data-fk-expert-block>
      {mark && <span className="fk-expert-mark">{t("fk.expertMark")}</span>}
      {children}
    </div>
  );
}

/* ── ボタン ─────────────────────────────────────────────────────────────── */
type ButtonVariant = "default" | "primary" | "ghost" | "danger" | "danger-solid";

export function Button({ variant = "default", size, block, icon, children, type = "button", ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: "sm"; block?: boolean; icon?: IconName }) {
  return (
    <button type={type} className="fk-btn" data-variant={variant} data-size={size} data-block={block ? "true" : undefined} {...props}>
      {icon && <Icon name={icon} />}
      {children}
    </button>
  );
}

/** 文字を出さない丸いボタン。label は必ず渡す（読み上げ名と title になる）。 */
export function IconButton({ label, icon, variant, attention, ...props }:
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label"> & { label: string; icon: IconName; variant?: "soft" | "primary"; attention?: boolean }) {
  return (
    <button type="button" title={label} {...props} aria-label={label} className="fk-icon-btn" data-variant={variant}>
      <Icon name={icon} />
      {attention && <span className="fk-attention" data-fk-attention />}
    </button>
  );
}

/* ── 入力 ───────────────────────────────────────────────────────────────── */
export function Field({ label, hint, action, children, htmlFor }:
  { label: ReactNode; hint?: ReactNode; action?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="fk-field">
      <div className="fk-field-head">
        {htmlFor ? <label className="fk-label" htmlFor={htmlFor}>{label}</label> : <span className="fk-label">{label}</span>}
        {action}
      </div>
      {children}
      {hint && <p className="fk-hint">{hint}</p>}
    </div>
  );
}

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input type="text" {...props} className="fk-input" />;
}
export function TextArea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={4} {...props} className="fk-textarea" />;
}
export interface Option<T extends string = string> { value: T; label: string; disabled?: boolean }
export function Select<T extends string = string>({ options, value, onChange, ...props }:
  Omit<SelectHTMLAttributes<HTMLSelectElement>, "onChange" | "value"> & { options: Option<T>[]; value: T; onChange: (value: T) => void }) {
  return (
    <select {...props} className="fk-select" value={value} onChange={(event) => onChange(event.target.value as T)}>
      {options.map((option) => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
    </select>
  );
}
export function Checkbox({ checked, onChange, children, disabled, id }:
  { checked: boolean; onChange: (checked: boolean) => void; children: ReactNode; disabled?: boolean; id?: string }) {
  return (
    <label className="fk-check">
      <input id={id} type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span>{children}</span>
    </label>
  );
}
export function Switch({ checked, onChange, label, disabled }:
  { checked: boolean; onChange: (checked: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} disabled={disabled} className="fk-switch" onClick={() => onChange(!checked)}>
      <span className="fk-switch-track" />
      <span>{label}</span>
    </button>
  );
}

/* ── チップ・タブ ───────────────────────────────────────────────────────── */
export interface Choice<T extends string | number = string> { value: T; label: string; icon?: IconName; disabled?: boolean }

/** 名前付きの選択肢（1 つ選ぶ）。生の数値や ID を打たせない所に使う。 */
export function Chips<T extends string | number>({ label, choices, value, onChange, disabled }:
  { label: string; choices: Choice<T>[]; value: T; onChange: (value: T) => void; disabled?: boolean }) {
  return (
    <div className="fk-chips" role="radiogroup" aria-label={label}>
      {choices.map((choice) => (
        <button key={String(choice.value)} type="button" role="radio" className="fk-chip" aria-checked={choice.value === value}
          disabled={disabled || choice.disabled} onClick={() => onChange(choice.value)}>
          {choice.icon && <Icon name={choice.icon} />}{choice.label}
        </button>
      ))}
    </div>
  );
}
/** 複数選べる選択肢。 */
export function ToggleChips<T extends string>({ label, choices, values, onChange, min = 0 }:
  { label: string; choices: Choice<T>[]; values: T[]; onChange: (values: T[]) => void; min?: number }) {
  return (
    <div className="fk-chips" role="group" aria-label={label}>
      {choices.map((choice) => {
        const on = values.includes(choice.value);
        return (
          <button key={choice.value} type="button" className="fk-chip" aria-pressed={on} disabled={choice.disabled}
            onClick={() => {
              const next = on ? values.filter((item) => item !== choice.value) : [...values, choice.value];
              if (next.length >= min) onChange(next);
            }}>
            {choice.label}
          </button>
        );
      })}
    </div>
  );
}

export function Tabs<T extends string>({ label, tabs, value, onChange, scroll }:
  { label: string; tabs: Choice<T>[]; value: T; onChange: (value: T) => void; scroll?: boolean }) {
  return (
    <div className="fk-tabs" role="group" aria-label={label} data-scroll={scroll ? "true" : undefined}>
      {tabs.map((tab) => (
        <button key={tab.value} type="button" aria-pressed={tab.value === value} onClick={() => onChange(tab.value)}>{tab.label}</button>
      ))}
    </div>
  );
}

export interface Purpose<T extends string = string> { id: T; label: string; icon: IconName; expert?: boolean; attention?: boolean }
/** 目的ごとの入口（絵 + 名前）。エキスパートだけの入口は破線で区別する。 */
export function PurposeBar<T extends string>({ label, items, value, onChange, hidden = [] }:
  { label: string; items: Purpose<T>[]; value: T; onChange: (value: T) => void; /** エキスパートで開く入口の名前。あれば、最後に「ほかの機能」の入口を出す。 */ hidden?: string[] }) {
  const locale = useLocale();
  const expert = useExpert();
  const active = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    // 帯の中だけを横へ送る（scrollIntoView はページの縦の位置まで動かすことがある）。
    const node = active.current;
    const box = node?.parentElement;
    if (node && box && box.scrollWidth > box.clientWidth) box.scrollLeft = node.offsetLeft - (box.clientWidth - node.offsetWidth) / 2;
  }, [value, items.length]);
  return (
    <div className="fk-purposes" role="group" aria-label={label}>
      {items.map((item) => (
        <button key={item.id} ref={item.id === value ? active : undefined} type="button" className="fk-purpose"
          aria-pressed={item.id === value} data-expert={item.expert ? "true" : undefined}
          data-attention={item.attention ? "true" : undefined} data-purpose={item.id} onClick={() => onChange(item.id)}>
          <Icon name={item.icon} />
          <span>{item.label}</span>
        </button>
      ))}
      {!expert && hidden.length > 0 && (
        // 隠した入口が「無くなった」と見えないよう、最後に 1 つだけ入口を残す。押すとエキスパートが入る。
        <button type="button" className="fk-purpose" data-more="true" data-fk-expert-more
          title={t("fk.expertMoreTitle", { items: hidden.join(locale === "ja" ? "・" : ", ") })} onClick={() => setExpert(true)}>
          <Icon name="more" />
          <span>{t("fk.expertMore")}</span>
        </button>
      )}
    </div>
  );
}

/* ── 面・並べ方 ─────────────────────────────────────────────────────────── */
export function Card({ children, tone, pad, ...props }: { children: ReactNode; tone?: "sunk"; pad?: "none" } & React.HTMLAttributes<HTMLDivElement>) {
  return <div {...props} className="fk-card" data-tone={tone} data-pad={pad}>{children}</div>;
}
export function Stack({ children, gap, ...props }: { children: ReactNode; gap?: 1 | 2 | 5 } & React.HTMLAttributes<HTMLDivElement>) {
  return <div {...props} className="fk-stack" data-gap={gap}>{children}</div>;
}
export function Row({ children, wrap, align, justify, ...props }:
  { children: ReactNode; wrap?: boolean; align?: "start"; justify?: "between" | "end" } & React.HTMLAttributes<HTMLDivElement>) {
  return <div {...props} className="fk-row" data-wrap={wrap ? "true" : undefined} data-align={align} data-justify={justify}>{children}</div>;
}
export function Section({ title, hint, action, children }: { title: ReactNode; hint?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="fk-section">
      <div className="fk-section-head">
        <div><h2 className="fk-h2">{title}</h2>{hint && <p className="fk-hint">{hint}</p>}</div>
        {action}
      </div>
      {children}
    </section>
  );
}
export function EmptyState({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="fk-empty"><p>{children}</p>{action && <div>{action}</div>}</div>;
}
export function Badge({ tone, children }: { tone?: "ok" | "warn" | "danger" | "accent"; children: ReactNode }) {
  return <span className="fk-badge" data-tone={tone}>{children}</span>;
}
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="fk-facts">
      {items.map(([key, value]) => [<dt key={`k-${key}`}>{key}</dt>, <dd key={`v-${key}`}>{value}</dd>])}
    </dl>
  );
}

/** 知らせ（失敗・注意・完了）。出口の操作を 1 つ以上添えられる。 */
export function Notice({ tone = "info", children, actions }:
  { tone?: "info" | "danger" | "warn" | "ok"; children: ReactNode; actions?: ReactNode }) {
  const icon = tone === "danger" ? "error" : tone === "warn" ? "warn" : tone === "ok" ? "check" : "info";
  return (
    <div className="fk-notice" data-tone={tone} role={tone === "danger" ? "alert" : "status"}>
      <Icon name={icon} />
      <div className="fk-notice-body">
        <div>{children}</div>
        {actions && <div className="fk-notice-actions">{actions}</div>}
      </div>
    </div>
  );
}
/** 失敗を利用者の言葉 1 文にして出す。error が空なら何も出さない。 */
export function ErrorNotice({ error, actions }: { error: unknown; actions?: ReactNode }) {
  useLocale();
  if (!error) return null;
  return <Notice tone="danger" actions={actions}>{describeError(error)}</Notice>;
}

/** 一覧の 1 行（設定・声・準備の行）。 */
export function ListItem({ title, sub, side, children, stack = true, align }:
  { title: ReactNode; sub?: ReactNode; side?: ReactNode; children?: ReactNode; stack?: boolean; align?: "start" }) {
  return (
    <div className="fk-list-item" data-stack={stack ? "true" : undefined} data-align={align}>
      <div className="fk-list-body">
        <div className="fk-list-title">{title}</div>
        {sub && <div className="fk-list-sub">{sub}</div>}
        {children}
      </div>
      {side && <div className="fk-list-side">{side}</div>}
    </div>
  );
}
export function List({ children }: { children: ReactNode }) {
  return <Card pad="none"><div className="fk-list">{children}</div></Card>;
}

/* ── 進捗・ジョブ ───────────────────────────────────────────────────────── */
export function Progress({ value, tone }: { value: number | null; tone?: "wait" }) {
  const indeterminate = value === null || !(value > 0);
  return (
    <div className="fk-track" data-indeterminate={indeterminate ? "true" : undefined} data-tone={tone}
      role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={indeterminate ? undefined : Math.round(value * 100)}>
      <i style={indeterminate ? undefined : { width: `${Math.round(Math.min(1, value) * 100)}%` }} />
    </div>
  );
}

/** 待ちの理由・順番・見込み。生の英語や enum は出さない。 */
export function WaitNotice({ wait }: { wait: WaitInfo }) {
  useLocale();
  const { reason, lines } = describeWait(wait);
  return (
    <div className="fk-wait" role="status" data-fk-wait={wait.reason || "unknown"}>
      <b>{reason}</b>
      {lines.map((line) => <span key={line}>{line}</span>)}
      <span>{t("fk.wait.cancelHint")}</span>
    </div>
  );
}

export type JobState = "queued" | "waiting" | "running" | "succeeded" | "failed" | "canceled";
export interface JobView {
  id: string;
  title: string;
  subtitle?: string;
  state: JobState;
  /** 0〜1。分からなければ null。 */
  progress: number | null;
  /** 実行中の段の説明（利用者の言葉になっているものだけ）。 */
  message?: string;
  wait?: WaitInfo | null;
  error?: unknown;
  cancelRequested?: boolean;
}
export const isActiveJob = (job: Pick<JobView, "state">): boolean => job.state === "queued" || job.state === "waiting" || job.state === "running";
const JOB_TONE: Record<JobState, "ok" | "warn" | "danger" | "accent" | undefined> = {
  queued: "accent", waiting: "warn", running: "accent", succeeded: "ok", failed: "danger", canceled: undefined,
};
export function JobBadge({ state }: { state: JobState }) {
  useLocale();
  return <Badge tone={JOB_TONE[state]}>{t(`fk.job.${state}`)}</Badge>;
}

/** ジョブ 1 件。実行中は進捗と中止、待ちは理由、失敗は 1 文と出口、を同じ形で出す。 */
export function JobCard({ job, onCancel, actions, compact }:
  { job: JobView; onCancel?: (id: string) => void; actions?: ReactNode; compact?: boolean }) {
  useLocale();
  const active = isActiveJob(job);
  return (
    <div className="fk-job" data-job-id={job.id} data-job-state={job.state}>
      <div className="fk-job-head">
        <span className="fk-job-title">{job.title}</span>
        <JobBadge state={job.state} />
        {active && onCancel && (
          <Button size="sm" disabled={job.cancelRequested} onClick={() => onCancel(job.id)}>
            {job.cancelRequested ? t("fk.cancelRequested") : t("fk.cancel")}
          </Button>
        )}
      </div>
      {job.subtitle && <p className="fk-job-sub">{job.subtitle}</p>}
      {active && <Progress value={job.state === "running" ? job.progress : null} tone={job.state === "waiting" ? "wait" : undefined} />}
      {job.state === "waiting" && job.wait && <WaitNotice wait={job.wait} />}
      {job.state === "running" && job.message && !compact && <p className="fk-hint" role="status">{job.message}</p>}
      {job.state === "failed" && <ErrorNotice error={job.error || { code: "worker_failed" }} actions={actions} />}
      {job.state !== "failed" && actions && <Row wrap>{actions}</Row>}
    </div>
  );
}

/** どの画面にいても見える、実行中の仕事の小さな帯。押すと状況へ行く。 */
export function MiniProgress({ job, count, onOpen, onCancel }:
  { job: JobView; count: number; onOpen: () => void; onCancel?: (id: string) => void }) {
  useLocale();
  const label = `${job.title} — ${t(`fk.job.${job.state}`)}${count > 1 ? ` (+${count - 1})` : ""}`;
  return (
    <div className="fk-mini" data-fk-mini role="status">
      <button type="button" className="fk-mini-body" onClick={onOpen} aria-label={`${label} / ${t("fk.activity")}`}>
        <span className="fk-mini-text">{label}</span>
        <Progress value={job.state === "running" ? job.progress : null} tone={job.state === "waiting" ? "wait" : undefined} />
      </button>
      {onCancel && <IconButton label={t("fk.cancel")} icon="close" disabled={job.cancelRequested} onClick={() => onCancel(job.id)} />}
    </div>
  );
}

/* ── メニュー（指に付いて出る） ─────────────────────────────────────────── */
export interface MenuItem { id: string; label: string; icon?: IconName; tone?: "danger"; disabled?: boolean; onSelect: () => void }

export function MenuButton({ label, items, icon = "more" }: { label: string; items: MenuItem[]; icon?: IconName }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const open = (event: ReactMouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    // 押した場所に出す。キーボードで開いたとき（座標 0,0）はボタンの位置に出す。
    const rect = event.currentTarget.getBoundingClientRect();
    const keyboard = event.clientX === 0 && event.clientY === 0;
    setAt({ x: keyboard ? rect.left : event.clientX, y: keyboard ? rect.bottom : event.clientY });
  };
  return (
    <>
      <IconButton label={label} icon={icon} aria-haspopup="menu" aria-expanded={at !== null} onClick={open} />
      {at && <MenuPopup at={at} items={items} onClose={() => setAt(null)} />}
    </>
  );
}

function MenuPopup({ at, items, onClose }: { at: { x: number; y: number }; items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<{ left: number; top: number; visibility: "hidden" | "visible" }>({ left: at.x, top: at.y, visibility: "hidden" });
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const rect = node.getBoundingClientRect();
    const margin = 8;
    const left = Math.max(margin, Math.min(at.x, window.innerWidth - rect.width - margin));
    const top = at.y + rect.height + margin > window.innerHeight ? Math.max(margin, at.y - rect.height) : at.y;
    setPosition({ left, top, visibility: "visible" });
    node.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
  }, [at.x, at.y]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  // 開いている <dialog> の中から開かれることがある。dialog は top layer なので、その中へ置かないと下に隠れる。
  return (
    <>
      <div className="fk-menu-scrim" onClick={(event) => { event.stopPropagation(); onClose(); }} />
      <div ref={ref} className="fk-menu" role="menu" style={position} data-fk-menu>
        {items.map((item) => (
          <button key={item.id} type="button" role="menuitem" data-tone={item.tone} data-menu-item={item.id} disabled={item.disabled}
            onClick={(event) => { event.stopPropagation(); onClose(); item.onSelect(); }}>
            {item.icon && <Icon name={item.icon} />}{item.label}
          </button>
        ))}
      </div>
    </>
  );
}

/* ── シート（PC は中央、携帯は下から） ──────────────────────────────────── */
export function Sheet({ open, onClose, title, children, footer, size, dismissible = true }:
  { open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode; size?: "lg"; dismissible?: boolean }) {
  useLocale();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  // onClose はインライン関数で渡されることが多い。依存に入れると親の描き直しのたびに開き直してしまう。
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  if (!open) return null;
  return (
    <dialog ref={ref} className="fk-sheet" data-size={size} aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); if (dismissible) closeRef.current(); }}
      onClick={(event) => { if (dismissible && event.target === ref.current) closeRef.current(); }}>
      <div className="fk-sheet-head">
        <h2 id={titleId}>{title}</h2>
        <IconButton label={t("fk.close")} icon="close" onClick={() => closeRef.current()} />
      </div>
      <div className="fk-sheet-body">{children}</div>
      {footer && <div className="fk-sheet-foot">{footer}</div>}
    </dialog>
  );
}

/* ── 確認と、画面内の短い知らせ ─────────────────────────────────────────── */
interface ConfirmRequest { title: string; body?: string; confirmLabel?: string; tone?: "danger" | "primary"; resolve: (value: boolean) => void }
interface Toast { id: number; text: string; tone?: "danger" }
const overlayStore = createStore<{ confirm: ConfirmRequest | null; toasts: Toast[] }>({ confirm: null, toasts: [] });
let toastSequence = 0;

/** 取り消せない操作の前に必ず挟む。`await confirmDialog(...)` が true のときだけ進める。 */
export function confirmDialog(request: Omit<ConfirmRequest, "resolve">): Promise<boolean> {
  return new Promise((resolve) => {
    overlayStore.get().confirm?.resolve(false);
    overlayStore.set({ confirm: { ...request, resolve } });
  });
}
/** 画面内の短い知らせ。終端（成功・失敗）にだけ使う。ホストの中ではホストの通知を優先する。 */
export function toast(text: string, tone?: "danger"): void {
  const id = ++toastSequence;
  overlayStore.set((state) => ({ toasts: [...state.toasts.slice(-2), { id, text, tone }] }));
  window.setTimeout(() => overlayStore.set((state) => ({ toasts: state.toasts.filter((item) => item.id !== id) })), 4200);
}

export function Overlays() {
  useLocale();
  const confirm = overlayStore.use((state) => state.confirm);
  const toasts = overlayStore.use((state) => state.toasts);
  const settle = useCallback((value: boolean) => {
    overlayStore.get().confirm?.resolve(value);
    overlayStore.set({ confirm: null });
  }, []);
  return (
    <>
      <Sheet open={confirm !== null} onClose={() => settle(false)} title={confirm?.title || ""}
        footer={<>
          <Button onClick={() => settle(false)}>{t("fk.back")}</Button>
          <Button variant={confirm?.tone === "primary" ? "primary" : "danger-solid"} data-fk-confirm onClick={() => settle(true)}>
            {confirm?.confirmLabel || t("fk.deleteConfirm")}
          </Button>
        </>}>
        {confirm?.body && <p className="fk-hint" style={{ fontSize: 14 }}>{confirm.body}</p>}
      </Sheet>
      {toasts.length > 0 && (
        <div className="fk-toasts" aria-live="polite">
          {toasts.map((item) => <div key={item.id} className="fk-toast" data-tone={item.tone}>{item.text}</div>)}
        </div>
      )}
    </>
  );
}

/* ── 成果物 ─────────────────────────────────────────────────────────────── */
/** 音は押されるまで取りに行かない（一覧を開いただけで全件を取得させない。iOS は preload を守らない）。 */
export function LazyAudio({ src, label }: { src: string; label?: string }) {
  useLocale();
  const [on, setOn] = useState(false);
  if (!on) return <Button size="sm" icon="play" data-fk-play onClick={(event) => { event.stopPropagation(); setOn(true); }}>{label || t("fk.play")}</Button>;
  return <audio className="fk-audio" controls autoPlay src={src} onClick={(event) => event.stopPropagation()} />;
}

export interface AssetView { id: string; title: string; tags: string[]; meta?: string; badge?: ReactNode }

export function AssetCard({ asset, media, menu, selecting, selected, onToggle }:
  { asset: AssetView; media?: ReactNode; menu?: MenuItem[]; selecting?: boolean; selected?: boolean; onToggle?: (id: string) => void }) {
  useLocale();
  return (
    <div className="fk-asset" data-asset-id={asset.id} aria-selected={selecting ? Boolean(selected) : undefined}
      data-selecting={selecting ? "true" : undefined} onClick={selecting ? () => onToggle?.(asset.id) : undefined}>
      <div className="fk-asset-head">
        {selecting && (
          <input type="checkbox" checked={Boolean(selected)} aria-label={asset.title} onChange={() => onToggle?.(asset.id)}
            onClick={(event) => event.stopPropagation()} style={{ width: 18, height: 18, marginTop: 2, accentColor: "var(--fk-accent)" }} />
        )}
        <div className="fk-asset-body">
          <div className="fk-asset-title">{asset.title}</div>
          <div className="fk-tags">
            {asset.badge}
            {asset.tags.map((tag) => <span key={tag}>{tag}</span>)}
          </div>
        </div>
        {!selecting && menu && menu.length > 0 && <MenuButton label={t("fk.more")} items={menu} />}
      </div>
      {media && <div className="fk-asset-media">{media}</div>}
      {asset.meta && <div className="fk-hint">{asset.meta}</div>}
    </div>
  );
}
export function AssetGrid({ children }: { children: ReactNode }) {
  return <div className="fk-grid" data-fk-asset-grid>{children}</div>;
}
/** 複数選択の帯。選んだ数と、まとめて行う操作。 */
export function SelectionBar({ count, onAll, onNone, children }: { count: number; onAll: () => void; onNone: () => void; children: ReactNode }) {
  useLocale();
  return (
    <div className="fk-selbar" data-fk-selection>
      <span>{t("fk.selectedCount", { n: count })}</span>
      <Button size="sm" variant="ghost" onClick={onAll}>{t("fk.selectAll")}</Button>
      <Button size="sm" variant="ghost" onClick={onNone} disabled={count === 0}>{t("fk.selectNone")}</Button>
      {children}
    </div>
  );
}

/* ── 殻 ─────────────────────────────────────────────────────────────────── */
export interface NavItem<T extends string = string> { id: T; label: string; icon: IconName; count?: number }

/** 画面の殻。上にタイトル・ナビ・エキスパート・設定、携帯ではナビが下のタブになる。 */
export function Shell<T extends string>({ title, nav, current, onNavigate, settingsActive, onSettings, settingsAttention, mini, children }:
  { title: string; nav: NavItem<T>[]; current: T | null; onNavigate: (id: T) => void; settingsActive: boolean; onSettings: () => void;
    settingsAttention?: boolean; mini?: ReactNode; children: ReactNode }) {
  useLocale();
  return (
    <div className="fk-shell" data-mini={mini ? "true" : undefined}>
      <header className="fk-header">
        <h1 className="fk-title">{title}</h1>
        <nav className="fk-nav" aria-label={title}>
          {nav.map((item) => (
            <button key={item.id} type="button" data-nav={item.id} aria-current={item.id === current ? "page" : undefined} onClick={() => onNavigate(item.id)}>
              <Icon name={item.icon} />
              <span>{item.label}</span>
              {item.count ? <span className="fk-count" aria-label={t("fk.job.activeCount", { n: item.count })}>{item.count}</span> : null}
            </button>
          ))}
        </nav>
        <span className="fk-grow" />
        <ExpertSwitch />
        <IconButton label={t("fk.settings")} icon="settings" data-nav="settings" aria-current={settingsActive ? "page" : undefined}
          attention={settingsAttention} onClick={onSettings} />
      </header>
      <main className="fk-main">{children}</main>
      {mini}
      <Overlays />
    </div>
  );
}
