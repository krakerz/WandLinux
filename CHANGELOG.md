# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.7] - 2026-12-25

### Fixed

- `wandlinux/reporters.py`, `wandlinux/watch.py`: WeMod sometimes attached to a
  game's crash reporter instead of the game ("Failed to detect Unity backend" in
  Cinderia). WeMod picks the process that uses the most memory, but Wine Mono
  reads the memory of the Linux process that has the same ID. The watcher now
  closes `crashpad_handler.exe` or `UnityCrashHandler32/64.exe` in the game's
  folder when its ID clashes like that, before WeMod starts and when a new one
  appears later. All other crash reporters keep running.
- `wandlinux/watch.py`: a `crashpad_handler.exe` that outlives the game no longer
  counts as the game, so WeMod closes on time.

## [1.2.6] - 2026-12-25

### Fixed

- `wandlinux/launch.py`: WeMod 11.x opened as a blank white window on systems
  with Flatpak `protontricks` (such as Bazzite) and Proton 11.0. The Steam
  Linux Runtime launch (`proton runinprefix`) never enabled DXVK, so WeMod fell
  back to Wine's builtin D3D. It now gets the same DXVK overrides that
  `protontricks` sets. In a prefix without DXVK (`PROTON_USE_WINED3D`), WeMod
  starts with `--disable-gpu` instead. `WANDLINUX_D3D=builtin` turns DXVK off.
- `wandlinux/gui.py`: at its default size the desktop app squeezed the
  **Output** box to one line on the Play tab and pushed the status bar out of
  the window. Only the game list shrinks now when the window is short, and the
  window opens as tall as its content needs (limited to the screen height).
- `wandlinux/gui.py`: the game list keeps its scrollbar in a narrow window.

### Changed

- `README.md`: restructured and updated for the 1.x features, with a preview of
  the desktop app.

## [1.2.5] - 2026-12-24

### Fixed

- `wandlinux/launch.py`: strip `dxgi` entries from inherited `WINEDLLOVERRIDES`
  inside `clean_env()` (via `_strip_dll_overrides()` and
  `_SCRUB_DLL_OVERRIDES`) while preserving unrelated overrides such as
  `winmm=n`. Steam/Bazzite exports `WINEDLLOVERRIDES=dxgi=n` for games; when
  inherited by `watch.py` -> WeMod, Proton 11.0 aborts repeatedly on
  unimplemented `dxgi.dll.DXGID3D10CreateDevice` and crash-loops WeMod's
  Chromium GPU process.

## [1.2.4] - 2026-12-24

### Fixed

- `wandlinux/targets.py`: extract executable basenames with `_exe_display_name()`
  / `_exe_token()` so Wine processes that pack arguments into `argv[0]` (e.g.
  `Z:\...\WeMod.exe --no-sandbox`) correctly report `wemod_running=True` without
  polluting `exes`, while keeping `WeModAuxiliaryService.exe` and
  `WeMod_ExecutionStub.exe` excluded.
- `decky-plugin/main.py` & `wandlinux/watch.py`: rotate non-empty
  `decky-attach.log` and `watch-<appid>.log` to `.prev.log` before overwriting on
  a new run, and add UTC `[HH:MM:SS]` prefixes to key `watch:` lifecycle lines.
- `wandlinux/diag.py`: expand **Pack Debug Log** into a one-shot, anonymized
  Game Mode troubleshooting bundle:
  - include processes matching `STEAM_COMPAT_DATA_PATH` / `WINEPREFIX` and
    expand `_ALLOWLIST_ENV` with Proton/DXVK/Wine/layer/LD_PRELOAD variables;
  - raise `collect_logs` default limit to 20 files and record `log_meta`
    (`mtime_utc`, size, truncated) in `summary.json` and `summary.txt`;
  - add `prefix-health.txt` (resolved Proton + version + `toolmanifest.vdf`,
    `config_info`, `dosdevices`, `WeMod`/`Wand` symlinks, `.NET` dirs,
    `CompatToolMapping` names only, safe `appmanifest` fields, `Temp` listing
    and matching log tails, `~/.wandlinux` wrapper) and `steam-libraryfolders.vdf`;
  - capture anonymized WeMod/Wand userdata logs (`games/logs/**`, text files in
    `games/crash/**`, `weobs/weobs.log`, `App/init.json`, `logs/*.log`,
    `service-ports.json`) plus metadata-only crash/Crashpad/trainer listings
    (never `Preferences`, `Local State`, `Cookies`, or binary `.dmp` contents);
  - add `system-health.txt` (`wandlinux`/Decky versions, `umu-run`, Flatpak
    `protontricks`, `/dev/ntsync`, `free -h`, `df -h`, detailed `/tmp/.wine-<uid>`
    servers) and `crash-info.txt` (filtered `coredumpctl`, user/kernel
    `journalctl` hints with `crash_hints` counts in `summary.json` and
    `summary.txt`), all with short subprocess timeouts.

