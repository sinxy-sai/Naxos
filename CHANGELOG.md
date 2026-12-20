# Changelog

## [0.1.0](https://github.com/sinxy-sai/Naxos/releases/tag/v0.1.0) · 2026-12-20

First public release of Naxos. This experimental version targets single-file programs.

- Introduces `.nax` source files, static type checking, local type inference, functions, recursion, loops, byte strings and integer arrays.
- Runs shared register bytecode on a Python VM or lowers it to LLVM for ORC JIT and ahead-of-time compilation.
- Provides `check`, `run`, `build` and `emit` commands with source locations for diagnostics.
- Includes a lexer written in Naxos and tests comparing it with the Python frontend.
- Ships a wheel, a source distribution and a Python zip application with SHA-256 checksums.

The [implementation record](docs/requirements.md) lists current limits and the self-hosting plan.
