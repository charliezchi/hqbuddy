"""Project-local ownership, history and atomic publication of XPN artifacts."""

import gzip
import json
import re
import zlib
from pathlib import Path

from .native import digest, require, write
from .physical import Index, sha


def root_for(path):
    path = Path(path)
    if not path.is_absolute():
        path = path.resolve()
    # Inputs inside hq_opt/ (best/, .work/runs/) belong to the project:
    # keep their workspace at the project-level hq_xpn/ — never nest
    # hq_xpn/ next to best/ or inside every candidate directory.
    for i in range(len(path.parts) - 1, -1, -1):
        if path.parts[i].lower() == "hq_opt":
            project_root = Path(*path.parts[:i]) if i else Path(".")
            return project_root / "hq_xpn"
    return path.parent if path.parent.name.lower() == "hq_xpn" else path.parent / "hq_xpn"


def read_json(path, default=None):
    if not path.exists() and default is not None:
        return default

    def unique(pairs):
        obj = dict(pairs)
        require(len(pairs) == len(obj), f"JSON contains duplicate field {path}.")
        return obj

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def revision(text):
    require(
        isinstance(text, str) and re.fullmatch("[a-f0-9]{64}", text), "History index is corrupted."
    )
    return text


def commit(changes):
    """Restore published files if a later rename fails (e.g. a GUI file lock)."""
    old = {}
    try:
        for path, data in changes.items():
            require(not path.is_symlink(), f"Refusing to write through a link: {path}")
            previous = path.read_bytes() if path.exists() else None
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                write(path, data)
            old[path] = previous
    except BaseException:
        for path, data in reversed(old.items()):
            if data is None:
                path.unlink(missing_ok=True)
            else:
                write(path, data)
        raise


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2).encode()


class Workspace:
    def __init__(self, base):
        self.base = base
        self.root = root_for(base)
        self.work = self.root / ".work"
        self.eco = self.root / (base.stem + "_eco.xpn")
        require(
            self.work.resolve() == self.work, "Working directory must not use links or redirection."
        )
        self.work.mkdir(parents=True, exist_ok=True)
        self.meta = self.work / "manifest.json"
        self.records = read_json(self.meta, {})
        self.record = self.records.setdefault(str(base), {})
        for other, record in self.records.items():
            if record.get("history") and Path(other) != base:
                require(
                    not (Path(other).stem.casefold() == base.stem.casefold()),
                    "ECO outputs from different baselines have the same name; use a separate working directory.",
                )
        self.stack = self.record.setdefault("history", [])

    def index(self, path):
        data = path.read_bytes()
        # Cache one parsed index for the active design. Never trust it for edits.
        cache = self.work / "index.gz"
        key = sha(data)
        try:
            if cache.is_file():
                header, raw = gzip.decompress(cache.read_bytes()).split(b"\n", 1)
                if header == f"3 {key} {sha(raw)}".encode():
                    return Index(data, json.loads(raw))
        except (ValueError, KeyError, TypeError, AttributeError, OSError, EOFError, zlib.error):
            pass
        idx = Index(data)
        raw = json.dumps(idx.info, separators=(",", ":")).encode()
        write(cache, gzip.compress(f"3 {key} {sha(raw)}\n".encode() + raw, 1))
        return idx

    def active(self):
        require(self.base.is_file(), f"Baseline missing: {self.base}")
        if self.stack:
            require(
                digest(self.base) == self.record["base_sha256"],
                "Baseline changed; refusing to continue ECO.",
            )
            require(
                self.eco.is_file() and digest(self.eco) == self.stack[-1]["after"],
                "ECO file is missing or was modified externally.",
            )
            return self.eco
        return self.base

    def invalidate(self, source, changes):
        for name, receipt in list(self.record.get("bins", {}).items()):
            if receipt["source"] == str(source):
                path = Path(name)
                if path == self.root / (source.stem + ".bin") and path.is_file():
                    require(
                        digest(path) == receipt["sha256"],
                        f"BIN was modified externally; refusing to replace {path}",
                    )
                    changes[path] = None
                del self.record["bins"][name]

    def publish(self, changes):
        changes[self.meta] = encode(self.records)
        commit(changes)

    def export(self, idx, origin, overwrite):
        same = self.base.exists() and digest(self.base) == idx.key
        require(
            same or not self.stack, "ECO edits exist; roll back first or choose another -o export."
        )
        changes = {}
        if not same:
            if self.base.exists():
                require(
                    overwrite or self.record.get("export_sha256") == digest(self.base),
                    f"Target is unmanaged or has been modified; choose another -o or pass --overwrite explicitly: {self.base}",
                )
            self.invalidate(self.base, changes)
            changes[self.base] = idx.data
        self.record.update(origin=origin, export_sha256=idx.key)
        self.publish(changes)

    def save_bin(self, source, dest, data, receipt, overwrite, origin=None):
        bins = self.record.setdefault("bins", {})
        prior = bins.get(str(dest), {})
        require(self.work not in dest.parents, "Do not overwrite internal working files.")
        if dest.exists():
            require(
                overwrite
                or (prior.get("source") == str(source) and prior.get("sha256") == digest(dest)),
                f"BIN already exists with different origin or modified content; choose another -o or pass --overwrite explicitly: {dest}",
            )
        require(
            digest(source) == receipt["source_sha256"],
            "XPN changed during generation; not published.",
        )
        entry = dict(receipt, source=str(source))
        if origin:
            entry["origin"] = origin
        bins[str(dest)] = entry
        self.publish({dest: data})

    def apply(self, before, after, patch):
        require(digest(self.active()) == before.key, "Input changed during the operation.")
        require(before.key != after.key, "The edit changed nothing.")
        require(
            not self.eco.exists() or self.stack, f"Target already contains another file: {self.eco}"
        )
        changes = {}
        if self.stack:
            changes[self.work / "history" / (before.key + ".gz")] = gzip.compress(before.data, 1)
        else:
            self.record["base_sha256"] = before.key
        self.stack.append(dict(before=before.key, after=after.key, patch=patch))
        if len(self.stack) > 10:
            self.stack.pop(0)
        self.invalidate(self.eco, changes)
        changes[self.eco] = after.data
        self.publish(changes)
        self.prune()

    def rollback(self, all_steps):
        require(self.stack, "No edits to roll back.")
        self.active()
        key = self.stack[-1]["before"]
        if all_steps or key == self.record["base_sha256"]:
            self.stack.clear()
            data = None
        else:
            data = gzip.decompress((self.work / "history" / (revision(key) + ".gz")).read_bytes())
            require(sha(data) == key, "History file verification failed.")
            self.stack.pop()
            if not self.stack:
                self.stack.append(
                    dict(before=self.record["base_sha256"], after=key, patch="checkpoint")
                )
        changes = {self.eco: data}
        self.invalidate(self.eco, changes)
        self.publish(changes)
        self.prune()
        return dict(xpn=str(self.active()), remaining=len(self.stack))

    def prune(self):
        keep = {h["before"] for r in self.records.values() for h in r.get("history", [])}
        for path in (self.work / "history").glob("*.gz"):
            if re.fullmatch("[a-f0-9]{64}", path.stem) and path.stem not in keep:
                try:
                    path.unlink()
                except OSError:
                    pass
