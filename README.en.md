<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/naxos-dark-horizontal.svg">
    <img src="assets/brand/naxos-light-horizontal.svg" width="340" alt="Naxos">
  </picture>
</p>

<p align="center">
  <a href="README.md">简体中文</a> · English · <a href="https://github.com/sinxy-sai/Naxos/releases">Releases</a> · <a href="CONTRIBUTING.md">Contributing</a>
</p>

# Naxos

Naxos is an experimental statically typed programming language. Run the same `.nax` source on a register VM, compile it in memory with LLVM ORC JIT, or build a native executable with LLVM AOT. The compiler is written in Python.

```naxos
fn fib(n: int) -> int {
    if n < 2 { return n; }
    return fib(n - 1) + fib(n - 2);
}

fn main() {
    print(fib(10));
}
```

## Try it

Save the program as `fib.nax`. Download `naxos-0.1.0.pyz` from [GitHub Releases](https://github.com/sinxy-sai/Naxos/releases/latest) and run the following command with Python 3.10 or later. It prints `55`.

```sh
python naxos-0.1.0.pyz run fib.nax
```

The VM needs only the Python standard library. To install the `naxos` command and the LLVM binding in a virtual environment, download the wheel from the same release and run `python -m pip install ./naxos_lang-0.1.0-py3-none-any.whl`.

## Run from source

```sh
git clone https://github.com/sinxy-sai/Naxos.git
cd Naxos
python -m naxos run examples/hello.nax
python -m venv .venv
```

Activate the virtual environment with `source .venv/bin/activate` on Unix or `.\.venv\Scripts\Activate.ps1` in PowerShell. On Windows, `.\naxos.cmd` also picks up the local virtual environment without activation.

```sh
python -m pip install -r requirements.txt
python -m naxos check examples/primes.nax
python -m naxos run examples/primes.nax --mode jit
python -m naxos run examples/primes.nax --mode aot
python -m naxos build examples/primes.nax -o build/primes
```

Both native modes require a 64-bit host and `llvmlite 0.47.x`. AOT also needs a linker driver such as `gcc`, `clang` or `cc` on `PATH`. Set `CC` to select a driver. On Windows the output above is `build/primes.exe`. The executable runs independently of Python and LLVM.

## Explore the compiler

The frontend resolves names, checks types and emits typed register bytecode. The VM interprets this bytecode directly. Both native paths lower it to LLVM IR and link the runtime before optimization.

```sh
python -m naxos emit examples/fibonacci.nax --kind bytecode
python -m naxos emit examples/fibonacci.nax --kind llvm -O0 -o build/fib.ll
python -m naxos emit examples/fibonacci.nax --kind asm -o build/fib.s
python -m naxos emit examples/fibonacci.nax --kind obj -o build/fib.o
```

Version 0.1.0 supports single-file programs, signed 64-bit integers, booleans, byte strings, fixed-length integer arrays, recursion, branches and loops. The [experimental lexer](bootstrap/lexer.nax) can tokenize its own source. The full compiler still uses the Python frontend.

The [syntax guide](docs/syntax.md), [architecture walkthrough](docs/architecture.md) and [implementation record](docs/requirements.md) are in Chinese. See [contributing](CONTRIBUTING.md) for tests and [the changelog](CHANGELOG.md) for releases.

Licensed under [MIT](LICENSE).
