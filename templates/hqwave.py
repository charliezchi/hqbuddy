"""Loaded from stdin by the HqInsight Python 3.6 runtime."""

import gettext
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path


def recent(root, patterns):
    found = {}
    for pattern in patterns:
        for path in root.glob(pattern):
            if path.name.lower().endswith("_flat.vcd"):
                continue
            try:
                if path.is_file():
                    found[path] = path.stat().st_mtime_ns
            except OSError:
                continue  # capture removed during refresh
    return sorted(found, key=lambda p: (found[p], p.name == "signals.vcd", str(p)), reverse=True)


def title_for(src):
    if src.name == "signals.vcd" and src.parent.name.startswith("capture_"):
        stamp = datetime.fromtimestamp(src.stat().st_mtime)
        return "Insight X  " + stamp.strftime("%m-%d %H:%M:%S")
    return src.name


_UNIT_FS = {"s": 1e15, "ms": 1e12, "us": 1e9, "ns": 1e6, "ps": 1e3, "fs": 1.0}
_TICK_COMMENT = re.compile(
    rb"\$comment\b[^\n]*?hqbuddy\s+raw_tick_fs\s*=\s*([0-9]+(?:\.[0-9]+)?)[^\n]*?\$end"
)


def _period_from_fs(tick_fs):
    if tick_fs >= _UNIT_FS["s"]:
        return tick_fs / _UNIT_FS["s"], "s"
    for name in ("ms", "us", "ns", "ps"):
        if tick_fs >= _UNIT_FS[name]:
            return tick_fs / _UNIT_FS[name], name
    return tick_fs, "fs"


