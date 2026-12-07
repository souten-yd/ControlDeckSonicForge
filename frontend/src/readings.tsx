import { useEffect, useRef, useState } from "react";
import {
  Badge, Button, Card, Checkbox, confirmDialog, createStore, describeError, ErrorNotice, Facts, Field, List, ListItem, Row, Section, Select,
  Stack, t, TextArea, TextInput, toast, useExpert, useLocale,
} from "@forge/kit";
import { api, encodeId } from "./api";

/* 読みの辞書。共通（common）はいつもかかり、プロジェクトの辞書は読み上げのときに選ぶ。 */
export interface ReadingDictionary { id: string; name: string; count: number }
export interface ReadingEntry { term: string; reading: string; note?: string }
export const COMMON_DICTIONARY = "common";
const ID_PATTERN = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export const readingsStore = createStore<{ dictionaries: ReadingDictionary[]; loaded: boolean }>({ dictionaries: [], loaded: false });

export async function loadReadings(): Promise<void> {
  try {
    const data = await api.get<{ dictionaries: ReadingDictionary[] }>("/readings");
    readingsStore.set({ dictionaries: data.dictionaries || [], loaded: true });
  } catch { readingsStore.set({ loaded: true }); }
}

/** 辞書 1 つの中身と操作の画面。 */
function DictionaryEditor({ id, onChanged }: { id: string; onChanged: () => void }) {
  useLocale();
  const [entries, setEntries] = useState<ReadingEntry[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [term, setTerm] = useState("");
  const [reading, setReading] = useState("");
  const [note, setNote] = useState("");
  const expert = useExpert();
  const load = async () => {
    try { const data = await api.get<{ entries: ReadingEntry[] }>(`/readings/${encodeId(id)}`); setEntries(data.entries || []); setError(null); }
    catch (reason) { setError(reason); }
  };
  useEffect(() => { setEntries(null); void load(); }, [id]);
  const add = async () => {
    if (!term.trim() || !reading.trim()) { setError(t("readings.needBoth")); return; }
    try {
      const body: Record<string, string> = { term: term.trim(), reading: reading.trim() };
      if (note.trim()) body.note = note.trim();
      await api.post(`/readings/${encodeId(id)}/entries`, body);
      setTerm(""); setReading(""); setNote(""); setError(null);
      await load(); onChanged();
    } catch (reason) { setError(reason); }
  };
  const remove = async (entryTerm: string) => {
    try { await api.post(`/readings/${encodeId(id)}/entries/delete`, { term: entryTerm }); await load(); onChanged(); }
    catch (reason) { setError(reason); }
  };
  return (
    <Stack data-readings-entries={id}>
      {entries && entries.length === 0 && <p className="fk-hint">{t("readings.empty")}</p>}
      {entries && entries.length > 0 && (
        <List>
          {entries.map((entry) => (
            <ListItem key={entry.term} title={<Row><b>{entry.term}</b><span>→ {entry.reading}</span></Row>} sub={expert ? entry.note : undefined}
              side={<Button size="sm" variant="ghost" icon="trash" aria-label={t("fk.delete")} onClick={() => void remove(entry.term)}>{t("fk.delete")}</Button>} />
          ))}
        </List>
      )}
      <div className="fk-cols">
        <Field label={t("readings.term")} htmlFor="readings-term"><TextInput id="readings-term" maxLength={200} value={term} onChange={(event) => setTerm(event.target.value)} /></Field>
        <Field label={t("readings.reading")} htmlFor="readings-reading" hint={t("readings.readingHint")}><TextInput id="readings-reading" maxLength={400} value={reading} onChange={(event) => setReading(event.target.value)} /></Field>
      </div>
      {expert && <Field label={t("readings.note")} htmlFor="readings-note"><TextInput id="readings-note" maxLength={400} value={note} onChange={(event) => setNote(event.target.value)} /></Field>}
      <ErrorNotice error={error} />
      <Row><Button variant="primary" icon="plus" data-readings-add onClick={() => void add()}>{t("readings.add")}</Button></Row>
    </Stack>
  );
}

/** JSON を貼る・ファイルで選ぶ → 取り込み。 */
function ImportBox({ target, onDone }: { target: string; onDone: (id: string) => void }) {
  useLocale();
  const [text, setText] = useState("");
  const [replace, setReplace] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const picker = useRef<HTMLInputElement>(null);
  const pick = async (file: File | undefined) => { if (file) setText(await file.text()); };
  const run = async () => {
    let data: unknown;
    try { data = JSON.parse(text); } catch { setError(t("readings.badJson")); return; }
    if (!data || typeof data !== "object") { setError(t("readings.badJson")); return; }
    try {
      const done = await api.post<{ id: string; imported: number; count: number }>(`/readings/${encodeId(target)}/import`, { data, replace });
      toast(t("readings.imported", { n: done.imported }));
      setText(""); setError(null); onDone(done.id);
    } catch (reason) { setError(reason); }
  };
  return (
    <Stack data-readings-import>
      <Field label={t("readings.import")} hint={t("readings.importHint")}>
        <TextArea rows={4} className="fk-textarea fk-mono" value={text} placeholder='{"readings":[{"term":"…","reading":"…"}]}' onChange={(event) => setText(event.target.value)} />
      </Field>
      <input ref={picker} type="file" accept=".json,application/json" hidden onChange={(event) => { void pick(event.target.files?.[0]); event.target.value = ""; }} />
      <Checkbox checked={replace} onChange={setReplace}>{t("readings.replace")}</Checkbox>
      <ErrorNotice error={error} />
      <Row wrap>
        <Button icon="file" onClick={() => picker.current?.click()}>{t("readings.pickFile")}</Button>
        <Button variant="primary" disabled={!text.trim()} onClick={() => void run()}>{t("readings.importRun")}</Button>
      </Row>
    </Stack>
  );
}

/** 設定の「読みの辞書」。 */
export function ReadingsSection() {
  useLocale();
  const dictionaries = readingsStore.use((state) => state.dictionaries);
  const [selected, setSelected] = useState(COMMON_DICTIONARY);
  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { void loadReadings(); }, []);
  const create = async () => {
    const id = newId.trim();
    if (!ID_PATTERN.test(id)) { setError(t("readings.badId")); return; }
    try {
      await api.post("/readings", { id, name: newName.trim() || id });
      setNewId(""); setNewName(""); setError(null); setSelected(id); await loadReadings();
    } catch (reason) { setError(reason); }
  };
  const destroy = async (id: string) => {
    if (!(await confirmDialog({ title: t("readings.deleteTitle"), body: t("readings.deleteBody") }))) return;
    try { await api.del(`/readings/${encodeId(id)}`); if (selected === id) setSelected(COMMON_DICTIONARY); await loadReadings(); }
    catch (reason) { toast(describeError(reason), "danger"); }
  };
  const current = dictionaries.find((item) => item.id === selected);
  return (
    <Section title={t("readings.title")} hint={t("readings.hint")} data-readings>
      <List>
        {dictionaries.map((item) => (
          <ListItem key={item.id} title={<Row>{item.name}{item.id === COMMON_DICTIONARY && <Badge tone="accent">{t("readings.common")}</Badge>}</Row>}
            sub={t("readings.count", { n: item.count })}
            side={<>
              <Button size="sm" variant={item.id === selected ? "primary" : "default"} data-readings-open={item.id} onClick={() => setSelected(item.id)}>{t("readings.open")}</Button>
              {item.id !== COMMON_DICTIONARY && <Button size="sm" variant="ghost" icon="trash" aria-label={t("fk.delete")} onClick={() => void destroy(item.id)}>{t("fk.delete")}</Button>}
            </>} />
        ))}
      </List>
      <Card>
        <Stack>
          <h3 className="fk-h3">{current?.name || selected}</h3>
          <DictionaryEditor id={selected} onChanged={() => void loadReadings()} />
        </Stack>
      </Card>
      <Card>
        <Stack>
          <h3 className="fk-h3">{t("readings.create")}</h3>
          <div className="fk-cols">
            <Field label={t("readings.newId")} htmlFor="readings-new-id" hint={t("readings.newIdHint")}><TextInput id="readings-new-id" maxLength={64} value={newId} onChange={(event) => setNewId(event.target.value)} /></Field>
            <Field label={t("readings.newName")} htmlFor="readings-new-name"><TextInput id="readings-new-name" maxLength={80} value={newName} onChange={(event) => setNewName(event.target.value)} /></Field>
          </div>
          <ErrorNotice error={error} />
          <Row><Button onClick={() => void create()}>{t("readings.createRun")}</Button></Row>
        </Stack>
      </Card>
      <Card><ImportBox target={selected} onDone={(id) => { setSelected(id); void loadReadings(); }} /></Card>
    </Section>
  );
}

