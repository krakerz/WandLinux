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

export function buildWeModShortcutLaunchOptions(compatdata?: string): string {
  if (!compatdata) {
    return "%command% --no-sandbox";
  }
  const escaped = compatdata.replace(/"/g, '\\"');
  return `STEAM_COMPAT_DATA_PATH="${escaped}" %command% --no-sandbox`;
}
