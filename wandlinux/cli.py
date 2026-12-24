"""Command line interface."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__, diag, extract, launch, patch, prefix, userdata, watch, x11


def _split_dashdash(argv: list[str]) -> tuple[list[str], list[str]]:
    if "--" in argv:
        i = argv.index("--")
        return argv[:i], argv[i + 1 :]
    return argv, []


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wandlinux", description="Run genuine WeMod in a Proton prefix (wine-mono)."
    )
    p.add_argument("--version", action="version", version=f"wandlinux {__version__}")
    p.add_argument("--dry-run", action="store_true", help="print the plan, change nothing")
    sub = p.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS,
        help="print the plan, change nothing",
    )

    s = sub.add_parser("setup", parents=[common], help="prepare the shared WeMod build")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--from-dir", help="pre-extracted WeMod/Wand dir, 11.x or 12.x (supported path)")
    g.add_argument("--installer", help="Squirrel installer .exe (best effort)")
    s.add_argument("--dir", help="shared dir (default: $XDG_DATA_HOME/wandlinux/<wand|wemod>-<version>)")
    s.add_argument("--force", action="store_true")

    def prefix_opts(sp: argparse.ArgumentParser, appid_required: bool = True) -> None:
        sp.add_argument("--appid", required=appid_required)
        sp.add_argument("--prefix", help="explicit prefix path (bypass discovery)")
        sp.add_argument("--steam-root")

    def shared_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--dir", help="shared WeMod/Wand dir (default: newest installed)")
        sp.add_argument("--no-shared-login", action="store_true")
        sp.add_argument(
            "--no-autoquit",
            action="store_true",
            help="keep WeMod running after the game exits (default: close it)",
        )
        sp.add_argument(
            "--game-exe",
            help="game executable name (e.g. Game.exe) used to detect when the game "
            "exits; needed for auto-quit with non-Steam games",
        )

    a = sub.add_parser("attach", parents=[common], help="[mode 2] patch + launch WeMod into a running game's prefix")
    prefix_opts(a, appid_required=False)
    shared_opts(a)
    a.add_argument(
        "--proton",
        help="non-Steam (--prefix without --appid): Proton dir to use "
        "(default: the one that created the prefix)",
    )
    a.add_argument("--gameid", help="non-Steam: GAMEID passed to umu-run (default: umu's default)")
    a.add_argument(
        "--auto",
        action="store_true",
        help="auto-detect the currently running Proton or umu game",
    )
    a.add_argument(
        "--wait",
        action="store_true",
        help="wait for WeMod to exit (keeps Steam non-Steam shortcut marked running)",
    )
    a.add_argument("extra", nargs="*", help="extra chromium args after --")

    st = sub.add_parser("steam", parents=[common], help="[mode 1] Steam launch wrapper: wandlinux steam -- %%command%%")
    prefix_opts(st, appid_required=False)
    shared_opts(st)
    st.add_argument(
        "--strict",
        action="store_true",
        help="abort instead of starting the game when WeMod setup fails",
    )
    st.add_argument("command", nargs="*", help="game command after --")

    for name, hlp in (("patch", "patch mscorlib only"), ("unpatch", "restore mscorlib backups")):
        sp = sub.add_parser(name, help=hlp, parents=[common])
        prefix_opts(sp, appid_required=False)
    sp_stop = sub.add_parser(
        "stop", parents=[common], help="stop running WeMod/WandLinux processes"
    )
    sp_stop.add_argument("--dir", help="shared WeMod/Wand dir (default: newest installed)")
    sp_diag = sub.add_parser(
        "diag", parents=[common], help="save an anonymized debug bundle (.tar.gz)"
    )
    sp_diag.add_argument(
        "--out",
        help="output .tar.gz path (default: ~/wandlinux-debug-<timestamp>.tar.gz)",
    )
    sp_diag.add_argument(
        "--appid",
        help="optional Steam AppID to focus process/env capture",
    )
    sub.add_parser("gui", help="open the graphical interface (needs tkinter)")
    return p


def _say(msg: str, error: bool = False) -> None:
    """Default output sink: the CLI's stdout/stderr (resolved per call)."""
    print(msg, file=sys.stderr if error else sys.stdout)


