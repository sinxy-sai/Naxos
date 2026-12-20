<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/naxos-dark-horizontal.svg">
    <img src="assets/brand/naxos-light-horizontal.svg" width="340" alt="Naxos">
  </picture>
</p>

<p align="center">
  简体中文 · <a href="README.en.md">English</a> · <a href="https://github.com/sinxy-sai/Naxos/releases">下载</a> · <a href="docs/syntax.md">语法</a> · <a href="docs/architecture.md">架构</a>
</p>

# Naxos

Naxos 是一门实验性的静态类型编程语言。同一份 `.nax` 程序可以在自制寄存器虚拟机上运行，也可以由 LLVM 即时编译（JIT），或提前编译（AOT）为独立可执行文件。编译器用 Python 编写。

```naxos
fn main() {
    let language: str = "Naxos";
    print("你好，" + language + "!");
    print(6 * 7);
}
```

## 第一次运行

将上面的代码保存为 UTF-8 编码的 `hello.nax`。从 [GitHub Releases](https://github.com/sinxy-sai/Naxos/releases/latest) 下载 `naxos-0.1.0.pyz` 放在同一目录，使用 Python 3.10 或更高版本运行。

```sh
python naxos-0.1.0.pyz run hello.nax
```

```text
你好，Naxos!
42
```

默认的 VM 模式仅使用 Python 标准库。若希望安装 `naxos` 命令，可下载同一版本的 wheel，在虚拟环境中运行 `python -m pip install ./naxos_lang-0.1.0-py3-none-any.whl`。pip 会同时安装 LLVM 绑定。

## 从源码体验三种模式

```sh
git clone https://github.com/sinxy-sai/Naxos.git
cd Naxos
python -m naxos run examples/hello.nax
```

编译器的前端负责名字解析、类型检查和寄存器字节码生成。VM 直接解释这份字节码，另外两种模式把它转换为 LLVM IR。

| 模式 | 从源码执行的命令 | 所需环境 |
| --- | --- | --- |
| VM | `python -m naxos run examples/primes.nax` | Python 3.10+ |
| JIT | `python -m naxos run examples/primes.nax --mode jit` | 64 位 Python 和 `llvmlite 0.47.x` |
| AOT | `python -m naxos build examples/primes.nax -o build/primes` | JIT 依赖和本机链接驱动 |

Windows PowerShell 下可直接使用项目启动脚本，它优先选择项目内的 `.venv`。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\naxos.cmd run examples\fibonacci.nax --mode jit
.\naxos.cmd build examples\primes.nax -o build\primes.exe
.\build\primes.exe
```

在 Linux 或 macOS 上，创建虚拟环境后使用 `.venv/bin/python -m pip install -r requirements.txt`，之后以 `.venv/bin/python -m naxos` 运行。AOT 依次查找 `gcc`、`clang` 和 `cc`，也可设置 `CC` 指向链接驱动。0.1.0 在 Windows x64 和 MinGW-w64 上完成本地验证。生成的程序可以脱离 Python 和 LLVM 运行。

## 查看编译过程

```sh
python -m naxos check examples/fibonacci.nax
python -m naxos emit examples/fibonacci.nax --kind bytecode
python -m naxos emit examples/fibonacci.nax --kind llvm -O0 -o build/fib.ll
python -m naxos emit examples/fibonacci.nax --kind asm -o build/fib.s
python -m naxos emit examples/fibonacci.nax --kind obj -o build/fib.o
```

`run --mode aot` 在临时目录构建并执行，`build` 保留可执行文件。LLVM 优化级别为 `-O0` 到 `-O3`，默认 `-O2`。

## 语言与自举

0.1.0 支持 64 位整数、布尔值、按字节处理的字符串、定长整数数组、函数、递归、条件分支和循环。当前以单文件程序为主，语法和运行时接口仍会演进。

[自举实验中的词法分析器](bootstrap/lexer.nax) 已用 Naxos 实现，可以读取自己的源码。复制下面的命令，可以观察它怎样将一行程序拆成词法单元。

```powershell
'fn main() { print(42); }' | .\naxos.cmd run bootstrap\lexer.nax
```

完整编译器仍由 Python 实现。[语法手册](docs/syntax.md) 介绍如何写程序，[内核架构](docs/architecture.md) 用 Mermaid 图说明一条指令如何执行，[功能需求与实现记录](docs/requirements.md) 列出运行边界和后续自举计划。

## 测试与贡献

```sh
python -m unittest tests.test_language -v
python -m unittest discover -v
```

第一条命令只测试前端和 VM。完整测试需要 LLVM 绑定和链接驱动。提交改动前请阅读[贡献指南](CONTRIBUTING.md)。已发布的变更见[更新记录](CHANGELOG.md)。

采用 [MIT 许可证](LICENSE)。
