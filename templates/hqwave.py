"""Loaded from stdin by the HqInsight Python 3.6 runtime."""
from datetime import datetime
import gettext
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import traceback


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


def prepare(src, target):
    # HQWave indexes samples by integer tick and rejects e.g. 40 ns.
    data = src.read_bytes()
    header, sep, body = data.partition(b"$enddefinitions")
    if not sep or b"$var" not in header or not re.search(rb"(?m)^#\d+", body):
        raise ValueError("VCD 缺少信号声明或时间戳")
    scale = re.search(rb"\$timescale\s*([\d.]+)\s*([munpf]?s)\s*\$end", header)
    period, unit = (float(scale[1]), scale[2].decode()) if scale else (1, "tick")
    if period <= 0:
        raise ValueError("VCD 时间单位必须为正数")
    if scale and period not in (1, 10, 100):
        header = header[:scale.start()] + b"$timescale 1 ns $end" + header[scale.end():]
    trigger = re.search(rb"\$var\s+\S+\s+1\s+(\S+)\s+trigger_event\s", header)
    marker = None
    if trigger:
        edge = re.search(rb"(?m)^1" + re.escape(trigger[1]) + rb"\s", body)
        if edge:
            stamp = body.rfind(b"\n#", 0, edge.start())
            if stamp >= 0:
                marker = int(body[stamp+2:body.index(b"\n", stamp+2)])
    label = "标记"
    summary = src.with_name("summary.json")
    if src.name == "signals.vcd" and summary.exists():
        try:
            info = json.loads(summary.read_text(encoding="utf-8-sig"))
            if "overflow" in str(info.get("marker")):
                label = "溢出尾窗 · 合成标记"
        except (OSError, ValueError, AttributeError):
            pass
    with target.open("wb") as output:
        output.writelines((header, sep, body))
    return period, unit, marker, label


def main(opts):
    sys.argv = ["hq_ins.exe"]
    sys.dont_write_bytecode = True
    sys.frozen = True
    sys.executable = os.path.abspath("hq_ins.exe")
    sys.stdout = sys.stderr = open(os.devnull, "w")
    from PyQt5.QtCore import QTimer, Qt
    from PyQt5.QtWidgets import (QApplication, QFileDialog, QMainWindow, QMenu, QMessageBox,
                                 QTabWidget, QToolButton)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication(sys.argv)
    import insight_sample_data  # initialize vendor types before the circular GUI imports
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
            tools = self.addToolBar("文件")
            tools.setMovable(False)
            tools.addAction("打开 VCD", self.pick).setShortcut("Ctrl+O")
            tools.addAction("打开最新", self.latest).setShortcut("Ctrl+L")
            menu = QMenu(self)
            menu.aboutToShow.connect(lambda: self.refresh_menu(menu))
            button = QToolButton()
            button.setText("最近波形")
            button.setMenu(menu)
            button.setPopupMode(QToolButton.InstantPopup)
            tools.addWidget(button)
            tools.addAction("重新加载", self.reload).setShortcut("F5")
            tools.addAction("关闭当前页", lambda: self.remove(self.tabs.currentIndex())).setShortcut("Ctrl+W")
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
                    action = menu.addAction(title_for(src).replace("&", "&&"),
                                            lambda checked=False, p=src: self.load(p))
                    action.setStatusTip(str(src))
                except OSError:
                    continue
            if menu.isEmpty():
                menu.addAction("当前目录暂无波形").setEnabled(False)

        def latest(self):
            files = recent(Path(opts["root"]), opts["patterns"])
            if files:
                self.load(files[0], refresh=True)
            else:
                self.pick()

        def status(self):
            pane = self.tabs.currentWidget()
            if not pane:
                self.statusBar().showMessage("拖入 VCD 文件，或按 Ctrl+O 打开")
                return
            wave, period, unit, marker, label = pane.details
            cursor = wave.cursor_time or 0
            text = "共 {:g} 个时间刻度    步长 {:g} {}    光标 {:g}（{:g} {}）".format(
                wave.time_len, period, unit, cursor, cursor * period, unit)
            if marker is not None:
                text += "    {} {}    Δt {:+g} {}".format(label, marker, (cursor-marker)*period, unit)
            self.statusBar().showMessage(text)

        def pick(self):
            files, _ = QFileDialog.getOpenFileNames(self, "打开波形", opts["root"], "VCD (*.vcd)")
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
                if pane.layout_file.is_file():
                    shutil.copyfile(str(pane.layout_file), str(pane.auto))
                pane.manager = HqWaveManager(os.path.abspath("../../win_x64/bin/hqfpga.exe"), pane, False, *langs)
                wave = pane.manager.new_hq_wave_widget(str(target), None, 0, 0, meta[2] or 0)
                if not wave or not wave.is_loaded:
                    raise ValueError("HQWave 未能解析该文件")
                pane.details = (wave,) + meta
            except Exception as exc:
                pane.tmp.cleanup()
                if strict:
                    raise
                QMessageBox.warning(self, "无法打开波形", "{}\n{}".format(src, exc))
                return
            index = self.tabs.addTab(pane, title)
            self.tabs.setTabToolTip(index, str(src))
            self.tabs.setCurrentIndex(index)

        def reload(self):
            pane = self.tabs.currentWidget()
            if pane:
                src = pane.src
                if not src.is_file():
                    QMessageBox.warning(self, "无法重新加载", "文件已移走或删除，保留当前波形。")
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
                        self.statusBar().showMessage("无法保存波形布局")
                pane.tmp.cleanup()
                pane.deleteLater()

        def closeEvent(self, event):
            while self.tabs.count():
                self.remove(0)
            event.accept()

    window = Viewer()
    if not opts["files"] and not opts["pick"]:
        opts["files"] = recent(Path(opts["root"]), opts["patterns"])[:1]
    for file in opts["files"]:
        window.load(Path(file), strict=True)
    window.show()
    if not opts["files"]:
        QTimer.singleShot(0, window.pick)
    def notify():
        ready = Path(opts["ready"])
        pending = ready.with_suffix(".tmp")
        pending.write_text(json.dumps([str(f) for f in opts["files"]]), encoding="utf8")
        pending.replace(ready)

    QTimer.singleShot(0, notify)
    app.exec_()


if "options" in globals():
    try:
        main(options)
    except BaseException:
        Path(options["ready"]).with_name("error").write_text(traceback.format_exc(), encoding="utf8")
        raise