## [1.2.3] - 2026-12-24

### Fixed

- `wandlinux/prefix.py`, `wandlinux/launch.py`, `wandlinux/cli.py`,
  `wandlinux/watch.py`: bypass Flatpak `protontricks` using Steam's own
  **Steam Linux Runtime** `_v2-entry-point` (`--verb=run -- <proton>/proton runinprefix ...`)
  on the host instead of `umu-run`. Older `umu-launcher` builds (such as 1.2.9
  on Bazzite 43) crash on Proton 11.0 / `steamrt4` with
  `ValueError: Failed to match ... with a container runtime`. The runtime is
  resolved generically from `<proton>/toolmanifest.vdf` (`require_tool_appid`)
  and `appmanifest_<id>.acf`, working across soldier, sniper, steamrt4, and
  future runtimes. Native `protontricks` stays unchanged; `umu-run` and Flatpak
  `protontricks` remain fallbacks when no runtime entry point is found.
- `wandlinux/launch.py`: scrub `WINEPREFIX`, `UMU_ID`, and stale nonexistent
  `XAUTHORITY` paths in `slr_env()`, populate `STEAM_COMPAT_DATA_PATH`,
  `STEAM_COMPAT_CLIENT_INSTALL_PATH`, `STEAM_COMPAT_APP_ID`, `SteamAppId`,
  `SteamGameId`, and `STEAM_COMPAT_MOUNTS` (including resolved paths for
  Bazzite `/home` -> `/var/home` symlinks), and mirror disabled
  fsync/esync/ntsync flags from a running prefix `wineserver`.
- `wandlinux/diag.py`: report `slr-bypass-flatpak` and `steam_runtime` in
  `summary.json` / `summary.txt`, and allowlist
  `STEAM_COMPAT_CLIENT_INSTALL_PATH`, `STEAM_COMPAT_MOUNTS`, `WINEFSYNC`,
  `WINEESYNC`, and `WINENTSYNC` in `processes.txt`.

## [1.2.2] - 2026-12-24

### Fixed

- `wandlinux/launch.py` & `wandlinux/cli.py`: bypass Flatpak `protontricks` via
  host `umu-run` (`PROTON_VERB=run`, `WINEPREFIX=<compat_dir>`,
  `GAMEID=umu-<appid>`) when `umu-run` is available and both the Steam prefix
  and Proton directory resolve. Flatpak isolates `/tmp`, which prevented Wine
  from seeing a running Steam game's `/tmp/.wine-<uid>` socket and spawned a
  second `wineserver` on the same prefix so WeMod could not hook the game.
  Native `protontricks` installs remain unchanged, and Flatpak `protontricks`
  remains the fallback when `umu-run` is unavailable.
- `wandlinux/prefix.py`: deduplicate `library_paths()` by resolved path so
  `/home` vs `/var/home` symlinks on Bazzite do not list Steam libraries twice.
- `wandlinux/diag.py` & `wandlinux/watch.py`: capture `launcher_mode`,
  running `wineserver` instances with a duplicate-wineserver warning, host
  `.wine-<uid>/server-*` socket dirs, `umu-run`/prefix env vars in
  `processes.txt`, `Steam libraries` count, and anonymized
  `prefix-libraryfolders.vdf` in the **Pack Debug Log** bundle (plus log the
  chosen launch mode in `watch-<appid>.log`) so Game Mode debugging needs no
  SSH or Desktop Mode.

## [1.2.1] - 2026-12-24

### Fixed

