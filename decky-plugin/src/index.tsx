import React, { useCallback, useEffect, useState } from "react";
import { callable, definePlugin, toaster } from "@decky/api";
import {
  ButtonItem,
  ConfirmModal,
  Field,
  PanelSection,
  PanelSectionRow,
  Router,
  showModal,
  SliderField,
  ToggleField,
} from "@decky/ui";
import { FaCheckCircle, FaExclamationTriangle } from "react-icons/fa";
import { MarkdownBody } from "./MarkdownBody";
import {
  buildInjectedLaunchOption,
  buildWeModShortcutLaunchOptions,
  hasInjectedLaunchOption,
  stripInjectedLaunchOption,
} from "./steam-launch";

interface MscorlibStatus {
  status: "patched" | "unpatched" | "missing" | "error";
  version: string;
  has_backup: boolean;
  path: string;
  error?: string;
}

interface RunningGame {
  name: string;
  kind: "steam" | "umu";
  appid: string;
  prefix: string;
  wemod_running: boolean;
  exes: string[];
  mscorlib: MscorlibStatus;
}

interface HealthStatus {
  user: string;
  user_home?: string;
  uid: number;
  plugin_version?: string | null;
  standalone_prefix?: string;
  wandlinux: { ok: boolean; version: string | null; bin: string | null };
  wemod: {
    ok: boolean;
    name: string | null;
    flavor: string | null;
    supported: boolean;
    path: string | null;
    error: string | null;
  };
  protontricks: string | null;
  protontricks_source?: "native" | "flatpak" | null;
  umu_run: string | null;
  steam_root: string | null;
}

interface ActionResult {
  ok: boolean;
  error?: string;
  stdout?: string;
  stderr?: string;
  mscorlib?: MscorlibStatus;
}

interface UpdateState {
  decky_current: string | null;
  wandlinux_current: string | null;
  wandlinux_can_update: boolean;
  latest: string | null;
  decky_available: boolean;
  wandlinux_available: boolean;
  available: boolean;
  installed_decky_version: string | null;
  installed_wandlinux_version: string | null;
  error: string | null;
  check_updates: boolean;
  release_url: string | null;
  release_notes: string | null;
  release_notes_version: string | null;
}

const healthCheck = callable<[], HealthStatus>("health_check");
const getRunningGames = callable<[], RunningGame[]>("get_running_games");
const getPrefixStatus = callable<[string, string], { ok: boolean; mscorlib?: MscorlibStatus; error?: string }>("get_prefix_status");
const patchGame = callable<[string, string], ActionResult>("patch_game");
const unpatchGame = callable<[string, string], ActionResult>("unpatch_game");
const attachGame = callable<[string, string, string, boolean, boolean], ActionResult>("attach_game");
const stopWemod = callable<[], ActionResult>("stop_wemod");
const exportDiagnostics = callable<[string], { ok: boolean; path?: string; stdout?: string; stderr?: string; error?: string }>("export_diagnostics");
const preparePrefix = callable<
  [string, string, boolean],
  {
    ok: boolean;
    compatdata?: string;
    prefix?: string;
    initialized?: boolean;
    proton_tool_name?: string | null;
    proton_name?: string | null;
    mscorlib?: MscorlibStatus | null;
    error?: string;
  }
>("prepare_prefix");
const findWemodShortcut = callable<[string], { appid: number | null }>("find_wemod_shortcut");
const getLaunchOption = callable<[], { command: string }>("get_launch_option");
const copyToClipboard = callable<[string], { ok: boolean; method?: string; error?: string }>("copy_to_clipboard");
const getSettings = callable<[], { ok: boolean; launch_delay?: number; error?: string }>("get_settings");
const setLaunchDelay = callable<[number], { ok: boolean; launch_delay?: number; error?: string }>("set_launch_delay");
const getUpdateState = callable<[], UpdateState>("get_update_state");
const checkUpdate = callable<[boolean], { ok: boolean; error?: string | null; update?: UpdateState }>("check_update");
const applyUpdate = callable<
  [],
  {
    ok: boolean;
    error?: string | null;
    decky_updated?: boolean;
    wandlinux_updated?: boolean;
    installed_version?: string | null;
    update?: UpdateState;
  }
