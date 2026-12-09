/**
 * Helpers for merging or removing the WandLinux Steam launch wrapper
 * while preserving existing env-var prefixes (e.g. MANGOHUD=1 %command%).
 */

export function hasInjectedLaunchOption(existing: string): boolean {
  return /(?:^|\s)\S*\.wandlinux(?:\s|$)/.test(existing) || existing.includes("wandlinux steam --");
}

export function buildInjectedLaunchOption(existing: string, wrapperCmd: string): string {
  const trimmed = existing.trim();
  if (!trimmed) {
    return wrapperCmd;
  }
  if (hasInjectedLaunchOption(trimmed)) {
    return trimmed;
  }
  const wrapperPrefix = wrapperCmd.replace(/\s*%command%\s*$/, "").trim();
  if (trimmed.includes("%command%")) {
    return trimmed.replace("%command%", `${wrapperPrefix} %command%`);
  }
  return `${wrapperPrefix} %command% ${trimmed}`;
}

export function stripInjectedLaunchOption(existing: string): string {
  const trimmed = existing.trim();
  if (!trimmed) {
    return "";
  }
  const cleaned = trimmed
    .replace(/(?:^|\s)\S*wandlinux\s+steam\s+--\s+%command%/g, " %command%")
    .replace(/(?:^|\s)\S*\.wandlinux\s+%command%/g, " %command%")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned === "%command%" ? "" : cleaned;
}

const WEMOD_LAYER_ISOLATION =
  "VK_LOADER_LAYERS_DISABLE=~all~ VK_LOADER_LAYERS_ALLOW=VK_LAYER_MESA_device_select ENABLE_GAMESCOPE_WSI=0 DISABLE_LSFGVK=1 DISABLE_LSFG=1";

export function buildWeModShortcutLaunchOptions(compatdata?: string): string {
  if (!compatdata) {
    return `${WEMOD_LAYER_ISOLATION} %command% --no-sandbox`;
  }
  const escaped = compatdata.replace(/"/g, '\\"');
  return `STEAM_COMPAT_DATA_PATH="${escaped}" ${WEMOD_LAYER_ISOLATION} %command% --no-sandbox`;
}