def _report(results: list[patch.Result], say=_say) -> bool:
    ok = False
    for r in results:
        say(f"  mscorlib [{r.status}] {r.path}: {r.message}")
        ok = ok or r.status in ("patched", "already-ok", "restored")
    return ok


def _shared_dir(d: str | None) -> Path:
    if not d:
        return extract.find_shared_dir()
    p = Path(d).expanduser()
    if p.exists():
        return p
    cand = extract.data_home() / d
    if cand.exists():
        return cand
    return p


def _wemod_exe(d: str | None) -> Path:
    return extract.main_exe(_shared_dir(d))


def _prepare(
    appid,
    pfx: Path,
    args,
    extra: list[str],
    dry: bool,
    defer: bool = False,
    umu: tuple[Path, str | None] | None = None,
    say=_say,
) -> int:
    say(f"[1/4] prefix: {pfx} (appid {appid})")
    say("[2/4] patching mscorlib version")
    if not _report(patch.patch_prefix(pfx, dry), say):
        say("error: no mscorlib.dll could be patched or verified", True)
        return 1
    exe = _wemod_exe(args.dir)
    app_dir = "Wand" if extract.detect_flavor(exe.parent) == "wand" else "WeMod"
    if args.no_shared_login:
        say("[3/4] shared login: disabled")
    else:
        say("[3/4] shared login: " + userdata.link_userdata(pfx, dry_run=dry, app_dir=app_dir))
    udir = (
        userdata.roaming_dirs(pfx)[0] / app_dir
        if args.no_shared_login
        else userdata.shared_userdata_dir(app_dir)
    )
    bounds_msg = userdata.sanitize_window_bounds(udir, screen=x11.screen_size(), dry_run=dry)
    if bounds_msg:
        say("  window bounds: " + bounds_msg)
    if not defer:
        sync_msg = prefix.sync_library_folders(
            pfx, getattr(args, "steam_root", None), dry_run=dry
        )
        say("  steam libraries: " + sync_msg)
    steam_root = getattr(args, "steam_root", None)
    resolved_proton = None
    display_umu = umu
    display_slr = None
    if umu:
        cmd = launch.build_umu_command(exe, extra)
    else:
        launcher = launch.find_protontricks_launch()
        resolved_proton = prefix.resolve_proton(
            appid=appid, wine_prefix=pfx, steam_root=steam_root
        )
        slr_target = launch.slr_steam_target(
            appid, pfx, resolved_proton, launcher, steam_root=steam_root
        )
        umu_target = (
            None
            if slr_target is not None
            else launch.umu_steam_target(appid, pfx, resolved_proton, launcher)
        )
        if slr_target is not None:
            display_slr = slr_target
            cmd = launch.build_slr_command(slr_target[0], slr_target[2], exe, extra)
        elif umu_target is not None:
            display_umu = (umu_target[0], umu_target[1], umu_target[2])
            cmd = launch.build_umu_command(exe, extra)
        else:
            fp_args = None
            if launcher and launcher[0] == "flatpak":
                resolved_steam = Path(steam_root) if steam_root else None
                if resolved_steam is None:
                    try:
                        resolved_steam = prefix.find_steam_root()
                    except prefix.PrefixError:
                        resolved_steam = None
                env = launch.launch_env(exe)
                if str(appid).isdigit():
                    env.setdefault("SteamAppId", str(appid))
                    env.setdefault("SteamGameId", str(appid))
                fp_args = launch.flatpak_run_args(
                    exe,
                    env,
                    steam_root=resolved_steam,
                    wine_prefix=pfx,
                )
            cmd = launch.build_command(
                appid, exe, extra, launcher=launcher, flatpak_args=fp_args
            )
    say("[4/4] launch: " + " ".join(cmd))
    if umu:
        say(f"  umu: WINEPREFIX={pfx} PROTONPATH={umu[0]}")
    elif display_slr is not None:
        say(
            f"  slr (bypassing flatpak protontricks): "
            f"STEAM_COMPAT_DATA_PATH={display_slr[1]} PROTON={display_slr[2]}"
        )
    elif display_umu is not None:
        say(
            f"  umu (bypassing flatpak protontricks): "
            f"WINEPREFIX={display_umu[0]} PROTONPATH={display_umu[1]}"
        )
    game_exe = getattr(args, "game_exe", None)
    marker = watch.exe_marker(game_exe) if game_exe else None
    stopped = watch.stop_existing(exe, dry_run=dry)
    if any(stopped.values()):
        say(
            ("  [dry-run] cleanup: " if dry else "  cleanup: ")
            + watch.format_stop_summary(stopped, dry_run=dry)
        )
    if dry:
        say("  [dry-run] not launching")
        return 0
    if defer:
        # Steam mode: the watcher starts WeMod once the game is running.
        watch.spawn_watcher(
            appid,
            exe,
            steam_root,
            launch_when_game_runs=True,
            marker=marker,
        )
        say("  WeMod will start once the game is running")
        return 0
    if umu:
        proc = launch.launch_wemod_umu(pfx, umu[0], exe, extra, umu[1])
    else:
        proc = launch.launch_wemod(
            appid,
            exe,
            extra,
            proton=resolved_proton,
            steam_root=steam_root,
        )
    if getattr(args, "no_autoquit", False):
        say("  auto-quit: disabled")
    elif umu and not marker:
        say("  auto-quit: off (non-Steam game: pass --game-exe NAME.exe to enable)")
    else:
        spawned = watch.spawn_watcher(
            appid, exe, getattr(args, "steam_root", None), marker=marker
        )
        say(
            "  auto-quit: WeMod closes when the game exits"
            if spawned
            else "  auto-quit: watcher already running"
        )
    if getattr(args, "wait", False):
        proc.wait()
    return 0