- `decky-plugin/plugin.json` & `decky-plugin/main.py`: run the Decky plugin
  with `"flags": ["root"]` so in-plugin Decky updates and **Restart Decky** can
  write to `~/homebrew/plugins/` and restart `plugin_loader`, while keeping
  prefixes, shared userdata, configs, and logs owned by the target user (never
  root). Guard `restart_decky()` when non-root, log update errors to
  `decky.logger`, and surface an actionable message in `updater.py` if a
  non-root install hits `PermissionError`.
- `wandlinux/x11.py` & `wandlinux/watch.py`: match WeMod windows by `WM_CLASS`
  (`wemod.exe`, `wand.exe`, `steam_app_<appid>` >=200×200) in addition to
  `_NET_WM_PID` so Gamescope tags WeMod in the `STEAM` menu even across
  Flatpak/`srt-bwrap` PID namespaces; match both raw and resolved
  `exe.parent` in `wemod_pids()` for `/home` vs `/var/home` on Bazzite; log
  window-tagging state to `watch-<appid>.log`.
- `wandlinux/diag.py`: inspect all `/tmp/.X11-unix/X*` displays (e.g. `:0` and
  `:1` under Gamescope) and include `wm_class` (no window titles) in
  `x11-windows.txt`.

## [1.2.0] - 2026-12-24

### Added

- Automatic cleanup of stale/existing WeMod, Wand, `wandlinux.watch`, and
  matching `protontricks-launch` / `bwrap` / `flatpak` / `umu-run` wrapper
  processes before launching (`wandlinux/watch.py` `stop_existing()`, called in
  `wandlinux attach`, `wandlinux steam`, and `watch --launch-when-game-runs`) so
  only one game runs WeMod at a time.
- `wandlinux stop [--dry-run] [--dir DIR]` CLI subcommand (`wandlinux/cli.py`).
- **Stop WeMod** button in the Decky plugin (`decky-plugin/main.py`
  `stop_wemod()`, `decky-plugin/src/index.tsx`).
- Anonymized diagnostics bundle (`wandlinux/diag.py`, `wandlinux diag` CLI
  subcommand writing `~/wandlinux-debug-<timestamp>.tar.gz`, and **Save Debug
  Bundle** button in the Decky plugin).

### Fixed

- `decky-plugin/main.py`: extract `_running_game_env()` to forward `DISPLAY`,
  `WAYLAND_DISPLAY`, and `XAUTHORITY` from the running game's
  `/proc/<pid>/environ` during `attach_game()` (fixing missing display env vars
  in `steam-runtime-launch-client --pass-env` on Bazzite), include `XAUTHORITY`
  in `_PASS_ENV` for `runuser`, and replace empty `DISPLAY=""` values in
  `_user_env()`.
- `decky-plugin/main.py`: detect bare Flatpak wrapper shims in `health_check()`
  via `wandlinux.launch._is_flatpak_wrapper()` so Bazzite reports
  `Found (Flatpak)` instead of `Found`.
- `wandlinux/cli.py`: resolve the active launcher (and Flatpak args) when
  printing `[4/4] launch:` so Flatpak installs display the actual `flatpak run`
  command instead of a hardcoded `protontricks-launch`.

## [1.1.0] - 2026-12-24

### Added

- Decky plugin self-updater (`decky-plugin/updater.py`, `decky-plugin/main.py`,
  `decky-plugin/src/index.tsx`):
  - Checks published GitHub releases (`krakerz/WandLinux`) on startup (toggleable
    in **Updates**) and updates both the WandLinux CLI (`wandlinux-v<ver>.tar.gz`,
    run via `install.sh` as the target user for `~/.local` installs) and the Decky
    plugin (`wandlinux-decky-v<ver>.zip`, SHA-256 verified, archive-validated,
    atomic swap with rollback, and a **Restart Decky** button).
  - **Changelog** button opens a modal rendering full GitHub-Flavored Markdown
    via `marked` (`decky-plugin/src/MarkdownBody.tsx`, pure React elements with
    no `dangerouslySetInnerHTML`).
- Prerequisite gating in the Decky plugin (`decky-plugin/src/index.tsx`,
  `decky-plugin/main.py`): disables **Attach**, **Add / Update WeMod Shortcut**,
  **Inject Launch Option**, and **Patch / Restore** when their required tools
  are missing, shows a **Requirements missing** banner listing what's absent,
  and keeps **Remove Launch Option**, **Copy Launch Option**, **Updates**, and
  **Recheck Health** always enabled.
