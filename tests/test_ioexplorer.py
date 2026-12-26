"""IO Explorer regressions without a vendor installation."""

import json

import pytest

from hqbuddy import ioexplorer, iohtml, ioproject, ioquery


@pytest.fixture
def data():
    rows = ["bank\t1\t1.2 1.8", "pin\tC1\t", "pin\tB1\t1"]
    for direction in ioquery.DIRECTIONS:
        vref = "OFF" if direction == "OUTPUT" else "I50 I505 VREF1_LOAD"
        rows.extend(
            [
                f"attr\t{direction}\tHSUL12\tVREF\t{vref}",
                f"attr\t{direction}\tHSUL12D\tVREF\t{vref}",
                f"types\t{direction}\tC1\t1.2\tHSUL12 HSUL12D",
                f"types\t{direction}\tB1\t1.2\tHSUL12",
                f"types\t{direction}\tC1\t1.8\t",
                f"types\t{direction}\tB1\t1.8\t",
            ]
        )
    result = ioquery._parse(rows, "IO = C1, site = PIO, tile = PT9C, bank = 1, desc = IO")
    result.update(device="TEST", family="SHARK", build="build")
    return result


def query(data, *args):
    return ioexplorer._query(data, ioexplorer._options(["-device", "TEST", *args]))


def test_directions_and_reverse(data):
    report = query(data, "hsul12", "vref")["directions"]
    assert report["OUTPUT"]["values"]["HSUL12"] == ["OFF"]
    assert report["INOUT"]["values"]["HSUL12"] == ["I50", "I505", "VREF1_LOAD"]
    assert query(data, "-attrs")["attributes"] == ["IO_TYPE", "VREF"]
    assert query(data, "-attr", "VREF")["directions"]["INPUT"]["values"]["HSUL12D"][0] == "I50"


def test_pin_voltage_and_reverse(data):
    assert query(data, "-pin", "c1")["bank"] == "1"
    assert query(data, "-pin", "B1", "-vccio", "1.2V")["directions"]["INPUT"]["standards"] == [
        "HSUL12"
    ]
    assert query(data, "HSUL12D", "-pins")["directions"]["INOUT"] == dict(pins=["C1"], unknown=[])
    assert (
        query(data, "HSUL12", "-pin", "C1", "-vccio", "1.8")["directions"]["INOUT"]["status"]
        == "not_enumerated"
    )


def test_missing_voltage_data_is_unknown(data):
    data["locations"] = {}
    assert query(data, "-pin", "C1")["directions"]["OUTPUT"]["status"] == "unknown"
    assert query(data, "HSUL12", "-pins")["directions"]["INPUT"]["unknown"] == ["C1", "B1"]


@pytest.mark.parametrize(
    "args", [["BAD"], ["-pin", "Z99"], ["HSUL12", "UNKNOWN"], ["-vccio", "4.1"]]
)
def test_unknown_selection(data, args):
    with pytest.raises(ValueError):
        query(data, *args)


def test_project_isolated_values(data, monkeypatch):
    calls = [
        ("phycst.vccio.set", ["1", "1.2V"]),
        ("phycst.pin.set", ["dq[0]", "C1", "-attr", "IO_TYPE=HSUL12 VREF=I999"]),
        ("phycst.pin.set", ["dq[1]", "B1", "-attr", "IO_TYPE=HSUL12 VREF=I505"]),
    ]
    monkeypatch.setattr(
        ioproject,
        "_read",
        lambda p, d: ({"dq[0]": "INOUT", "dq[1]": "INOUT", "q": "OUTPUT"}, calls),
    )
    bad, good, missing = ioproject.inspect_project({}, data)["ports"]
    assert bad["status"] == "mismatch" and "I999" not in bad["allowed"]["VREF"]
    assert good["status"] == "matched" and good["vccio"] == "1.2"
    assert missing["status"] == "unknown"
    calls.append(("ioh.set_global_attr", []))
    assert ioproject.inspect_project({}, data, "dq[1]")["ports"][0]["status"] == "unknown"


def test_json_and_html(data, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ioexplorer, "capabilities", lambda p, r: data)
    target = tmp_path / "report.html"
    args = ["HSUL12", "VREF", "-device", "TEST", "-gui", "-o", str(target), "--json"]
    ioexplorer.run_io(args)
    assert json.loads(capsys.readouterr().out)["html"] == str(target)
    original = target.read_bytes()
    with pytest.raises(SystemExit):
        ioexplorer.run_io(args)
    assert target.read_bytes() == original
    assert "</script><script>" not in iohtml.render(data, {"port": "</script><script>"}, None)


def test_cache_refresh_and_corruption(tmp_path, monkeypatch):
    exe = tmp_path / "fake.exe"
    exe.touch()
    monkeypatch.setattr(
        ioquery.launcher,
        "require_hqfpga_version",
        lambda: dict(hqfpga_path=str(exe), path=str(tmp_path)),
    )
    monkeypatch.setattr(ioquery.device, "get_family_for_device", lambda part: "SHARK")
    monkeypatch.setattr(ioquery, "cache_dir", lambda: tmp_path)
    calls = []

    def session(*args):
        calls.append(args)
        return [f"attr\t{d}\tHSUL12\tVREF\tI50" for d in ioquery.DIRECTIONS], ""

    monkeypatch.setattr(ioquery, "_session", session)
    assert ioquery.capabilities("TEST") == ioquery.capabilities("TEST")
    assert len(calls) == 1
    ioquery.capabilities("TEST", True)
    next(tmp_path.glob("*.json")).write_text("{", encoding="utf8")
    ioquery.capabilities("TEST")
    assert len(calls) == 3


