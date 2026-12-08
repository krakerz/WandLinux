"""Tkinter GUI for WandLinux.

Lists running/known games and prefixes, launches WeMod into the selected one,
runs setup/patch/unpatch, and offers install helpers (bin symlink, pipx
command, .desktop entry). Stdlib only; tkinter is imported lazily (never at
module level of cli.py).
"""

from __future__ import annotations

import shlex
import shutil
import sys
import threading
import tkinter as tk
import tkinter.messagebox as messagebox
import tkinter.ttk as ttk
from queue import Queue, Empty
from tkinter import filedialog
from tkinter.font import Font

from . import cli, prefix, targets, install
from . import __version__

POLL_MS = 100
SCAN_MS = 3000


def run(say) -> int:
    """Open the GUI. Returns 0 on normal close, 1 if a display cannot be opened."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        say(f"error: cannot open a display: {e}", True)
        return 1
    try:
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
    except tk.TclError:
        pass
    App(root)
    root.title(f"WandLinux {__version__}")
    root.minsize(760, 520)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    return 0


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.say_queue: Queue = Queue()
        self.busy = False
        self.job_thread: threading.Thread | None = None

        self._build_layout(root)
        self._refresh_targets()
        root.after(SCAN_MS, self._scan_loop)
        root.after(POLL_MS, self._poll)

    # ---------------- layout ----------------

    def _build_layout(self, root: tk.Tk):
        container = ttk.Frame(root)
        container.pack(fill=tk.BOTH, expand=True)

        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(8, 0))

        self.play_frame = ttk.Frame(self.notebook)
        self.build_frame = ttk.Frame(self.notebook)
        self.install_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.play_frame, text="Play")
        self.notebook.add(self.build_frame, text="WeMod build")
        self.notebook.add(self.install_frame, text="Install")

        self._build_play_tab(self.play_frame)
        self._build_we_mod_tab(self.build_frame)
        self._build_install_tab(self.install_frame)

        # shared log + status
        log_frame = ttk.Frame(container)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.log = tk.Text(log_frame, height=8, wrap=tk.WORD, state=tk.DISABLED)
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.tag_configure("error", foreground="red")

        self.status = ttk.Label(container, text="Ready", anchor=tk.W)
        self.status.pack(fill=tk.X, padx=8, pady=(0, 8))

    def _build_play_tab(self, frame: ttk.Frame):
        top = ttk.Frame(frame)
        top.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(top, text="Games and prefixes").pack(side=tk.LEFT)
        ttk.Button(top, text="Browse prefix…", command=self._browse_prefix).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="Refresh", command=self._refresh_targets).pack(side=tk.RIGHT)

        cols = ("name", "type", "idprefix", "status")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", height=10)
        for col, text, width in (
            ("name", "Name", 220),
            ("type", "Type", 70),
            ("idprefix", "ID / prefix", 260),
            ("status", "Status", 200),
        ):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor=tk.W)
        self.tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 6))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        opts = ttk.Frame(frame)
        opts.pack(fill=tk.X, padx=8, pady=(0, 6))
        ttk.Label(opts, text="Game exe (auto-quit):").pack(side=tk.LEFT)
        self.exe_var = tk.StringVar()
        self.exe_combo = ttk.Combobox(opts, textvariable=self.exe_var, values=(), state="readonly", width=24)
        self.exe_combo.pack(side=tk.LEFT, padx=(4, 16))
        ttk.Label(opts, text="Proton (umu):").pack(side=tk.LEFT)
        self.proton_var = tk.StringVar()
        self.proton_combo = ttk.Combobox(opts, textvariable=self.proton_var, values=(), state="readonly", width=30)
        self.proton_combo.pack(side=tk.LEFT, padx=(4, 16))

        chk = ttk.Frame(frame)
        chk.pack(fill=tk.X, padx=8, pady=(0, 8))
        self.shared_var = tk.BooleanVar(value=True)
        self.quit_var = tk.BooleanVar(value=True)
        self.dry_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(chk, text="Shared login", variable=self.shared_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(chk, text="Auto-quit", variable=self.quit_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(chk, text="Dry run", variable=self.dry_var).pack(side=tk.LEFT)

        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X, padx=8, pady=(0, 10))
        self.launch_btn = ttk.Button(btns, text="Launch WeMod", command=self._launch)
        self.launch_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.patch_btn = ttk.Button(btns, text="Patch", command=self._patch)
        self.patch_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.unpatch_btn = ttk.Button(btns, text="Unpatch", command=self._unpatch)
        self.unpatch_btn.pack(side=tk.LEFT)

    def _build_we_mod_tab(self, frame: ttk.Frame):
        top = ttk.Frame(frame)
        top.pack(fill=tk.X, padx=8, pady=8)
        ttk.Label(top, text="Installed build:").pack(side=tk.LEFT)
        self.build_var = tk.StringVar()
        self.build_combo = ttk.Combobox(top, textvariable=self.build_var, values=(), state="readonly", width=36)
        self.build_combo.pack(side=tk.LEFT, padx=(6, 0))
        self._refresh_builds()

        opts = ttk.Frame(frame)
        opts.pack(fill=tk.X, padx=8, pady=8)
        self.src_var = tk.StringVar(value="dir")
        ttk.Radiobutton(opts, text="Extracted dir", variable=self.src_var, value="dir").pack(side=tk.LEFT)
        ttk.Radiobutton(opts, text="Installer .exe", variable=self.src_var, value="installer").pack(side=tk.LEFT, padx=(16, 0))
        self.installer_var = tk.StringVar()
        ttk.Entry(opts, textvariable=self.installer_var, width=34).pack(side=tk.LEFT, padx=(8, 4))
        ttk.Button(opts, text="Browse", command=self._browse_installer).pack(side=tk.LEFT)
        self.force_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Force", variable=self.force_var).pack(side=tk.LEFT, padx=(16, 0))
        ttk.Button(opts, text="Run setup", command=self._run_setup).pack(side=tk.LEFT, padx=(16, 0))

        note = (
            "Note: WeMod 11.6 is the last version that renders under Proton; "
            "12.x (Wand) is not supported."
        )
        ttk.Label(frame, text=note, foreground="#666").pack(padx=8, pady=(0, 8), anchor=tk.W)

    def _build_install_tab(self, frame: ttk.Frame):
        top = ttk.Frame(frame)
        top.pack(fill=tk.X, padx=8, pady=8)
        which = shutil.which("wandlinux")
        self.path_var = tk.StringVar(value=which or "not on PATH")
        ttk.Label(top, text="wandlinux on PATH:").pack(side=tk.LEFT)
        ttk.Label(top, textvariable=self.path_var, foreground="#006400" if which else "red").pack(side=tk.LEFT, padx=(6, 0))
        ttk.Button(top, text="Link into ~/.local/bin", command=self._link_bin).pack(side=tk.RIGHT)

        mid = ttk.Frame(frame)
        mid.pack(fill=tk.X, padx=8, pady=8)
        ttk.Label(mid, text="pipx command:").pack(side=tk.LEFT)
        self.pipx_var = tk.StringVar(value=install.pipx_command() or "(none)")
        self.pipx_entry = ttk.Entry(mid, textvariable=self.pipx_var, state="readonly", width=40)
        self.pipx_entry.pack(side=tk.LEFT, padx=(6, 4))
        cmd = install.pipx_command()
        self.pipx_copy_btn = ttk.Button(mid, text="Copy", command=lambda: self._copy(self.pipx_var.get()))
        self.pipx_copy_btn.pack(side=tk.LEFT)
        if not cmd:
            self.pipx_copy_btn.configure(state=tk.DISABLED)

        bot = ttk.Frame(frame)
        bot.pack(fill=tk.X, padx=8, pady=8)
        ttk.Button(bot, text="Create desktop entry", command=self._write_desktop).pack(side=tk.LEFT)

    # ---------------- targets ----------------

    def _refresh_targets(self):
        if self.busy:
            return
        running = targets.running_targets()
        known = targets.known_targets()
        rows = targets.merge(running, known)
        self._rows = rows
        sel = self.tree.selection()
        sel_prefix = None
        if sel:
            try:
                sel_prefix = self.tree.item(sel[0], "tags")[0]
            except IndexError:
                pass
        self.tree.delete(*self.tree.get_children())
        for t in rows:
            kind = "Steam" if t.kind == "steam" else "umu"
            ident = t.appid if t.appid else str(t.prefix)
            status = []
            if t.running:
                status.append("running")
                if t.wemod_running:
                    status.append("WeMod open")
            status_txt = ", ".join(status) if status else "—"
            item = self.tree.insert(
                "", tk.END,
                values=(t.name, kind, ident, status_txt),
                tags=(str(t.prefix),),
            )
            if str(t.prefix) == sel_prefix:
                self.tree.selection_set(item)
                self.tree.see(item)
        self._set_exes_for_selection()

    def _scan_loop(self):
        # Refresh running status on the Tk thread every few seconds.
        if not self.busy:
            self._refresh_targets()
        self.root.after(SCAN_MS, self._scan_loop)

    def _on_select(self, _event=None):
        self._set_exes_for_selection()

    def _set_exes_for_selection(self):
        sel = self.tree.selection()
        self.exe_combo.configure(values=())
        self.proton_combo.configure(values=())
        self.exe_var.set("")
        self.proton_var.set("")
        if not sel:
            self._set_buttons(state=tk.DISABLED)
            return
        prefix_str = self.tree.item(sel[0], "tags")[0]
        target = next((t for t in getattr(self, "_rows", []) if str(t.prefix) == prefix_str), None)
        self._selected = target
        if target is None:
            self._set_buttons(state=tk.DISABLED)
            return
        self._set_buttons(state=tk.NORMAL)
        if target.exes:
            self.exe_combo.configure(values=target.exes)
            self.exe_var.set(target.exes[0])
        if target.kind == "umu":
            # offer the prefix dir as proton candidate + blank
            self.proton_combo.configure(values=("", str(target.prefix)))
            self.proton_var.set("")
        else:
            self.proton_combo.configure(values=())
            self.proton_var.set("")

    def _set_buttons(self, state):
        for b in (self.launch_btn, self.patch_btn, self.unpatch_btn):
            b.configure(state=state)

    def _browse_prefix(self):
        d = filedialog.askdirectory(title="Select a Wine/Proton prefix")
        if not d:
            return
        try:
            pfx = prefix.resolve_wine_prefix(d)
        except prefix.PrefixError as e:
            messagebox.showerror("Browse prefix", str(e))
            return
        target = targets.Target(kind="umu", prefix=pfx, name=pfx.parent.name)
        rows = list(getattr(self, "_rows", []))
        if any(str(t.prefix) == str(pfx) for t in rows):
            return
        rows.append(target)
        self.tree.insert("", tk.END, values=(target.name, "umu", str(pfx), "—"), tags=(str(pfx),))

    def _selected_target(self):
        sel = self.tree.selection()
        if not sel:
            return None
        prefix_str = self.tree.item(sel[0], "tags")[0]
        return next((t for t in getattr(self, "_rows", []) if str(t.prefix) == prefix_str), None)

    # ---------------- jobs ----------------

    def _sink(self, msg: str, error: bool = False):
        self.say_queue.put((msg, error))

    def _run_job(self, argv: list[str]):
        if self.busy:
            return
        self.busy = True
        for b in (self.launch_btn, self.patch_btn, self.unpatch_btn):
            b.configure(state=tk.DISABLED)
        self.status.configure(text="Running…")
        self._log(f"$ wandlinux {shlex.join(argv)}")
        self.job_thread = threading.Thread(target=self._job_worker, args=(argv,), daemon=True)
        self.job_thread.start()

    def _job_worker(self, argv: list[str]):
        rc = 1
        try:
            rc = cli.main(argv, say=self._sink)
        except SystemExit as e:
            rc = int(e.code or 0)
        except Exception as e:  # noqa: BLE001 - surface in GUI log
            self._sink(f"error: {e}", True)
            rc = 1
        self.say_queue.put(("__done__", rc))

    def _poll(self):
        try:
            while True:
                item = self.say_queue.get_nowait()
                if item[0] == "__done__":
                    self._finish(item[1])
                else:
                    msg, error = item
                    self._log(msg, error=error)
        except Empty:
            pass
        self.root.after(POLL_MS, self._poll)

    def _finish(self, rc: int):
        self.busy = False
        for b in (self.launch_btn, self.patch_btn, self.unpatch_btn):
            b.configure(state=tk.NORMAL)
        self.status.configure(text="Done" if rc == 0 else f"Failed (exit {rc})")
        self._refresh_targets()

    def _log(self, msg: str, error: bool = False):
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, msg + "\n", "error" if error else None)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    # ---------------- play actions ----------------

    def _launch(self):
        target = self._selected_target()
        if target is None:
            messagebox.showinfo("WandLinux", "Select a game or prefix first.")
            return
        argv = targets.attach_argv(
            target,
            build=self.build_var.get() or None,
            game_exe=self.exe_var.get() or None,
            proton=self.proton_var.get() or None,
            shared_login=self.shared_var.get(),
            autoquit=self.quit_var.get(),
            dry=self.dry_var.get(),
        )
        self._run_job(argv)

    def _patch(self):
        target = self._selected_target()
        if target is None:
            messagebox.showinfo("WandLinux", "Select a game or prefix first.")
            return
        self._run_job(targets.patch_argv(target, undo=False, dry=self.dry_var.get()))

    def _unpatch(self):
        target = self._selected_target()
        if target is None:
            messagebox.showinfo("WandLinux", "Select a game or prefix first.")
            return
        self._run_job(targets.patch_argv(target, undo=True, dry=self.dry_var.get()))

    # ---------------- we mod build tab ----------------

    def _refresh_builds(self):
        from . import extract
        home = extract.data_home()
        cands = []
        if home.is_dir():
            try:
                for p in sorted(home.iterdir()):
                    if p.is_dir() and extract.is_populated(p):
                        cands.append(p.name)
            except OSError:
                pass
        default = ""
        try:
            default = extract.find_shared_dir().name
        except extract.ExtractError:
            default = "none installed"
        self.build_combo.configure(values=cands)
        self.build_var.set(default if default in cands else (cands[0] if cands else default))

    def _browse_installer(self):
        f = filedialog.askopenfilename(title="Select WeMod installer", filetypes=[("Executable", "*.exe"), ("All files", ".*")])
        if f:
            self.installer_var.set(f)

    def _run_setup(self):
        if self.src_var.get() == "dir":
            src = self.build_var.get() or None
            if not src:
                messagebox.showinfo("WandLinux", "No installed build selected.")
                return
            from . import extract
            src_path = extract.data_home() / src
            argv = ["setup", "--from-dir", str(src_path)]
        else:
            inst = self.installer_var.get()
            if not inst:
                messagebox.showinfo("WandLinux", "No installer selected.")
                return
            argv = ["setup", "--installer", inst]
        if self.force_var.get():
            argv.append("--force")
        if self.dry_var.get():
            argv.append("--dry-run")
        self._run_job(argv)

    # ---------------- install tab ----------------

    def _link_bin(self):
        try:
            msg = install.link_bin()
        except install.InstallError as e:
            self._log(f"error: {e}", True)
            return
        self._log(msg)
        which = shutil.which("wandlinux")
        self.path_var.set(which or "not on PATH")

    def _copy(self, text: str):
        if not text or text == "(none)":
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._log(f"copied: {text}")

    def _write_desktop(self):
        try:
            msg = install.write_desktop_entry()
        except install.InstallError as e:
            self._log(f"error: {e}", True)
            return
        self._log(msg)
