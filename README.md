# WandLinux

Run genuine WeMod inside a game's Proton prefix on Linux, using Proton's wine-mono to host the trainer.

## Description

WeMod 11.6 (Electron 34) refuses to start under Proton because wine-mono's `mscorlib.dll` stub reports an old .NET version. WandLinux patches that version field in the game's prefix, links one shared WeMod login across prefixes, and starts WeMod in the same wineserver as the game so it can see it (via `protontricks-launch`, or `umu-run` for standalone prefixes). No .NET install and no prefix download: the targeted wine-mono `mscorlib.dll` stub is the only file changed. Stdlib-only Python 3.11+.

**Latest version that works: WeMod 11.6.** Newer builds (Wand 12.x) are detected and launched but their window does not render under Proton's Wine; see [WeMod/Wand 12.x status](#wemodwand-12x-status).

## Features

- Two modes: attach to a game that is already running, or wrap the game's Steam launch option
- Works with Steam games, non-Steam shortcuts and standalone Proton/umu prefixes
- One shared WeMod login for all games
- WeMod closes by itself when the game exits (auto-quit)
- Reversible: the patched file is backed up and `unpatch` restores it
- `--dry-run` prints the plan and changes nothing
- Tkinter GUI (`wandlinux gui`) for launching, patching, setup and install helpers

## Dependencies

### Runtime