def test_live_gui_dispatch_without_terminal(monkeypatch, tmp_path):
    from hqbuddy import ioserver

    monkeypatch.chdir(tmp_path)
    opened = []
    monkeypatch.setattr(ioserver, "serve", lambda opt, part, report: opened.append(part))
    ioexplorer.run_io(["-gui"])
    ioexplorer.run_io(["-gui", "-device", "test"])
    assert opened == [None, "TEST"]


def test_browser_session(data, tmp_path, monkeypatch):
    import contextlib
    import http.client
    import threading
    import time

    from hqbuddy import ioserver

    calls = []

    def fetch(part, refresh):
        calls.append((part, refresh))
        return dict(data, device=part)

    def catalog():
        return dict(parts={p: dict(family="SHARK", cached=False) for p in ("A", "B")}, build="test")

    monkeypatch.setattr(ioquery, "catalog", catalog)
    monkeypatch.setattr(ioquery, "capabilities", fetch)
    monkeypatch.setattr(ioquery, "cache_dir", lambda: tmp_path)
    opt = ioexplorer._options(["-gui"])
    with ioserver._Explorer(opt, None, lambda d: {}) as server:
        assert server.initial is None
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(path="", origin=None, method="POST"):
            with contextlib.closing(http.client.HTTPConnection(server.host, timeout=5)) as client:
                client.request(
                    method,
                    server.prefix + path,
                    headers={"Origin": origin or "http://" + server.host},
                )
                response = client.getresponse()
                return response.status, response.read()

        try:
            page = request(method="GET")[1]
            assert b'id="find"' in page
            assert b'id="refresh"' not in page
            assert b'id="exit"' not in page
            assert b'id="cancel" hidden' in page
            filters = [
                page.index(f'<input id="{name}" role="combobox"'.encode())
                for name in ("pin", "standard", "attr")
            ]
            assert filters == sorted(filters)
            assert b"<aside" not in page
            assert request("load/A", "http://example.invalid")[0] == 403
            assert request("load/INVALID")[0] == 400
            assert not calls
            assert json.loads(request("load/A")[1])["data"]["device"] == "A"
            assert request("refresh/B")[0] == 200
            assert calls == [("A", False), ("B", True)]
            assert server.catalog["parts"]["B"]["cached"]
            assert request("close")[0] == 200 and server.deadline - time.monotonic() <= 15
            assert request("ping")[0] == 200 and server.deadline - time.monotonic() > 15
            assert request("quit")[0] == 200 and server.stopping
        finally:
            server.shutdown()
            worker.join()
    with ioserver._Explorer(opt, None, lambda d: {}) as remembered:
        assert remembered.initial == "B"
    with ioserver._Explorer(opt, "A", lambda d: {"ports": []}) as explicit:
        assert explicit.initial == "A"
        assert explicit.load("B", False)["report"] == {}
        assert explicit.load("A", False)["report"] == {"ports": []}


def test_offline_snapshot_has_no_service(data):
    page = iohtml.render(data, {}, None)
    assert '<select id="bank">' in page
    assert "details.open=true;" in page
    assert "showPin(active)" in page and "showPin(b)" in page
    assert 'aria-controls' in page and "pinCard" in page
    assert "Browse this pin" not in page
    assert "['Attributes','Compare','Package']" in page
    assert "$('standard').parentElement.hidden=tab==='Compare'" in page
    assert "compareStd" not in page
    assert "fetch(" not in page and 'id="find"' not in page


def test_cancel_load_preserves_previous_device(tmp_path, monkeypatch):
    import contextlib
    import http.client
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from hqbuddy import ioserver

    started = threading.Event()

    def fetch(part, refresh):
        event = ioquery.cancel_event.get()
        started.set()
        assert event.wait(5)
        ioquery.check_cancelled()

    monkeypatch.setattr(ioquery, "catalog", lambda: dict(parts={"A": {}, "B": {}}, build="test"))
    monkeypatch.setattr(ioquery, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(ioquery, "capabilities", fetch)
    with ioserver._Explorer(ioexplorer._options(["-gui"]), "A", lambda d: {}) as server:

        def post(route):
            with contextlib.closing(http.client.HTTPConnection(server.host, timeout=8)) as client:
                client.request(
                    "POST",
                    server.prefix + route,
                    headers={"Origin": "http://" + server.host, "X-IO-Request": "job1"},
                )
                return json.loads(client.getresponse().read())

        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                job = pool.submit(post, "load/B")
                assert started.wait(5)
                assert not post("cancel/unrelated")["canceled"]
                assert post("cancel/job1")["canceled"]
                assert job.result()["canceled"]
            assert server.current == "A" and not server.history.exists()
        finally:
            server.shutdown()
            worker.join()
