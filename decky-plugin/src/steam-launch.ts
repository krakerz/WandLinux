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

export function buildAttachShortcutArgs(opts: {
  appid?: string;
  prefix?: string;
  gameExe?: string;
  sharedLogin: boolean;
  autoQuit: boolean;
}): string {
  const parts = ["attach", "--wait"];
  if (opts.appid) {
    parts.push("--appid", opts.appid);
  } else if (opts.prefix) {
    const escaped = opts.prefix.replace(/"/g, '\\"');
    parts.push("--prefix", `"${escaped}"`);
    if (opts.gameExe) {
      const exeEscaped = opts.gameExe.replace(/"/g, '\\"');
      parts.push("--game-exe", `"${exeEscaped}"`);
    }
  } else {
    parts.push("--auto");
  }
  if (!opts.sharedLogin) parts.push("--no-shared-login");
  if (!opts.autoQuit) parts.push("--no-autoquit");
  return parts.join(" ");
}
