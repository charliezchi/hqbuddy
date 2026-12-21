"""Interactive build selection with keyboard navigation and search."""

from . import config, scanner
from .term import interactive_pick

# pseudo-item at index 0: "let hqbuddy auto-select the newest version"
_LATEST = object()


def _select_latest() -> None:
    def mutate(cfg):
        changed = cfg.get("selected_build") is not None or cfg.get("selected_path") is not None
        cfg["selected_build"] = None
        cfg["selected_path"] = None
        return cfg, changed

    config.mutate_config(mutate)


def _select_path(path: str, build: str) -> None:
    def mutate(cfg):
        changed = cfg.get("selected_path") != path or cfg.get("selected_build") is not None
        cfg["selected_path"] = path
        cfg["selected_build"] = None
        return cfg, changed

    config.mutate_config(mutate)


def run_build_selector() -> "str | None":
    """Run interactive build selection with search.

    Returns:
        Selected build string, None for latest (or when cancelled).
    """
    try:
        cfg = config.load_config()
    except config.ConfigError as exc:
        print(f"Error: {exc}")
        print("Next: hqbuddy -cfg edit")
        return None
    # Keep full version dicts (without binary fields) for picker rendering.
    full_versions = [v for v in scanner.discover(cfg)["candidates"] if v.get("has_hqfpga")]
    if not full_versions:
        print("No HqFpga installations found.")
        print("Next: hqbuddy -cfg scan  (or hqbuddy -cfg add <dir>)")
        return None

    current_path = cfg.get("selected_path")
    current_build = cfg.get("selected_build") if not current_path else None

    def _match(v, needle):
        return needle in v["build"].upper() or needle in v["semver"].upper()

    def row(v):
        if v is _LATEST:
            marker = ">" if not current_path and not current_build else " "
            return f"{marker} [latest]  Auto-select (configured roots first)"
        selected = (current_path and v["path"] == current_path) or (
            current_build and v["build"] == current_build
        )
        marker = ">" if selected else " "
        return f"{marker} v{v['semver']}  (build {v['build']})  {v['path']}"

    def match(item, needle):
        # the [latest] row stays visible only while some real version matches
        if item is _LATEST:
            return any(_match(v, needle) for v in full_versions)
        return _match(item, needle)

    start = 0 if not current_path and not current_build else 1
    idx = interactive_pick([_LATEST] + full_versions, row, match, start_idx=start)
    if idx is None:
        return None
    if idx == 0:
        _select_latest()
        print("Selected: automatic (configured roots first)")
        return None
    ver = full_versions[idx - 1]
    _select_path(ver["path"], ver["build"])
    print(f"Selected: v{ver['semver']} (build {ver['build']}) -> {ver['path']}")
    return ver["build"]