- First-class Flatpak support for Bazzite / SteamOS (`wandlinux/launch.py`,
  `wandlinux/prefix.py`, `decky-plugin/main.py`):
  - Discovers Flatpak Steam (`~/.var/app/com.valvesoftware.Steam/.local/share/Steam`)
    and falls back to `flatpak run --command=protontricks-launch
    com.github.Matoking.protontricks` automatically when native
    `protontricks-launch` is missing or is a bare Flatpak wrapper shim,
    forwarding key environment variables via `--env=` and mounting resolved
    `~/.local/share/wandlinux`, Steam root (handles Bazzite/ostree `/home` ->
    `/var/home` symlinks), and non-default compatdata dirs via `--filesystem=`.
  - Decky health check detects Flatpak `com.github.Matoking.protontricks` as the
    target user and displays `Found (Flatpak)`.

### Fixed

- `decky-plugin/main.py`: summarize `attach_game` failures to the most
  informative error line (skipping leading `protontricks (WARNING):` noise such
  as `Unknown Flatpak file system permission ...`) so Steam's single-line toast
  shows the real failure reason while keeping the full output in `stdout` and
  `~/.local/state/wandlinux/decky-attach.log`.

### Changed

- `decky-plugin/README.md`: document the Flatpak `protontricks` filesystem
  override for `~/.local/share/wandlinux` and the attach log path.
- `scripts/package.sh`, `.github/workflows/ci-build.yml`: include
  `decky-plugin/updater.py` and `CHANGELOG.md` in the Decky plugin zip.

## [1.0.4] - 2026-12-24

### Fixed

- `decky-plugin/main.py`: stop passing Decky Loader's bundled `LD_LIBRARY_PATH`
  to Proton, `wandlinux` and other host programs. On systems whose Python
  matches Decky's bundled version (seen on Bazzite), `python3` crashed with
  `No module named 'encodings'` and the plugin reported "Failed to initialize
  standalone prefix".

## [1.0.3] - 2026-12-09

### Fixed

- `wandlinux/userdata.py`, `wandlinux/x11.py`, `wandlinux/cli.py`,
  `wandlinux/watch.py`: auto-sanitize oversized, negative, malformed, or
  offscreen saved window `bounds` in `App/init.json` against the active X11
  root window size before launching WeMod/Wand, preventing clipped or offscreen
  windows when switching between Desktop Mode and Steam Game Mode (`gamescope`).

## [1.0.2] - 2026-12-09

### Fixed

- `wandlinux/x11.py`, `wandlinux/watch.py`: tag WeMod's mapped X11 windows with
  `STEAM_GAME=<appid>` via stdlib `ctypes` (`libX11.so.6`) so Steam Game Mode
  (`gamescope`) always lists WeMod in the STEAM window switcher even with
  `LD_PRELOAD` scrubbed, and automatically restore any game window stuck in
  `WM_STATE=3` (`IconicState` / shrunk `160×31` DXVK surface) on mid-game
  attach or WeMod close.

## [1.0.1] - 2026-12-09

### Added

- `wandlinux/prefix.py`, `decky-plugin/main.py`, `decky-plugin/src/index.tsx`:
  automatically initialize the standalone WeMod Proton prefix (via Steam's
  default `CompatToolMapping["0"]` or fallback Proton), patch `mscorlib.dll`,
  link shared login, and select the matching compatibility tool when
  creating/updating the `"WeMod"` non-Steam shortcut.
- `wandlinux/prefix.py`, `wandlinux/cli.py`, `wandlinux/watch.py`,
  `decky-plugin/main.py`: sync all host Steam libraries into each prefix's
  `libraryfolders.vdf` as stable `Z:\...` paths (and after Proton startup in
  deferred Steam mode) so WeMod sees the full Steam library consistently across
  prefixes and standalone WeMod.
- `decky-plugin/src/steam-launch.ts`, `wandlinux/watch.py`, `decky-plugin/main.py`,
  `decky-plugin/src/index.tsx`: isolate the standalone WeMod Steam shortcut's
  Vulkan layers (`VK_LOADER_LAYERS_DISABLE=~all~`,
  `VK_LOADER_LAYERS_ALLOW=VK_LAYER_MESA_device_select`, `ENABLE_GAMESCOPE_WSI=0`,
  `DISABLE_LSFGVK=1`, `DISABLE_LSFG=1`) and add a configurable launch delay
  (default 5s, 0–30s slider in the Decky plugin UI, `WANDLINUX_LAUNCH_DELAY` /
  `--delay` / `config.json`) after game start before launching WeMod.

