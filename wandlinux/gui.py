"""Tkinter GUI for WandLinux.

Lists running/known games and prefixes, launches WeMod into the selected one,
runs setup/patch/unpatch, and offers install helpers (bin symlink, pipx
command, .desktop entry). Stdlib only; tkinter is imported lazily (never at
module level of cli.py).
"""

from __future__ import annotations

import shlex
import shutil
import threading
import tkinter as tk
import tkinter.messagebox as messagebox
import tkinter.ttk as ttk
from queue import Empty, Queue
from tkinter import filedialog

from . import __version__, cli, install, prefix, targets

POLL_MS = 100
SCAN_MS = 3000

# Dark slate palette (Steam / Proton inspired)
BG = "#141821"
SURFACE = "#1c2230"
SURFACE_ALT = "#232a3b"
INPUT_BG = "#10141c"
BORDER = "#2c3448"
TEXT = "#e2e8f0"
MUTED = "#94a3b8"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
ACCENT_PRESSED = "#1d4ed8"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
ERROR = "#f87171"


def _apply_theme(root: tk.Tk) -> None:
    """Configure a clean dark ttk theme on top of clam."""
    root.configure(bg=BG)
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    base_font = ("TkDefaultFont", 10)
    bold_font = ("TkDefaultFont", 10, "bold")
    heading_font = ("TkDefaultFont", 13, "bold")
    small_font = ("TkDefaultFont", 9)

    style.configure(".", background=BG, foreground=TEXT, font=base_font, borderwidth=0)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=SURFACE, relief="flat")
    style.configure("Header.TFrame", background=SURFACE)

    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Card.TLabel", background=SURFACE, foreground=TEXT)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=small_font)
    style.configure("CardMuted.TLabel", background=SURFACE, foreground=MUTED, font=small_font)
    style.configure("Title.TLabel", background=SURFACE, foreground=TEXT, font=heading_font)
    style.configure("Version.TLabel", background=SURFACE_ALT, foreground=MUTED, font=small_font, padding=(8, 3))
    style.configure("ReadyBadge.TLabel", background="#143322", foreground=SUCCESS, font=small_font, padding=(8, 3))
    style.configure("WarnBadge.TLabel", background="#332611", foreground=WARNING, font=small_font, padding=(8, 3))
    style.configure("Section.TLabel", background=SURFACE, foreground=TEXT, font=bold_font)

    # Buttons
    style.configure(
        "TButton",
        background=SURFACE_ALT,
        foreground=TEXT,
        padding=(12, 7),
        font=base_font,
        borderwidth=1,
        relief="flat",
    )
    style.map(
        "TButton",
        background=[("active", BORDER), ("disabled", SURFACE)],
        foreground=[("disabled", "#475569")],
    )
    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground="#ffffff",
        padding=(16, 7),
        font=bold_font,
    )
    style.map(
        "Accent.TButton",
        background=[("pressed", ACCENT_PRESSED), ("active", ACCENT_HOVER), ("disabled", "#1e3a5f")],
        foreground=[("disabled", "#64748b")],
    )

    # Inputs & toggles
    style.configure(
        "TEntry",
        fieldbackground=INPUT_BG,
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=(8, 5),
    )
    style.map("TEntry", fieldbackground=[("readonly", SURFACE_ALT)])

    style.configure(
        "TCombobox",
        fieldbackground=INPUT_BG,
        background=SURFACE_ALT,
        foreground=TEXT,
        arrowcolor=TEXT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=(8, 5),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", INPUT_BG)],
        foreground=[("readonly", TEXT)],
        selectbackground=[("readonly", INPUT_BG)],
        selectforeground=[("readonly", TEXT)],
    )
    root.option_add("*TCombobox*Listbox.background", SURFACE_ALT)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    style.configure("Card.TCheckbutton", background=SURFACE, foreground=TEXT, padding=(4, 2))
    style.map("Card.TCheckbutton", background=[("active", SURFACE)])
    style.configure("Card.TRadiobutton", background=SURFACE, foreground=TEXT, padding=(4, 2))
    style.map("Card.TRadiobutton", background=[("active", SURFACE)])

    # Treeview
    style.configure(
        "Treeview",
        background=SURFACE,
        fieldbackground=SURFACE,
        foreground=TEXT,
        rowheight=30,
        borderwidth=0,
        font=base_font,
    )
    style.configure(
        "Treeview.Heading",
        background=SURFACE_ALT,
        foreground=MUTED,
        font=bold_font,
        padding=(10, 7),
        relief="flat",
    )
    style.map(
        "Treeview",
        background=[("selected", ACCENT)],
        foreground=[("selected", "#ffffff")],
    )
    style.map("Treeview.Heading", background=[("active", BORDER)])

    style.configure(
        "Vertical.TScrollbar",
        background=SURFACE_ALT,
        troughcolor=INPUT_BG,
        arrowcolor=MUTED,
        borderwidth=0,
    )


