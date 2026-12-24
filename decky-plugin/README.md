# WandLinux Decky Plugin

Decky Loader Quick Access Menu plugin for **WandLinux**.

## Features

- **Running game detection:** Automatically detects active Steam Proton / umu prefixes and shows whether WeMod is open and whether `mscorlib.dll` is patched.
- **One-click Attach:** Launches WeMod into the running game's prefix as a second window in Game Mode (`gamescope`), with toggles for shared login and auto-quit.
- **Steam Launch Option injector:** Injects or removes `wandlinux steam -- %command%` directly into the running game's Steam Launch Options (preserving existing env vars), or copies it to the clipboard.
- **mscorlib.dll patch / restore:** Inspects, patches, and restores `mscorlib.dll` backups for the active prefix.
- **Health check:** Verifies WandLinux CLI/package, WeMod 11.6 build readiness, `protontricks-launch`, and `umu-run`.

## Build from source

Requires Node.js 18+ and `npm` (or `pnpm`):

```sh
cd decky-plugin
npm install
npm run typecheck
npm run build
```

This produces `dist/index.js`. Package `plugin.json`, `main.py`, `package.json`, and `dist/` into a `WandLinux/` folder inside a `.zip` and install via Decky Loader's Developer Mode ("Install Plugin from ZIP").

## Prerequisites on SteamOS / Linux

1. Install WandLinux (`./install.sh` from a WandLinux release or checkout).
2. Set up a WeMod 11.6 build (`wandlinux setup --from-dir ...`).
3. Ensure `protontricks-launch` is installed and on `PATH`. If using Flatpak `protontricks` (`com.github.Matoking.protontricks`), grant access to WandLinux and any extra Steam libraries (warnings like `Unknown Flatpak file system permission` are harmless):

```sh
flatpak override --user --filesystem="$HOME/.local/share/wandlinux" com.github.Matoking.protontricks
```

Full attach output is saved to `~/.local/state/wandlinux/decky-attach.log`.