/* ── 読み上げの検査の結果 ─────────────────────────────────────────────── */
interface Candidate { term: string; reading: string; heard?: string }
interface Attempt { seed?: number; verdict?: string; similarity?: number }
export interface SpeechCheck {
  verdict?: string; similarity?: number; length_ratio?: number; asr_text?: string; expected_kana?: string; heard_kana?: string; asr_sec?: number;
  attempts?: Attempt[]; dictionary_candidates?: Candidate[]; reason?: string; trimmed_head_sec?: number | null; runaway?: boolean;
}
const VERDICT_TONE: Record<string, "ok" | "warn" | "danger" | undefined> = { ok: "ok", misread: "warn", contaminated: "warn", truncated: "warn", garbled: "danger" };
const VERDICTS = ["ok", "misread", "contaminated", "truncated", "garbled", "unavailable"];

function CandidateRow({ candidate }: { candidate: Candidate }) {
  useLocale();
  const dictionaries = readingsStore.use((state) => state.dictionaries);
  const [reading, setReading] = useState(candidate.reading);
  const [dictionary, setDictionary] = useState(COMMON_DICTIONARY);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (!readingsStore.get().loaded) void loadReadings(); }, []);
  const add = async () => {
    if (!reading.trim()) return;
    try {
      await api.post(`/readings/${encodeId(dictionary)}/entries`, { term: candidate.term, reading: reading.trim() });
      setDone(true); setError(null); void loadReadings();
    } catch (reason) { setError(reason); }
  };
  return (
    <div data-candidate={candidate.term} style={{ display: "grid", gap: 6 }}>
      <Row wrap>
        <b>{candidate.term}</b><span>→</span>
        <TextInput aria-label={t("readings.reading")} style={{ flex: "1 1 8em", minWidth: 0 }} value={reading} disabled={done} onChange={(event) => setReading(event.target.value)} />
      </Row>
      {candidate.heard ? <span className="fk-hint">{t("check.heard", { heard: candidate.heard })}</span> : null}
      <Row wrap>
        {done ? <Badge tone="ok">{t("check.added")}</Badge> : (
          <>
            <Select aria-label={t("check.dictionary")} value={dictionary} onChange={setDictionary}
              options={(dictionaries.length ? dictionaries : [{ id: COMMON_DICTIONARY, name: t("readings.common"), count: 0 }]).map((item) => ({ value: item.id, label: item.name }))} />
            <Button size="sm" data-candidate-add disabled={!reading.trim()} onClick={() => void add()}>{t("check.addToDictionary")}</Button>
          </>
        )}
      </Row>
      <ErrorNotice error={error} />
    </div>
  );
}

