"""GUI downloader: recursively scan cwd for .bin files and download via cable.exe."""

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
    if not head.startswith(BITSTREAM_MAGIC):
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
    for line in head[len(BITSTREAM_MAGIC) :].split(b"\n"):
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
    """Probe a .bin file and return (is_fpga, design, device).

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
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "-dl_gui"]
    else:
        cmd = [sys.executable, "-m", "hqbuddy", "-dl_gui"]
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(cmd, cwd=cwd, creationflags=flags, close_fds=True)


def _fmt_size(n):
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


class DownloaderGUI(_TkBase):
    def __init__(self, cable_path):
        super().__init__()
        self.cable_path = cable_path
        self.root_dir = os.getcwd()
        self.notes_path = os.path.join(self.root_dir, NOTES_FILE)
        self.notes = self._load_notes()
        self.model = None
        self.downloading = False
        self.log_queue = queue.Queue()
        self.done_queue = queue.Queue()
        self.current_proc = None  # running cable.exe, killed on window close

        self.title(f"hqbuddy downloader - {self.root_dir}")
        self.geometry("900x560")

        top = ttk.Frame(self)
        top.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(top, text="Rescan", command=self.rescan).pack(side=tk.LEFT)
        ttk.Button(top, text="Download Selected", command=self.download_selected).pack(
            side=tk.LEFT, padx=6
        )
        ttk.Button(top, text="Clear Log", command=self.clear_log).pack(side=tk.LEFT)
        ttk.Button(top, text="Reset Status", command=self.reset_status).pack(side=tk.LEFT, padx=6)
        ttk.Label(
            top,
            text="Double-click a row to download that bin; double-click the note column to edit the note",
        ).pack(side=tk.LEFT, padx=12)

        cols = ("design", "device", "size", "mtime", "status", "note")
        self.tree = ttk.Treeview(self, columns=cols, show="tree headings")
        self.tree.heading("#0", text="Directory / File")
        self.tree.heading("design", text="Design")
        self.tree.heading("device", text="Device")
        self.tree.heading("size", text="Size")
        self.tree.heading("mtime", text="Modified")
        self.tree.heading("status", text="Status")
        self.tree.heading("note", text="Note")
        self.tree.column("#0", width=240, anchor=tk.W)
        self.tree.column("design", width=130, anchor=tk.W)
        self.tree.column("device", width=160, anchor=tk.W)
        self.tree.column("size", width=80, anchor=tk.E)
        self.tree.column("mtime", width=140, anchor=tk.CENTER)
        self.tree.column("status", width=70, anchor=tk.CENTER)
        self.tree.column("note", width=200, anchor=tk.W)
        self.tree.tag_configure("ok", foreground="green")
        self.tree.tag_configure("fail", foreground="red")
        self.tree.tag_configure("busy", foreground="orange")
        self.tree.pack(fill=tk.BOTH, expand=True, padx=8)
        self.tree.bind("<Double-1>", self._on_double_click)

        self.log = ScrolledText(self, height=12, state=tk.DISABLED)
        self.log.pack(fill=tk.BOTH, padx=8, pady=6)

        self.rescan()
        self.after(100, self._poll_log)
        self.after(100, self._poll_done)
        # closing the window must not orphan a running cable.exe
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        proc = self.current_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        self.destroy()

    # ---------- bin scan & notes ----------

    def _load_notes(self):
        try:
            with open(self.notes_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_notes(self):
        try:
            with open(self.notes_path, "w", encoding="utf-8") as f:
                json.dump(self.notes, f, ensure_ascii=False, indent=2)
        except OSError as e:
            self._log(f"[WARN] Failed to save notes: {e}")

    def rescan(self):
        self.tree.delete(*self.tree.get_children())
        groups = {}  # rel dir -> [(full path, design, device)]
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
                if not f.lower().endswith(".bin"):
                    continue
                full = os.path.join(base, f)
                is_fpga, design, device = read_bin_info(full)
                if not is_fpga:
                    n_filtered += 1
                    continue
                rel_dir = os.path.relpath(base, self.root_dir).replace(os.sep, "/")
                groups.setdefault(rel_dir, []).append((full, design, device))
        n_bins = 0
        for rel_dir in sorted(groups, key=str.lower):
            files = sorted(groups[rel_dir], key=lambda t: os.path.basename(t[0]).lower())
            n_bins += len(files)
            dir_iid = f"dir:{rel_dir}"
            self.tree.insert(
                "",
                tk.END,
                iid=dir_iid,
                open=True,
                text=f"{rel_dir} ({len(files)})",
                values=("", "", "", "", "", ""),
            )
            for full, design, device in files:
                rel = os.path.relpath(full, self.root_dir).replace(os.sep, "/")
                st = os.stat(full)
                self.tree.insert(
                    dir_iid,
                    tk.END,
                    iid=rel,
                    text=os.path.basename(full),
                    values=(
                        design or "-",
                        device or "-",
                        _fmt_size(st.st_size),
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
                        "",
                        self.notes.get(rel, ""),
                    ),
                )
        msg = (
            f"[i] Found {n_bins} FPGA bitstreams in {len(groups)} directories"
            f" (root: {self.root_dir})"
        )
        if n_filtered:
            msg += f"; filtered {n_filtered} non-FPGA bins"
        self._log(msg)

    # ---------- interaction ----------

    def _on_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid.startswith("dir:"):
            # Folder node: toggle expand/collapse only, never download.
            # "break" suppresses the class binding so it toggles exactly once
            self.tree.item(iid, open=not self.tree.item(iid, "open"))
            return "break"
        col = self.tree.identify_column(event.x)
        if col == "#6":  # note column
            old = self.notes.get(iid, "")
            new = simpledialog.askstring("Note", iid, initialvalue=old, parent=self)
            if new is not None:
                new = new.strip()
                if new:
                    self.notes[iid] = new
                else:
                    self.notes.pop(iid, None)
                self._save_notes()
                self.tree.set(iid, "note", new)
        else:
            self.start_download(iid)

    def download_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Notice", "Select a bin in the list first", parent=self)
            return
        if sel[0].startswith("dir:"):
            messagebox.showinfo(
                "Notice", "Selected item is a folder; select a bin file", parent=self
            )
            return
        self.start_download(sel[0])

    # ---------- download ----------

    def start_download(self, rel):
        if self.downloading:
            messagebox.showinfo(
                "Notice", "A download is in progress; wait for it to finish", parent=self
            )
            return
        self.downloading = True
        self.tree.set(rel, "status", "Downloading")
        self.tree.item(rel, tags=("busy",))
        t = threading.Thread(target=self._download_worker, args=(rel,), daemon=True)
        t.start()

    def _download_worker(self, rel):
        from . import jtag

        try:
            with jtag.jtag_lock({"cable_path": self.cable_path}):
                jtag.combined_program_record(clear=True)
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
                m = re.search(r"Device Model\s*:\s*(\S+)", r.stdout or "")
                if not m:
                    self._log(
                        "[FAIL] Could not detect board model; download aborted. cable output:"
                    )
                    self._log((r.stdout or "").strip() or "(no output)")
                    self._finish(rel, False)
                    return
                self.model = m.group(1)
                self._log(f"[OK] Board model: {self.model}")

                bin_abs = os.path.join(self.root_dir, rel)
                cmd = [self.cable_path, "--sealion", bin_abs, "--model", self.model, "--Burst"]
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
            self._log(f"[FAIL] {rel}: JTAG is busy; download not started.")
            self._finish(rel, False)
        except Exception as e:
            self._log(f"[FAIL] {rel}: {e}")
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
        def walk(parent):
            for iid in self.tree.get_children(parent):
                if iid.startswith("dir:"):
                    walk(iid)
                else:
                    self.tree.set(iid, "status", "")
                    self.tree.item(iid, tags=())

        walk("")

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
                # Row may be gone if the user rescanned mid-download
                if self.tree.exists(rel):
                    self.tree.set(rel, "status", "Succeeded" if ok else "Failed")
                    self.tree.item(rel, tags=("ok" if ok else "fail",))
                self.downloading = False
        except queue.Empty:
            pass
        self.after(100, self._poll_done)


def run_gui(cable_path):
    app = DownloaderGUI(cable_path)
    app.mainloop()
