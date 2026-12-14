import { useEffect, useState } from "react";
import {
  AssetCard, AssetGrid, Badge, Button, Card, Checkbox, Chips, describeError, EmptyState, ErrorNotice, errorDetail, ExpertHint,
  ExpertOnly, ExpertSwitch, Facts, Field, formatBytes, formatDateTime, formatDuration, getLocale, hasMessage, IconButton, JobBadge, JobCard,
  LazyAudio, List, ListItem, localeFromHost, Notice, PurposeBar, Row, Section, Select, SelectionBar, setLocale, Sheet, Stack, t, TextInput,
  toast, useExpert, useLocale,
} from "@forge/kit";
import { api, assetContentUrl, encodeId, host, prefs, type Asset, type DeliveryProfile, type SetupPlan } from "./api";
import { BatchPanel } from "./batch";
import { ACEMUSIC_SITE, ACEMUSIC_TERMS, DELETE_MAX, DOWNLOAD_MAX, LIBRARY_FILTERS, PURPOSES, SETUP_COMPONENTS, SETUP_PROFILES, STABILITY_TERMS, SUPERTONIC_TERMS, type PurposeId } from "./constants";
import { MusicForm, SfxForm, SpeakForm, TranscribeForm } from "./forms";
import { ChatPanel, MeetingPanel } from "./live";
import { PipelinePanel } from "./pipeline";
import { assetMenu, assetTags, assetTitle, confirmDeleteAssets } from "./shared";
import {
  app, cancelJob, downloadAssets, isActive, jobError, jobView, loadAssets, loadCapabilities, loadCredentials, loadJobs, loadSetup,
  navigate, reloadAll, setupNeededFor, startSetup, taskLabel,
} from "./state";
import { AppliedReadings, ReadingsSection, SpeechCheckView, type SpeechCheck } from "./readings";
import { VoicesPanel } from "./voices";

/* ── 作る ───────────────────────────────────────────────────────────────── */
export function setPurpose(purpose: PurposeId): void {
  app.set({ purpose });
  prefs.set({ purpose });
}

export function CreateView() {
  useLocale();
  const purpose = app.use((state) => state.purpose);
  const expert = useExpert();
  const attention = app.use((state) => PURPOSES.filter((item) => setupNeededFor(state, item.capability) !== null).map((item) => item.id).join(","));
  const visible = PURPOSES.filter((item) => expert || !item.expert);
  // エキスパートを切ったときに、エキスパートだけの入口に取り残されないようにする。
  useEffect(() => { if (!visible.some((item) => item.id === purpose)) setPurpose("speak"); }, [expert, purpose]);
  return (
    <Stack gap={5}>
      <Stack gap={2}>
        <PurposeBar label={t("purpose.label")} value={purpose} onChange={setPurpose}
          hidden={PURPOSES.filter((item) => item.expert).map((item) => t(`purpose.${item.id}`))}
          items={visible.map((item) => ({ id: item.id, label: t(`purpose.${item.id}`), icon: item.icon, expert: item.expert, attention: attention.split(",").includes(item.id) }))} />
        <p className="fk-hint" style={{ padding: "0 4px" }} data-purpose-summary>{t(`purpose.${purpose}.summary`)}</p>
      </Stack>
      {purpose === "speak" && <SpeakForm />}
      {purpose === "voices" && <VoicesPanel onUse={() => setPurpose("speak")} />}
      {purpose === "transcribe" && <TranscribeForm />}
      {purpose === "sfx" && <SfxForm />}
      {purpose === "music" && <MusicForm />}
      {purpose === "meeting" && <MeetingPanel />}
      {purpose === "chat" && <ChatPanel />}
      {purpose === "batch" && <BatchPanel />}
      {purpose === "pipeline" && <PipelinePanel />}
    </Stack>
  );
}