- Linux with Steam and a Proton version that ships wine-mono
- Python 3.11 or newer (no third-party Python packages)
- `protontricks-launch` (from [protontricks](https://github.com/Matoking/protontricks)) on `PATH`. Arch: `sudo pacman -S protontricks`
- `umu-run` (umu-launcher) on `PATH`, only for standalone Proton/umu prefixes (`attach --prefix`). Arch: `umu-launcher`
- tkinter, only for `wandlinux gui`. Arch: `tk`; Debian/Ubuntu: `python3-tk`; Fedora: `python3-tkinter`
- A WeMod 11.x build (`WeMod.exe` and `resources/app.asar`) to feed to `wandlinux setup`

### Build

Only needed to build a wheel: `setuptools` >= 68 and the `build` Python module.

## Installation

From a release archive or a checkout (installs into `~/.local/bin` and creates a desktop entry, no `pip` needed):

    ./install.sh                       # or: ./install.sh --prefix DIR --no-desktop
    wandlinux --version

To uninstall:

    ./install.sh --uninstall

Or install via `pipx` / `pip` from a checkout:

    pipx install .                     # recommended on PEP 668 distros (Arch, Ubuntu, Fedora)
    python3 -m pip install -e .        # editable dev install

The GUI's Install tab also offers helpers: link `wandlinux` into
`~/.local/bin`, copy the `pipx install <repo>` command, or create a desktop
entry.

## Building from source

From a clean clone, with the [build dependencies](#build) installed:

    python3 -m build --wheel --no-isolation
    python3 -m pip install dist/wandlinux-*.whl

Run the tests (they use temporary directories and never touch a real prefix):

    python3 -m unittest -v

The suite covers patch, prefix discovery, extract (including a synthetic
Squirrel installer and zip-slip guard), shared userdata, launch, the auto-quit
watcher, and the CLI.

## Usage

Run from the checkout as `bin/wandlinux ...` or `python -m wandlinux ...`.

    wandlinux --version
    wandlinux <subcommand> --dry-run ...   # print the plan, change nothing

### 1. Prepare the WeMod build (once)

    wandlinux setup --from-dir /path/to/wemod_bin      # supported
    wandlinux setup --installer WeMod-Setup.exe        # best effort

`--from-dir` must contain `resources/app.asar` and `WeMod.exe` (11.x) or
`Wand.exe` (12.x, detected automatically). It is copied to
`$XDG_DATA_HOME/wandlinux/<wemod|wand>-<version>` (default `~/.local/share/...`,
e.g. `wand-12.68.0`); `attach`/`steam` use the newest installed build. Use
`--dir` to change it and `--force` to refresh. `--installer` scans the Squirrel
installer for the embedded ZIP (EOCD scan), pulls `*-full.nupkg` and extracts
`lib/net45/*`. It is less tested; prefer `--from-dir`.

### 2. Two modes

**Mode 2, attach** (game already running in the prefix):

    wandlinux attach --appid 1868140 [--prefix PATH] [--steam-root PATH] \
        [--no-shared-login] [--no-autoquit] [-- <extra chromium args>]

Discovers the prefix (Steam root + `libraryfolders.vdf`), patches mscorlib,
links shared login data, and launches WeMod via
`protontricks-launch --appid N WeMod.exe`. Same prefix means same wineserver,
so WeMod sees the game.

On Wine/Proton, WeMod's Chromium GPU process fails to start unless the sandbox
attributes are skipped. `--no-sandbox` is therefore **added automatically** to
every launch (the printed command shows it):

    wandlinux attach --appid 1868140

Without it the log fills with `GPU process launch failed: error_code=43` and no
window appears. `--disable-gpu` is optional; pass anything after `--` if you
want extra Chromium flags:

    wandlinux attach --appid 1868140 -- --disable-gpu

WeMod is closed automatically when the game exits (a detached watcher polls the
game's cmdline and stops WeMod about 5 s after it disappears). Disable it with
`--no-autoquit`. The watcher also exits by itself if WeMod is closed first.

**Mode 1, Steam launch option wrapper**: set the game's Launch Options to

    /path/to/WandLinux/bin/wandlinux steam -- %command%

It reads `STEAM_COMPAT_DATA_PATH` and `SteamAppId`/`STEAM_COMPAT_APP_ID`,
patches the prefix, starts WeMod in the background, then `exec`s the game
command so Steam keeps tracking it. Only the explicit `steam --` form is
supported.

If WeMod setup fails, the game still starts (with a warning on stderr). Add
`--strict` before `--` to abort instead:

    wandlinux steam --strict -- %command%

Manual: `wandlinux patch --appid N` and `wandlinux unpatch --appid N`.

### Auto-quit

`attach` and `steam` start a small detached watchdog
(`python -m wandlinux.watch`) that closes WeMod a few seconds after the game
process exits. It finds the game through `appmanifest_<appid>.acf`, waits for
WeMod to finish starting, and stays idle if the game was never started. Add
`--no-autoquit` to keep WeMod open after the game closes.

Only the game's own `argv[0]` counts as "running". Steam's `reaper`,
pressure-vessel helpers and `steam.exe` keep the game path in their command
lines and outlive the game; matching them would mean WeMod never closes.

### Shared login

By default `<pfx>/drive_c/users/steamuser/AppData/Roaming/WeMod` becomes a
symlink to `$XDG_DATA_HOME/wandlinux/wemod-userdata`, so you log in once for
all games. An existing real directory is moved into the shared dir (or kept as
`WeMod.wandlinux-bak` if the shared dir is already populated). Disable with
`--no-shared-login`.

### Graphical interface

Run `wandlinux gui`. It opens a window with three tabs:

- **Play** — running/known games and prefixes; launch WeMod, patch/unpatch.
- **WeMod build** — pick the installed build or an installer `.exe`, run setup.
- **Install** — link `wandlinux` into `~/.local/bin`, copy the pipx command,
  create a desktop entry (`Icon=applications-games` from the icon theme).

Jobs run one at a time on a worker thread; output streams into a shared log
pane.

### Non-Steam games

**Steam shortcuts** (a non-Steam game added to Steam) have their own Proton
prefix and appid, so they work with `attach`. List the appids with
`protontricks -l`, then:

    wandlinux attach --appid <shortcut appid> --game-exe Game.exe

**Standalone Proton/umu prefixes** (for example a shared `~/Games/default`
prefix) are attached with `--prefix` and no `--appid`:

    wandlinux attach --prefix ~/Games/default --game-exe Game.exe
    wandlinux attach --prefix ~/Games/default --proton ~/.local/share/Steam/compatibilitytools.d/GE-Proton10-1 \
        --game-exe Game.exe [--gameid umu-12345]

- Needs `umu-run` on `PATH`; WeMod is started with `umu-run <WeMod.exe>` and
  `WINEPREFIX`/`PROTONPATH`/`GAMEID` set.
- Proton is read from the prefix's `config_info` file; pass `--proton PATH` if
  it is missing. `--gameid` is optional (umu's default is used otherwise).
- Run the game first through the same prefix and the same Proton, so WeMod
  joins its wineserver and can see the game.
- `--game-exe NAME.exe` enables auto-quit: the watcher looks for a process by
  that name. Without it WeMod stays open after the game exits. `--game-exe`
  also works with `--appid` (and with `steam`) for Steam shortcuts.
- Plain-Wine prefixes (Lutris, Heroic or Bottles using Wine rather than
  Proton) are not supported.

### Reversibility

- mscorlib: original saved once as `mscorlib.dll.wandlinux-bak`; `wandlinux
  unpatch` restores it (it also accepts legacy `*.penguin-bak` backups).
  Patching is idempotent (skipped if version >= 4.7.2556). To undo the patch:

      wandlinux unpatch --appid N                 # prefix found via Steam
      wandlinux unpatch --appid N --prefix PATH   # or point at the prefix directly

  Add `--dry-run` to preview. `wandlinux patch --appid N` applies it again.
- Login data: remove the symlink (`Roaming/WeMod`, or `Roaming/Wand` for 12.x)
  and move/restore `WeMod.wandlinux-bak` (`Wand.wandlinux-bak`).
- The shared WeMod dir can simply be deleted.

### Exit codes

0 ok, 1 runtime error, 2 usage error.

## The mscorlib note

WeMod 11.6 reads the PE file version of
`<prefix>/drive_c/windows/Microsoft.NET/Framework64/v4.0.30319/mscorlib.dll`
(fallback `.../Framework/...`) and requires >= 4.7.2556. The wine-mono stub
reports 4.0.30319.1, so WeMod shows a ".NET framework" modal and won't start.
WandLinux scans for the VS_FIXEDFILEINFO signature (0xFEEF04BD) and rewrites
the version fields to 4.8.4084.0. File size is unchanged. Proton's wine-mono
then genuinely hosts the trainer.

## WeMod/Wand 12.x status

12.x builds (`Wand.exe`) are detected and launched, and the same `mscorlib` patch
lets them past the .NET check. **The window does not render under Proton's Wine
11.0** (blank white/black, or a splash that never finishes); the same build draws
correctly under system Wine 11.21 in a plain or copied prefix, so this is a Wine
limitation, not a WandLinux one. Findings for a future attempt:

- Proton's `d3dcompiler_47` makes Chromium compile no shaders; forcing builtin
  (`d3dcompiler_47=b`, done automatically for 12.x) fixes that step.
- Proton's Wine 11.0 has EGL off (`win32u` only enables it with `WINE_USE_EGL=1`);
  without it Wand's window gets no GL pixel format and wined3d falls back to a GDI
  present. With it the GL errors disappear but the window still stops presenting
  after Chromium recreates its swapchain.
- Switching the Proton version (CachyOS, GE, DW, Experimental), disabling the Steam
  runtime container, Chromium GPU flags and `WINE_D3D_CONFIG` renderers did not help.
- Try again with a Proton whose Wine is newer than 11.0.

## FAQ

**WeMod shows a ".NET framework" message and won't start.**
The prefix's `mscorlib.dll` still reports the wine-mono stub version. Run `wandlinux attach` (or `patch`) for that prefix; see [The mscorlib note](#the-mscorlib-note).

**No window appears and the log says `GPU process launch failed: error_code=43`.**
The Chromium sandbox must be skipped under Wine. WandLinux adds `--no-sandbox` to every launch; if you launch WeMod some other way, add it yourself.

**WeMod doesn't close when the game exits.**
Auto-quit needs to recognise the game process: Steam games are found through their appid; for non-Steam games pass `--game-exe NAME.exe`. `--no-autoquit` turns it off on purpose.

**Does it work with Lutris, Heroic or Bottles?**
Only when they use Proton. Plain-Wine prefixes are not supported.

**How do I undo everything?**
See [Reversibility](#reversibility).

## License

MIT, see [LICENSE](LICENSE).

---

### Notes

Built and maintained with the help of AI.