### Fixed

- `wandlinux/prefix.py`: `proton_display_name()` now returns the internal
  `compat_tools` key from `compatibilitytool.vdf` (e.g. `proton-cachyos-slr`,
  `UMU-Proton-10.0-4-proton`) instead of `display_name`
  (`proton-cachyos-11.0-20261015 (steam linux runtime)`), matching the exact
  name `protontricks` expects in `PROTON_VERSION`.
- `wandlinux/cli.py`: `_shared_dir()` resolves bare build names passed via
  `--dir` (e.g. `--dir wemod-11.6.0` from the GUI) under `$XDG_DATA_HOME/wandlinux/`.
- `wandlinux/watch.py`: match Wine/Proton single-token `argv[0]` command lines
  (e.g. `WeMod.exe --no-sandbox`, `Game.exe -arg`) and mark `seen_game = True`
  after deferred Steam-mode detection so the watcher exits cleanly instead of
  holding Steam's `reaper` open after the game and WeMod exit.
- `wandlinux/launch.py`: isolate WeMod's process from all third-party Vulkan
  layers (`VK_LOADER_LAYERS_DISABLE=~all~`, allowing only
  `VK_LAYER_MESA_device_select`, opt-out via `WANDLINUX_KEEP_LAYERS=1`) and
  scrub overlay/frame-gen/HUD/preload env vars (`LSFG*`, `MANGOHUD*`,
  `VKBASALT*`, `OBS_VKCAPTURE*`, `DXVK_HUD`, `DXVK_FRAME_RATE`, `GALLIUM_HUD`,
  `VK_INSTANCE_LAYERS`, `LD_PRELOAD`/`LD_AUDIT`, etc.) so unknown performance
  and frame-gen tools stay on the game and never hook WeMod's Chromium UI.
- `wandlinux/watch.py`: log deferred Steam-mode WeMod launches to
  `~/.local/state/wandlinux/watch-<appid>.log` instead of discarding output to
  `DEVNULL`.

## [1.0.0] - 2026-12-08

### Changed

- `wandlinux/prefix.py`, `wandlinux/launch.py`, `wandlinux/cli.py`:
  - Resolve the target game's Proton directly from the live game process
    (`/proc/<pid>` `STEAM_COMPAT_TOOL_PATHS` / `PROTONPATH` / `proton` argv)
    first, then Steam's `config/config.vdf` (`CompatToolMapping`), falling back
    to the prefix's `config_info` only when needed.
  - Resolve Proton's display name (`compatibilitytool.vdf` `display_name` or
    `appmanifest_*.acf` `name`) for `PROTON_VERSION` instead of passing raw
    folder names, preventing `wine client error:0: version mismatch` with
    custom Protons.

### Fixed

- `wandlinux/targets.py`:
  - `running_targets()` ignores leftover `protontricks` / `srt-launcher-service`
    / `pv-adverb` / `srt-bwrap` daemons, WandLinux's own standalone prefix
    (`~/.local/share/wandlinux/prefix`), and prefixes with no active game `.exe`
    (helper/WeMod-only leftovers), and sorts active game `.exe` targets first.
  - Captures `SteamAppId` / `STEAM_COMPAT_APP_ID` for non-Steam shortcuts using
    custom `STEAM_COMPAT_DATA_PATH` prefixes.
- `decky-plugin/main.py`:
  - `_running_game_display()` prefers the actual game `.exe` process's
    `DISPLAY` over Steam/helper processes and ignores `protontricks`/`srt-*`.
  - `attach_game()` and `_resolve_prefix()` pass `--prefix` /
    `resolve_wine_prefix()` for custom non-`compatdata` prefixes instead of
    failing on `--appid`.
- `decky-plugin/src/index.tsx`:
  - Prefers `Router.MainRunningApp` over `games[0]` so switching games in Steam
    immediately updates the active target (and Launch Option / Attach actions),
    while ignoring the standalone `"WeMod"` shortcut itself as a target.
  - Matches single-running custom-prefix (`umu`) non-Steam games when
    `Router.MainRunningApp` has no matching `compatdata` appid.
  - **Add / Update WeMod Shortcut** now always uses WandLinux's own standalone
    prefix (`~/.local/share/wandlinux/prefix`) instead of the running game's
    compatdata prefix.