>("apply_update");
const restartDecky = callable<[], { ok: boolean }>("restart_decky");
const setCheckUpdates = callable<[boolean], { ok: boolean; check_updates?: boolean; error?: string }>("set_check_updates");

declare const SteamClient: {
  Apps?: {
    AddShortcut?: (
      appName: string,
      executablePath: string,
      directory: string,
      launchOptions: string
    ) => Promise<number>;
    GetAvailableCompatTools?: (appId: number) => Promise<Array<{ strToolName: string; strDisplayName?: string }>>;
    SetAppLaunchOptions?: (appid: number, options: string) => void;
    SetShortcutExe?: (appid: number, path: string) => void;
    SetShortcutLaunchOptions?: (appid: number, options: string) => void;
    SetShortcutName?: (appid: number, name: string) => void;
    SetShortcutStartDir?: (appid: number, directory: string) => void;
    SpecifyCompatTool?: (appId: number, strToolName: string) => void;
    RegisterForAppDetails?: (
      appid: number,
      cb: (details: { strLaunchOptions?: string }) => void
    ) => { unregister?: () => void };
  };
};

declare const appStore:
  | {
      allApps?: Array<{ appid: number; display_name?: string; gameid?: string; app_type?: number }>;
      GetAppOverviewByAppID?: (appid: number) => { appid: number; gameid?: string; m_strCompatToolName?: string } | null;
    }
  | undefined;

const WEMOD_SHORTCUT_NAME = "WeMod";

function notify(title: string, body: string) {
  try {
    toaster.toast({ title, body });
  } catch {
    // ignore outside Decky runtime
  }
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Steam CEF often denies navigator.clipboard in QAM; fall through.
  }

  let ta: HTMLTextAreaElement | null = null;
  try {
    ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, text.length);
    if (document.execCommand("copy")) {
      return true;
    }
  } catch {
    // Fall through to backend clipboard utility.
  } finally {
    ta?.remove();
  }

  try {
    const res = await copyToClipboard(text);
    return Boolean(res?.ok);
  } catch {
    return false;
  }
}

function StatusIcon({ ok }: { ok: boolean }) {
  return ok ? (
    <FaCheckCircle style={{ color: "#22c55e", marginRight: 6 }} />
  ) : (
    <FaExclamationTriangle style={{ color: "#f59e0b", marginRight: 6 }} />
  );
}

function isWemodApp(app: { appid?: number | string; display_name?: string } | null | undefined): boolean {
  if (!app) return false;
  const appId = app.appid ? String(app.appid) : "";
  let savedId = "";
  try {
    savedId = localStorage.getItem("wandlinux_wemod_shortcut_id") || "";
  } catch {
    savedId = "";
  }
  if (savedId && savedId !== "0" && appId === savedId) return true;
  return app.display_name === WEMOD_SHORTCUT_NAME || app.display_name === "WandLinux (WeMod)";
}

function matchActiveGame(gamesList: RunningGame[], effectiveMainAppId: string): RunningGame | null {
  if (effectiveMainAppId) {
    const exact = gamesList.find((g) => g.appid === effectiveMainAppId);
    if (exact) return exact;
    if (gamesList.length === 1 && gamesList[0].kind === "umu" && !gamesList[0].appid) {
      return gamesList[0];
    }
    return null;
  }
  return gamesList[0] ?? null;
}

