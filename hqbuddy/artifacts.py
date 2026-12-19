"""Resolve one report directory and describe evidence of stale inputs."""
from pathlib import Path

from .hqprj_parser import parse_hqprj


def project_context(target):
    path = Path(target).resolve()
    if path.is_dir():
        projects = sorted(path.glob("*.hqprj"))
        if len(projects) > 1:
            raise ValueError("目录包含多个工程，请明确指定 .hqprj")
        project = projects[0] if projects else None
    elif path.is_file() and path.suffix.lower() == ".hqprj":
        project, path = path, path.parent
    else:
        raise ValueError(f"找不到工程或目录：{target}")
    return path, parse_hqprj(str(project)) if project else None


def locations(root, project):
    run = Path(project["out_dir_abs"]) if project else root / "hq_run"
    return list(dict.fromkeys([root / "hq_tcl", run, root / "hq_run", root,
                               root / "hqins_run/hq_import/hqins_impl"]))


def provenance(root, project, paths):
    inputs = set()
    if project:
        inputs.add(Path(project["path"]))
        for key in ("sources", "tc", "pc"):
            inputs.update(map(Path, project[key]))
        for name in (".dep_inc_V3.flist", ".rtl_all_V3.flist"):
            listing = root / name
            if listing.is_file():
                for line in listing.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                    if line.strip():
                        inputs.add(Path(project["work_dir"]) / line.strip())
    missing = sorted(str(p) for p in inputs if not p.is_file())
    stamps = {str(p): p.stat().st_mtime_ns for p in inputs if p.is_file()}
    reports = {}
    changed = set()
    for key, path in paths.items():
        if not path:
            continue
        stamp = Path(path).stat().st_mtime_ns
        newer = sorted(p for p, t in stamps.items() if t > stamp)
        changed.update(newer)
        reports[key] = dict(mtime_ns=stamp, changed_files=newer)
    status = ("stale" if changed else "unknown" if missing or not stamps or not reports
              else "no_newer_inputs")
    return dict(source=str(root), freshness=status, changed_files=sorted(changed),
                missing_inputs=missing, artifacts=reports)