def cmd_setup(args, say=_say) -> int:
    if args.dir:
        dest = Path(args.dir).expanduser()
    elif args.from_dir:
        src = Path(args.from_dir).expanduser()
        dest = extract.data_home() / extract.shared_dir_name(src)
    else:
        dest = None  # installer: named from the extracted build
    if args.from_dir:
        msg = extract.from_dir(Path(args.from_dir), dest, args.force, args.dry_run)
    else:
        inst = Path(args.installer)
        if dest is None:
            msg = extract.from_installer_auto(inst, args.force, args.dry_run)
        else:
            msg = extract.from_installer(inst, dest, args.force, args.dry_run)
    say(msg)
    return 0


def cmd_attach(args, extra, say=_say) -> int:
    if not args.appid and not args.prefix and getattr(args, "auto", False):
        from . import targets

        running = targets.running_targets(args.steam_root)
        if not running:
            say("error: no running Proton or umu game found", True)
            return 2
        t = running[0]
        if t.kind == "steam" and t.appid:
            args.appid = t.appid
        else:
            args.prefix = str(t.prefix)
            if not getattr(args, "game_exe", None) and t.exes:
                args.game_exe = t.exes[0]
    if args.appid:
        pfx = prefix.find_prefix(args.appid, args.steam_root, args.prefix)
        return _prepare(args.appid, pfx, args, extra, args.dry_run, say=say)
    if not args.prefix:
        say(
            "error: attach needs --appid N (Steam game) or --prefix PATH (non-Steam game)",
            True,
        )
        return 2
    wine_pfx = prefix.resolve_wine_prefix(args.prefix)
    proton = (
        Path(args.proton).expanduser()
        if args.proton
        else prefix.resolve_proton(wine_prefix=wine_pfx)
    )
    if not proton or not proton.is_dir():
        say(
            "error: could not detect the Proton used by this prefix; pass --proton PATH",
            True,
        )
        return 2
    key = "umu-" + "".join(c if c.isalnum() else "_" for c in wine_pfx.parent.name + wine_pfx.name)
    return _prepare(key, wine_pfx, args, extra, args.dry_run, say=say, umu=(proton, args.gameid))


