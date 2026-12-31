# 用 Naxos 编译 Naxos

以下命令在仓库根目录执行。独立自举链验证平台为 Linux x86-64，需要支持不透明指针的 Clang（本地验证使用 Zig 0.14.1 附带的 Clang）、C11 编译环境、系统链接驱动和 POSIX shell。若工具名不同，可将 `CLANG` 和 `CC` 分别指向驱动程序的可执行路径。

## 无 Python 的独立构建

在仓库根目录执行以下命令。需要 POSIX shell、C11 编译器、Clang 和系统链接器。

    mkdir -p build
    sh bootstrap/standalone.sh build/naxc
    build/naxc check examples/hello.nax
    sh bootstrap/build.sh build/naxc examples/hello.nax build/hello

stage0.c 是用自举编译器对 bootstrap/compiler.nax 生成的 C 种子。构建脚本用种子重编译当前源码，再用新编译器编译一次，比较两代的 LLVM IR。更新种子时先完成固定点验证，再用 build/naxc c bootstrap/compiler.nax 生成新副本。种子只需能编译当前编译器源码。

可用 sh bootstrap/cross.sh build/naxc examples/hello.nax aarch64-unknown-linux-gnu /path/to/sysroot build/hello-arm 链接目标程序。Clang 需要配套的目标链接器和系统头文件。只生成目标文件可用 python -m naxos emit examples/hello.nax --kind obj --target aarch64-unknown-linux-gnu -o build/hello.o。

## 通过 Python 构建第一代

这个入口生成第一代需要 Python、llvmlite 和本机链接驱动。

```sh
python -m naxos build bootstrap/compiler.nax -O1 -o build/gen1
build/gen1 check examples/types.nax
build/gen1 bytecode examples/fibonacci.nax
bootstrap/verify.sh build/gen1
```

`verify.sh` 在临时目录用第一代编译同一份源码得到第二代，再用第二代产生第三代。通过标准输入向 Clang 提交 C 代码，避免临时文件路径污染模块名。脚本直接比较两份 LLVM IR 的每个字节，再核对三代编译器对自身和每个示例产生的寄存器指令，最后由第二、三代分别编译、链接和运行各个示例，比较输出。此脚本不调用 Python。需要保留可执行程序和 IR 时可单独运行以下命令。

```sh
bootstrap/build.sh build/gen1 bootstrap/compiler.nax build/gen2
bootstrap/build.sh build/gen2 examples/types.nax build/types
build/types
```

最后一条命令输出 `3`。中间产物为 `build/types.ll`。传入已存在的输出路径将替换旧产物。

## 实现

1. [scan.nax](scan.nax) 与 [parse.nax](parse.nax) 处理分词、表达式优先级和带源码位置的树。可用 [lexer.nax](lexer.nax) 或 [parser.nax](parser.nax) 分别从标准输入检查它们。
2. [lower.nax](lower.nax) 加载相对路径导入、收集签名，维护局部变量和循环栈，检查可变性、类型、可达性和返回路径，按需生成泛型函数实例。每个实例都有寄存器类型表和已回填跳转目标的指令序列。
3. `bytecode` 模式输出制表符分隔的行。每个函数前的 `source` 行用十六进制字节转义保存文件路径。函数头依次为 `fn`、名字、参数个数、返回类型和各寄存器类型。指令行为操作码、目标寄存器（无目标时为 -1）、逗号分隔的源寄存器、行号、列号和附加数据。字符串保留字面量拼写。该格式供测试使用，[测试适配器](../tests/test_bootstrap.py) 将它读入已有的寄存器 VM，并与 Python 前端的执行结果核对。
4. [emit.nax](emit.nax) 从同一份指令生成 C11 代码。每个指令地址对应一个标签，按寄存器类型选择操作。[support.h](support.h) 负责值布局、影子栈与宿主调用。[build.sh](build.sh) 通过 Clang 导出 LLVM IR，再编译并链接共享的 [runtime.ll](../naxos/runtime.ll)。用 `build/gen1 c 文件.nax` 可查看 C 中间代码。

## 使用共享工具入口

第一代及后续代都可用于生成带布局和源码位置的寄存器指令。使用共享 LLVM 后端时可直接编译下一代，无需生成中间 C 源码。编译器是受信任的可执行文件。以下命令在仓库根目录运行。

```sh
python -m naxos build bootstrap/compiler.nax --bootstrap build/gen1 -O1 -o build/gen2-llvm
python -m naxos run examples/types.nax --mode jit --bootstrap build/gen1
python -m naxos build examples/types.nax -g --incremental --bootstrap build/gen1
```

共享驱动准备统一换行的源文件、导入图和本地包路径。根据导入字符串的原始字节位置传递依赖关系，保留诊断列。自举编译器独立完成语法、类型检查和寄存器指令生成，驱动消费版本化的内部指令流，提供 VM、LLVM JIT 和 AOT。check 在编译器拒绝输入后调用 Python 前端补充诊断。直接调用独立编译器时仍适用下方限制。

## 边界

这是能重编译自身的实验性 AOT 编译器。它实现自举所需的语言和示例，默认 `python -m naxos` 仍是完整的工具入口。

- 自举路径使用 UTF-8、LF、无 BOM 的源文件，导入请写普通相对路径。它按路径文本规范化 `.` 与 `..`，不解析符号链接、路径转义或 `@包` 清单。
- 使用外部函数时运行 `bootstrap/build.sh build/gen1 app.nax build/app --lib /path/to/lib.so`。只加载可信库。声明和调用约定见[语法手册](../docs/syntax.md#12-程序参数文件与原生接口)。字节码中的 `foreign` 行依次记录符号名、返回类型和参数类型。
- VM/JIT 执行、调试行表、增量构建和多诊断选项使用 Python 驱动。自举编译器输出首个诊断。原生运行时在标准错误中报告文件名、行号、列号与出错原因，退出码为 70。行列从 1 开始，列按 Unicode 码点计算。两套前端对极端字面量和深度的限制可能不同。
- 保留 8 MiB 输入、64 MiB 逻辑堆和 256 层调用上限。编译器自身也占用这些预算。该链依赖 Clang 和 C 运行库，尚未验证其他平台的 ABI。只编译及执行可信源码。
