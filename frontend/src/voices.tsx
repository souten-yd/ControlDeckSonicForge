import { useEffect, useState } from "react";
import {
  Button, Card, Checkbox, Chips, confirmDialog, createStore, EmptyState, ErrorNotice, ExpertOnly,
  Field, List, ListItem, MenuButton, Notice, Row, Section, Sheet, Stack, t, TextArea, TextInput, toast,
  useExpert, useLocale,
} from "@forge/kit";
import { api, encodeId, isSpeakableVoice, type Voice } from "./api";
import { AudioInput, emptySlot, type AudioSlot } from "./AudioInput";
import { IRODORI_COMPONENT, IRODORI_ENGINE } from "./constants";
import { speakForm } from "./forms";
import { SetupGate, useGated } from "./shared";
import { app, loadVoices } from "./state";

type VoiceMethod = "design" | "clone";
const sheet = createStore<{ open: boolean; onCreated: ((voice: Voice) => void) | null }>({ open: false, onCreated: null });
export function openVoiceSheet(onCreated?: (voice: Voice) => void): void { sheet.set({ open: true, onCreated: onCreated ?? null }); }

export function VoiceSheet() {
  useLocale();
  const open = sheet.use((state) => state.open);
  const expert = useExpert();
  const gated = useGated("speech.tts.synthesize", IRODORI_COMPONENT);
  const [method, setMethod] = useState<VoiceMethod>("design");
  const [name, setName] = useState("");
  const [instruction, setInstruction] = useState("");
  const [seed, setSeed] = useState("");
  const [reference, setReference] = useState<AudioSlot>(emptySlot());
  const [rights, setRights] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMethod("design"); setName(""); setInstruction(""); setSeed(""); setReference(emptySlot());
    setRights(false); setError(null);
  }, [open]);
  const close = () => sheet.set({ open: false, onCreated: null });

  const save = async () => {
    setError(null);
    const title = name.trim();
    if (!title) { setError(t("voice.needName")); return; }
    const recipe: Record<string, unknown> = {};
    if (method === "design") {
      if (!instruction.trim()) { setError(t("voice.needInstruction")); return; }
      recipe.design_instruction = instruction.trim();
      if (expert && seed.trim()) recipe.seed = Number(seed);
    } else {
      if (!reference.uploadId) { setError(t("voice.needReference")); return; }
      if (!rights) { setError(t("voice.needRights")); return; }
      recipe.reference_upload = reference.uploadId;
    }
    setSaving(true);
    try {
      const created = await api.post<Voice>("/voices", {
        name: title, source_type: method, languages: ["ja"], engine_id: IRODORI_ENGINE,
        recipe, rights_confirmed: method === "clone" && rights,
      });
      await loadVoices();
      const voice = app.get().voices.find((item) => item.id === created.id);
      toast(t("voice.saved"));
      const callback = sheet.get().onCreated;
      close();
      if (voice && isSpeakableVoice(voice)) callback?.(voice);
    } catch (reason) {
      setError(reason);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet open={open} onClose={close} title={t("voice.newTitle")} dismissible={!saving}
      footer={<>
        <Button onClick={close} disabled={saving}>{t("fk.back")}</Button>
        <Button variant="primary" disabled={saving || gated} data-voice-save onClick={() => void save()}>{t("fk.save")}</Button>
      </>}>
      <SetupGate capability="speech.tts.synthesize" component={IRODORI_COMPONENT} />
      <Field label={t("voice.method")} hint={t(`voice.kind.${method}.hint`)}>
        <Chips label={t("voice.method")} value={method} onChange={(value) => { setMethod(value); setError(null); }}
          choices={[{ value: "design", label: t("voice.kind.design") }, { value: "clone", label: t("voice.kind.clone") }]} />
      </Field>
      <p className="fk-hint">{t("speak.irodoriOnly")}</p>
      <Field label={t("voice.name")} htmlFor="voice-name">
        <TextInput id="voice-name" maxLength={120} value={name} placeholder={t("voice.namePlaceholder")} onChange={(event) => setName(event.target.value)} />
      </Field>
      {method === "design" && <>
        <Field label={t("voice.instruction")} htmlFor="voice-instruction">
          <TextArea id="voice-instruction" rows={3} maxLength={600} value={instruction} placeholder={t("voice.instructionPlaceholder")} onChange={(event) => setInstruction(event.target.value)} />
        </Field>
        <ExpertOnly>
          <Field label={t("adv.seed")} htmlFor="voice-seed" hint={t("voice.seedHint")}>
            <TextInput id="voice-seed" inputMode="numeric" value={seed} placeholder={t("adv.unset")} onChange={(event) => setSeed(event.target.value.replace(/[^0-9]/g, "").slice(0, 10))} />
          </Field>
        </ExpertOnly>
      </>}
      {method === "clone" && <>
        <Field label={t("voice.reference")} hint={t("voice.referenceHint")}>
          <AudioInput value={reference} onChange={setReference} />
        </Field>
        <Checkbox checked={rights} onChange={setRights}>{t("voice.rights")}</Checkbox>
      </>}
      <ErrorNotice error={error} />
    </Sheet>
  );
}

