<div align="center">

# WandLinux

**Run genuine WeMod 11.6 next to your Proton games on Linux, on the desktop and in Steam Game Mode, without installing .NET.**

[![Latest Release](https://img.shields.io/github/v/release/krakerz/WandLinux?style=for-the-badge&logo=github&label=Release&color=7EC8E3)](https://github.com/krakerz/WandLinux/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/krakerz/WandLinux/total?style=for-the-badge&label=Downloads&color=4A5A6A)](https://github.com/krakerz/WandLinux/releases)
[![Platform](https://img.shields.io/badge/Platform-Linux-3DDC84?style=for-the-badge&logo=linux&logoColor=white)](https://github.com/krakerz/WandLinux/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](#dependencies)
[![License](https://img.shields.io/github/license/krakerz/WandLinux?style=for-the-badge&color=5C7CFA)](LICENSE)

[Installation](#installation) • [Features](#features) • [Building](#building-from-source) • [Usage](#usage) • [Limitations](#limitations) • [FAQ](#faq)

</div>

## Description

WeMod refuses to start under Proton because wine-mono, Proton's .NET replacement, reports a .NET version that is too old. WandLinux patches that version number in the game's prefix, then starts WeMod in the same Wine session as the game so it can find and hook it. Your WeMod login is shared between all games.

The wine-mono `mscorlib.dll` is the only Proton file it patches. The original is backed up and one command restores it. Besides that, WandLinux links the shared login folder and copies your Steam library list into the prefix, so WeMod finds your installed games.

> [!IMPORTANT]
> **WeMod 11.6 is the latest version that works.** Wand 12.x starts, but its window stays blank under Proton. See [Limitations](#limitations).

> [!NOTE]
> WandLinux is not affiliated with WeMod and contains no WeMod files. You supply the WeMod 11.x build yourself.

## Preview

| Play | WeMod build |
|:---:|:---:|
| <img src=".github/readme-images/preview-play.png" width="420" alt="WandLinux Play tab listing games and prefixes with the launch and patch buttons" /> | <img src=".github/readme-images/preview-build.png" width="420" alt="WandLinux WeMod build tab showing the installed build and the setup options" /> |
| Pick a game or prefix and launch WeMod into it | Choose the installed build or set up a new one |

## Features

### Launching

- Start WeMod together with a game through its Steam launch option, or attach it to a game that is already running
- Works with Steam games, non-Steam shortcuts and standalone Proton/umu prefixes
- One shared WeMod login for all games
- WeMod closes by itself when the game exits
- Native and Flatpak protontricks are both supported
- Overlays, frame generation and Vulkan layers stay on the game and are kept away from WeMod
- `--dry-run` shows what would happen and changes nothing

### Desktop app

- `wandlinux gui` lists running and known games, launches WeMod, patches or restores a prefix, and sets up the WeMod build

### Decky plugin (Steam Game Mode)

- Attach or stop WeMod from the Quick Access Menu; WeMod opens as a second window you reach through the STEAM menu
- Add or remove the Steam launch option for the running game
- Create a standalone **WeMod** entry in your Steam library
- Set how long to wait after the game starts before WeMod opens
- Health check, debug bundle, and updates for both the plugin and WandLinux

## Dependencies

### Runtime

| Dependency | Needed for | Package |
|---|---|---|
| Steam and a Proton version that ships wine-mono | everything | |
| Python 3.11 or newer | everything (no third-party Python packages) | |
| `protontricks-launch` | Steam games and shortcuts | Arch: `protontricks`; Flatpak: `com.github.Matoking.protontricks` |
| `umu-run` | standalone prefixes (`attach --prefix`) | Arch: `umu-launcher` |
| tkinter | `wandlinux gui` | Arch: `tk`; Debian/Ubuntu: `python3-tk`; Fedora: `python3-tkinter` |
| [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) | the Decky plugin | |
| A WeMod 11.x build | everything | an extracted folder with `WeMod.exe` and `resources/app.asar`, or the installer `.exe` |

### Build

| Dependency | Needed for | Package |
|---|---|---|
| `setuptools` 68 or newer, `build` | the Python wheel | Arch: `python-setuptools`, `python-build` |
| Node.js 22, pnpm 9 | the Decky plugin | |

## Installation

Download from the [latest release](https://github.com/krakerz/WandLinux/releases/latest):

| File | What it is |
|---|---|
| `wandlinux-v<version>.tar.gz` | Command line tool and desktop app (required) |
| `wandlinux-decky-v<version>.zip` | Decky plugin for Game Mode (optional, needs the one above) |

**1. Install WandLinux**

```sh
tar xzf wandlinux-v*.tar.gz
cd wandlinux-v*/
./install.sh
wandlinux --version
```

This installs into `~/.local`, adds a menu entry, and creates `~/.wandlinux`, the short wrapper for Steam launch options. Use `--prefix DIR` for another location (without the `~/.wandlinux` wrapper) or `--no-desktop` to skip the menu entry.

**2. Set up WeMod (once)**

```sh
wandlinux setup --from-dir /path/to/extracted/wemod   # recommended
wandlinux setup --installer WeMod-Setup.exe           # best effort
```

**3. Install the Decky plugin (optional)**

In Decky Loader, turn on Developer Mode, choose **Install Plugin from ZIP** and pick `wandlinux-decky-v<version>.zip`.

**Uninstall:** run `./install.sh --uninstall`. Your WeMod builds and login stay in `~/.local/share/wandlinux`; delete that folder to remove them too. Restore patched games first, see [Undo the changes](#undo-the-changes).

## Building from source

A clone runs without building:

```sh
git clone https://github.com/krakerz/WandLinux.git
cd WandLinux
bin/wandlinux --version
./install.sh            # optional: install it like a release
```

Build the release files into `dist/`, with the [build dependencies](#build) installed:

```sh
./scripts/package.sh                # runs the tests, then builds both files
./scripts/package.sh --only linux   # only the tar.gz, no Node.js needed
```

<details>
<summary>Python wheel, pipx and tests</summary>

```sh
python3 -m build --wheel --no-isolation    # wheel in dist/
pipx install .                             # or install the checkout with pipx
```

`pipx` and `pip` install only the `wandlinux` command, not the menu entry or `~/.wandlinux`.

```sh
python3 -m unittest discover -s wandlinux/tests
python3 -m unittest discover -s decky-plugin/tests
```

The tests use temporary folders and never touch a real prefix.

</details>

## Usage

### Start WeMod with a game

Run the game once so its Proton prefix exists, then set its Steam **Launch Options** to:

```
~/.wandlinux %command%
```

WeMod opens a few seconds after the game starts and closes after it exits. If something goes wrong with WeMod, the game still starts.

### Attach to a running game

```sh
wandlinux attach --auto            # find the running game
wandlinux attach --appid 1868140   # or name it by Steam AppID
```

`wandlinux gui` and the Decky plugin's **Attach WeMod (2nd Window)** button do the same without a terminal.

### Non-Steam games

A non-Steam game added to Steam has its own AppID, which `protontricks -l` lists:

```sh
wandlinux attach --appid <shortcut appid> --game-exe Game.exe
```

For a standalone Proton/umu prefix, start the game first, then attach with the same Proton:

```sh
wandlinux attach --prefix ~/Games/default --game-exe Game.exe
```

Proton is read from the prefix; pass `--proton PATH` if it can't be found. `--game-exe` tells WandLinux which process to watch, so WeMod can close with the game.

### Commands

| Command | What it does |
|---|---|
| `setup` | Prepare the shared WeMod build |
| `attach` | Patch the prefix and launch WeMod into a running game |
| `steam -- %command%` | Steam launch wrapper (what `~/.wandlinux` calls) |
| `patch` / `unpatch` | Patch `mscorlib.dll`, or restore the original |
| `stop` | Stop running WeMod and WandLinux processes |
| `diag` | Save an anonymized debug bundle to your home folder |
| `gui` | Open the desktop app |

### Options

| Option | Commands | Effect |
|---|---|---|
| `--dry-run` | all except `gui` | Print the plan, change nothing |
| `--no-shared-login` | `attach`, `steam` | Keep this game's WeMod login separate |
| `--no-autoquit` | `attach`, `steam` | Keep WeMod open after the game exits |
| `--game-exe NAME.exe` | `attach`, `steam` | Process to watch for auto-quit |
| `--dir DIR` | `setup`, `attach`, `steam`, `stop` | WeMod build to use (default: the newest installed) |
| `--strict` | `steam` | Don't start the game if the WeMod setup fails |
| `-- <args>` | `attach` | Extra Chromium flags for WeMod |

`wandlinux <command> --help` lists the rest. To use options in a Steam launch option, write the wrapper out in full:

```
~/.local/bin/wandlinux steam --no-autoquit -- %command%
```

<details>
<summary>Environment variables and files</summary>

| Variable | Effect |
|---|---|
| `WANDLINUX_LAUNCH_DELAY` | Seconds to wait after the game starts before opening WeMod from the launch option (0 to 60, default 5). The Decky slider (0 to 30) saves the same setting as `launch_delay` in `~/.config/wandlinux/config.json`. |
| `WANDLINUX_KEEP_LAYERS=1` | Don't disable third-party Vulkan layers for WeMod |

| Path | Content |
|---|---|
| `~/.local/share/wandlinux/` | WeMod builds and the shared login |
| `~/.local/state/wandlinux/` | Logs (`watch-<appid>.log`, `decky-attach.log`) |

</details>

### Undo the changes

```sh
wandlinux unpatch --appid N        # Steam game
wandlinux unpatch --prefix PATH    # standalone prefix
```

This restores the original `mscorlib.dll`. The shared login is a symlink at `drive_c/users/steamuser/AppData/Roaming/WeMod` inside the prefix; delete the link to detach a game from it.

## Limitations

- **Wand 12.x is not usable yet.** WandLinux detects and launches it, and it passes the .NET check, but its window stays blank under Proton's Wine 11.0. The same build draws correctly under system Wine 11.21, so a Proton based on a newer Wine may fix it.
- **Plain Wine prefixes are not supported.** Lutris, Heroic and Bottles only work with games that run through Proton.
- **One game at a time.** Launching WeMod for a game closes any WeMod that is still open.

## FAQ

**WeMod shows a ".NET framework" message and won't start.**
The prefix isn't patched, or Proton recreated it. Launch through WandLinux, or run `wandlinux patch --appid N`. WeMod 11.6 needs .NET 4.7.2556 or newer; the patch makes `mscorlib.dll` report 4.8.4084.0.

**No window appears and the log says `GPU process launch failed: error_code=43`.**
WeMod was started without `--no-sandbox`, which it needs under Wine. WandLinux always adds it, so add it yourself only if you launch WeMod some other way.

**WeMod doesn't close when the game exits.**
For non-Steam games, pass `--game-exe NAME.exe` so WandLinux knows which process to watch. You can always close it with `wandlinux stop`.

**WeMod opens too early and the game has trouble loading.**
Raise the launch delay with the slider in the Decky plugin, or use `WANDLINUX_LAUNCH_DELAY=15 ~/.wandlinux %command%` as the launch option.

**In Game Mode, the Steam keyboard's Paste button only types `v` into Launch Options.**
That's a Steam bug. Start the game and use **Inject Launch Option into Game** in the Decky plugin, or paste it in Desktop Mode.

**How do I report a problem?**
While the game is running, run `wandlinux diag` or press **Save Debug Bundle** in the Decky plugin, then attach the file to a [GitHub issue](https://github.com/krakerz/WandLinux/issues).

## Credits

- [protontricks](https://github.com/Matoking/protontricks) and [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher) start WeMod inside the game's prefix
- [wine-mono](https://github.com/wine-mono/wine-mono) runs WeMod's .NET code
- [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) hosts the Game Mode plugin, which bundles [marked](https://github.com/markedjs/marked) (MIT)

WandLinux is released under the [MIT License](LICENSE).

---

### Notes

Built and maintained with the help of AI.
