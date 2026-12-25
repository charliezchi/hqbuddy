import json
from contextlib import nullcontext
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

from hqbuddy import downloader as dl
from hqbuddy import jtag


@pytest.mark.parametrize(
    "part,model",
    [
        ("SA5T-200-D0-7H676CI", "SA200K"),
        ("SA5T-100-D0A2-7FA676CI", "SA100K_A2"),
        ("sa5t-100-d0a2", "SA100K_A2"),
        ("SA5T-100-D0-7F676CI", "SA100K"),
        ("SA5Z-30-D1-8U213C", "SA30K"),
        ("SL2-7V-6F256", "SL7K"),
        ("SL2-12X", "SL12X"),
        ("sa100k", "SA100K"),
    ],
)
def test_device_model(part, model):
    assert dl._matches_model(part, model)
    assert not dl._matches_model(part, "SA20K")


def test_sa100k_revision_mismatch():
    assert not dl._matches_model("SA5T-100-D0A2-7FA676CI", "SA100K")
    assert not dl._matches_model("SA5T-100-D0-7F676CI", "SA100K_A2")


def test_gui(tmp_path, monkeypatch):
    if dl.tk is None:
        pytest.skip("Tk unavailable")
    monkeypatch.chdir(tmp_path)
    header = b"XIST ASCII Bitstream\r\nDesign name: counter\r\nDevice: SA5T-200-D0-7H676CI\r\n"
    folder = tmp_path / "demo [1]"
    folder.mkdir()
    (folder / "a.BIT").write_bytes(header)
    (folder / "b.bin").write_bytes(b"\xff\x00" + header)
    (folder / "c.bin").write_bytes(b"\xff\x00" + header.replace(b"200", b"100"))
    (folder / "junk.bit").write_bytes(b"junk")
    (folder / "junk.bin").write_bytes(header)
    (tmp_path / dl.NOTES_FILE).write_text('{"demo [1]/a.BIT":"test"}')
    run = Mock(return_value=CompletedProcess([], 0, "...detect Device Model : SA200K", ""))
    launch = Mock()
    clear = Mock()
    monkeypatch.setattr(jtag, "jtag_lock", lambda *_: nullcontext())
    monkeypatch.setattr(jtag, "combined_program_record", clear)
    monkeypatch.setattr(dl.subprocess, "run", run)
    monkeypatch.setattr(dl.subprocess, "Popen", launch)
    try:
        app = dl.DownloaderGUI("mock")
    except dl.tk.TclError as exc:
        if "display" in str(exc):
            pytest.skip("No display")
        raise
    app.withdraw()
    try:
        run.assert_not_called()
        assert len(app.files["BIN"]) == 2
        assert len(app.files["BIT"]) == 1
        app._cable_worker(None, None)
        app._poll_done()
        clear.assert_not_called()
        assert app.model == "SA200K"
        assert not app.tree.exists("demo [1]/c.bin")
        app.mode.set("BIT")
        app.search.set("COUNTER")
        rel = "demo [1]/a.BIT"
        app.tree.selection_set(rel)
        app._mark("PASS")
        app.rescan()
        assert app.tree.set(rel, "result") == "PASS"
        assert app.tree.set(rel, "note") == "test"
        app._mark("FAIL")
        assert json.loads((tmp_path / dl.MARKS_FILE).read_text())[rel] == "FAIL"
        app.reset_status()
        assert app.tree.set(rel, "result") == "FAIL"
        app.test_filter.set("PASS")
        assert not app.tree.get_children()
        app.test_filter.set("FAIL")
        app.tree.selection_set(rel)
        app._mark("")
        assert not app.tree.get_children()
        app.test_filter.set("All tests")
        assert not app.marks
        run.return_value.stdout = "Device Model : SA100K"
        app._cable_worker(rel, app.model)
        app._poll_done()
        assert app.tree.set(rel, "status") == "Failed"
        launch.assert_not_called()
        clear.assert_not_called()
        run.return_value.stdout = "no cable"
        app._cable_worker(None, None)
        app._poll_done()
        assert app.model is None
        part = b"SA5T-100-D0A2-7FA676CI"
        (folder / "fifo.bin").write_bytes(
            b"\xff\x00" + header.replace(b"SA5T-200-D0-7H676CI", part)
        )
        app.mode.set("BIN")
        app.search.set("")
        app.rescan()
        run.return_value.stdout = "Device Model : SA100K_A2"
        app._cable_worker(None, None)
        app._poll_done()
        fifo = "demo [1]/fifo.bin"
        assert app.tree.get_children("dir:demo [1]") == (fifo,)
        launch.return_value.stdout = ["Task completed."]
        launch.return_value.returncode = 0
        app._cable_worker(fifo, app.model)
        app._poll_done()
        assert launch.call_args.args[0][-3:] == ["--model", "SA100K_A2", "--Burst"]
        assert app.tree.set(fifo, "status") == "Succeeded"
        app.search.set("missing")
        assert not app.tree.get_children()
        _check_folder_rows(app)
    finally:
        app.destroy()


@pytest.mark.parametrize("frozen", [True, False])
def test_detached_environment(tmp_path, monkeypatch, frozen):
    spawn = Mock()
    monkeypatch.setattr(dl.subprocess, "Popen", spawn)
    monkeypatch.setattr(dl.sys, "frozen", frozen, raising=False)
    monkeypatch.delenv("PYINSTALLER_RESET_ENVIRONMENT", raising=False)
    dl.spawn_gui_detached(cwd=tmp_path)
    args, kwargs = spawn.call_args
    assert args[0][-1] == "-dl_gui"
    assert kwargs["cwd"] == tmp_path
    if dl.os.name == "nt":
        flags = kwargs["creationflags"]
        assert flags & dl.subprocess.CREATE_NO_WINDOW
        assert not flags & dl.subprocess.DETACHED_PROCESS
        for stream in ("stdin", "stdout", "stderr"):
            assert kwargs[stream] == dl.subprocess.DEVNULL
    if frozen:
        assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
        assert kwargs["env"]["PATH"] == dl.os.environ["PATH"]
    else:
        assert kwargs["env"] is None
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in dl.os.environ


def _check_folder_rows(app):
    app.deiconify()
    app.geometry("1024x540")
    tree = app.tree
    path = "long directory/" * 22
    for i in range(50):
        key = f"dir:{i}/{path}"
        tree.insert("", "end", iid=key, text=key[4:], open=True)
        tree.insert(key, "end", text="demo.bin")
    app.update()
    tree.yview_moveto(0)
    app.update()
    label = app._folder_labels[0]
    assert label.winfo_width() > tree.column("#0", "width")
    assert label.winfo_width() >= tree.winfo_width() - 30
    label.event_generate("<Button-1>", x=40, y=10)
    app.update()
    assert app._full_path.winfo_ismapped()
    assert app._full_path["text"] == "0/" + path
    label.event_generate("<Button-1>", x=40, y=10)
    app.update()
    assert not tree.item("dir:0/" + path, "open")
    tree.yview_moveto(0.5)
    app.update()
    assert label["text"] != "0/" + path
    assert label["text"] == tree.identify_row(label.winfo_y() + 5)[4:]
    app.search.set("missing")
    app.update()
    assert not app._full_path.winfo_ismapped()
    assert not label.winfo_ismapped()
