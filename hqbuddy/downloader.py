"""GUI downloader: recursively scan cwd for .bin and .bit files and download via cable.exe."""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

try:
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk
    from tkinter.scrolledtext import ScrolledText

    _TK_IMPORT_ERROR = None
except ImportError as _tk_exc:  # headless/minimal Python without Tk
    tk = None
    messagebox = simpledialog = ttk = ScrolledText = None
    _TK_IMPORT_ERROR = _tk_exc


class _FallbackTk:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("Tkinter is required for the GUI downloader: %s" % (_TK_IMPORT_ERROR,))


_TkBase = tk.Tk if tk is not None else _FallbackTk

MARKS_FILE = ".hqbuddy_dl_marks.json"
NOTES_FILE = ".hqbuddy_dl_notes.json"

# FPGA bitstreams start with FF 00 + this ASCII signature, followed by a
# "Key:<spaces>value" header (Design name / Device / Date / ...) that ends
# with 0A FF FF FF before the binary frame data.
BITSTREAM_MAGIC = b"\xff\x00XIST ASCII Bitstream"
_HEADER_KEYS = re.compile(
    r"^(Design name|Device|Date|Architecture|Bitstream Status|Version):\s*(\S.*)"
)
_KEY_ALIAS = {
    "Design name": "design",
    "Device": "device",
    "Date": "date",
    "Architecture": "architecture",
    "Bitstream Status": "status",
    "Version": "version",
}


