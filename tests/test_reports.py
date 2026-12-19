import json
import os

import pytest

from hqbuddy import fsm, report
from hqbuddy.resources import parse_resources
from hqbuddy.rtl import options, setup


def slack(kind, value, number=1):
    return (f"*******\n* 路径 {number}\n*******\n时间余量 : {value} ps\n"
            f"起始 : A [时钟: c]\n终点 : B [时钟: c]\n类型 : {kind}\n")


def test_gbk_partial_and_full(tmp_path):
    f = tmp_path / 'top_slack.rpt'
    text = slack('建立(setup)', -2)
    f.write_text(text, encoding='gbk')
    d = report.report_digest(str(tmp_path), 'top')
    assert d['status'] == {'setup': 'FAIL', 'hold': 'UNKNOWN'}
    assert d['wns']['hold_met'] is None
    f.write_text(text + slack('保持(hold)', 8, 2) + text, encoding='gbk')
    d = report.report_digest(str(tmp_path), 'top')
    assert d['status']['hold'] == 'PASS' and d['wns']['paths'] == 2
    assert d['wns']['setup_ps'] == -2


def test_one_root_and_stale_input(tmp_path, capsys):
    project = tmp_path/'a.hqprj'
    project.write_text('TOP_MODULE=demo\nFILE_SRC=$WORK_DIR$demo.v\n')
    src = tmp_path/'demo.v'
    src.touch()
    old, new = tmp_path/'hq_tcl', tmp_path/'hq_run'
    old.mkdir()
    new.mkdir()
    freq = old/'fmax.rpt'
    freq.write_text('# FMAX Summary\n########\nSlowest clock : c\nMaximum frequency : 40 MHz\n')
    os.utime(freq, (1, 1))
    f = new/'demo_slack.rpt'
    f.write_text(slack('建立(setup)', 30))
    os.utime(f, (2, 2))
    report.run_report([str(project), '--json', '-paths', '1'])
    d = json.loads(capsys.readouterr().out)
    assert d['source'] == str(new) and d['files']['fmax'] is None
    assert d['freshness'] == 'stale' and str(src) in d['changed_files']
    assert d['paths'][0]['type'] == 'Setup'
    assert d['other_sources'] == [str(old)]


def test_per_clock_fmax_slowest_first(tmp_path):
    (tmp_path/'fmax.rpt').write_text("""# Clock  : a
# Minimum period : 4000 ps
# FMAX Summary
#############
Slowest clock : b
Minimum period : 10000 ps
Maximum frequency : 100 MHz
#############
a : 250.0 Mhz
b : 100.0 Mhz
""")
    rows = report._parse_fmax(str(tmp_path))
    assert [r['clock'] for r in rows] == ['b', 'a']
    assert rows[1]['period'] == '4000ps' and rows[1]['fmax'] == '250.0 MHz'


def test_fsm_order_and_different_widths(tmp_path, capsys):
    data = """.fromstates u/state[1] u/state[0]
.tostates u/state_0 u/state_1 u/state_2
.begin
01 100
11 010
.end
"""
    (tmp_path/'org_vs_imp.fsmap').write_text(data)
    fsm.run(['decode','u','100','--project',str(tmp_path),'--json'])
    d = json.loads(capsys.readouterr().out)
    assert d['rtl'] == ['01'] and d['hardware_bits'][0] == 'u/state_0'
    assert d['freshness'] == 'unknown'
    with pytest.raises(ValueError):
        fsm.parse_fsm(data.replace('010','10'))
    with pytest.raises(ValueError):
        fsm.parse_fsm(data.replace('.end',''))


def test_hier_tables():
    simple = """| Name | LUT | Register |
| top | 12 | 9 |
|   gen.u(mod[1]) | 9 | 8 |
|     v(child) | 3 | 0 |
|   b(mod[2]) | 1 | 1 |
"""
    rows = parse_resources(simple)
    assert [r['path'] for r in rows] == ['top','top.gen.u','top.gen.u.v','top.b']
    detail = """| Hier Id | Name | LUT |
|  | device | 200 |
|  |        |     |
|  | top    | 12(3) |
| 0 |   u(mod) | 9(9) |
"""
    rows = parse_resources(detail)
    assert rows[0]['self_resources'] == {'LUT': 3}
    assert rows[0]['resources'] == {'LUT': 12}
    with pytest.raises(ValueError):
        parse_resources('')


