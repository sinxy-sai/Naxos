"""Check the files produced by build_release.py without importing the checkout."""

import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


def check_cli(args: list[str], folder: Path) -> None:
    source = folder / "check.nax"
    source.write_text('fn main() -> int { print("Naxos " + text(42)); return 23; }', "utf-8")
    for mode in ("vm", "jit", "aot"):
        result = subprocess.run(
            [sys.executable, *args, "run", source.name, "--mode", mode],
            cwd=folder, capture_output=True, timeout=60,
        )
        if (result.returncode, result.stdout, result.stderr) != (23, b"Naxos 42\n", b""):
            raise RuntimeError(f"{mode} smoke test failed: {result!r}")
        print(f"{args[-1]} / {mode} passed")


def main() -> None:
    version = subprocess.check_output(
        [sys.executable, "-c", "import naxos; print(naxos.__version__)"],
        cwd=ROOT, text=True,
    ).strip()
    dist = ROOT / "dist" / f"v{version}"
    wheel = dist / f"naxos_lang-{version}-py3-none-any.whl"
    source = dist / f"naxos_lang-{version}.tar.gz"
    app = dist / f"naxos-{version}.pyz"
    expected = [
        f"{hashlib.sha256(item.read_bytes()).hexdigest()}  {item.name}"
        for item in (app, wheel, source)
    ]
    if (dist / "SHA256SUMS.txt").read_text("ascii").splitlines() != expected:
        raise RuntimeError("Checksum mismatch")
    with tarfile.open(source) as archive:
        prefix = f"naxos_lang-{version}/"
        for path in ("LICENSE", "naxos/runtime.ll", "bootstrap/lexer.nax", "docs/syntax.md",
                     "examples/hello.nax", "scripts/check_release.py", "tests/test_backends.py"):
            archive.getmember(prefix + path)
    with ZipFile(wheel) as package:
        if not any(name.endswith("/licenses/LICENSE") for name in package.namelist()):
            raise RuntimeError("Missing wheel license")
    with TemporaryDirectory() as folder:
        root = Path(folder)
        check_cli(["-I", str(app)], root)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
             "--target", str(root), str(wheel)], cwd=root, check=True,
        )
        # This fresh directory contains only our test program and the installed wheel.
        check_cli(["-E", "-m", "naxos"], root)


if __name__ == "__main__":
    main()
