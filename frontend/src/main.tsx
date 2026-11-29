import { createRoot } from "react-dom/client";
import { expertStore, isActiveJob, MiniProgress, setExpert, setLocale, Shell, t, useLocale, type NavItem } from "@forge/kit";
import { host, prefs } from "./api";
import { isPurpose, type View } from "./constants";
import "./messages";
import { app, cancelJob, isActive, jobView, navigate, reloadAll, setupRequired, startEvents } from "./state";
import { ActivityView, CreateView, DetailSheet, ExportSheet, LibraryView, SettingsView } from "./views";
import { VoiceSheet } from "./voices";

function App() {
  useLocale();
  const view = app.use((state) => state.view);
  const purpose = app.use((state) => state.purpose);
  const stageJob = app.use((state) => state.stage[state.purpose] ?? "");
  const jobs = app.use((state) => state.jobs);
  const attention = app.use(setupRequired);
  const active = jobs.filter(isActive);
  const nav: NavItem<Exclude<View, "settings">>[] = [
    { id: "create", label: t("fk.create"), icon: "create" },
    { id: "library", label: t("fk.library"), icon: "library" },
    { id: "activity", label: t("fk.activity"), icon: "activity", count: active.length || undefined },
  ];
  // いま見ている画面にその仕事の進み具合が出ているなら、下の帯は出さない（同じものを 2 か所に出さない）。
  const shown = active.find((job) => !(view === "activity" || (view === "create" && job.id === stageJob) || (view === "settings" && job.task === "system.setup")));
  const miniJob = shown ? jobView(shown) : null;
  void purpose;
  return (
    <Shell title="SonicForge" nav={nav} current={view === "settings" ? null : view} onNavigate={navigate}
      settingsActive={view === "settings"} onSettings={() => navigate(view === "settings" ? "create" : "settings")} settingsAttention={attention}
      mini={miniJob && isActiveJob(miniJob) ? <MiniProgress job={miniJob} count={active.length} onOpen={() => navigate("activity")} onCancel={(id) => void cancelJob(id)} /> : undefined}>
      {view === "create" && <CreateView />}
      {view === "library" && <LibraryView />}
      {view === "activity" && <ActivityView />}
      {view === "settings" && <SettingsView />}
      <ExportSheet />
      <DetailSheet />
      <VoiceSheet />
    </Shell>
  );
}

function boot(container: HTMLElement): void {
  // サーバーは /settings/ のとき data-start-view を settings に書き換えて返す。
  const start = container.dataset.startView;
  if (start === "settings") app.set({ view: "settings" });

  // エキスパートと最後の入口は、サーバー側の好みに覚える。読めなくても既定（切・話す）で動く。
  void prefs.ready.then(() => {
    const saved = prefs.get();
    setExpert(saved.expert);
    if (isPurpose(saved.purpose)) app.set({ purpose: saved.purpose });
    // 言語は、自分で選んでいればそれを、いなければ ControlDeck（単体ならブラウザ）にあわせる。
    if (saved.locale === "ja" || saved.locale === "en") setLocale(saved.locale);
    expertStore.subscribe(() => { if (prefs.get().expert !== expertStore.get().on) prefs.set({ expert: expertStore.get().on }); });
  });
  // ControlDeck が言語を変えても、自分で選んだ言語は保つ。
  host.on("locale.changed", () => { const chosen = prefs.get().locale; if (chosen === "ja" || chosen === "en") setLocale(chosen); });
  host.on("connected", () => { const chosen = prefs.get().locale; if (chosen === "ja" || chosen === "en") setLocale(chosen); void prefs.reload().then(() => setExpert(prefs.get().expert)); });

  createRoot(document.getElementById("root") ?? container).render(<App />);
  void host.ready.then(() => {
    container.setAttribute("aria-busy", "false");
    document.getElementById("skeleton")?.remove();
    startEvents();
    void reloadAll();
  });
}

if (typeof document !== "undefined") {
  const container = document.getElementById("app");
  if (container) boot(container);
}