/* ── ライブラリ ─────────────────────────────────────────────────────────── */
export function LibraryView() {
  useLocale();
  const assets = app.use((state) => state.assets);
  const loaded = app.use((state) => state.assetsLoaded);
  const loading = app.use((state) => state.assetsLoading);
  const error = app.use((state) => state.assetsError);
  const cursor = app.use((state) => state.libraryCursor);
  const filter = app.use((state) => state.libraryFilter);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  // 消えた素材を選んだままにしない。数だけ残ると、押しても何も起きない。
  const present = new Set(assets.map((asset) => asset.id));
  const chosen = [...selected].filter((id) => present.has(id));
  const toggle = (id: string) => setSelected((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const stop = () => { setSelecting(false); setSelected(new Set()); };
  const removeChosen = async () => { if (await confirmDeleteAssets(chosen.slice(0, DELETE_MAX))) stop(); };
  const download = () => {
    if (chosen.length > DOWNLOAD_MAX) { toast(t("library.downloadTooMany", { n: DOWNLOAD_MAX }), "danger"); return; }
    downloadAssets(chosen);
  };
  return (
    <Stack>
      <Row justify="between" align="start">
        <Chips label={t("library.filter")} value={filter} onChange={(id) => { app.set({ libraryFilter: id, assets: [], assetsLoaded: false, libraryCursor: null }); void loadAssets(); }}
          choices={LIBRARY_FILTERS.map((item) => ({ value: item.id as string, label: t(`library.filter.${item.id}`) }))} />
        <Row>
          <Button size="sm" aria-pressed={selecting} data-select-toggle onClick={() => (selecting ? stop() : setSelecting(true))}>{selecting ? t("fk.selectDone") : t("fk.select")}</Button>
          <IconButton label={t("fk.refresh")} icon="refresh" onClick={() => void loadAssets()} />
        </Row>
      </Row>
      {selecting && (
        <SelectionBar count={chosen.length} onAll={() => setSelected(new Set(assets.map((asset) => asset.id)))} onNone={() => setSelected(new Set())}>
          <Button size="sm" icon="download" disabled={chosen.length === 0} data-bulk-download onClick={download}>{t("fk.download")}</Button>
          <Button size="sm" icon="trash" variant="danger" disabled={chosen.length === 0} data-bulk-delete onClick={() => void removeChosen()}>{t("fk.delete")}</Button>
        </SelectionBar>
      )}
      {error ? <ErrorNotice error={error} actions={<Button size="sm" onClick={() => void loadAssets()}>{t("fk.retry")}</Button>} /> : null}
      {!loaded && !error && <p className="fk-hint" role="status">{t("fk.loading")}</p>}
      {loaded && assets.length === 0 && (
        <EmptyState action={<Button variant="primary" onClick={() => navigate("create")}>{t("library.emptyAction")}</Button>}>{t("library.empty")}</EmptyState>
      )}
      <AssetGrid>
        {assets.map((asset) => (
          <AssetCard key={asset.id} asset={{ id: asset.id, title: assetTitle(asset), tags: assetTags(asset) }}
            media={asset.mime_type?.startsWith("audio/") ? <LazyAudio src={assetContentUrl(asset.id)} /> : undefined}
            menu={assetMenu(asset)} selecting={selecting} selected={selected.has(asset.id)} onToggle={toggle} />
        ))}
      </AssetGrid>
      {loaded && cursor && <Button block disabled={loading} data-load-more onClick={() => void loadAssets({ append: true })}>{loading ? t("fk.loading") : t("fk.loadMore")}</Button>}
    </Stack>
  );
}

/* ── 状況 ───────────────────────────────────────────────────────────────── */
export function ActivityView() {
  useLocale();
  const jobs = app.use((state) => state.jobs);
  const loaded = app.use((state) => state.jobsLoaded);
  const error = app.use((state) => state.jobsError);
  const expert = useExpert();
  const active = jobs.filter(isActive);
  const done = jobs.filter((job) => !isActive(job));
  return (
    <Stack gap={5}>
      <Section title={t("activity.running")} action={<IconButton label={t("fk.refresh")} icon="refresh" onClick={() => void loadJobs()} />}>
        {error ? <ErrorNotice error={error} actions={<Button size="sm" onClick={() => void loadJobs()}>{t("fk.retry")}</Button>} /> : null}
        {!loaded && !error && <p className="fk-hint" role="status">{t("fk.loading")}</p>}
        {loaded && active.length === 0 && <EmptyState>{t("activity.noneRunning")}</EmptyState>}
        {active.map((job) => <Card key={job.id}><JobCard job={jobView(job)} onCancel={(id) => void cancelJob(id)} /></Card>)}
      </Section>
      {done.length > 0 && (
        <Section title={t("activity.history")} hint={t("activity.historyHint")}>
          <List>
            {done.map((job) => {
              const assetId = typeof job.result?.asset_id === "string" ? job.result.asset_id : "";
              const view = jobView(job);
              return (
                <ListItem key={job.id} title={<Row><span className="sf-clamp" style={{ flex: "1 1 0", minWidth: 0 }}>{job.summary || view.title}</span><JobBadge state={view.state} /></Row>}
                  sub={<>{view.title} · {formatDateTime(job.updated_at || job.created_at)}{expert ? <span className="fk-mono"> · {job.id}</span> : null}</>}
                  side={assetId && job.state === "succeeded" ? <Button size="sm" onClick={() => app.set({ detailAssetId: assetId })}>{t("fk.details")}</Button> : undefined}>
                  {job.state === "failed" && <div className="fk-hint" style={{ color: "var(--fk-danger)" }}>{describeError(jobError(job))}</div>}
                  {job.state === "failed" && expert && errorDetail(jobError(job)) && (
                    <details className="fk-hint"><summary>{t("result.rawError")}</summary><pre className="fk-pre">{errorDetail(jobError(job))}</pre></details>
                  )}
                  {job.state === "succeeded" && Boolean(job.result?.speech_check) && <SpeechCheckView check={job.result.speech_check as SpeechCheck} />}
                  {job.state === "succeeded" && <AppliedReadings applied={job.result?.readings_applied} />}
                  {job.state === "succeeded" && typeof job.result?.text === "string" && !assetId && <div className="fk-hint sf-clamp">{job.result.text}</div>}
                </ListItem>
              );
            })}
          </List>
        </Section>
      )}
    </Stack>
  );
}

/* ── 設定 ───────────────────────────────────────────────────────────────── */
type SetupTone = "ok" | "warn" | "danger" | undefined;
function componentState(id: string): { label: string; tone: SetupTone; available: boolean; known: boolean } {
  const state = app.get();
  if (!state.setup) return { label: t(state.setupError ? "setup.state.unavailable" : "setup.state.checking"), tone: undefined, available: false, known: false };
  const value = state.setup.components.find((item) => item.id === id)?.state || "missing";
  if (value === "available") return { label: t("setup.state.available"), tone: "ok", available: true, known: true };
  if (value === "installing" || value === "preparing") return { label: t("setup.state.preparing"), tone: "warn", available: false, known: true };
  if (value === "error" || value === "failed") return { label: t("setup.state.failed"), tone: "danger", available: false, known: true };
  return { label: t("setup.state.required"), tone: "warn", available: false, known: true };
}

function HuggingFaceToken({ component }: { component: string }) {
  useLocale();
  const credentials = app.use((state) => state.credentials);
  const [token, setToken] = useState("");
  const gated = (credentials?.gated_models || []).filter((item) => item.component === component);
  if (!gated.length) return null;
  const save = async (value: string) => {
    try { app.set({ credentials: await api.put("/setup/credentials", { huggingface_token: value }) }); setToken(""); toast(t(value ? "setup.tokenSaved" : "setup.tokenCleared")); }
    catch (error) { toast(describeError(error), "danger"); }
  };
  // Hugging Face が gate している配布物は、ライセンス同意だけでは降りてこない。同意したアカウントのトークンが要る。
  return (
    <Notice tone="warn">
      <b>{t("setup.token")}</b>
      <div className="fk-hint">{t("setup.tokenHint")}</div>
      {gated.map((model) => <div key={model.repo}><a href={model.url} target="_blank" rel="noreferrer noopener">{t("setup.tokenModelPage", { repo: model.repo })}</a></div>)}
      <Row wrap style={{ marginTop: 8 }}>
        <div style={{ flex: "1 1 160px", minWidth: 0 }}>
          <TextInput type="password" autoComplete="off" value={token} aria-label={t("setup.token")} placeholder={credentials?.huggingface_token_set ? t("setup.tokenSet") : "hf_…"} onChange={(event) => setToken(event.target.value)} />
        </div>
        <Button size="sm" disabled={!token.trim()} onClick={() => void save(token.trim())}>{t("fk.save")}</Button>
        {credentials?.huggingface_token_set && <Button size="sm" variant="ghost" onClick={() => void save("")}>{t("setup.tokenClear")}</Button>}
      </Row>
    </Notice>
  );
}

function SetupPlanBlock({ onApply }: { onApply: (profile: string, endpoint: string) => void }) {
  useLocale();
  const [profile, setProfile] = useState("speech-essentials");
  const [plan, setPlan] = useState<SetupPlan | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let live = true;
    api.get<SetupPlan>(`/setup/plan?profile=${encodeURIComponent(profile)}`).then((value) => { if (live) { setPlan(value); setError(null); } }).catch((reason) => { if (live) setError(reason); });
    return () => { live = false; };
  }, [profile]);
  const notes = [...(plan?.warnings || []), ...(plan?.blockers || [])];
  return (
    <Card>
      <Stack>
        <Field label={t("setup.plan")} htmlFor="setup-profile" hint={t("setup.planHint")}>
          <Select id="setup-profile" value={profile} onChange={setProfile} options={SETUP_PROFILES.map((id) => ({ value: id, label: t(`setup.profile.${id}`) }))} />
        </Field>
        {plan && <Facts items={[[t("setup.backend"), plan.backend || "—"], [t("setup.platform"), plan.platform || "—"], [t("setup.freeSpace"), formatBytes(plan.free_bytes)], [t("setup.requiredSpace"), formatBytes(plan.required_bytes_estimate)]]} />}
        {notes.length > 0 && <Notice tone="warn">{notes.join(" · ")}</Notice>}
        <ErrorNotice error={error} />
        <Row><Button disabled={!plan || Boolean(plan.blockers?.length)} onClick={() => onApply(profile, "apply")}>{t("setup.planApply")}</Button></Row>
      </Stack>
    </Card>
  );
}