def _meta_tick_fs(src, header):
    summary = src.with_name("summary.json")
    if summary.exists():
        try:
            info = json.loads(summary.read_text(encoding="utf-8-sig"))
            value = info.get("raw_tick_fs") if isinstance(info, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return float(value)
        except (OSError, ValueError, AttributeError):
            pass
    comment = _TICK_COMMENT.search(header)
    if comment:
        try:
            value = float(comment[1])
            if value > 0:
                return value
        except ValueError:
            pass
    return None


def prepare(src, target):
    # HQWave indexes samples by integer tick and rejects e.g. 40 ns or fs.
    data = src.read_bytes()
    header, sep, body = data.partition(b"$enddefinitions")
    if not sep or b"$var" not in header or not re.search(rb"(?m)^#\d+", body):
        raise ValueError("VCD is missing signal declarations or timestamps")
    scale = re.search(rb"\$timescale\b(.*?\$end)", header, re.S)
    period, unit = 1.0, "tick"
    header_tick_fs = None
    clean_standard = False
    if scale:
        body_txt = re.sub(rb"\$end$", b"", scale[1].strip()).decode("ascii", "ignore")
        m_num = re.fullmatch(r"\s*([0-9.\s]+?)\s*([A-Za-z]+)\s*", body_txt)
        if m_num and m_num.group(2).lower() in _UNIT_FS:
            period = float(m_num.group(1).replace(" ", ""))
            unit = m_num.group(2).lower()
            if period > 0:
                header_tick_fs = period * _UNIT_FS[unit]
            clean_standard = unit != "fs" and bool(
                re.fullmatch(r"(1|10|100)\s*(s|ms|us|ns|ps)", body_txt.strip())
            )
    if period <= 0:
        raise ValueError("VCD time unit must be positive")
    stamps = [int(m.group(1)) for m in re.finditer(rb"(?m)^#([0-9]+)", body)]
    compact = unit == "fs"
    if not compact and stamps:
        if max(stamps) > 2147483647:
            compact = True
        elif len(stamps) >= 4:
            deltas = [b - a for a, b in zip(stamps, stamps[1:])]
            low, high = min(deltas), max(deltas)
            if low >= 1000 and high - low <= max(1, low // 1000):
                compact = True
    tick_fs = _meta_tick_fs(src, header)
    if compact:
        remap = {}

        def renumber(match):
            stamp = int(match.group(1))
            if stamp not in remap:
                remap[stamp] = len(remap)
            return b"#" + str(remap[stamp]).encode("ascii")

        body = re.sub(rb"(?m)^#([0-9]+)", renumber, body)
        if tick_fs is None and header_tick_fs:
            if len(stamps) >= 2 and stamps[-1] > stamps[0]:
                tick_fs = header_tick_fs * (stamps[-1] - stamps[0]) / (len(stamps) - 1)
            else:
                tick_fs = header_tick_fs
    if tick_fs is not None and tick_fs > 0:
        period, unit = _period_from_fs(tick_fs)
    if not clean_standard:
        header = (
            header[: scale.start()] + b"$timescale 1 ns $end" + header[scale.end() :]
            if scale
            else b"$timescale 1 ns $end\n" + header
        )
    trigger = re.search(rb"\$var\s+\S+\s+1\s+(\S+)\s+trigger_event\s", header)
    marker = None
    if trigger:
        edge = re.search(rb"(?m)^1" + re.escape(trigger[1]) + rb"\s", body)
        if edge:
            stamp = body.rfind(b"\n#", 0, edge.start())
            if stamp >= 0:
                marker = int(body[stamp + 2 : body.index(b"\n", stamp + 2)])
    label = "Marker"
    summary = src.with_name("summary.json")
    if src.name == "signals.vcd" and summary.exists():
        try:
            info = json.loads(summary.read_text(encoding="utf-8-sig"))
            if "overflow" in str(info.get("marker")):
                label = "overflow tail window · synthesized marker"
        except (OSError, ValueError, AttributeError):
            pass
    with target.open("wb") as output:
        output.writelines((header, sep, body))
    return period, unit, marker, label


def load_initial(loader, files):
    loaded = []
    failures = []
    for file in files:
        path = Path(file)
        try:
            loader(path)
        except BaseException as exc:
            failures.append((path, exc))
        else:
            loaded.append(str(path))
    if files and not loaded:
        raise failures[0][1]
    return loaded, failures


def finish_display_ticks(src, target):
    """Append the bare end tick HQWave uses for its time length."""
    data = target.read_bytes()
    header, sep, body = data.partition(b"$enddefinitions")
    if not sep:
        return
    has_meta = b"hqbuddy raw_tick_fs=" in header
    if not has_meta:
        summary = src.with_name("summary.json")
        if summary.exists():
            try:
                info = json.loads(summary.read_text(encoding="utf-8-sig"))
                value = info.get("raw_tick_fs") if isinstance(info, dict) else None
                has_meta = (
                    isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
                )
            except (OSError, ValueError, AttributeError):
                pass
    if not has_meta:
        return
    stamps = [int(m.group(1)) for m in re.finditer(rb"(?m)^#([0-9]+)", body)]
    if not stamps or stamps != list(range(len(stamps))):
        return
    matches = list(re.finditer(rb"(?m)^#[0-9]+[^\n]*(?:\n|$)", body))
    if not matches or not body[matches[-1].end() :].strip():
        return
    if not body.endswith(b"\n"):
        body += b"\n"
    target.write_bytes(header + sep + body + b"#" + str(len(stamps)).encode() + b"\n")


def preload_new_rtl_data():
    """Preload new_rtl_data against a stub package to break circular import on startup.

    In some HQWave installations new_rtl_data.pyc lives in lib/library.zip while
    insight_sample_data/__init__.pyc is loose under lib/. new_rtl_data only needs
    SampleType from insight_sample_data, but loading that package runs all_data,
    which imports OneLaFinalData back from a partially initialized new_rtl_data.
    """
    import importlib.machinery
    import importlib.util
    import types

    if "new_rtl_data" in sys.modules:
        return False
    pkg_dir = None
    for entry in sys.path:
        candidate = Path(entry) / "insight_sample_data"
        if (candidate / "sample_type.pyc").is_file():
            pkg_dir = candidate
            break
    if pkg_dir is None or "insight_sample_data" in sys.modules:
        return False

    pkg = types.ModuleType("insight_sample_data")
    pkg.__path__ = [str(pkg_dir)]
    pkg.__package__ = "insight_sample_data"
    sys.modules["insight_sample_data"] = pkg
    try:
        mod_name = "insight_sample_data.sample_type"
        loader = importlib.machinery.SourcelessFileLoader(
            mod_name, str(pkg_dir / "sample_type.pyc")
        )
        spec = importlib.util.spec_from_loader(mod_name, loader)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        loader.exec_module(mod)
        pkg.SampleType = mod.SampleType
        import new_rtl_data

        return hasattr(new_rtl_data, "OneLaFinalData")
    finally:
        sys.modules.pop("insight_sample_data", None)
        sys.modules.pop("insight_sample_data.sample_type", None)


def main(opts):
    sys.argv = ["hq_ins.exe"]
    sys.dont_write_bytecode = True
    sys.frozen = True
    sys.executable = os.path.abspath("hq_ins.exe")
    sys.stdout = sys.stderr = open(os.devnull, "w")
    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import (
        QApplication,
        QFileDialog,
        QMainWindow,
        QMenu,
        QMessageBox,
        QTabWidget,
        QToolButton,
    )

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication(sys.argv)
    preload_new_rtl_data()
    from hqwave2.hqwave_manager import HqWaveManager

    langs = [gettext.translation("insight", "locale", [name]) for name in ("en_US", "zh_CN")]
    cache = Path(os.environ["LOCALAPPDATA"]) / "hqbuddy/wave"
    cache.mkdir(parents=True, exist_ok=True)

    class Viewer(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("HQWave · hqbuddy")
            self.setAcceptDrops(True)
            self.resize(1250, 730)
            self.tabs = QTabWidget()
            self.setCentralWidget(self.tabs)
            self.tabs.setTabsClosable(True)
            self.tabs.setMovable(True)
            self.tabs.tabCloseRequested.connect(self.remove)
            self.tabs.currentChanged.connect(self.changed)
            tools = self.addToolBar("File")
            tools.setMovable(False)
            tools.addAction("Open VCD", self.pick).setShortcut("Ctrl+O")
            tools.addAction("Open Latest", self.latest).setShortcut("Ctrl+L")
            menu = QMenu(self)
            menu.aboutToShow.connect(lambda: self.refresh_menu(menu))
            button = QToolButton()
            button.setText("Recent Waveforms")
            button.setMenu(menu)
            button.setPopupMode(QToolButton.InstantPopup)
            tools.addWidget(button)
            tools.addAction("Reload", self.reload).setShortcut("F5")
            tools.addAction(
                "Close Current Tab", lambda: self.remove(self.tabs.currentIndex())
            ).setShortcut("Ctrl+W")
            tools.setStyleSheet("QToolButton { padding: 6px 12px; }")
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.status)
            self.timer.start(120)

        def changed(self, index):
            pane = self.tabs.widget(index)
            self.setWindowTitle((str(pane.src) + "    —    " if pane else "") + "HQWave · hqbuddy")
            self.status()

        def refresh_menu(self, menu):
            menu.clear()
            for src in recent(Path(opts["root"]), opts["patterns"])[:30]:
                try:
                    action = menu.addAction(
                        title_for(src).replace("&", "&&"), lambda checked=False, p=src: self.load(p)
                    )
                    action.setStatusTip(str(src))
                except OSError:
                    continue
            if menu.isEmpty():
                menu.addAction("No waveforms in the current directory").setEnabled(False)

        def latest(self):
            files = recent(Path(opts["root"]), opts["patterns"])
            if files:
                self.load(files[0], refresh=True)
            else:
                self.pick()

        def status(self):
            pane = self.tabs.currentWidget()
            if not pane:
                self.statusBar().showMessage("Drop a VCD file here, or press Ctrl+O to open")
                return
            wave, period, unit, marker, label = pane.details
            cursor = wave.cursor_time or 0
            text = "Total {:g} ticks    step {:g} {}    cursor {:g} ({:g} {})".format(
                wave.time_len, period, unit, cursor, cursor * period, unit
            )
            if marker is not None:
                text += "    {} {}    Δt {:+g} {}".format(
                    label, marker, (cursor - marker) * period, unit
                )
            self.statusBar().showMessage(text)

        def pick(self):
            files, _ = QFileDialog.getOpenFileNames(
                self, "Open Waveform", opts["root"], "VCD (*.vcd)"
            )
            for file in files:
                self.load(Path(file))

        def dragEnterEvent(self, event):
            if any(u.toLocalFile().lower().endswith(".vcd") for u in event.mimeData().urls()):
                event.acceptProposedAction()

        def dropEvent(self, event):
            for url in event.mimeData().urls():
                if url.toLocalFile().lower().endswith(".vcd"):
                    self.load(Path(url.toLocalFile()))

        def load(self, src, strict=False, refresh=False):
            for index in range(self.tabs.count()):
                if self.tabs.widget(index).src == src:
                    self.tabs.setCurrentIndex(index)
                    if refresh:
                        self.reload()
                    return
            pane = QTabWidget()
            pane.tabBar().hide()
            pane.src = src
            pane.tmp = tempfile.TemporaryDirectory(prefix="hqwave_view_")
            target = Path(pane.tmp.name) / "wave_0_ww.vcd"
            pane.layout_file = cache / (hashlib.sha256(str(src).encode()).hexdigest() + ".hws")
            pane.auto = target.with_name("wave_0_auto.hws")
            try:
                title = title_for(src)
                meta = prepare(src, target)
                finish_display_ticks(src, target)
                if pane.layout_file.is_file():
                    shutil.copyfile(str(pane.layout_file), str(pane.auto))
                pane.manager = HqWaveManager(
                    os.path.abspath("../../win_x64/bin/hqfpga.exe"), pane, False, *langs
                )
                wave = pane.manager.new_hq_wave_widget(str(target), None, 0, 0, meta[2] or 0)
                if not wave or not wave.is_loaded:
                    raise ValueError("HQWave could not parse this file")
                pane.details = (wave,) + meta
            except BaseException as exc:
                pane.tmp.cleanup()
                if strict:
                    raise
                QMessageBox.warning(self, "Cannot Open Waveform", "{}\n{}".format(src, exc))
                return
            index = self.tabs.addTab(pane, title)
            self.tabs.setTabToolTip(index, str(src))
            self.tabs.setCurrentIndex(index)

        def reload(self):
            pane = self.tabs.currentWidget()
            if pane:
                src = pane.src
                if not src.is_file():
                    QMessageBox.warning(
                        self,
                        "Cannot Reload",
                        "The file has been moved or deleted; keeping the current waveform.",
                    )
                    return
                self.remove(self.tabs.currentIndex())
                self.load(src)

        def remove(self, index):
            pane = self.tabs.widget(index)
            if pane:
                self.tabs.removeTab(index)
                pane.manager.on_closed()
                if pane.auto.exists():
                    try:
                        shutil.copyfile(str(pane.auto), str(pane.layout_file))
                    except OSError:
                        self.statusBar().showMessage("Failed to save waveform layout")
                pane.tmp.cleanup()
                pane.deleteLater()

        def closeEvent(self, event):
            while self.tabs.count():
                self.remove(0)
            event.accept()

    window = Viewer()
    if not opts["files"] and not opts["pick"]:
        opts["files"] = recent(Path(opts["root"]), opts["patterns"])[:1]
    loaded, _ = load_initial(lambda path: window.load(path, strict=True), opts["files"])
    window.show()
    if not opts["files"]:
        QTimer.singleShot(0, window.pick)

    def notify():
        ready = Path(opts["ready"])
        pending = ready.with_suffix(".tmp")
        pending.write_text(json.dumps(loaded), encoding="utf8")
        pending.replace(ready)

    QTimer.singleShot(0, notify)
    app.exec_()


if "options" in globals():
    _opts = globals()["options"]
    try:
        main(_opts)
    except BaseException:
        Path(_opts["ready"]).with_name("error").write_text(traceback.format_exc(), encoding="utf8")
        raise
