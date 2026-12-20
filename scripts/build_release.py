"""Build local release files. This script never uploads to a package index."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipapp
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    # Derive the archive version from the package, then confirm wheel metadata
    # and source distribution names agree with it.
    version = subprocess.check_output(
        [sys.executable, "-c", "import naxos; print(naxos.__version__)"],
        cwd=ROOT, text=True,
    ).strip()
    out = ROOT / "dist" / f"v{version}"
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder:
        stage = Path(folder)
        subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", "--outdir", str(stage)],
            cwd=ROOT, check=True,
        )
        wheel = stage / f"naxos_lang-{version}-py3-none-any.whl"
        source = stage / f"naxos_lang-{version}.tar.gz"
        app = stage / f"naxos-{version}.pyz"
        payload = stage / "payload"
        payload.mkdir()
        with ZipFile(wheel) as package:
            names = [name for name in package.namelist() if name.startswith("naxos/")]
            if "naxos/runtime.ll" not in names:
                raise RuntimeError("The wheel is missing the LLVM runtime")
            package.extractall(payload, names)
        shutil.copyfile(ROOT / "LICENSE", payload / "LICENSE")
        (payload / "__main__.py").write_text(
            "from naxos.cli import main\nraise SystemExit(main())\n", encoding="utf-8"
        )
        zipapp.create_archive(payload, target=app, compressed=True)
        actual = subprocess.check_output(
            [sys.executable, "-I", str(app), "--version"], cwd=stage, text=True,
        ).strip()
        if actual != f"Naxos {version}":
            raise RuntimeError(f"Unexpected zipapp version: {actual}")
        sums = []
        for path in (app, wheel, source):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            sums.append(f"{digest}  {path.name}\n")
            shutil.copyfile(path, out / path.name)
        (out / "SHA256SUMS.txt").write_text("".join(sums), encoding="ascii", newline="\n")
    print(f"Release files in {out}")


if __name__ == "__main__":
    main()
