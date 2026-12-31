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

Naxos 是一门实验性的静态类型编程语言。同一份 `.nax` 程序可以在自制寄存器虚拟机上运行，也可以由 LLVM 即时编译（JIT），或提前编译（AOT）为独立可执行文件。默认工具链用 Python 编写，[实验性自举编译器](bootstrap/README.md) 用 Naxos 编写。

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

发布版 0.1.0 支持单文件程序、整数、布尔值、字节字符串、定长整数数组、函数、递归、分支和循环。以下功能需要从开发版源码运行。

- [模块与工具](docs/syntax.md#10-多文件与本地包)支持相对路径导入、基于本地目录的包清单、多错误检查、调试行表和增量构建。
- [类型示例](examples/types.nax)演示浮点数、结构体、枚举、泛型函数、动态数组和字符串键映射。
- [运行时](docs/syntax.md#12-程序参数文件与原生接口)支持垃圾回收、文件读写、命令行参数和显式加载的 C 函数。程序拥有当前用户的文件权限，请只运行可信代码和共享库。

```sh
python -m naxos run examples/types.nax
python -m naxos run bootstrap/parser.nax < examples/hello.nax
python -m naxos build bootstrap/compiler.nax -O1 -o build/gen1
```

Linux x86-64 上安装 Clang 后，执行 `bootstrap/verify.sh build/gen1`，用 Naxos 编译器连续编译自身，对照第二、三代的 LLVM IR 和样例结果。详见[自举步骤与边界](bootstrap/README.md)、[内核架构](docs/architecture.md)和[实现记录](docs/requirements.md)。

## 开发版语言与工具

[语法手册第 13 节](docs/syntax.md#13-泛型数据类型)介绍泛型数据类型、模式匹配、错误传播、函数值与闭包、方法与接口、模块别名和标准库。开发版还提供以下工具。

| 命令 | 用法 |
| --- | --- |
| python -m naxos fmt --check examples | 检查格式，移除 --check 后写入文件 |
| python -m naxos repl | 交互式运行表达式、声明和语句 |
| python -m naxos test tests_dir | 发现并运行目录内的 Naxos 测试 |
| python -m naxos lint app.nax | 检查局部变量和遮蔽 |
| python -m naxos doc src -o api.md | 从声明和注释生成 API 文档 |
| python -m naxos emit app.nax --kind ssa | 查看控制流和寄存器活跃信息 |
| python -m naxos emit app.nax --kind nxb -o app.nxb | 保存可独立加载的 VM 程序 |
| python -m naxos run app.nxb | 执行受信任的字节码 |
| python -m naxos dap | 启动 [VS Code 扩展](editors/vscode/README.md)使用的调试适配器 |
| python -m naxos lsp | 从编辑器以标准输入输出协议启动语言服务器 |
| python -m naxos run examples/types.nax --bootstrap build/gen1 --mode jit | 使用自举前端和 LLVM JIT |

### 开发版并发示例

保存为 tasks.nax，运行 python -m naxos run tasks.nax。两个任务轮流执行到挂起点，再按输入顺序返回结果。输出为 12 和 6，两行之间有换行。

~~~naxos
import "std/tasks.nax" as tasks;
async fn double(n:int)->int {
    write(n);
    yield;
    return n*2;
}
fn main(){
    let (a,b) = tasks::join(double(1),double(2));
    print("");
    print(a+b);
}
~~~

[语法手册](docs/syntax.md#协程与协作式异步运行时)说明任务挂起、缓存和阻塞调用的边界。计算密集型的独立整数函数可用 fork_join 并行求值。需要文件流、时间、操作系统或 TCP 的程序通过 host 命令构建可选库，并用 --lib 显式加载。

## 测试与贡献

```sh
python -m unittest tests.test_language -v
python -m unittest discover -v
```

第一条命令只测试前端和 VM。完整测试需要 LLVM 绑定和链接驱动。提交改动前请阅读[贡献指南](CONTRIBUTING.md)。已发布的变更见[更新记录](CHANGELOG.md)。

采用 [MIT 许可证](LICENSE)。
