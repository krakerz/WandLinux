/**
 * Helpers for merging or removing the WandLinux Steam launch wrapper
 * while preserving existing env-var prefixes (e.g. MANGOHUD=1 %command%).
 */

export function buildInjectedLaunchOption(existing: string, wrapperCmd: string): string {
  const trimmed = existing.trim();
  if (!trimmed) {
    return wrapperCmd;
  }
  if (trimmed.includes("wandlinux steam --")) {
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
    .replace(/\s+/g, " ")
    .trim();
  return cleaned === "%command%" ? "" : cleaned;
}