def test_synthesis_input(tmp_path):
    p = tmp_path/'demo.hqprj'
    p.write_text("FAMILY=SEAL\nDIE=SA5Z-30-D2\nPACKAGES=U256\nSPEEDS=8\nCONDITION=CI\n"
                 "TOP_MODULE=top\nFILE_SRC=top.v\nRTL_3=false\nRTL_13=true\n")
    (tmp_path/'top.v').touch()
    _, tcl = setup(options(['resources', str(p)]), synthesis=True)
    assert 'SA5Z-30-D2-8U256CI' in tcl
    assert 'rtl.set -fsm_opt off' in tcl
    assert tcl.endswith('design.tdomap -no_ioins')


def test_empty_report_unknown(tmp_path):
    data = report.report_digest(str(tmp_path), None)
    assert data["status"] == {"setup": "UNKNOWN", "hold": "UNKNOWN"}
    assert data["freshness"] == "unknown" and data["wns"] is None


def test_fsm_ambiguous_instance(tmp_path):
    block = ".fromstates u/{0}[0]\n.tostates u/{0}_0\n.begin\n0 1\n.end\n"
    (tmp_path/"org_vs_imp.fsmap").write_text(block.format("a")+block.format("b"))
    with pytest.raises(SystemExit):
        fsm.run(["decode", "u", "1", "--project", str(tmp_path)])


def test_path_details_units_and_chinese_endpoints():
    text = slack('保持(hold)', 3).replace('起始', '起点').replace('时钟:', '激发时钟:')
    text += """数据路径延迟 = 1.2 ns
总的单元延迟 = 200
总的连线延迟 = 840
逻辑级数 = 3
时钟偏差 = -10
"""
    r = report._slack_records(text, detail=True)[0]
    assert r['from'] == 'A' and r['launch_clock'] == 'c'
    assert r['wire_pct'] == 70 and r['data_ps'] == 1200
    assert r['logic_levels'] == 3 and r['clock_skew_ps'] == -10


def test_placement_fallback_and_empty_flags(tmp_path):
    from hqbuddy.ioreg import io_report
    rpt = tmp_path/'res_place.rpt'
    rpt.write_text("""| Port Name | Direction | Pin Location | IO Standard | Bank | VCCIO | DRIVE | SLEWRATE | PULLMODE | In | Out | Tri |
| spi | INPUT | B7 | LVCMOS33 | 1 | 3.3 | | | NONE | registered | | |
""")
    os.utime(rpt, (1, 1))
    xml = tmp_path/'_place.xml'
    xml.write_text('<rpt></broken>')
    data = io_report(tmp_path, None)
    assert data['skipped'] == [str(xml)]
    assert data['ports'][0]['ioreg'] == {'in': 'registered', 'out': None, 'tri': None}
    xml.write_text('<rpt><sec><tbl><cols>'+''.join('<c>'+k+'</c>' for k in
                   '端口名 方向 位置 标准 Bank VCCIO In Out Tri'.split())+
                   '</cols><r><v>tx</v><v>OUTPUT</v><v>A1</v><v>LVDS</v><v>3</v>'
                   '<v>2.5</v><v/><v>registered</v><v/></r></tbl></sec></rpt>', encoding='gbk')
    row = io_report(tmp_path, None)['ports'][0]
    assert row['port'] == 'tx' and row['ioreg']['out'] == 'registered'


def test_view_resources_opt_in(tmp_path):
    from hqbuddy.rtl import query
    p = tmp_path/'test.hqprj'
    p.write_text('TOP_MODULE=design\n')
    report_file = tmp_path/'hier.rpt'
    report_file.write_text('| Name | LUT |\n| design | 12 |\n')
    data = dict(top='design', modules={'design':dict(children={}, params={})}, warnings=[])
    a = options(['view', '--from-report', str(report_file), '-o', str(tmp_path/'view.html'), str(p)])
    query(data, a)
    assert data['resource_report']['rows'][0]['resources'] == {'LUT': 12}
    report_file.write_text('| Name | LUT |\n| different | 12 |\n')
    with pytest.raises(ValueError):
        query(data, a)
    assert not options(['view']).resources