/** 作る → 声。保存した声の一覧と、新しい声を作る入口。 */
export function VoicesPanel({ onUse }: { onUse: () => void }) {
  useLocale();
  const voices = app.use((state) => state.voices);
  const loaded = app.use((state) => state.voicesLoaded);
  const [error, setError] = useState<unknown>(null);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [bulkFailure, setBulkFailure] = useState<{ deleted: number; failed: number } | null>(null);
  const chosen = voices.filter((voice) => selected.has(voice.id));
  const stopSelecting = () => { setSelecting(false); setSelected(new Set()); setBulkFailure(null); };
  const setChecked = (id: string, checked: boolean) => setSelected((current) => {
    const next = new Set(current);
    if (checked) next.add(id);
    else next.delete(id);
    return next;
  });
  const deleteVoice = async (id: string) => {
    await api.del(`/voices/${encodeId(id)}`);
    if (speakForm.get().voiceId === id) speakForm.set({ voiceId: "" });
    // A failed refresh must not bring a successfully deleted voice back into the visible list.
    app.set((state) => ({ voices: state.voices.filter((voice) => voice.id !== id) }));
  };
  const remove = async (voice: Voice) => {
    if (!(await confirmDialog({ title: t("voice.deleteTitle", { name: voice.name }), body: t("voice.deleteBody") }))) return;
    setError(null);
    try {
      await deleteVoice(voice.id);
      await loadVoices();
      toast(t("voice.deleted"));
    } catch (reason) { setError(reason); }
  };
  const removeChosen = async () => {
    if (busy || chosen.length === 0) return;
    const ids = chosen.map((voice) => voice.id);
    if (!(await confirmDialog({ title: t("voice.bulkTitle", { n: ids.length }), body: t("voice.bulkBody") }))) return;
    setBusy(true);
    setBulkFailure(null);
    let deleted = 0;
    try {
      const failed = new Set<string>();
      for (const id of ids) {
        try { await deleteVoice(id); deleted += 1; }
        catch { failed.add(id); }
      }
      await loadVoices();
      if (failed.size > 0) {
        setSelected(failed);
        setBulkFailure({ deleted, failed: failed.size });
      } else {
        stopSelecting();
        toast(t("voice.bulkDeleted", { n: deleted }));
      }
    } finally { setBusy(false); }
  };
  const use = (voice: Voice) => { speakForm.set({ voiceId: voice.id, language: "ja" }); onUse(); };
  return (
    <Stack gap={5}>
      <SetupGate capability="speech.tts.synthesize" component={IRODORI_COMPONENT} />
      <Section title={t("voice.title")} hint={t("voice.hint")}
        action={<Row wrap>
          {(selecting || voices.length > 0) && <Button size="sm" aria-pressed={selecting} disabled={busy} data-voice-select
            onClick={() => { setError(null); if (selecting) stopSelecting(); else setSelecting(true); }}>
            {selecting ? t("voice.cancelSelection") : t("fk.select")}
          </Button>}
          <Button variant="primary" icon="plus" size="sm" data-new-voice disabled={selecting} onClick={() => openVoiceSheet()}>{t("voice.new")}</Button>
        </Row>}>
        {selecting && <Row wrap justify="end">
          <Button size="sm" icon="trash" variant="danger" disabled={busy || chosen.length === 0} data-voice-bulk-delete onClick={() => void removeChosen()}>
            {busy ? t("voice.bulkWorking") : t("voice.bulkAction", { n: chosen.length })}
          </Button>
        </Row>}
        {bulkFailure && <Notice tone="danger">{t("voice.bulkFailure", bulkFailure)}</Notice>}
        {voices.length === 0 ? (
          <EmptyState action={<Button variant="primary" icon="plus" onClick={() => openVoiceSheet()}>{t("voice.new")}</Button>}>
            {loaded ? t("voice.empty") : t("fk.loading")}
          </EmptyState>
        ) : (
          <List>
            {voices.map((voice) => (
              <ListItem key={voice.id} title={selecting ? <Checkbox checked={selected.has(voice.id)} disabled={busy}
                onChange={(checked) => setChecked(voice.id, checked)}><span style={{ overflowWrap: "anywhere" }}>{voice.name}</span></Checkbox> : voice.name}
                sub={<>
                  {t(`voice.kind.${voice.source_type}`)} · {(voice.languages || []).map((id) => (id === "ja" || id === "en" ? t(`language.${id}`) : id)).join(" / ")}
                  {!isSpeakableVoice(voice) && <> · <span data-retired-voice>{t("voice.retainedUnavailable")}</span></>}
                </>}
                side={selecting ? undefined : <>
                  {isSpeakableVoice(voice) && <Button size="sm" icon="speak" data-use-voice={voice.id} onClick={() => use(voice)}>{t("voice.use")}</Button>}
                  <MenuButton label={t("fk.more")} items={[{ id: "delete", label: t("fk.delete"), icon: "trash", tone: "danger", onSelect: () => void remove(voice) }]} />
                </>} />
            ))}
          </List>
        )}
        <ErrorNotice error={error} />
      </Section>
      <Card tone="sunk"><p className="fk-hint">{t("voice.rightsNote")}</p></Card>
    </Stack>
  );
}