function DevicePairing() {
  useLocale();
  const [label, setLabel] = useState("");
  const [result, setResult] = useState("");
  const [error, setError] = useState<unknown>(null);
  const pair = async () => {
    const body: Record<string, unknown> = { relay_id: "voice" };
    if (label.trim()) body.device_label = label.trim();
    try { setResult(JSON.stringify(await api.post("/devices/pairings", body), null, 2)); setError(null); }
    catch (reason) { setResult(""); setError((reason as { code?: string })?.code === "control_deck_required" ? { code: "bridge_unavailable" } : reason); }
  };
  return (
    <Card>
      <Stack>
        <p className="fk-hint">{t("device.hint")}</p>
        <Field label={t("device.label")} htmlFor="device-label"><TextInput id="device-label" maxLength={80} value={label} placeholder={t("device.labelPlaceholder")} onChange={(event) => setLabel(event.target.value)} /></Field>
        <Row><Button onClick={() => void pair()}>{t("device.pair")}</Button></Row>
        {result && <pre className="fk-pre">{result}</pre>}
        <ErrorNotice error={error} />
      </Stack>
    </Card>
  );
}

export function SettingsView() {
  const locale = useLocale();
  app.use((state) => state.setup);
  const setupError = app.use((state) => state.setupError);
  const capabilities = app.use((state) => state.capabilities);
  const setupJobs = app.use((state) => state.jobs.filter((job) => job.task === "system.setup" && isActive(job)).map((job) => job.id).join(","));
  const jobs = app.use((state) => state.jobs);
  const expert = useExpert();
  const [terms, setTerms] = useState(false);
  const [aceTerms, setAceTerms] = useState(false);
  const [supertonicTerms, setSupertonicTerms] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const persistent = prefs.persistent();
  useEffect(() => { void loadCredentials(); }, []);

  const apply = async (profile: string, endpoint: string) => {
    const accepted: string[] = [];
    if (profile === "game-audio" || profile === "full-studio") {
      if (!terms && !componentState("game-audio").available) { setError({ code: "terms_required" }); return; }
      accepted.push(STABILITY_TERMS);
    }
    if (profile === "music" || profile === "full-studio") {
      if (!aceTerms && !componentState("music").available) { setError({ code: "terms_required" }); return; }
      accepted.push(ACEMUSIC_TERMS);
    }
    if (profile === "tts-supertonic") {
      if (!supertonicTerms && !componentState("tts-supertonic").available) { setError({ code: "terms_required" }); return; }
      accepted.push(SUPERTONIC_TERMS);
    }
    try {
      setError(null);
      await startSetup(endpoint, { profile, components: [], accepted_terms: accepted });
    } catch (reason) { setError(reason); }
  };
  const chooseLocale = (value: string) => {
    prefs.set({ locale: value });
    if (value === "ja" || value === "en") setLocale(value);
    else void host.call<{ locale?: string }>("host.theme.get").then((theme) => { if (theme?.locale) setLocale(theme.locale, { fromHost: true }); }).catch(() => setLocale((navigator.language || "ja").startsWith("en") ? "en" : "ja"));
  };
  const localeValue = prefs.use((state) => state.locale) || (host.isConnected() && localeFromHost() ? "" : locale);

  return (
    <Stack gap={5}>
      <Section title={t("setup.title")} hint={t("setup.hint")} action={<IconButton label={t("fk.refresh")} icon="refresh" onClick={() => { void loadSetup(); void loadCapabilities(); void loadCredentials(); }} />}>
        {setupError ? <ErrorNotice error={setupError} actions={<Button size="sm" onClick={() => void loadSetup()}>{t("fk.retry")}</Button>} /> : null}
        {setupJobs.split(",").filter(Boolean).map((id) => {
          const job = jobs.find((item) => item.id === id);
          return job ? <Card key={id}><JobCard job={jobView(job)} onCancel={(jobId) => void cancelJob(jobId)} /></Card> : null;
        })}
        <List>
          {SETUP_COMPONENTS.filter((component) => expert || !component.expert).map((component) => {
            const state = componentState(component.id);
            const needsTerms = component.id === "game-audio" && state.known && !state.available;
            const needsAceTerms = component.id === "music" && state.known && !state.available;
            const needsSupertonicTerms = component.id === "tts-supertonic" && state.known && !state.available;
            return (
              <ListItem key={component.id} align="start" title={<Row>{t(`component.${component.id}`)}<Badge tone={state.tone}>{state.label}</Badge></Row>} sub={t(`component.${component.id}.detail`)}
                side={component.profile && state.known ? (
                  !state.available
                    ? <Button size="sm" variant="primary" data-setup={component.id} disabled={Boolean(setupJobs) || (needsSupertonicTerms && !supertonicTerms)} onClick={() => void apply(component.profile!, "apply")}>{t("setup.start")}</Button>
                    : expert ? <>
                      <Button size="sm" disabled={Boolean(setupJobs)} onClick={() => void apply(component.profile!, "repair")}>{t("setup.repair")}</Button>
                      <Button size="sm" disabled={Boolean(setupJobs)} onClick={() => void apply(component.profile!, "update")}>{t("setup.update")}</Button>
                    </> : undefined
                ) : undefined}>
                {needsSupertonicTerms && (
                  <Stack gap={2} style={{ marginTop: 8 }}>
                    <p className="fk-hint"><a href="https://huggingface.co/supertone-oss-archive/supertonic-3/blob/aafc6e32416a594460b32413efc49d7fe4ce6d46/LICENSE" target="_blank" rel="noreferrer noopener">OpenRAIL-M</a></p>
                    <Checkbox checked={supertonicTerms} onChange={setSupertonicTerms}>{t("setup.termsSupertonic")}</Checkbox>
                  </Stack>
                )}
                {needsAceTerms && (
                  <Stack gap={2} style={{ marginTop: 8 }}>
                    <Checkbox checked={aceTerms} onChange={setAceTerms}>{t("setup.termsAceMusic")}</Checkbox>
                    <p className="fk-hint"><a href={ACEMUSIC_SITE} target="_blank" rel="noreferrer noopener">ACE Music</a></p>
                  </Stack>
                )}
                {needsTerms && (
                  <Stack gap={2} style={{ marginTop: 8 }}>
                    <HuggingFaceToken component={component.id} />
                    <Checkbox checked={terms} onChange={setTerms}>{t("setup.termsStability")}</Checkbox>
                  </Stack>
                )}
              </ListItem>
            );
          })}
        </List>
        <ErrorNotice error={error} />
        <ExpertHint items={[t("setup.repair"), t("setup.plan"), t("device.title"), t("diagnostics.title")]} />
      </Section>

      <ReadingsSection />

      <Section title={t("display.title")}>
        <List>
          <ListItem title={t("display.language")} sub={host.isConnected() ? t("display.languageHostHint") : undefined} stack>
            <div style={{ marginTop: 8 }}>
              <Chips label={t("display.language")} value={localeValue} onChange={chooseLocale}
                choices={[...(host.isConnected() ? [{ value: "", label: t("display.languageHost") }] : []), { value: "ja", label: "日本語" }, { value: "en", label: "English" }]} />
            </div>
          </ListItem>
          <ListItem title={t("fk.expert")} sub={t("display.expertHint")} side={<ExpertSwitch compact />} stack={false} />
        </List>
        {!persistent && <Notice tone="warn">{t("fk.prefsNotSaved")}</Notice>}
        <p className="fk-hint" data-credit="acemusic">
          {t("credit.settings")}{" "}
          <a href={ACEMUSIC_SITE} target="_blank" rel="noreferrer noopener">ACE Music</a>
        </p>
      </Section>

      {expert && (
        <>
          <Section title={t("setup.planTitle")}><SetupPlanBlock onApply={(profile, endpoint) => void apply(profile, endpoint)} /></Section>
          <Section title={t("device.title")}><DevicePairing /></Section>
          <Section title={t("diagnostics.title")} action={<Button size="sm" variant="ghost" onClick={() => void reloadAll()}>{t("fk.refresh")}</Button>}>
            <Card>
              <Facts items={[
                [t("diagnostics.service"), `${capabilities?.service?.id || "sonic-forge"} ${capabilities?.service?.version || ""}`],
                [t("diagnostics.api"), capabilities?.api_version || "—"],
                [t("diagnostics.host"), host.isConnected() ? t("diagnostics.hostConnected") : t("diagnostics.hostStandalone")],
                [t("diagnostics.locale"), getLocale()],
              ]} />
            </Card>
            <List>
              {(capabilities?.capabilities || []).map((item) => (
                <ListItem key={item.id} stack={false} title={taskLabel(item.id)} sub={<span className="fk-mono">{item.id}</span>}
                  side={<Badge tone={item.state === "available" ? "ok" : "warn"}>{t(item.state === "available" ? "setup.state.available" : "setup.state.required")}</Badge>} />
              ))}
            </List>
          </Section>
        </>
      )}
    </Stack>
  );
}