## [0.10.3] - 2026-12-08

### Fixed

- `decky-plugin/main.py`:
  - `attach_game` now writes output to `~/.local/state/wandlinux/decky-attach.log`
    instead of `capture_output=True` pipes, preventing a 30s hang while
    `WeMod.exe` holds inherited stdout/stderr open.
  - `_as_user_cmd` explicitly forwards `HOME`, `XDG_*`, `DBUS_SESSION_BUS_ADDRESS`,
    `DISPLAY`, and `WAYLAND_DISPLAY` through `runuser -u <user> -- env ...` so
    `runuser` doesn't strip them when `plugin_loader` runs as `root`.
- `decky-plugin/src/index.tsx`: prefix-matched Proton display names (e.g.
  `Proton 9.0` -> `Proton 9.0-4`) and renamed legacy `WandLinux (WeMod)`
  shortcuts to `WeMod` on update.

## [0.10.2] - 2026-12-08

### Fixed

- `launch_wemod` (`wandlinux/launch.py`) now sets `SteamAppId` / `SteamGameId`
  so gamescope groups WeMod's window with the game in the STEAM menu, and
  raises `DEFAULT_GRACE_SECONDS` to `2.0s` so early `protontricks-launch`
  failures are surfaced instead of reporting success.

## [0.10.1] - 2026-12-08

### Fixed

- `launch_wemod` (`wandlinux/launch.py`) now sets `PROTON_VERSION` from the
  prefix's `config_info` Proton directory so `protontricks-launch` uses the
  exact Proton version running the game (fixes `wine client error:0: version
  mismatch` when e.g. `Proton 11.0` is used instead of the default Proton).
- **Add / Update WeMod Shortcut** in `decky-plugin/src/index.tsx` and
  `decky-plugin/main.py`:
  - Deduplicates by saved shortcut ID, `shortcuts.vdf` `Exe` path
    (`find_wemod_shortcut`), and app name so only one `WeMod` shortcut is
    created and subsequent runs update it.
  - Matches the running game's Proton compatibility tool (e.g. Proton 9 / 11)
    on the `WeMod` shortcut via `SpecifyCompatTool`.
  - Uses `~/.local/share/wandlinux/prefix` as the dedicated standalone prefix
    when no game is running, and patches it when initialized.

## [0.10.0] - 2026-12-08

### Added