def run(say) -> int:
    """Open the GUI. Returns 0 on normal close, 1 if a display cannot be opened."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        say(f"error: cannot open a display: {e}", True)
        return 1
    try:
        _apply_theme(root)
    except tk.TclError:
        pass
    App(root)
    root.title(f"WandLinux {__version__}")
    # Tall enough for the Play tab with the current fonts, but never off-screen.
    # Hidden while measuring, so the window appears at its final size.
    root.withdraw()
    root.update_idletasks()
    height = min(max(680, root.winfo_reqheight()), root.winfo_screenheight() - 100)
    root.geometry(f"920x{height}")
    root.minsize(780, 660)
    root.deiconify()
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
        # Header bar
        header = ttk.Frame(root, style="Header.TFrame", padding=(16, 12))
        header.pack(fill=tk.X)
        ttk.Label(header, text="WandLinux", style="Title.TLabel").pack(side=tk.LEFT)
        ttk.Label(header, text=f"v{__version__}", style="Version.TLabel").pack(side=tk.LEFT, padx=(10, 0))
        self.build_badge = ttk.Label(header, text="", style="WarnBadge.TLabel")
        self.build_badge.pack(side=tk.RIGHT)

        container = ttk.Frame(root, padding=(14, 10, 14, 10))
        container.pack(fill=tk.BOTH, expand=True)

        # Custom segmented tab bar (avoids clam Notebook border/height glitches)
        tab_bar = tk.Frame(container, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        tab_bar.pack(fill=tk.X, pady=(0, 10))

        self._tab_host = ttk.Frame(container)
        self._tab_host.pack(fill=tk.BOTH, expand=True)

        self.play_frame = ttk.Frame(self._tab_host)
        self.build_frame = ttk.Frame(self._tab_host)
        self.install_frame = ttk.Frame(self._tab_host)

        self._tabs: dict[str, tuple[tk.Button, ttk.Frame]] = {}
        for key, label, frame in (
            ("play", "Play", self.play_frame),
            ("build", "WeMod Build", self.build_frame),
            ("install", "Install", self.install_frame),
        ):
            btn = tk.Button(
                tab_bar,
                text=label,
                command=lambda k=key: self._select_tab(k),
                bg=SURFACE,
                fg=MUTED,
                activebackground=SURFACE_ALT,
                activeforeground=TEXT,
                relief="flat",
                bd=0,
                highlightthickness=0,
                padx=18,
                pady=8,
                font=("TkDefaultFont", 10, "bold"),
                cursor="hand2",
            )
            btn.pack(side=tk.LEFT, padx=(4, 0), pady=4)
            self._tabs[key] = (btn, frame)

        self._build_play_tab(self.play_frame)
        self._build_we_mod_tab(self.build_frame)
        self._build_install_tab(self.install_frame)
        self._select_tab("play")

        # Shared output log card
        log_card = ttk.Frame(container, style="Card.TFrame", padding=10)
        # Packed before the tabs, so a short window shrinks the tab and not the log.
        log_card.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 6), before=self._tab_host)
        log_head = ttk.Frame(log_card, style="Card.TFrame")
        log_head.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(log_head, text="Output", style="Section.TLabel").pack(side=tk.LEFT)
        ttk.Button(log_head, text="Clear", command=self._clear_log).pack(side=tk.RIGHT)

        log_body = ttk.Frame(log_card, style="Card.TFrame")
        log_body.pack(fill=tk.BOTH, expand=True)
        self.log = tk.Text(
            log_body,
            height=5,
            wrap=tk.WORD,
            state=tk.DISABLED,
            bg=INPUT_BG,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            padx=8,
            pady=6,
            font=("TkFixedFont", 9),
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
        )
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(log_body, command=self.log.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.tag_configure("error", foreground=ERROR)
        self.log.tag_configure("cmd", foreground=SUCCESS)

        # Status bar
        self.status = ttk.Label(container, text="Ready", style="Muted.TLabel", anchor=tk.W)
        self.status.pack(side=tk.BOTTOM, fill=tk.X, pady=(2, 0), before=log_card)

    def _build_play_tab(self, frame: ttk.Frame):
        top = ttk.Frame(frame)
        top.pack(fill=tk.X, pady=(0, 8))
        self.count_label = ttk.Label(top, text="Games and prefixes", style="Muted.TLabel")
        self.count_label.pack(side=tk.LEFT)
        ttk.Button(top, text="Browse Prefix…", command=self._browse_prefix).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(top, text="Refresh", command=self._refresh_targets).pack(side=tk.RIGHT)

        tree_wrap = ttk.Frame(frame, style="Card.TFrame", padding=1)
        tree_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        cols = ("name", "type", "idprefix", "status")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=7)
        for col, text, width in (
            ("name", "Name", 230),
            ("type", "Type", 75),
            ("idprefix", "AppID / Prefix", 275),
            ("status", "Status", 180),
        ):
            self.tree.heading(col, text=text, anchor=tk.W)
            self.tree.column(col, width=width, anchor=tk.W)
        tree_scroll = ttk.Scrollbar(tree_wrap, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y, before=self.tree)
        self.tree.tag_configure("running", foreground=SUCCESS)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", lambda _e: self._launch())

        # Options card
        opts_card = ttk.Frame(frame, style="Card.TFrame", padding=(12, 10))
        # Packed before the list: only the list (which scrolls) gives up height.
        opts_card.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, 10), before=tree_wrap)

        row1 = ttk.Frame(opts_card, style="Card.TFrame")
        row1.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(row1, text="Game exe (auto-quit):", style="Card.TLabel").pack(side=tk.LEFT)
        self.exe_var = tk.StringVar()
        self.exe_combo = ttk.Combobox(row1, textvariable=self.exe_var, values=(), state="readonly", width=22)
        self.exe_combo.pack(side=tk.LEFT, padx=(6, 18))
        ttk.Label(row1, text="Proton (umu):", style="Card.TLabel").pack(side=tk.LEFT)
        self.proton_var = tk.StringVar()
        self.proton_combo = ttk.Combobox(row1, textvariable=self.proton_var, values=(), state="readonly", width=28)
        self.proton_combo.pack(side=tk.LEFT, padx=(6, 0), fill=tk.X, expand=True)

        row2 = ttk.Frame(opts_card, style="Card.TFrame")
        row2.pack(fill=tk.X)
        self.shared_var = tk.BooleanVar(value=True)
        self.quit_var = tk.BooleanVar(value=True)
        self.dry_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="Shared login", variable=self.shared_var, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(row2, text="Auto-quit with game", variable=self.quit_var, style="Card.TCheckbutton").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(row2, text="Dry run", variable=self.dry_var, style="Card.TCheckbutton").pack(side=tk.LEFT)

        # Action bar
        btns = ttk.Frame(frame)
        btns.pack(side=tk.BOTTOM, fill=tk.X, before=opts_card)
        self.launch_btn = ttk.Button(btns, text="Launch WeMod", style="Accent.TButton", command=self._launch)
        self.launch_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.patch_btn = ttk.Button(btns, text="Patch mscorlib", command=self._patch)
        self.patch_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.unpatch_btn = ttk.Button(btns, text="Restore Backup", command=self._unpatch)
        self.unpatch_btn.pack(side=tk.LEFT)

    def _build_we_mod_tab(self, frame: ttk.Frame):
        installed_card = ttk.Frame(frame, style="Card.TFrame", padding=14)
        installed_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(installed_card, text="Active Build", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 8))

        row = ttk.Frame(installed_card, style="Card.TFrame")
        row.pack(fill=tk.X)
        ttk.Label(row, text="Installed build:", style="Card.TLabel").pack(side=tk.LEFT)
        self.build_var = tk.StringVar()
        self.build_combo = ttk.Combobox(row, textvariable=self.build_var, values=(), state="readonly", width=34)
        self.build_combo.pack(side=tk.LEFT, padx=(8, 8))
        ttk.Button(row, text="Refresh", command=self._refresh_builds).pack(side=tk.LEFT)
        self._refresh_builds()

        setup_card = ttk.Frame(frame, style="Card.TFrame", padding=14)
        setup_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(setup_card, text="Setup WeMod", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 8))

        mode_row = ttk.Frame(setup_card, style="Card.TFrame")
        mode_row.pack(fill=tk.X, pady=(0, 8))
        self.src_var = tk.StringVar(value="dir")
        ttk.Radiobutton(mode_row, text="Extracted WeMod folder", variable=self.src_var, value="dir", style="Card.TRadiobutton").pack(side=tk.LEFT)
        ttk.Radiobutton(mode_row, text="Squirrel installer (.exe)", variable=self.src_var, value="installer", style="Card.TRadiobutton").pack(side=tk.LEFT, padx=(18, 0))

        path_row = ttk.Frame(setup_card, style="Card.TFrame")
        path_row.pack(fill=tk.X, pady=(0, 10))
        self.installer_var = tk.StringVar()
        ttk.Entry(path_row, textvariable=self.installer_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        ttk.Button(path_row, text="Browse…", command=self._browse_source).pack(side=tk.LEFT)

        act_row = ttk.Frame(setup_card, style="Card.TFrame")
        act_row.pack(fill=tk.X)
        self.force_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(act_row, text="Overwrite existing build (--force)", variable=self.force_var, style="Card.TCheckbutton").pack(side=tk.LEFT)
        ttk.Button(act_row, text="Run Setup", style="Accent.TButton", command=self._run_setup).pack(side=tk.RIGHT)

        note = (
            "WeMod 11.6 is the latest version that renders cleanly under Proton; "
            "12.x (Wand) is detected for testing but its window does not render yet."
        )
        ttk.Label(frame, text=note, style="Muted.TLabel", wraplength=740).pack(anchor=tk.W, pady=(2, 0))

    def _build_install_tab(self, frame: ttk.Frame):
        # PATH card
        path_card = ttk.Frame(frame, style="Card.TFrame", padding=14)
        path_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(path_card, text="CLI on PATH", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 6))
        top = ttk.Frame(path_card, style="Card.TFrame")
        top.pack(fill=tk.X)
        which = shutil.which("wandlinux")
        self.path_var = tk.StringVar(value=which or "not on PATH")
        ttk.Label(top, textvariable=self.path_var, style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Link into ~/.local/bin", command=self._link_bin).pack(side=tk.RIGHT)

        # pipx card
        pipx_card = ttk.Frame(frame, style="Card.TFrame", padding=14)
        pipx_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(pipx_card, text="Install with pipx", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 6))
        mid = ttk.Frame(pipx_card, style="Card.TFrame")
        mid.pack(fill=tk.X)
        cmd = install.pipx_command()
        self.pipx_var = tk.StringVar(value=cmd or "(checkout not detected)")
        self.pipx_entry = ttk.Entry(mid, textvariable=self.pipx_var, state="readonly")
        self.pipx_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.pipx_copy_btn = ttk.Button(mid, text="Copy", command=lambda: self._copy(self.pipx_var.get()))
        self.pipx_copy_btn.pack(side=tk.RIGHT)
        if not cmd:
            self.pipx_copy_btn.configure(state=tk.DISABLED)

        # Desktop entry card
        desk_card = ttk.Frame(frame, style="Card.TFrame", padding=14)
        desk_card.pack(fill=tk.X)
        ttk.Label(desk_card, text="Desktop Integration", style="Section.TLabel").pack(anchor=tk.W, pady=(0, 6))
        bot = ttk.Frame(desk_card, style="Card.TFrame")
        bot.pack(fill=tk.X)
        ttk.Label(bot, text="Add WandLinux to your application launcher menu.", style="CardMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bot, text="Create Desktop Entry", command=self._write_desktop).pack(side=tk.RIGHT)

    def _select_tab(self, active_key: str):
        for key, (btn, frame) in self._tabs.items():
            if key == active_key:
                btn.configure(bg=ACCENT, fg="#ffffff", activebackground=ACCENT_HOVER, activeforeground="#ffffff")
                frame.pack(fill=tk.BOTH, expand=True)
            else:
                btn.configure(bg=SURFACE, fg=MUTED, activebackground=SURFACE_ALT, activeforeground=TEXT)
                frame.pack_forget()

    # ---------------- targets ----------------

    def _refresh_targets(self):
        if self.busy:
            return
        running = targets.running_targets()
        known = targets.known_targets()
        rows = targets.merge(running, known)
        self._rows = rows
        n_running = sum(1 for t in rows if t.running)
        self.count_label.configure(
            text=f"{len(rows)} target(s) ({n_running} running)" if rows else "No Steam or umu prefixes found"
        )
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
                status.append("Running")
                if t.wemod_running:
                    status.append("WeMod open")
            status_txt = " · ".join(status) if status else "Idle"
            tags = [str(t.prefix)]
            if t.running:
                tags.append("running")
            item = self.tree.insert(
                "", tk.END,
                values=(t.name, kind, ident, status_txt),
                tags=tuple(tags),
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
            self.proton_combo.configure(values=("", str(target.prefix)))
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
        self._rows = rows
        item = self.tree.insert("", tk.END, values=(target.name, "umu", str(pfx), "Idle"), tags=(str(pfx),))
        self.tree.selection_set(item)
        self.tree.see(item)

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
        self._set_buttons(state=tk.DISABLED)
        self.status.configure(text="Running…")
        self._log(f"$ wandlinux {shlex.join(argv)}", tag="cmd")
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
        self._set_buttons(state=tk.NORMAL if self._selected_target() else tk.DISABLED)
        self.status.configure(text="Ready" if rc == 0 else f"Failed (exit {rc})")
        self._refresh_builds()
        self._refresh_targets()

    def _clear_log(self):
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    def _log(self, msg: str, error: bool = False, tag: str | None = None):
        use_tag = "error" if error else tag
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, msg + "\n", use_tag)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    # ---------------- play actions ----------------

    def _launch(self):
        target = self._selected_target()
        if target is None:
            messagebox.showinfo("WandLinux", "Select a game or prefix first.")
            return
        build = self.build_var.get()
        if build == "none installed":
            build = ""
        argv = targets.attach_argv(
            target,
            build=build or None,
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
        try:
            default = extract.find_shared_dir().name
        except extract.ExtractError:
            default = "none installed"
        self.build_combo.configure(values=cands)
        self.build_var.set(default if default in cands else (cands[0] if cands else default))
        if hasattr(self, "build_badge"):
            if cands:
                self.build_badge.configure(text=f"Build: {self.build_var.get()}", style="ReadyBadge.TLabel")
            else:
                self.build_badge.configure(text="No WeMod build", style="WarnBadge.TLabel")

    def _browse_source(self):
        if self.src_var.get() == "dir":
            d = filedialog.askdirectory(title="Select extracted WeMod folder")
            if d:
                self.installer_var.set(d)
        else:
            f = filedialog.askopenfilename(
                title="Select WeMod installer",
                filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
            )
            if f:
                self.installer_var.set(f)

    def _run_setup(self):
        src = self.installer_var.get().strip()
        if self.src_var.get() == "dir":
            if not src:
                messagebox.showinfo("WandLinux", "Select an extracted WeMod folder first.")
                return
            argv = ["setup", "--from-dir", src]
        else:
            if not src:
                messagebox.showinfo("WandLinux", "Select a WeMod installer .exe first.")
                return
            argv = ["setup", "--installer", src]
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
        if not text or text.startswith("("):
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
