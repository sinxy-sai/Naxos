# Contributing to Naxos

Bug reports and pull requests are welcome in English or Chinese. 欢迎用中文或英文提交问题和改动。

## Report a bug

Open an [issue](https://github.com/sinxy-sai/Naxos/issues) with a small `.nax` program, the exact command, expected and actual output, and the exit code. Include `python -m naxos --version`, your OS, Python version and the affected execution modes. For native failures, include the llvmlite version and linker driver. Remove any private paths or credentials from logs.

## Run tests

Use a virtual environment with Python 3.10 or later. The first command below needs only Python. The full suite exercises LLVM JIT, native linking, standalone executables and the Naxos lexer reading its own source. Install GCC or Clang for the full suite.

```sh
python -m unittest tests.test_language -v
python -m pip install -r requirements.txt
python -m unittest discover -v
```

For changes to language semantics, add a focused case in `tests/test_language.py` and compare results across VM, JIT and AOT in `tests/test_backends.py`. Check stdout, stderr and exit status. Update [the syntax guide](docs/syntax.md) and [implementation record](docs/requirements.md) when behavior changes.

## Check self-hosting

The [bootstrap guide](bootstrap/README.md) explains the independent Linux x86-64 build. Install Clang or set `CLANG` to a compatible driver executable for the fixed-point test. Test discovery skips this case when the platform or toolchain is unavailable. Keep the Naxos scanner, parser and lowering passes in sync with language changes.

## Build release files locally

```sh
python -m pip install "build>=1.2,<2" "setuptools>=77.0.3" wheel
python scripts/build_release.py
python scripts/check_release.py
```

The scripts create and test a source distribution, wheel, Python zip application and `SHA256SUMS.txt` in `dist/v<version>/`. They publish nothing. The checks run the wheel and zip application outside the checkout so Python cannot accidentally import local sources.
