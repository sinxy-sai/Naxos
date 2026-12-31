"""Local and pinned Git dependencies. Compilation is always offline."""

from hashlib import sha256
from importlib.resources import files
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

MANIFEST = "naxos.json"


def dependencies(path: Path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except (ValueError, OSError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if (not isinstance(data, dict) or set(data) != {"dependencies"}
            or not isinstance(data["dependencies"], dict)):
        raise ValueError(f"{path}: expected an object containing 'dependencies'")
    for name, folder in data["dependencies"].items():
        if isinstance(folder, dict):
            from .registry import validate
            validate(folder)
        elif not isinstance(folder, str) or not folder:
            raise ValueError(f"{path}: invalid dependency {name!r}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
            raise ValueError(f"{path}: invalid dependency {name!r}")
    return data["dependencies"]


def manage(action: str, name=None, folder=None, version=None):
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
    if action in ("fetch", "update"):
        from .registry import install
        for key, spec in deps.items():
            if isinstance(spec, dict):
                deps[key] = install(key, spec["git"], spec["require"],
                                    spec if action == "fetch" else None)
    elif action == "add" and version:
        from .registry import install
        deps[name] = install(name, folder, version)
    elif action == "add":
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) or not Path(folder).is_dir():
            raise ValueError("expected a package identifier and an existing local directory")
        deps[name] = folder
    elif action == "remove":
        if name not in deps:
            raise ValueError(f"unknown dependency '{name}'")
        del deps[name]
    write_lock(path, {"dependencies": deps})


STD = Path(__file__).resolve().parent / "std"


def source_text(child: Path):
    if child.parent == STD:
        return files("naxos").joinpath("std").joinpath(child.name).read_text("utf-8-sig")
    return child.read_text("utf-8-sig")


def resolve(parent: Path, spec: str) -> Path:
    if not spec.endswith(".nax") or "\0" in spec or Path(spec).anchor:
        raise ValueError("expected a relative .nax path")
    if re.fullmatch(r"std/[a-z_]+\.nax", spec):
        return STD / spec[4:]
    if not spec.startswith("@"):
        return (parent / spec).resolve()
    name, _, member = spec[1:].partition("/")
    for ancestor in (parent, *parent.parents):
        manifest = ancestor / MANIFEST
        if manifest.is_file():
            deps = dependencies(manifest)
            if name not in deps:
                raise ValueError(f"unknown dependency '{name}'")
            dep = deps[name]
            if isinstance(dep, dict):
                from .registry import cache
                base = cache(ancestor, name, dep["commit"])
                if not base.is_dir():
                    raise ValueError(f"missing {name}, run naxos pkg fetch")
            else:
                base = (ancestor / dep).resolve()
            path = (base / member).resolve()
            if not member or not path.is_relative_to(base):
                raise ValueError(f"invalid package path '{spec}'")
            return path
    raise ValueError(f"no {MANIFEST} for '{spec}'")


def snapshot(entry: Path, sources: dict[str, str], imports: dict[str, dict[str, Path]]) -> dict:
    """Record exactly what the compiler read, without reopening mutable files."""
    base = entry.resolve().parent

    def relative(file: Path) -> str:
        if file.parent == STD:
            return "std/" + file.name
        return Path(os.path.relpath(file, base)).as_posix()

    # The entry point can change freely as long as its imports are unchanged.
    modules = {}
    for path, source in sources.items():
        name = relative(Path(path).resolve())
        item = {"imports": {spec: relative(child) for spec, child in imports.get(path, {}).items()}}
        if path != str(entry):
            item["sha256"] = sha256(source.encode("utf-8")).hexdigest()
        modules[name] = item
    return {"format": 1, "modules": modules}


def write_lock(path: Path, data: dict):
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    f = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(payload.encode("utf-8"))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def verify_lock(path: Path, current: dict):
    try:
        saved = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read dependency lock {path}: {exc}") from exc
    if not isinstance(saved, dict) or saved.get("format") != 1 or not isinstance(saved.get("modules"), dict):
        raise ValueError(f"invalid dependency lock: {path}")
    expected, actual = saved["modules"], current["modules"]
    for name in sorted(expected.keys() | actual.keys()):
        if name not in expected or name not in actual or expected[name] != actual[name]:
            raise ValueError(f"dependency lock mismatch for {name!r} in {path}")
