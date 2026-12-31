"""Resolve stable SemVer Git tags. Export only ordinary Naxos source files."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

VERSION = r"(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})"


def parse(value):
    match = re.fullmatch(VERSION, value, re.ASCII)
    if not match:
        raise ValueError(f"invalid stable version {value!r}")
    return tuple(map(int, match.groups()))


def accepts(require, version):
    mode = require[:1]
    if require == "*":
        return True
    if mode not in ("^", "~"):
        return version == parse(require)
    base = parse(require[1:])
    # A caret permits changes to the right of the first nonzero component.
    width = 2 if mode == "~" else 1 if base[0] else 2 if base[1] else 3
    return version >= base and version[:width] == base[:width]


def select(tags, require):
    choices = []
    for tag in tags:
        raw = tag.removeprefix("v")
        if re.fullmatch(VERSION, raw, re.ASCII):
            version = parse(raw)
            if accepts(require, version):
                choices.append((version, tag))
    if not choices:
        raise ValueError(f"no stable release matching {require!r}")
    return max(choices)[1]


def source(url):
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
        return "https"
    if parts.scheme == "file" and not parts.netloc and parts.path.startswith("/"):
        return "file"
    raise ValueError("expected HTTPS Git repository or explicit local file URI")


def validate(spec):
    if (set(spec) != {"git", "require", "tag", "commit"}
            or not all(isinstance(v, str) for v in spec.values())
            or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", spec["commit"])
            or not accepts(spec["require"], parse(spec["tag"].removeprefix("v")))):
        raise ValueError("invalid Git dependency")
    source(spec["git"])


def cache(root, name, commit):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
        raise ValueError("invalid package identifier")
    path = root / ".naxos" / "packages" / name / commit
    if path.resolve() != root.resolve() / path.relative_to(root):
        raise ValueError("symlink in package cache")
    return path


def install(name, url, require, pin=None):
    protocol = source(url)
    accepts(require, (0, 0, 0))
    root = Path.cwd()
    if pin and cache(root, name, pin["commit"]).is_dir():
        return pin
    with TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        def git(*args):
            try:
                result = subprocess.run(["git", *args], capture_output=True, timeout=90,
                                        env={**os.environ, "GIT_ALLOW_PROTOCOL": protocol,
                                             "GIT_TERMINAL_PROMPT": "0"})
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Git dependency operation timed out") from exc
            if result.returncode:
                raise ValueError("could not fetch Git release or pinned commit")
            return result.stdout

        # No checkout, filters, build scripts, hooks from the remote or submodules.
        git("clone", "--bare", "--no-local", "--", url, str(repo))
        def query(*args):
            return git("-C", str(repo), *args)

        if not pin:
            tag = select(query("tag", "--list").decode().splitlines(), require)
            commit = query("rev-parse", "--verify", "refs/tags/" + tag + "^{commit}").decode().strip()
            pin = {"git": url, "require": require, "tag": tag, "commit": commit}
        validate(pin)
        target = cache(root, name, pin["commit"])
        if target.exists():
            return pin
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as temp:
            out = Path(temp) / "package"
            for row in query("ls-tree", "-r", "-z", pin["commit"]).split(b"\0"):
                if not row:
                    continue
                meta, raw = row.split(b"\t", 1)
                mode, kind, oid = meta.decode().split()
                if kind != "blob" or mode not in ("100644", "100755") or not raw.endswith(b".nax"):
                    continue
                parts = raw.decode().split("/")
                if any(not re.fullmatch(r"[\w.-]+", p) or p in (".", "..") for p in parts):
                    raise ValueError("unsafe source path in package")
                file = out.joinpath(*parts)
                file.parent.mkdir(parents=True, exist_ok=True)
                with file.open("xb") as stream:
                    stream.write(query("cat-file", "blob", oid))
            if not out.exists():
                raise ValueError("no Naxos sources found in release")
            out.rename(target)
        return pin