def cmd_steam(args, game: list[str]) -> int:
    if not game:
        print("error: no game command given (use: wandlinux steam -- %command%)", file=sys.stderr)
        return 2
    try:
        if args.appid:
            pfx = prefix.find_prefix(args.appid, args.steam_root, args.prefix)
            appid = args.appid
        else:
            appid, pfx = prefix.from_steam_env()
        rc = _prepare(appid, pfx, args, [], args.dry_run, defer=True)
    except launch.LaunchError as e:
        print(f"warning: WeMod launch failed; starting game anyway ({e})", file=sys.stderr)
        rc = 0
    except prefix.PrefixError as e:
        print(f"warning: {e}; starting game anyway", file=sys.stderr)
        rc = 0
    if rc and args.strict:
        print("error: WeMod setup failed; not starting the game (--strict)", file=sys.stderr)
        return rc
    if rc:
        print("warning: WeMod setup failed; starting game anyway", file=sys.stderr)
    if args.dry_run:
        print("  [dry-run] would exec: " + " ".join(game))
        return 0
    os.execvp(game[0], game)
    return 0  # unreachable


def cmd_patch(args, undo: bool, say=_say) -> int:
    if args.appid:
        pfx = prefix.find_prefix(args.appid, args.steam_root, args.prefix)
    elif args.prefix:
        pfx = prefix.resolve_wine_prefix(args.prefix)
    else:
        say("error: patch needs --appid N or --prefix PATH", True)
        return 2
    fn = patch.unpatch_prefix if undo else patch.patch_prefix
    return 0 if _report(fn(pfx, args.dry_run), say) else 1


def cmd_stop(args, say=_say) -> int:
    try:
        exe = _wemod_exe(args.dir)
    except extract.ExtractError:
        if args.dir:
            raise
        exe = None
    res = watch.stop_existing(exe, dry_run=args.dry_run)
    say(watch.format_stop_summary(res, dry_run=args.dry_run))
    return 0


def cmd_diag(args, say=_say) -> int:
    path = diag.build_bundle(args.out, appid=args.appid)
    say(f"debug bundle saved: {path}")
    return 0


def cmd_gui(say=_say) -> int:
    """Open the tkinter GUI (tkinter imported lazily, never at module level)."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        say(
            "error: the GUI needs tkinter (Arch: tk, Debian/Ubuntu: python3-tk, "
            "Fedora: python3-tkinter)",
            True,
        )
        return 1
    from . import gui

    return gui.run(say)


def main(argv: list[str] | None = None, say=None) -> int:
    say = say or _say
    argv = list(sys.argv[1:] if argv is None else argv)
    own, tail = _split_dashdash(argv)
    parser = build_parser()
    args = parser.parse_args(own)  # exits 0 for -h/--version, 2 on usage error
    try:
        if args.cmd == "setup":
            return cmd_setup(args, say)
        if args.cmd == "attach":
            return cmd_attach(args, list(args.extra) + tail, say)
        if args.cmd == "steam":
            return cmd_steam(args, list(args.command) + tail)
        if args.cmd == "stop":
            return cmd_stop(args, say)
        if args.cmd == "diag":
            return cmd_diag(args, say)
        if args.cmd == "gui":
            return cmd_gui(say)
        return cmd_patch(args, args.cmd == "unpatch", say)
    except (prefix.PrefixError, extract.ExtractError, launch.LaunchError) as e:
        say(f"error: {e}", True)
        return 1