def read_bitstream_header(path):
    """Full XiST FPGA bitstream header probe.

    Returns {'path','size','design','device','date','architecture','status',
    'version'} for an FPGA bitstream (missing keys -> ''), None for MCU
    firmware / HqInsight module data / unreadable files (they lack the magic
    + ASCII header)."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
        size = os.path.getsize(path)
    except OSError:
        return None
    magic = BITSTREAM_MAGIC
    if str(path).lower().endswith(".bit") and head.startswith(BITSTREAM_MAGIC[2:]):
        magic = BITSTREAM_MAGIC[2:]
    if not head.startswith(magic):
        return None
    info = {
        "path": path,
        "size": size,
        "design": "",
        "device": "",
        "date": "",
        "architecture": "",
        "status": "",
        "version": "",
    }
    for line in head[len(magic) :].split(b"\n"):
        try:
            text = line.decode("ascii").rstrip("\r")
        except UnicodeDecodeError:
            break  # 0A FF FF FF terminator reached
        m = _HEADER_KEYS.match(text)
        if m:
            info[_KEY_ALIAS[m.group(1)]] = m.group(2).strip()
    return info


def derive_download_family(device: str) -> str | None:
    """Map a device part string to the hqdnload -family value.

    Mirrors the official GUI derivation in downloadBit.tcl (die suffix
    matching, order matters: -12X before -12, -100 before -10, ...).
    Returns None when no rule matches (caller then passes through untouched).
    """
    dev = (device or "").upper()
    if "SL2" in dev or dev.startswith("SL"):
        fam = "sealion"
        for suffix, name in (
            ("-12X", "sealion12x"),
            ("-12", "sealion12k"),
            ("-25", "sealion25k"),
            ("-7", "sealion7k"),
            ("-5", "sealion5k"),
            ("-4", "sealion4k"),
            ("-2", "sealion2k"),
        ):
            if suffix in dev:
                return name
        return fam
    if "SA" in dev or dev.startswith("S"):
        for suffix, name in (
            ("-30", "seal30k"),
            ("-100", "seal100k"),
            ("-50", "seal50k"),
            ("-366", "seal366k"),
            ("-126", "seal126k"),
            ("-22", "seal22k"),
        ):
            if suffix in dev:
                return name
        if "SCM905" in dev:
            return "SCM905"
        return "seal"
    return None


def derive_family_for_bit(path: str) -> str | None:
    """Read a bitstream header and return its hqdnload -family (or None)."""
    h = read_bitstream_header(path)
    if not h:
        return None
    return derive_download_family(h.get("device") or "")


def read_bin_info(path):
    """Probe a .bin or .bit file and return (is_fpga, design, device).

    Only XiST FPGA bitstreams carry the magic + ASCII header; MCU firmware,
    HqInsight module data etc. lack it and are rejected. Unreadable files
    are also rejected (counted as filtered)."""
    h = read_bitstream_header(path)
    if h is None:
        return False, "", ""
    return True, h["design"], h["device"]


def _no_window_flags():
    """CREATE_NO_WINDOW on Windows: keep cable.exe from popping a console."""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def spawn_gui_detached(cwd=None):
    """
    Launch the downloader GUI in a detached child process so the calling
    terminal is not blocked. The child re-enters hqbuddy via the internal
    -dl_gui command, which runs the GUI in-process. The GUI scans the child's
    working directory, so pass cwd to root it somewhere else than the caller.
    """
    env = None
    if getattr(sys, "frozen", False):
        # The GUI outlives the CLI and needs its own one-file extraction directory.
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        cmd = [sys.executable, "-dl_gui"]
    else:
        cmd = [sys.executable, "-m", "hqbuddy", "-dl_gui"]
    flags = 0
    streams = {}
    if os.name == "nt":
        # The one-file bootloader starts another console executable. Give both
        # processes a hidden console so the second launch cannot open a terminal.
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        streams = dict(
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    subprocess.Popen(cmd, cwd=cwd, creationflags=flags, close_fds=True, env=env, **streams)


def _fmt_size(n):
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _device_model(device: str) -> str | None:
    device = device.strip().upper()
    # Cable distinguishes the A2 revision from the original SA100K.
    if device == "SA100K_A2" or re.match(r"SA5T-100-D0A2(?:-|$)", device):
        return "SA100K_A2"
    if re.fullmatch(r"(?:SA|SL|SK)\d+(?:K|X)", device):
        return device
    match = re.fullmatch(r"(SA5|SL2|SK7)[A-Z]*-(\d+)(X?)[A-WY-Z]*(?:-.*)?", device)
    if match:
        return device[:2] + match[2] + (match[3] or "K")
    return None


def _matches_model(device: str, model: str) -> bool:
    return device.upper() == model.upper() or _device_model(device) == model.upper()


class DownloaderGUI(_TkBase):
    def __init__(self, cable_path):
        super().__init__()
        self.cable_path = cable_path
        self.root_dir = os.getcwd()
        self.notes_path = os.path.join(self.root_dir, NOTES_FILE)
        self.notes = self._load_data(self.notes_path)
        self.marks_path = os.path.join(self.root_dir, MARKS_FILE)
        self.marks = self._load_data(self.marks_path)
        self.model = None
        self.downloading = False
        self.log_queue = queue.Queue()
        self.done_queue = queue.Queue()
        self.current_proc = None  # running cable.exe, killed on window close

        self.title(f"hqbuddy downloader - {self.root_dir}")
        self.geometry("1280x720")
        self.minsize(1024, 500)
        style = ttk.Style(self)
        style.theme_use("clam")
        bg = "#f1f5f9"
        self.configure(background=bg)
        style.configure(".", background=bg, foreground="#18324a", font=("Segoe UI", 10))
        style.configure("TButton", padding=(9, 5), background="#ffffff")
        style.configure("Treeview", rowheight=30, background="white", fieldbackground="white")
        style.map(
            "Treeview", background=[("selected", "#245987")], foreground=[("selected", "white")]
        )
        style.configure(
            "Treeview.Heading", background="#e2eaf2", padding=6, font=("Segoe UI", 10, "bold")
        )
        for name, color, hover in (
            ("Download", "#1759ab", "#12468a"),
            ("PASS", "#087659", "#065842"),
            ("FAIL", "#b32e42", "#912237"),
        ):
            key = name + ".TButton"
            style.configure(key, background=color, foreground="white")
            style.map(
                key,
                background=[("disabled", "#64748b"), ("active", hover)],
                foreground=[("disabled", "#e2e8f0"), ("active", "white")],
            )
        self.mode = tk.StringVar(self, "BIN")
        self.search = tk.StringVar(self)
        self.statuses = {}
        top = ttk.Frame(self)
        top.pack(fill=tk.X, padx=8, pady=8)
        for mode in ("BIN", "BIT"):
            ttk.Radiobutton(
                top, text=mode, variable=self.mode, value=mode, command=self._render
            ).pack(side=tk.LEFT, padx=4)
        ttk.Button(top, text="Rescan", command=self.rescan).pack(side=tk.LEFT, padx=6)
        self.detect = ttk.Button(top, text="Detect & Filter", command=self._detect)
        self.detect.pack(side=tk.LEFT)
        self.board = ttk.Button(top, text="All models", command=self._clear_model, state="disabled")
        self.board.pack(side=tk.LEFT, padx=6)
        self.test_filter = tk.StringVar(self, "All tests")
        tests = ttk.Combobox(
            top,
            textvariable=self.test_filter,
            width=10,
            state="readonly",
            values=("All tests", "Unmarked", "PASS", "FAIL"),
        )
        tests.pack(side=tk.LEFT, padx=4)
        self.test_filter.trace_add("write", self._render)
        ttk.Label(top, text="Search").pack(side=tk.LEFT, padx=4)
        ttk.Entry(top, textvariable=self.search).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.search.trace_add("write", self._render)
        self.download = ttk.Button(
            top, text="Download Selected", style="Download.TButton", command=self.download_selected
        )
        self.download.pack(side=tk.RIGHT, padx=6)

        table = ttk.Frame(self)
        table.pack(fill=tk.BOTH, expand=True, padx=8)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        cols = ("design", "device", "size", "mtime", "status", "note", "result")
        self.tree = ttk.Treeview(
            table,
            selectmode="browse",
            columns=cols,
            show="tree headings",
            displaycolumns=("result", "status", "note", "device", "design", "mtime", "size"),
        )
        self.tree.heading("#0", text="Directory / File")
        self.tree.heading("design", text="Design")
        self.tree.heading("device", text="Device")
        self.tree.heading("size", text="Size")
        self.tree.heading("mtime", text="Modified")
        self.tree.heading("status", text="Download")
        self.tree.heading("result", text="Test")
        self.tree.column("result", width=72, anchor=tk.CENTER)
        self.tree.heading("note", text="Note")
        self.tree.column("#0", width=410, anchor=tk.W)
        self.tree.column("design", width=130, anchor=tk.W)
        self.tree.column("device", width=160, anchor=tk.W)
        self.tree.column("size", width=80, anchor=tk.E)
        self.tree.column("mtime", width=140, anchor=tk.CENTER)
        self.tree.column("status", width=105, anchor=tk.CENTER)
        self.tree.column("note", width=125, anchor=tk.W)
        self.tree.tag_configure("ok", foreground="#096848")
        self.tree.tag_configure("fail", foreground="#ac243a")
        self.tree.tag_configure("busy", foreground="#a45306")
        self.tree.tag_configure("folder", background="#eaf0f7", font=("Segoe UI", 10, "bold"))
        self.tree.tag_configure("PASS", background="#dcfce7")
        self.tree.tag_configure("FAIL", background="#ffe4e6")
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self._folder_labels = []
        self._folder_pending = False
        self._full_path = ttk.Label(table, justify="left", padding=4)

        def scroll(first, last):
            vertical.set(first, last)
            self._schedule_folders()

        self.tree.configure(yscrollcommand=scroll, xscrollcommand=horizontal.set)
        for event in ("<Configure>", "<<TreeviewSelect>>", "<<TreeviewOpen>>", "<<TreeviewClose>>"):
            self.tree.bind(event, self._schedule_folders)
        bar = ttk.Frame(self)
        bar.pack(fill=tk.X, padx=8, pady=(6, 0))
        self.summary = ttk.Label(bar)
        self.summary.pack(side=tk.LEFT)
        for result, shortcut in (("PASS", "p"), ("FAIL", "f"), ("", "Delete")):

            def mark(event=None, value=result):
                self._mark(value)
                return "break"

            label = f"{result} ({shortcut.upper()})" if result else "Clear Test (Del)"
            ttk.Button(
                bar, text=label, style=result + ".TButton" if result else "TButton", command=mark
            ).pack(side=tk.LEFT, padx=4)
            self.tree.bind(f"<{shortcut}>", mark)
        ttk.Label(bar, text="Double-click file to download or note to edit").pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(bar, text="Clear Log", command=self.clear_log).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Reset Status", command=self.reset_status).pack(side=tk.RIGHT, padx=6)
        self.tree.bind("<Double-1>", self._on_double_click)

        self.log = ScrolledText(
            self,
            height=9,
            state=tk.DISABLED,
            background="#102338",
            foreground="#dbeafe",
            font=("Consolas", 10),
            padx=10,
            pady=8,
            relief="flat",
        )
        self.log.pack(fill=tk.BOTH, padx=8, pady=6)

        self.rescan()
        self.after(100, self._poll_log)
        self.after(100, self._poll_done)
        # closing the window must not orphan a running cable.exe
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _schedule_folders(self, event=None):
        if not self._folder_pending:
            self._folder_pending = True
            self.after_idle(self._draw_folders)

    def _folder_click(self, event, toggle=False):
        tree = self.tree
        iid = event.widget.folder_id
        if tree.exists(iid):
            tree.focus_set()
            tree.focus(iid)
            tree.selection_set(iid)
            if toggle:
                tree.item(iid, open=not tree.item(iid, "open"))
                self._schedule_folders()

    def _draw_folders(self):
        # Tk 8.6 has no column spans. Reuse one label per visible folder,
        # leaving the native expand/collapse indicator uncovered.
        self._folder_pending = False
        tree = self.tree
        width = max(1, tree.winfo_width() - 26)
        selected = tree.selection()
        used = 0
        y = 0
        while y < tree.winfo_height():
            iid = tree.identify_row(y)
            box = tree.bbox(iid) if iid else None
            if not box:
                y += 10
                continue
            _, top, _, height = box
            y = max(y + 1, top + height + 1)
            if not iid.startswith("dir:"):
                continue
            if used == len(self._folder_labels):
                label = tk.Label(tree, anchor="w", font=("Segoe UI", 10, "bold"), borderwidth=0)
                label.bind("<Button-1>", self._folder_click)
                label.bind("<Double-1>", lambda e: self._folder_click(e, toggle=True))
                label.bind(
                    "<MouseWheel>", lambda e: tree.event_generate("<MouseWheel>", delta=e.delta)
                )
                self._folder_labels.append(label)
            label = self._folder_labels[used]
            used += 1
            label.folder_id = iid
            label.configure(
                text=tree.item(iid, "text"),
                background="#245987" if iid in selected else "#eaf0f7",
                foreground="white" if iid in selected else "#18324a",
            )
            label.place(x=23, y=top, width=width, height=height)
        for label in self._folder_labels[used:]:
            label.place_forget()
        if selected and selected[0].startswith("dir:"):
            text = tree.item(selected[0], "text")
            if tree.tk.call("font", "measure", ("Segoe UI", 10, "bold"), text) > width - 4:
                self._full_path.configure(text=selected[0][4:], wraplength=width)
                self._full_path.grid(row=2, column=0, sticky="ew")
                return
        self._full_path.grid_remove()

    def _on_close(self):
        proc = self.current_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self.destroy()

    # ---------- bin scan & notes ----------

    def _load_data(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_data(self, path, data):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError as e:
            self._log(f"[WARN] Failed to save {path}: {e}")

    def rescan(self):
        previous = getattr(self, "files", {})
        self.files = {"BIN": {}, "BIT": {}}
        n_filtered = 0
        for base, _dirs, files in os.walk(self.root_dir):
            rel_base = os.path.relpath(base, self.root_dir).replace(os.sep, "/")
            _dirs[:] = [
                d
                for d in _dirs
                if d != ".hqbuddy-backups"
                and not (rel_base == "hq_opt" and d == ".work")
                and not (rel_base + "/" + d).startswith("hq_opt/.work")
            ]
            for f in files:
                if not f.lower().endswith((".bin", ".bit")):
                    continue
                full = os.path.join(base, f)
                is_fpga, design, device = read_bin_info(full)
                if not is_fpga:
                    n_filtered += 1
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    n_filtered += 1
                    continue
                rel = os.path.relpath(full, self.root_dir).replace(os.sep, "/")
                mode = f[-3:].upper()
                old = previous.get(mode, {}).get(rel)
                if old and old[2].st_mtime_ns != st.st_mtime_ns:
                    self.statuses.pop(rel, None)
                self.files[mode][rel] = (design, device, st)
        self._log(
            f"[i] Found {len(self.files['BIN'])} BIN and {len(self.files['BIT'])} BIT "
            f"files in {self.root_dir}. Skipped {n_filtered} invalid or unreadable files."
        )
        self._render()

    def _render(self, *_):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        groups = {}
        query = self.search.get().strip().casefold()
        mode = self.mode.get()
        result = self.test_filter.get()
        for rel, (design, device, st) in self.files[mode].items():
            if result != "All tests" and self.marks.get(rel, "Unmarked") != result:
                continue
            if self.model and not _matches_model(device, self.model):
                continue
            if query not in f"{rel} {design} {device}".casefold():
                continue
            groups.setdefault(os.path.dirname(rel) or ".", []).append((rel, design, device, st))
        count = sum(map(len, groups.values()))
        self.summary.configure(text=f"{count} of {len(self.files[mode])} {mode} files shown")
        self._schedule_folders()
        for rel_dir in sorted(groups, key=str.lower):
            files = sorted(groups[rel_dir], key=lambda t: os.path.basename(t[0]).lower())
            dir_iid = f"dir:{rel_dir}"
            self.tree.insert(
                "",
                tk.END,
                iid=dir_iid,
                open=True,
                text=f"{rel_dir} ({len(files)})",
                tags=("folder",),
            )
            for rel, design, device, st in files:
                status, tags = self.statuses.get(rel, ("", ()))
                self.tree.insert(
                    dir_iid,
                    tk.END,
                    iid=rel,
                    text=os.path.basename(rel),
                    tags=tags + ((self.marks[rel],) if self.marks.get(rel) else ()),
                    values=(
                        design or "-",
                        device or "-",
                        _fmt_size(st.st_size),
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                        status,
                        self.notes.get(rel, ""),
                        self.marks.get(rel, ""),
                    ),
                )
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
            self.tree.see(selected[0])

    def _clear_model(self):
        self.model = None
        self.board.configure(text="All models", state="disabled")
        self._render()

    def _set_busy(self, busy):
        self.downloading = busy
        for button in (self.detect, self.download):
            button.configure(state="disabled" if busy else "normal")

    def _detect(self):
        if not self.downloading:
            self._set_busy(True)
            threading.Thread(target=self._cable_worker, args=(None, None), daemon=True).start()

    # ---------- interaction ----------

    def _mark(self, result):
        selected = self.tree.selection()
        if not selected or selected[0].startswith("dir:"):
            return
        rel = selected[0]
        if result:
            self.marks[rel] = result
        else:
            self.marks.pop(rel, None)
        self._save_data(self.marks_path, self.marks)
        self.tree.set(rel, "result", result)
        self._update_tags(rel)
        if self.test_filter.get() != "All tests":
            self._render()
        self.tree.focus_set()

    def _update_tags(self, rel):
        tags = self.statuses.get(rel, ("", ()))[1]
        if self.marks.get(rel):
            tags += (self.marks[rel],)
        self.tree.item(rel, tags=tags)

    def _on_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid.startswith("dir:"):
            # Folder node: toggle expand/collapse only, never download.
            # "break" suppresses the class binding so it toggles exactly once
            self.tree.item(iid, open=not self.tree.item(iid, "open"))
            self._schedule_folders()
            return "break"
        col = self.tree.identify_column(event.x)
        if not col or col == "#1":  # Test marks never trigger downloads.
            return "break"
        if col == "#3":  # note column
            old = self.notes.get(iid, "")
            new = simpledialog.askstring("Note", iid, initialvalue=old, parent=self)
            if new is not None:
                new = new.strip()
                if new:
                    self.notes[iid] = new
                else:
                    self.notes.pop(iid, None)
                self._save_data(self.notes_path, self.notes)
                self.tree.set(iid, "note", new)
        else:
            self.start_download(iid)

    def download_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Notice", "Select a file in the list first", parent=self)
            return
        if sel[0].startswith("dir:"):
            messagebox.showinfo("Notice", "Selected item is a folder; select a file", parent=self)
            return
        self.start_download(sel[0])

    # ---------- download ----------

    def start_download(self, rel):
        if self.downloading:
            messagebox.showinfo("Notice", "Cable is busy. Please wait.", parent=self)
            return
        self._set_busy(True)
        self.statuses[rel] = ("Downloading", ("busy",))
        self.tree.set(rel, "status", "Downloading")
        self._update_tags(rel)
        t = threading.Thread(target=self._cable_worker, args=(rel, self.model), daemon=True)
        t.start()

    def _cable_worker(self, rel, filtered_model):
        from . import jtag

        try:
            with jtag.jtag_lock({"cable_path": self.cable_path}, "downloader"):
                # Detect per download: the board may have been swapped mid-session
                self._log("[i] Detecting board model ...")
                r = subprocess.run(
                    [self.cable_path, "--detect_model"],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=60,
                    creationflags=_no_window_flags(),
                )
                output = "\n".join((r.stdout or "", r.stderr or "")).strip()
                self._log(output or "(no output)")
                m = re.search(r"Device Model[ \t]*:[ \t]*([A-Z0-9_-]+)", output, re.I)
                if r.returncode or not m or m[1].upper() in ("UNKNOWN", "NONE"):
                    raise ValueError("Could not detect board model")
                model = m[1].upper()
                if rel is None:
                    self._finish(None, model)
                    return

                path = os.path.join(self.root_dir, rel)
                header = read_bitstream_header(path)
                if not header:
                    raise ValueError("Invalid or unreadable bitstream")
                device = header["device"]
                if filtered_model and filtered_model != model:
                    raise ValueError("Board changed. Detect the model again.")
                if not _matches_model(device, model) and (filtered_model or _device_model(device)):
                    raise ValueError(f"Device {device} does not match {model}. Check the board.")
                cmd = [self.cable_path, "--sealion", path, "--model", model, "--Burst"]
                jtag.combined_program_record(clear=True)
                self._log(f"[*] Downloading {rel} ...")
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    creationflags=_no_window_flags(),
                )
                self.current_proc = proc
                output = []
                for line in proc.stdout:
                    output.append(line)
                    self._log(line.rstrip())
                proc.wait()
                self.current_proc = None
                # cable.exe prints errors like "Error : The file ID is unmatched"
                # but still exits 0 — scan the output, don't trust the exit code
                # Vendor tool may use a full-width colon after "error" or "fail".
                error_sep = re.compile(r"\b(error|fail(?:ed)?)\b\s*[:" + chr(0xFF1A) + r"]", re.I)
                has_error = any(error_sep.search(ln) for ln in output)
                ok = proc.returncode == 0 and not has_error
                self._log(
                    f"[{'OK' if ok else 'FAIL'}] {rel} download {'succeeded' if ok else 'failed'}"
                    f" (exit {proc.returncode})"
                )
                self._finish(rel, ok)
        except SystemExit:
            self._log(f"[FAIL] {rel or 'Detection'}: JTAG is busy; download not started.")
            self._finish(rel, False)
        except Exception as e:
            self._log(f"[FAIL] {rel or 'Detection'}: {e}")
            self._finish(rel, False)

    def _finish(self, rel, ok):
        # worker thread: route through the queue instead of calling
        # after() cross-thread
        self.done_queue.put((rel, ok))

    # ---------- log ----------

    def clear_log(self):
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    def reset_status(self):
        self.statuses = {k: v for k, v in self.statuses.items() if v[0] == "Downloading"}
        self._render()

    def _log(self, msg):
        self.log_queue.put(msg)

    def _poll_log(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log.configure(state=tk.NORMAL)
                self.log.insert(tk.END, msg + "\n")
                self.log.see(tk.END)
                self.log.configure(state=tk.DISABLED)
        except queue.Empty:
            pass
        self.after(100, self._poll_log)

    def _poll_done(self):
        try:
            while True:
                rel, ok = self.done_queue.get_nowait()
                self._set_busy(False)
                if rel is None:
                    if ok:
                        self.model = ok
                        self.board.configure(text=f"{ok}  (clear)", state="normal")
                        self._render()
                    else:
                        self._clear_model()
                else:
                    status = "Succeeded" if ok else "Failed"
                    tags = ("ok" if ok else "fail",)
                    self.statuses[rel] = (status, tags)
                    if self.tree.exists(rel):
                        self.tree.set(rel, "status", status)
                        self._update_tags(rel)
        except queue.Empty:
            pass
        self.after(100, self._poll_done)


def run_gui(cable_path):
    app = DownloaderGUI(cable_path)
    app.mainloop()
