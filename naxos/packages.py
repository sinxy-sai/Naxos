"""Local, path-based package dependencies. No downloads or install scripts."""

import json
from pathlib import Path
import re

MANIFEST = "naxos.json"


def dependencies(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except (ValueError, OSError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if (not isinstance(data, dict) or set(data) != {"dependencies"}
            or not isinstance(data["dependencies"], dict)):
        raise ValueError(f"{path}: expected an object containing 'dependencies'")
    for name, folder in data["dependencies"].items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) or not isinstance(folder, str) or not folder:
            raise ValueError(f"{path}: invalid dependency {name!r}")
    return data["dependencies"]


def manage(action: str, name=None, folder=None):
    path = Path(MANIFEST)
    if action == "init":
        with path.open("x", encoding="utf-8") as f:
            f.write('{"dependencies": {}}\n')
        return
    deps = dependencies(path)
    if action == "list":
        for key in sorted(deps):
            print(f"{key} = {deps[key]}")
        return
    if action == "add":
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) or not Path(folder).is_dir():
            raise ValueError("expected a package identifier and an existing local directory")
        deps[name] = folder
    elif action == "remove":
        if name not in deps:
            raise ValueError(f"unknown dependency '{name}'")
        del deps[name]
    path.write_text(json.dumps({"dependencies": deps}, indent=2, sort_keys=True) + "\n", "utf-8")


def resolve(parent: Path, spec: str) -> Path:
    if not spec.endswith(".nax") or "\0" in spec or Path(spec).anchor:
        raise ValueError("expected a relative .nax path")
    if not spec.startswith("@"):
        return (parent / spec).resolve()
    name, _, member = spec[1:].partition("/")
    for ancestor in (parent, *parent.parents):
        manifest = ancestor / MANIFEST
        if manifest.is_file():
            deps = dependencies(manifest)
            if name not in deps:
                raise ValueError(f"unknown dependency '{name}'")
            base = (ancestor / deps[name]).resolve()
            path = (base / member).resolve()
            if not member or not path.is_relative_to(base):
                raise ValueError(f"invalid package path '{spec}'")
            return path
    raise ValueError(f"no {MANIFEST} for '{spec}'")