/* ── 書き出し・詳細 ─────────────────────────────────────────────────────── */
let profilesCache: DeliveryProfile[] | null = null;

export function ExportSheet() {
  useLocale();
  const assetId = app.use((state) => state.exportAssetId);
  const [profiles, setProfiles] = useState<DeliveryProfile[]>(profilesCache || []);
  const [profile, setProfile] = useState("");
  const [filename, setFilename] = useState("");
  const [target, setTarget] = useState("library");
  const [error, setError] = useState<unknown>(null);
  const [sending, setSending] = useState(false);
  useEffect(() => {
    if (!assetId) return;
    setError(null); setFilename(""); setTarget("library");
    if (profilesCache) { setProfile((current) => current || profilesCache![0]?.id || ""); return; }
    api.get<{ profiles: DeliveryProfile[] }>("/delivery/audio/profiles").then((data) => {
      profilesCache = data.profiles || [];
      setProfiles(profilesCache);
      setProfile(profilesCache[0]?.id || "");
    }).catch((reason) => setError(reason));
  }, [assetId]);
  const close = () => app.set({ exportAssetId: "" });
  const current = profiles.find((item) => item.id === profile);
  const fallbackName = `${assetId.split(":").pop() || "audio"}${current?.extension || ".wav"}`;
  const confirm = async () => {
    const body: Record<string, unknown> = { profile };
    if (filename.trim()) body.filename = filename.trim();
    setSending(true);
    setError(null);
    try {
      if (target === "project") {
        // ホストは空の名前を断る。欄が空なら、既定の名前を渡す。
        const grant = await host.pickExportTarget(filename.trim() || fallbackName, current?.mime_type);
        if (!grant) { setSending(false); return; }
        body.project_output_grant = grant;
      }
      await api.post(`/assets/${encodeId(assetId)}/export`, body);
      void loadJobs();
      toast(t("export.started"));
      close();
    } catch (reason) { setError(reason); }
    setSending(false);
  };
  return (
    <Sheet open={Boolean(assetId)} onClose={close} title={t("export.title")} dismissible={!sending}
      footer={<><Button onClick={close} disabled={sending}>{t("fk.back")}</Button><Button variant="primary" disabled={sending || !profile} data-export-confirm onClick={() => void confirm()}>{t("export.confirm")}</Button></>}>
      <p className="fk-hint">{t("export.hint")}</p>
      <Field label={t("export.profile")} htmlFor="export-profile" hint={current?.label}>
        <Select id="export-profile" value={profile} onChange={setProfile}
          options={profiles.map((item) => ({ value: item.id, label: hasMessage(`export.profile.${item.id}`) ? t(`export.profile.${item.id}`) : item.label }))} />
      </Field>
      <Field label={t("export.filename")} htmlFor="export-filename">
        <TextInput id="export-filename" maxLength={128} value={filename} placeholder={fallbackName} onChange={(event) => setFilename(event.target.value.replace(/[\\/]/g, ""))} />
      </Field>
      <Field label={t("export.target")} hint={target === "project" ? t("export.targetProjectHint") : t("export.targetLibraryHint")}>
        <Chips label={t("export.target")} value={target} onChange={setTarget}
          choices={[{ value: "library", label: t("export.targetLibrary") }, { value: "project", label: t("export.targetProject"), disabled: !host.isConnected() }]} />
      </Field>
      {!host.isConnected() && <p className="fk-hint">{t("fk.error.bridge_unavailable")}</p>}
      <ErrorNotice error={error} />
    </Sheet>
  );
}

