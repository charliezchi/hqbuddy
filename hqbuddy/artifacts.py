"""Resolve one report directory and describe evidence of stale inputs."""

from pathlib import Path

from .hqprj_parser import _resolve, parse_hqprj


def project_context(target):
    path = Path(target).resolve()
    if path.is_dir():
        projects = sorted(path.glob("*.hqprj"))
        if len(projects) > 1:
            raise ValueError("Directory contains multiple projects; specify a .hqprj explicitly")
        project = projects[0] if projects else None
    elif path.is_file() and path.suffix.lower() == ".hqprj":
        project, path = path, path.parent
    else:
        raise ValueError(f"Project or directory not found: {target}")
    return path, parse_hqprj(str(project)) if project else None


def locations(root, project):
    run = Path(project["out_dir_abs"]) if project else root / "hq_run"
    return list(
        dict.fromkeys(
            [root / "hq_tcl", run, root / "hq_run", root, root / "hqins_run/hq_import/hqins_impl"]
        )
    )


def dependency_paths(listing, work_dir):
    raw = listing.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
    for line in text.splitlines():
        item = line.strip()
        # Only the include list alternates paths and epoch seconds.
        if item and not (listing.name == ".dep_inc_V3.flist" and item.isdecimal()):
            yield Path(_resolve(item, str(work_dir)))


def provenance(root, project, paths):
    inputs = set()
    if project:
        inputs.add(Path(project["path"]))
        for key in ("sources", "tc", "pc"):
            inputs.update(map(Path, project[key]))
        for name in (".dep_inc_V3.flist", ".rtl_all_V3.flist"):
            listing = root / name
            if listing.is_file():
                inputs.update(dependency_paths(listing, project["work_dir"]))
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
        equal = sorted(p for p, t in stamps.items() if t == stamp)
        reports[key] = dict(mtime_ns=stamp, changed_files=newer, equal_mtime_inputs=equal)
    status = (
        "stale"
        if changed
        else "unknown"
        if missing
        or not stamps
        or not reports
        or any(r["equal_mtime_inputs"] for r in reports.values())
        else "no_newer_inputs"
    )
    # Timestamps alone cannot prove that all artifacts share a build.
    return dict(
        source=str(root),
        freshness=status,
        valid_for_current_design=False if changed else None,
        changed_files=sorted(changed),
        missing_inputs=missing,
        artifacts=reports,
    )