function Content() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [games, setGames] = useState<RunningGame[]>([]);
  const [launchCmd, setLaunchCmd] = useState<string>("wandlinux steam -- %command%");
  const [sharedLogin, setSharedLogin] = useState<boolean>(true);
  const [autoQuit, setAutoQuit] = useState<boolean>(true);
  const [launchDelay, setLaunchDelayState] = useState<number>(5);
  const [busy, setBusy] = useState<boolean>(false);
  const [updateState, setUpdateState] = useState<UpdateState | null>(null);
  const [updateBusy, setUpdateBusy] = useState<"checking" | "updating" | "restarting" | null>(null);
  const [existingLaunchOpts, setExistingLaunchOpts] = useState<string>("");
  const [fallbackMscorlib, setFallbackMscorlib] = useState<MscorlibStatus | null>(null);

  const mainApp = Router.MainRunningApp;
  const isWemodMain = isWemodApp(mainApp);
  const effectiveMainAppId = isWemodMain ? "" : (mainApp?.appid ? String(mainApp.appid) : "");
  const effectiveMainName = isWemodMain ? "" : (mainApp?.display_name || "");
  const activeGame = matchActiveGame(games, effectiveMainAppId);
  const activeAppId = effectiveMainAppId || activeGame?.appid || "";
  const activeName = effectiveMainName || activeGame?.name || "No game running";
  const mscorlib = activeGame?.mscorlib ?? fallbackMscorlib;

  const refresh = useCallback(async () => {
    try {
      const [h, g, l, s, u] = await Promise.all([
        healthCheck(),
        getRunningGames(),
        getLaunchOption(),
        getSettings(),
        getUpdateState().catch(() => null),
      ]);
      setHealth(h);
      setGames(g);
      if (l?.command) setLaunchCmd(l.command);
      if (typeof s?.launch_delay === "number") setLaunchDelayState(s.launch_delay);
      if (u) setUpdateState(u);

      const curMain = Router.MainRunningApp;
      const curMainId = isWemodApp(curMain) ? "" : (curMain?.appid ? String(curMain.appid) : "");
      const matched = matchActiveGame(g, curMainId);
      if (matched && matched.mscorlib?.status === "unpatched") {
        const patched = await patchGame(matched.appid || "", matched.prefix || "");
        if (patched.ok && patched.mscorlib) {
          matched.mscorlib = patched.mscorlib;
          setGames([...g]);
        }
      }
      if (curMainId && !matched) {
        let st = await getPrefixStatus(curMainId, "");
        if (st.ok && st.mscorlib?.status === "unpatched") {
          const patched = await patchGame(curMainId, "");
          if (patched.ok && patched.mscorlib) {
            st = { ...st, mscorlib: patched.mscorlib };
          }
        }
        setFallbackMscorlib(st.ok ? st.mscorlib ?? null : null);
      } else {
        setFallbackMscorlib(null);
      }
    } catch (e) {
      notify("WandLinux", `Refresh failed: ${String(e)}`);
    }
  }, [effectiveMainAppId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const numId = Number(activeAppId);
    if (!numId || !SteamClient?.Apps?.RegisterForAppDetails) {
      setExistingLaunchOpts("");
      return;
    }
    const handle = SteamClient.Apps.RegisterForAppDetails(numId, (details) => {
      setExistingLaunchOpts(details?.strLaunchOptions ?? "");
    });
    return () => {
      handle?.unregister?.();
    };
  }, [activeAppId]);

  const handleAttach = async () => {
    if (!activeGame && !activeAppId) {
      notify("WandLinux", "Start a Proton game first.");
      return;
    }
    setBusy(true);
    try {
      const res = await attachGame(
        activeAppId,
        activeGame?.prefix ?? "",
        activeGame?.exes?.[0] ?? "",
        sharedLogin,
        autoQuit
      );
      if (res.ok) {
        notify("WandLinux", "WeMod launched. Switch windows via the STEAM menu.");
      } else {
        notify("WandLinux Attach Failed", res.stderr || res.error || "Unknown error");
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleStopWemod = async () => {
    setBusy(true);
    try {
      const res = await stopWemod();
      if (res.ok) {
        notify("WandLinux", res.stdout || "Stopped WeMod/WandLinux processes.");
      } else {
        notify("WandLinux Stop Failed", res.stderr || res.error || "Unknown error");
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleExportDiagnostics = async () => {
    setBusy(true);
    try {
      const res = await exportDiagnostics(activeAppId);
      if (res.ok) {
        notify("WandLinux", res.path || res.stdout || "Saved debug bundle in home folder.");
      } else {
        notify("WandLinux Debug Bundle Failed", res.stderr || res.error || "Unknown error");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateWeModShortcut = async () => {
    if (!health?.wemod?.ok || !health.wemod.path) {
      notify("WandLinux", "WeMod is not set up yet.");
      return;
    }
    if (!SteamClient?.Apps?.AddShortcut) {
      notify("WandLinux", "SteamClient shortcut API unavailable.");
      return;
    }

    const exeName = health.wemod.flavor === "wand" ? "Wand.exe" : "WeMod.exe";
    const exe = `${health.wemod.path}/${exeName}`;
    const startDir = health.wemod.path;

    setBusy(true);
    try {
      // Always use WandLinux's own standalone prefix (~/.local/share/wandlinux/prefix),
      // never a game's compatdata prefix.
      const prep = await preparePrefix("", "", sharedLogin);
      if (!prep.ok) {
        notify("WandLinux", prep.error || "Could not prepare standalone WeMod prefix.");
        return;
      }
      const compatdata = prep.compatdata;

      const launchOpts = buildWeModShortcutLaunchOptions(compatdata);
      const savedId = Number(localStorage.getItem("wandlinux_wemod_shortcut_id") || "0");
      let shortcutId: number | undefined =
        savedId && appStore?.GetAppOverviewByAppID?.(savedId) ? savedId : undefined;

      if (!shortcutId) {
        const found = await findWemodShortcut(exe);
        if (found?.appid) {
          shortcutId = found.appid;
        }
      }
      if (!shortcutId) {
        const shortcut = appStore?.allApps?.find(
          (a) =>
            (a.display_name === WEMOD_SHORTCUT_NAME || a.display_name === "WandLinux (WeMod)") &&
            (a.app_type === 1073741824 || a.appid > 0x80000000)
        );
        shortcutId = shortcut?.appid;
      }

      if (!shortcutId) {
        // SteamClient.Apps.AddShortcut's 4th param is iconPath, not launchOptions;
        // always apply name/exe/dir/launchOptions explicitly once shortcutId is known.
        shortcutId = await SteamClient.Apps.AddShortcut(WEMOD_SHORTCUT_NAME, exe, startDir, "");
      }
      if (shortcutId) {
        SteamClient.Apps.SetShortcutName?.(shortcutId, WEMOD_SHORTCUT_NAME);
        SteamClient.Apps.SetShortcutExe?.(shortcutId, exe);
        SteamClient.Apps.SetShortcutStartDir?.(shortcutId, startDir);
        SteamClient.Apps.SetShortcutLaunchOptions?.(shortcutId, launchOpts);
        SteamClient.Apps.SetAppLaunchOptions?.(shortcutId, launchOpts);
        localStorage.setItem("wandlinux_wemod_shortcut_id", String(shortcutId));
      }

      if (shortcutId && SteamClient.Apps.GetAvailableCompatTools && SteamClient.Apps.SpecifyCompatTool) {
        const overview = appStore?.GetAppOverviewByAppID?.(shortcutId);
        if (!overview?.m_strCompatToolName) {
          const tools = await SteamClient.Apps.GetAvailableCompatTools(shortcutId);
          const protonName = prep.proton_name;
          const exactTool = prep.proton_tool_name
            ? tools.find((t) => t.strToolName === prep.proton_tool_name)
            : undefined;
          const matchedByName =
            !exactTool && protonName
              ? tools.find(
                  (t) =>
                    t.strDisplayName === protonName ||
                    t.strToolName === protonName ||
                    t.strDisplayName?.startsWith(protonName) ||
                    t.strToolName.startsWith(protonName)
                )
              : undefined;
          const fallbackTool =
            tools.find((t) => t.strToolName === "proton_experimental") ||
            tools.find((t) => t.strToolName.startsWith("proton_"));
          const chosenToolName =
            exactTool?.strToolName ||
            matchedByName?.strToolName ||
            prep.proton_tool_name ||
            fallbackTool?.strToolName;
          if (chosenToolName) {
            SteamClient.Apps.SpecifyCompatTool(shortcutId, chosenToolName);
          }
        }
      }

      if (prep.initialized === false) {
        notify(
          "WandLinux",
          "WeMod shortcut ready (standalone prefix). Launch WeMod once, then re-update to patch it."
        );
      } else {
        notify("WandLinux", "WeMod shortcut ready (standalone prefix patched).");
      }
      await refresh();
    } catch (e) {
      notify("WandLinux Shortcut Error", String(e));
    } finally {
      setBusy(false);
    }
  };

  const handlePatch = async (undo: boolean) => {
    if (!activeAppId && !activeGame?.prefix) {
      notify("WandLinux", "No running game prefix detected.");
      return;
    }
    setBusy(true);
    try {
      const res = undo
        ? await unpatchGame(activeAppId, activeGame?.prefix ?? "")
        : await patchGame(activeAppId, activeGame?.prefix ?? "");
      if (res.ok) {
        notify("WandLinux", undo ? "mscorlib.dll backup restored." : "mscorlib.dll patched.");
      } else {
        notify("WandLinux", res.error || "Patch operation failed.");
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleInjectLaunchOption = () => {
    const numId = Number(activeAppId);
    if (!numId || !SteamClient?.Apps?.SetAppLaunchOptions) {
      notify("WandLinux", "SteamClient launch options API unavailable for this target.");
      return;
    }
    const next = buildInjectedLaunchOption(existingLaunchOpts, launchCmd);
    SteamClient.Apps.SetAppLaunchOptions(numId, next);
    setExistingLaunchOpts(next);
    notify("WandLinux", "Injected launch option into Steam game.");
  };

  const handleRemoveLaunchOption = () => {
    const numId = Number(activeAppId);
    if (!numId || !SteamClient?.Apps?.SetAppLaunchOptions) {
      notify("WandLinux", "SteamClient launch options API unavailable.");
      return;
    }
    const next = stripInjectedLaunchOption(existingLaunchOpts);
    SteamClient.Apps.SetAppLaunchOptions(numId, next);
    setExistingLaunchOpts(next);
    notify("WandLinux", "Removed WandLinux from Steam launch options.");
  };

  const handleCopyLaunchOption = async () => {
    if (await copyText(launchCmd)) {
      notify("WandLinux", "Copied launch option to clipboard.");
    } else {
      notify("WandLinux", `Copy failed — use: ${launchCmd}`);
    }
  };

  const isInjected = hasInjectedLaunchOption(existingLaunchOpts);
  const canTarget = Boolean(activeAppId || activeGame?.prefix);
  const wandlinuxReady = Boolean(health?.wandlinux.ok);
  const wemodReady = Boolean(health?.wemod.ok && health?.wemod.supported);
  const hasProtontricks = Boolean(health?.protontricks);
  const hasUmu = Boolean(health?.umu_run);
  const activeIsUmu = activeGame?.kind === "umu";
  const canAttach =
    canTarget && wandlinuxReady && wemodReady && (activeIsUmu ? hasUmu : hasProtontricks);
  const canShortcut = wandlinuxReady && Boolean(health?.wemod.ok);
  const canInjectLaunch = wandlinuxReady && wemodReady && hasProtontricks;
  const canPatch = canTarget && wandlinuxReady;
  const missingReqs: string[] = [];
  if (health) {
    if (!wandlinuxReady) missingReqs.push("WandLinux (install via Updates)");
    if (!health.wemod.ok) missingReqs.push("WeMod 11.6 build");
    else if (!health.wemod.supported) missingReqs.push("WeMod 11.6 (12.x unsupported)");
    if (!hasProtontricks) missingReqs.push("protontricks (native or Flatpak)");
  }

  const updateComponentSuffix =
    updateState?.decky_available && updateState?.wandlinux_available
      ? " (Decky & WandLinux)"
      : updateState?.decky_available
      ? " (Decky)"
      : updateState?.wandlinux_available
      ? " (WandLinux)"
      : "";

  const updateButtonSuffix =
    updateState?.decky_available && updateState?.wandlinux_available
      ? ""
      : updateState?.decky_available
      ? " (Decky)"
      : updateState?.wandlinux_available
      ? " (WandLinux)"
      : "";

  const updateDesc = (() => {
    if (!updateState) {
      return `Decky v${health?.plugin_version ?? "?"} · WandLinux ${
        health?.wandlinux.version ? `v${health.wandlinux.version}` : "not installed"
      }`;
    }
    let desc: string;
    if (updateState.installed_decky_version) {
      desc = `v${updateState.installed_decky_version} installed — restart Decky to finish`;
    } else if (updateState.available && updateState.latest) {
      desc = `Update v${updateState.latest} available${updateComponentSuffix}`;
    } else if (updateState.error) {
      desc = updateState.error;
    } else if (updateState.latest) {
      const deckyPart = updateState.decky_current ? `v${updateState.decky_current}` : "?";
      const wlPart = updateState.wandlinux_current
        ? ` / WandLinux v${updateState.wandlinux_current}`
        : "";
      desc = `Up to date (${deckyPart}${wlPart})`;
    } else {
      desc = `Decky v${updateState.decky_current ?? "?"} · WandLinux ${
        updateState.wandlinux_current ? `v${updateState.wandlinux_current}` : "not installed"
      }`;
    }
    if (updateState.available && !updateState.wandlinux_can_update && updateState.wandlinux_current) {
      desc += " · WandLinux managed externally";
    }
    return desc;
  })();

  const handleCheckUpdate = async () => {
    setUpdateBusy("checking");
    try {
      const res = await checkUpdate(false);
      if (res?.update) setUpdateState(res.update);
      else {
        const latestState = await getUpdateState().catch(() => null);
        if (latestState) setUpdateState(latestState);
      }
      if (!res?.ok) {
        notify("WandLinux", res?.error || "Update check failed.");
      } else if (res.update?.available && res.update.latest) {
        notify("WandLinux", `Update v${res.update.latest} available`);
      } else {
        notify("WandLinux", "Already up to date");
      }
    } catch (e) {
      notify("WandLinux", `Update check failed: ${String(e)}`);
    } finally {
      setUpdateBusy(null);
    }
  };

  const handleApplyUpdate = async () => {
    setUpdateBusy("updating");
    try {
      const res = await applyUpdate();
      if (res?.update) setUpdateState(res.update);
      if (!res?.ok) {
        notify("WandLinux", res?.error || "Update failed.");
      } else {
        const ver = res.installed_version ?? updateState?.latest ?? "";
        if (res.decky_updated && res.wandlinux_updated) {
          notify("WandLinux", `Updated Decky & WandLinux to v${ver}. Restart Decky to finish.`);
        } else if (res.decky_updated) {
          notify("WandLinux", `Updated Decky to v${ver}. Restart Decky to finish.`);
        } else if (res.wandlinux_updated) {
          notify("WandLinux", `Updated WandLinux to v${ver}.`);
        } else {
          notify("WandLinux", ver ? `Updated to v${ver}.` : "Update complete.");
        }
      }
      await refresh();
    } catch (e) {
      notify("WandLinux", `Update failed: ${String(e)}`);
    } finally {
      setUpdateBusy(null);
    }
  };

  const handleRestartDecky = async () => {
    setUpdateBusy("restarting");
    try {
      const res = await restartDecky();
      if (res?.ok) {
        notify("WandLinux", "Restarting Decky Loader...");
      } else {
        notify("WandLinux", "Failed to restart Decky Loader.");
      }
    } catch (e) {
      notify("WandLinux", `Restart failed: ${String(e)}`);
    } finally {
      setUpdateBusy(null);
    }
  };

  const handleToggleCheckUpdates = async (value: boolean) => {
    setUpdateState((prev) => (prev ? { ...prev, check_updates: value } : prev));
    try {
      const res = await setCheckUpdates(value);
      if (!res?.ok) {
        notify("WandLinux", res?.error || "Failed to save update setting.");
      }
      const next = await getUpdateState().catch(() => null);
      if (next) setUpdateState(next);
    } catch (e) {
      notify("WandLinux", `Failed to save update setting: ${String(e)}`);
    }
  };

  return (
    <>
      <PanelSection title="Running Game">
        {missingReqs.length > 0 && (
          <PanelSectionRow>
            <Field
              label={
                <span style={{ display: "inline-flex", alignItems: "center" }}>
                  <StatusIcon ok={false} />
                  Requirements missing
                </span>
              }
              description={missingReqs.join(" · ")}
            />
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <Field label="Target" description={activeAppId ? `AppID ${activeAppId}` : activeGame?.prefix || "Launch a game to attach"}>
            {activeName}
          </Field>
        </PanelSectionRow>
        {activeGame && (
          <PanelSectionRow>
            <Field label="WeMod">
              {activeGame.wemod_running ? "Open (switch via STEAM menu)" : "Not running"}
            </Field>
          </PanelSectionRow>
        )}
        {mscorlib && (
          <PanelSectionRow>
            <Field label="mscorlib.dll" description={mscorlib.version ? `v${mscorlib.version}` : undefined}>
              <span style={{ display: "inline-flex", alignItems: "center" }}>
                <StatusIcon ok={mscorlib.status === "patched"} />
                {mscorlib.status === "patched"
                  ? "Patched"
                  : mscorlib.status === "unpatched"
                  ? "Needs patch (auto-patches on launch)"
                  : mscorlib.status}
              </span>
            </Field>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !canAttach} onClick={handleAttach}>
            {busy ? "Working…" : "Attach WeMod (2nd Window)"}
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !health?.wandlinux?.ok} onClick={handleStopWemod}>
            Stop WeMod
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !canShortcut} onClick={handleUpdateWeModShortcut}>
            Add / Update WeMod Shortcut
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField label="Shared login across prefixes" checked={sharedLogin} onChange={setSharedLogin} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField label="Auto-quit when game exits" checked={autoQuit} onChange={setAutoQuit} />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Steam Launch Option">
        <PanelSectionRow>
          <Field label="Wrapper" description={launchCmd}>
            {isInjected ? "Injected" : "Not injected"}
          </Field>
        </PanelSectionRow>
        {activeAppId && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={busy || (!isInjected && !canInjectLaunch)}
              onClick={isInjected ? handleRemoveLaunchOption : handleInjectLaunchOption}
            >
              {isInjected ? "Remove Launch Option from Game" : "Inject Launch Option into Game"}
            </ButtonItem>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={handleCopyLaunchOption}>
            Copy Launch Option
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <SliderField
            label="Launch delay"
            description="Seconds to wait after game starts before opening WeMod (helps Unity games finish loading)"
            value={launchDelay}
            min={0}
            max={30}
            step={1}
            showValue={true}
            valueSuffix="s"
            onChange={(val) => {
              setLaunchDelayState(val);
              void setLaunchDelay(val);
            }}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="mscorlib.dll Patch">
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !canPatch} onClick={() => handlePatch(false)}>
            Patch mscorlib.dll
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || !canPatch || (mscorlib ? !mscorlib.has_backup : false)}
            onClick={() => handlePatch(true)}
          >
            Restore Original mscorlib.dll
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Health Check">
        <PanelSectionRow>
          <Field label="Decky Plugin">
            {health?.plugin_version ? `v${health.plugin_version}` : "Unknown"}
          </Field>
        </PanelSectionRow>
        <PanelSectionRow>
          <Field label="WandLinux">
            <span style={{ display: "inline-flex", alignItems: "center" }}>
              <StatusIcon ok={Boolean(health?.wandlinux.ok)} />
              {health?.wandlinux.ok ? `v${health.wandlinux.version}` : "Not installed"}
            </span>
          </Field>
        </PanelSectionRow>
        <PanelSectionRow>
          <Field label="WeMod Build" description={health?.wemod.error ?? undefined}>
            <span style={{ display: "inline-flex", alignItems: "center" }}>
              <StatusIcon ok={Boolean(health?.wemod.ok && health?.wemod.supported)} />
              {health?.wemod.ok
                ? `${health.wemod.name}${health.wemod.supported ? " (ready)" : " (12.x unsupported)"}`
                : "Not set up"}
            </span>
          </Field>
        </PanelSectionRow>
        <PanelSectionRow>
          <Field label="protontricks-launch">
            <span style={{ display: "inline-flex", alignItems: "center" }}>
              <StatusIcon ok={Boolean(health?.protontricks)} />
              {health?.protontricks
                ? health.protontricks_source === "flatpak"
                  ? "Found (Flatpak)"
                  : "Found"
                : "Missing"}
            </span>
          </Field>
        </PanelSectionRow>
        <PanelSectionRow>
          <Field label="umu-run (optional)">
            {health?.umu_run ? "Found" : "Not found"}
          </Field>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => void refresh()}>
            Recheck Health & Running Games
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !health?.wandlinux?.ok} onClick={handleExportDiagnostics}>
            Save Debug Bundle
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Updates">
        <PanelSectionRow>
          <Field label="Version" description={updateDesc} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Check for updates on startup"
            checked={updateState?.check_updates ?? true}
            onChange={(v) => void handleToggleCheckUpdates(v)}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          {updateState?.installed_decky_version ? (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={() => void handleRestartDecky()}
            >
              {updateBusy === "restarting" ? "Restarting Decky..." : "Restart Decky"}
            </ButtonItem>
          ) : updateState?.available && updateState?.latest ? (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={() => void handleApplyUpdate()}
            >
              {updateBusy === "updating"
                ? `Updating to v${updateState.latest}...`
                : `Update to v${updateState.latest}${updateButtonSuffix}`}
            </ButtonItem>
          ) : (
            <ButtonItem
              layout="below"
              disabled={updateBusy !== null}
              onClick={() => void handleCheckUpdate()}
            >
              {updateBusy === "checking" ? "Checking..." : "Check for updates"}
            </ButtonItem>
          )}
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            onClick={() =>
              showModal(
                <ConfirmModal
                  bAlertDialog
                  strTitle={`Changelog — v${updateState?.release_notes_version ?? updateState?.decky_current ?? ""}`}
                  strOKButtonText="Close"
                  strDescription={
                    updateState?.release_notes ? (
                      <MarkdownBody text={updateState.release_notes} />
                    ) : (
                      <div style={{ fontSize: 13 }}>
                        No changelog available. Check for updates to fetch the latest release notes.
                      </div>
                    )
                  }
                />
              )
            }
          >
            Changelog
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

function WandIcon() {
  return (
    <svg
      width="1em"
      height="1em"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.1"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M3 6l4.5 12L12 8.5 16.5 18 21 6" />
      <circle cx="19" cy="4" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export default definePlugin(() => ({
  name: "WandLinux",
  titleView: <div style={{ fontWeight: 600 }}>WandLinux</div>,
  content: <Content />,
  icon: <WandIcon />,
}));