/** 判定と近さは常に。詳しい中身は開いたとき（エキスパートでは最初から開く）。 */
export function SpeechCheckView({ check }: { check: SpeechCheck | undefined | null }) {
  useLocale();
  const expert = useExpert();
  if (!check || typeof check !== "object" || !check.verdict) return null;
  const verdict = VERDICTS.includes(check.verdict) ? check.verdict : "unavailable";
  const retries = Math.max(0, (check.attempts?.length ?? 1) - 1);
  const percent = typeof check.similarity === "number" ? Math.round(check.similarity * 100) : null;
  const candidates = check.dictionary_candidates ?? [];
  return (
    <div data-speech-check={verdict} style={{ display: "grid", gap: 8 }}>
      <Row wrap>
        <Badge tone={VERDICT_TONE[verdict]}>{t(`check.verdict.${verdict}`)}</Badge>
        {verdict !== "unavailable" && percent !== null && <span className="fk-hint">{t("check.similarity", { n: percent })}</span>}
        {retries > 0 && <span className="fk-hint">{t("check.retries", { n: retries })}</span>}
        {typeof check.trimmed_head_sec === "number" && <span className="fk-hint" data-check-trimmed>{t("check.trimmed", { n: check.trimmed_head_sec.toFixed(1) })}</span>}
      </Row>
      {verdict === "unavailable" && <p className="fk-hint">{t("check.unavailableHint")}</p>}
      {(check.asr_text || candidates.length > 0) && (
        <details open={expert || candidates.length > 0}>
          <summary className="fk-hint">{t("check.details")}</summary>
          <Stack gap={2}>
            {check.asr_text ? <Facts items={[[t("check.asrText"), check.asr_text]]} /> : null}
            {candidates.length > 0 && <p className="fk-hint">{t("check.candidates")}</p>}
            {candidates.map((candidate) => <CandidateRow key={candidate.term} candidate={candidate} />)}
          </Stack>
        </details>
      )}
    </div>
  );
}

/** 辞書を使ったときの印（エキスパート向けの短い一覧）。 */
export function AppliedReadings({ applied }: { applied: unknown }) {
  useLocale();
  if (!useExpert() || !Array.isArray(applied) || applied.length === 0) return null;
  return (
    <details className="fk-hint"><summary>{t("check.applied", { n: applied.length })}</summary>
      <ul>{applied.map((item: { term?: string; reading?: string; dictionary?: string }, index) => <li key={index}>{item.term} → {item.reading}（{item.dictionary}）</li>)}</ul>
    </details>
  );
}

/** 読み上げフォームの選択。common 以外の辞書を複数選ぶ。 */
export function ReadingDictionaryPicker({ value, onChange }: { value: string[]; onChange: (value: string[]) => void }) {
  useLocale();
  const dictionaries = readingsStore.use((state) => state.dictionaries).filter((item) => item.id !== COMMON_DICTIONARY);
  useEffect(() => { void loadReadings(); }, []);
  return (
    <Field label={t("readings.pick")} hint={dictionaries.length ? t("readings.pickHint") : t("readings.pickNone")}>
      <Stack gap={1}>
        {dictionaries.map((item) => (
          <Checkbox key={item.id} checked={value.includes(item.id)} onChange={(on) => onChange(on ? [...value, item.id] : value.filter((id) => id !== item.id))}>
            {item.name}（{t("readings.count", { n: item.count })}）
          </Checkbox>
        ))}
      </Stack>
    </Field>
  );
}
