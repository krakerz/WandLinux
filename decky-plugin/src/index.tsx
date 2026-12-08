import React, { useCallback, useEffect, useState } from "react";
import { callable, definePlugin, toaster } from "@decky/api";
import {
  ButtonItem,
  Field,
  PanelSection,
  PanelSectionRow,
  Router,
  ToggleField,
} from "@decky/ui";
import { FaCheckCircle, FaExclamationTriangle } from "react-icons/fa";
import { buildInjectedLaunchOption, hasInjectedLaunchOption, stripInjectedLaunchOption } from "./steam-launch";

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
  uid: number;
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

const healthCheck = callable<[], HealthStatus>("health_check");
const getRunningGames = callable<[], RunningGame[]>("get_running_games");
const getPrefixStatus = callable<[string, string], { ok: boolean; mscorlib?: MscorlibStatus; error?: string }>("get_prefix_status");
const patchGame = callable<[string, string], ActionResult>("patch_game");
const unpatchGame = callable<[string, string], ActionResult>("unpatch_game");
const attachGame = callable<[string, string, string, boolean, boolean], ActionResult>("attach_game");
const getLaunchOption = callable<[], { command: string }>("get_launch_option");
const copyToClipboard = callable<[string], { ok: boolean; method?: string; error?: string }>("copy_to_clipboard");

declare const SteamClient: {
  Apps?: {
    SetAppLaunchOptions?: (appid: number, options: string) => void;
    RegisterForAppDetails?: (
      appid: number,
      cb: (details: { strLaunchOptions?: string }) => void
    ) => { unregister?: () => void };
  };
};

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

function Content() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [games, setGames] = useState<RunningGame[]>([]);
  const [launchCmd, setLaunchCmd] = useState<string>("wandlinux steam -- %command%");
  const [sharedLogin, setSharedLogin] = useState<boolean>(true);
  const [autoQuit, setAutoQuit] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [existingLaunchOpts, setExistingLaunchOpts] = useState<string>("");
  const [fallbackMscorlib, setFallbackMscorlib] = useState<MscorlibStatus | null>(null);

  const mainApp = Router.MainRunningApp;
  const activeGame = games[0] ?? null;
  const activeAppId = activeGame?.appid || (mainApp?.appid ? String(mainApp.appid) : "");
  const activeName = activeGame?.name || mainApp?.display_name || "No game running";
  const mscorlib = activeGame?.mscorlib ?? fallbackMscorlib;

  const refresh = useCallback(async () => {
    try {
      const [h, g, l] = await Promise.all([
        healthCheck(),
        getRunningGames(),
        getLaunchOption(),
      ]);
      setHealth(h);
      setGames(g);
      if (l?.command) setLaunchCmd(l.command);
      if (g.length === 0 && mainApp?.appid) {
        const st = await getPrefixStatus(String(mainApp.appid), "");
        setFallbackMscorlib(st.ok ? st.mscorlib ?? null : null);
      } else {
        setFallbackMscorlib(null);
      }
    } catch (e) {
      notify("WandLinux", `Refresh failed: ${String(e)}`);
    }
  }, [mainApp?.appid]);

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

  return (
    <>
      <PanelSection title="Running Game">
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
          <ButtonItem layout="below" disabled={busy || !canTarget} onClick={handleAttach}>
            {busy ? "Working…" : "Attach WeMod (2nd Window)"}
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
              disabled={busy}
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
      </PanelSection>

      <PanelSection title="mscorlib.dll Patch">
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy || !canTarget} onClick={() => handlePatch(false)}>
            Patch mscorlib.dll
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || !canTarget || (mscorlib ? !mscorlib.has_backup : false)}
            onClick={() => handlePatch(true)}
          >
            Restore Original mscorlib.dll
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Health Check">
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
              {health?.protontricks ? "Found" : "Missing"}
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