- Decky plugin (`decky-plugin/src/index.tsx`, `decky-plugin/src/steam-launch.ts`,
  `decky-plugin/main.py`):
  - **Add / Update WeMod Shortcut** creates or updates a `"WeMod"` non-Steam
    shortcut pointing directly to `WeMod.exe` (`STEAM_COMPAT_DATA_PATH` set to
    the target game's prefix + Proton compatibility tool), auto-patching
    `mscorlib.dll` and linking shared login without launching it.
  - Auto-checks and re-patches `mscorlib.dll` on panel refresh / shortcut
    update if a prefix was wiped or recreated.

### Fixed

- **Attach WeMod (2nd Window)** in the Decky plugin now detects the running
  game's `DISPLAY` (e.g. `:1` in gamescope) from `/proc/<pid>/environ` so WeMod
  opens on the game's XWayland display.

## [0.9.0] - 2026-12-08

### Added

- `wandlinux attach` now supports `--auto` (auto-detect the currently running
  Proton/umu game) and `--wait` (wait for WeMod to exit so Steam keeps a
  non-Steam shortcut marked as running).
- Decky plugin **Health Check** now displays both the Decky plugin version
  (`package.json`) and the installed WandLinux version.

## [0.8.0] - 2026-12-08

### Added

- `install.sh` now installs `~/.wandlinux` (removed on `--uninstall`) for the
  default `~/.local` prefix so Steam Launch Options can use
  `~/.wandlinux %command%`.
- `decky-plugin` (`get_launch_option`, `steam-launch.ts`) prefers
  `~/.wandlinux %command%` when `~/.wandlinux` is present and supports
  injecting/stripping both `~/.wandlinux %command%` and
  `wandlinux steam -- %command%`.

### Fixed

- Fixed "Copy Launch Option" in the Decky plugin (`decky-plugin/src/index.tsx`
  and `decky-plugin/main.py`): added `document.execCommand("copy")` and a
  backend `copy_to_clipboard` (`wl-copy` / `xclip` / `xsel`) fallback with
  `gamescope-*` / `wayland-*` socket detection when `navigator.clipboard` is
  blocked in Steam's CEF.

## [0.7.1] - 2026-12-08

### Fixed

- Added `"type": "module"` to `decky-plugin/package.json` so Decky Loader's
  frontend loads the plugin as an ES module instead of failing with
  `Unexpected token 'export'`.
- Replaced the plugin icon with a custom `WandIcon` SVG in `decky-plugin/src/index.tsx`.

## [0.7.0] - 2026-12-08

### Added

- `install.sh` (`--prefix`, `--no-desktop`, `--uninstall`) and `INSTALL.txt`
  for installing from a release tarball or checkout without `pip`.
- Decky Loader plugin (`decky-plugin/`): Quick Access Menu UI for detecting
  running games, attaching WeMod, injecting/removing Steam launch options,
  patching/restoring `mscorlib.dll`, and running health checks.

### Changed

- Revamped `wandlinux gui` with a dark slate theme, segmented tab bar,
  build-readiness badge, and fixed source folder/installer browsing.

## [0.6.0] - 2026-11-05

### Added

- **`wandlinux gui`** — a small tkinter window listing running/known games and
  prefixes, launching WeMod into the selected one, running setup/patch/unpatch,
  and offering install helpers (bin symlink, pipx command, .desktop entry).
  Needs the distro tk package (Arch: `tk`, Debian/Ubuntu: `python3-tk`,
  Fedora: `python3-tkinter`).
- Running game/prefix detection: scans `/proc` for `STEAM_COMPAT_DATA_PATH` /
  `WINEPREFIX`, groups by prefix, and names Steam games from appmanifest /
  shortcuts.vdf.
- Install helpers: `link_bin` (~/.local/bin symlink), `pipx_command`, and
  `write_desktop_entry` (`wandlinux.desktop`).
- `patch`/`unpatch --prefix PATH` now works without `--appid` (umu prefixes).

## [0.5.0] - 2026-11-05

### Added

- **Non-Steam game support.** `attach --prefix PATH` without `--appid` patches
  a standalone Proton/umu prefix and starts WeMod through `umu-run`. Proton is
  detected from the prefix's `config_info`, or given with `--proton PATH`;
  `--gameid` sets the umu `GAMEID`.
- WeMod is started with `PROTON_VERB=run` for non-Steam prefixes: umu's default
  `waitforexitandrun` waited for the running game to exit before starting it.
- `--game-exe NAME.exe` for `attach` and `steam`: auto-quit by process name,
  needed for non-Steam games and Steam shortcuts.

## [0.4.0] - 2026-11-05

### Added

- **WeMod/Wand 12.x launch support (experimental).** The same mscorlib patch
  works for 12.x; the app-side handling is now version-aware. Note: the 12.x
  window still does not render under Proton's Wine 11.0 (see the README); 11.6
  is the latest version that works. A build directory containing
  `Wand.exe` is treated as 12.x: `Wand.exe` is launched (`WeMod.exe` is only a
  stub there), shared login uses `Roaming/Wand` (stored in
  `wandlinux/wand-userdata`), and auto-quit also closes `Wand.exe`.
- `setup --from-dir` names the shared dir after the build
  (`wand-<version>` / `wemod-<version>`, version read from `app.asar`).
  `attach`/`steam` use the newest installed build unless `--dir` is given.

### Fixed

- **12.x in Proton prefixes (partial).** Wand is launched with Wine's builtin
  D3D and `d3dcompiler_47` (`WINEDLLOVERRIDES`, per-process; the game keeps
  DXVK), which fixes shader compilation but not the final window rendering.
  Set `WANDLINUX_D3D=dxvk` to opt out.
- `setup --installer` without `--dir` now names the shared dir from the
  extracted build instead of always using `wemod-11.6`.
- **Steam mode:** WeMod now starts after the game is running (a detached watcher
  launches it), so protontricks' Wine no longer starts the prefix's wineserver
  before Proton does.
- WeMod is launched with Steam's runtime variables (`LD_LIBRARY_PATH`,
  `LD_PRELOAD`, `WINEDLLPATH`, ...) removed; inherited, they broke OpenGL and
  left WeMod without a window.