export function DetailSheet() {
  useLocale();
  const assetId = app.use((state) => state.detailAssetId);
  const [asset, setAsset] = useState<Asset | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    setAsset(null); setError(null);
    if (!assetId) return;
    let live = true;
    api.get<Asset>(`/assets/${encodeId(assetId)}`).then((value) => { if (live) setAsset(value); }).catch((reason) => { if (live) setError(reason); });
    return () => { live = false; };
  }, [assetId]);
  const close = () => app.set({ detailAssetId: "" });
  const remove = async () => { if (await confirmDeleteAssets([assetId])) close(); };
  const provenance = asset?.provenance;
  return (
    <Sheet open={Boolean(assetId)} onClose={close} title={asset ? assetTitle(asset) : t("fk.details")}
      footer={<>
        <Button variant="danger" icon="trash" disabled={!asset} onClick={() => void remove()}>{t("fk.delete")}</Button>
        <Button icon="export" disabled={!asset} onClick={() => { close(); app.set({ exportAssetId: assetId }); }}>{t("export.open")}</Button>
        <Button variant="primary" icon="download" disabled={!asset} onClick={() => downloadAssets([assetId])}>{t("fk.download")}</Button>
      </>}>
      <ErrorNotice error={error} />
      {!asset && !error && <p className="fk-hint">{t("fk.loading")}</p>}
      {asset && (
        <>
          {asset.mime_type?.startsWith("audio/") && <audio className="fk-audio" controls preload="metadata" src={assetContentUrl(asset.id)} />}
          <Facts items={[
            [t("detail.kind"), taskLabel(asset.task)],
            [t("length.label"), formatDuration(asset.duration_ms)],
            [t("detail.created"), formatDateTime(asset.created_at) || "—"],
            [t("detail.format"), [asset.sample_rate ? `${asset.sample_rate} Hz` : null, asset.channels === 2 ? t("adv.stereo") : asset.channels === 1 ? t("adv.mono") : null, formatBytes(asset.size_bytes)].filter(Boolean).join(" · ")],
          ]} />
          <ExpertOnly>
            <Facts items={[
              [t("detail.engine"), provenance?.engine_id || "—"],
              [t("adv.model"), provenance?.model_id || "—"],
              [t("detail.license"), provenance?.model_license_id || "—"],
              [t("adv.quality"), String(provenance?.parameters?.quality ?? "—")],
              [t("adv.seed"), String(provenance?.parameters?.seed ?? "—")],
              ["SHA-256", <span className="fk-mono" key="sha">{String(asset.sha256 || "").slice(0, 16)}…</span>],
            ]} />
            <details className="fk-hint"><summary>{t("detail.provenance")}</summary><pre className="fk-pre">{JSON.stringify(provenance || asset.metadata || {}, null, 2)}</pre></details>
          </ExpertOnly>
        </>
      )}
    </Sheet>
  );
}