## [0.3.2] - 2026-11-05

### Fixed

- **Steam launch wrapper now works when Steam doesn't export env vars.** `steam`
  previously aborted with exit 1 if `STEAM_COMPAT_DATA_PATH`/`SteamAppId` weren't
  set (Steam sets them inside the Proton container, not always for the launch
  wrapper). It now warns and starts the game anyway, matching the non-strict
  design. `--strict` still aborts on setup failure.

### Added

- `wandlinux steam` accepts `--appid N` and `--steam-root PATH` (plus `--prefix`)
  so you can hardcode the game instead of relying on Steam's env vars:

      wandlinux steam --appid 1868140 -- %command%

## [0.3.1] - 2026-11-05

### Fixed

- **Auto-quit with a real game.** The watcher matched the game path anywhere in
  a process command line, but Steam's `reaper`, pressure-vessel helpers and
  `steam.exe` keep that path after the game exits, so WeMod never closed. Only
  the game's own `argv[0]` now counts (and `unitycrashhandler`/`steam.exe` are
  ignored). Verified live: WeMod closed 7 s after the game exited while a
  leftover process still held the game path.
- `/proc` cmdlines are parsed as real argv lists, so paths containing spaces
  (`Dave the Diver`) are no longer truncated.

### Changed

- `--no-sandbox` is now added to every launch automatically; it is required on
  Wine/Proton (the GPU process dies on unsupported sandbox attributes
  otherwise). `--disable-gpu` is no longer needed.

## [0.3.0] - 2026-11-05

### Added

- **Auto-quit**: `attach` and `steam` now start a detached watchdog
  (`wandlinux/watch.py`, `python -m wandlinux.watch`) that closes WeMod about
  5 s after the game process exits. It locates the game via
  `appmanifest_<appid>.acf`, waits up to 90 s for WeMod to finish starting,
  never kills WeMod before the game has been seen, and exits on its own if
  WeMod is closed first. `--no-autoquit` opts out.
- Tests for the watcher (manifest parsing, WeMod PID matching, self-match
  guard, grace period, start timeout, dedupe, detach). Suite is now 69 tests.

### Fixed

- `setup --installer <missing>` returned 0 when the shared dir already existed
  (it short-circuited on "already populated" before validating the installer);
  it now reports the missing file.
- The watcher no longer matches its own `--wemod-exe` argument and keeps
  running forever.

### Documented

- The working Chromium flags on Wine/Proton: `--disable-gpu --no-sandbox`.
  Without `--no-sandbox` the GPU process retries and dies on
  `CreateProcessInternalW Unsupported attribute 0x2000e`, surfacing as
  `GPU process launch failed: error_code=43`.

## [0.2.0] - 2026-11-05

### Added

- Test suites for `extract`, `userdata`, `launch`, and the CLI, plus extra
  patch cases (plausible signature fallback, legacy backups). The suite is now
  54 tests, all stdlib `unittest`.
- `wandlinux steam --strict`: abort instead of starting the game when WeMod
  setup fails. The default remains "warn and start the game anyway".
- `pyproject.toml` with a `wandlinux` console script and a dynamic version
  read from `wandlinux.__version__`.

### Changed

- `launch_wemod` now reports an immediate non-zero exit from
  `protontricks-launch` instead of silently treating the launch as successful.
  A zero exit is still accepted (some launchers detach and return).
- Signature scanning rejects an implausible fallback hit (zero or 0xFFFFFFFF
  version fields) rather than patching unrelated bytes.
- `wandlinux unpatch` falls back to legacy `*.penguin-bak` backups when no
  `*.wandlinux-bak` exists (the manually patched prefixes from the PenguinStaff
  session used that suffix).

### Fixed

- Removed a redundant signature scan in `patch_buffer` (read the version from
  the offset already found).
- `setup --from-dir` now raises a clear error when the source and destination
  are the same directory.

## [0.1.0] - 2026-11-05

### Added

- Initial scaffold: `setup`, `attach`, `steam`, `patch`, and `unpatch`
  subcommands; mscorlib version patching; Steam prefix discovery; shared-login
  symlink; `protontricks-launch` wrapper; `--dry-run`; nine unit tests.
