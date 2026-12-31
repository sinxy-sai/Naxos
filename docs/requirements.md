# Naxos 功能需求与实现记录

发布基线 **0.1.0**　|　开发版 **Python 工具链与可自举的 Naxos AOT 编译器**

本版目标是让一份 `.nax` 源码在虚拟机、LLVM JIT、LLVM AOT 中具有相同的可观察行为，并为逐步用 Naxos 编写编译器建立可比较的基准。具体写法见 [语法文档](syntax.md)，执行命令见 [README](../README.md)。

## 需求与验收

| 编号 | 功能需求 | 当前状态 | 验收依据 |
| --- | --- | --- | --- |
| R01 | 用 Python 编写编译器，识别 `.nax` 源文件 | 已实现 | `check` 可检查源码，拒绝其他扩展名和非法程序 |
| R02 | 解释执行使用自制虚拟机 | 已实现 | 无需 llvmlite 即可运行寄存器 VM 和前端测试 |
| R03 | JIT 使用 LLVM 中端与后端 | 已实现 | LLVM 优化、校验后交给 ORC LLJIT，在当前进程执行机器码 |
| R04 | AOT 使用 LLVM 中端与后端 | 已实现 | LLVM 生成目标文件，系统链接驱动生成脱离 Python 运行的可执行文件 |
| R05 | 第一版能表达实际算法 | 已实现 | 递归 Fibonacci、数组筛素数、扫描源码三个示例 |
| R06 | 三种模式结果可核对 | 已实现 | 相同输入下对照预期的标准输出、标准错误和退出码 |
| R07 | 提供定位错误与检查编译产物的工具 | 已实现 | 行列诊断、字节码清单、LLVM IR、汇编和目标文件导出 |
| R08 | 能用 Naxos 编写编译器的一部分 | 阶段验证通过 | Naxos 词法分析器可扫描自身，和 Python 实现对照 |
| R09 | 用 Naxos 完成完整自举 | 开发版在 Linux x86-64 验证通过 | [连续三代自举](../bootstrap/README.md)比较 LLVM IR、寄存器指令和程序输出，原生路径通过 Clang 和共享运行时构建 |
| R10 | 维护语法、功能清单和后续计划 | 已实现 | 本文、语法手册、可执行文档示例测试 |

## 开发版变更

- R07、R09 自举编译器保留源码位置，字节码和原生程序都能定位依赖文件中的运行时错误。`test_bytecode_locations` 与 `test_native_locations` 核对中文注释后的错误列和嵌套调用的报错位置。

- R05、R06、R09 允许向 C 函数传递只读字节和长度，以及传入和返回布尔值。自举编译器也支持外部函数，示例库与测试见 [foreign.py](../tests/foreign.py)。

- R01、R07 新增按入口生成的导入图与依赖摘要，见[锁定依赖](syntax.md#锁定依赖)。测试覆盖转移目录、间接依赖变化、包路径改指和锁文件损坏。

- R05、R06、R09 支持范围和序列遍历以及复合赋值。[示例](../examples/loops.nax) 与求值顺序测试覆盖循环控制、作用域、别名与带副作用的下标。

- R05、R06、R09 的两个前端支持多类型参数泛型函数，从嵌套容器推断类型，按声明顺序缓存实例。用 [generics.nax](../examples/generics.nax) 核对三模式与自举结果。

- R05、R06 新增程序参数、二进制文件接口、显式共享库 ABI 和垃圾回收，详见[手册](syntax.md#12-程序参数文件与原生接口)。测试覆盖超过原累计预算的程序、跨帧切片、环、带空格的文件路径和 Unix 动态库。

- R05、R06 新增浮点数、结构体、枚举、泛型函数、动态数组与映射，见[手册](syntax.md#11-开发版类型扩展)。三模式核对共享引用、扩容、覆盖、缺失键与浮点零除。每个结构体字段或动态数组槽位计 24 字节，映射条目与哈希索引共计 72 字节。两类容器头各计 24 字节，容量从 4 开始翻倍。

- R01、R07 新增相对路径导入、本地依赖清单、跨文件定位和声明级错误恢复。原生构建支持调试行表与整程序增量构建。用法和限制见[语法手册](syntax.md#10-多文件与本地包)。
- R06 由 `test_import_graph` 核对三种模式的依赖去重与错误路径，`test_debug_and_incremental` 检查行表与依赖失效。

## 编译与执行路径

```text
.nax → 词法分析 → 语法树 → 名字解析和静态类型检查 → 寄存器字节码
                                                     ├─ VM 取指执行
                                                     └─ 生成 LLVM IR + 链入运行时 IR
                                                        ↓
                                                 校验 → LLVM 优化 → 校验
                                                     ├─ ORC LLJIT → 进程内执行
                                                     └─ LLVM 目标文件 → 系统链接 → 可执行文件
```

| 实现位置 | 负责的工作 |
| --- | --- |
| [lexer.py](../naxos/lexer.py) | 切分词法单元，记录行列，处理嵌套注释与字符串转义 |
| [ast.py](../naxos/ast.py)、[parser.py](../naxos/parser.py) | 语法树、递归下降语句解析、按优先级解析表达式 |
| [compiler.py](../naxos/compiler.py) | 预登记函数签名，按作用域绑定名字，检查可变性、类型和返回路径，生成指令 |
| [bytecode.py](../naxos/bytecode.py) | 函数、寄存器类型表、指令表示、反汇编清单和共享资源上限 |
| [vm.py](../naxos/vm.py) | 显式调用栈、指令分派、整数语义、内置函数和错误报告 |
| [llvm_backend.py](../naxos/llvm_backend.py) | 划分基本块，生成控制流、寄存器读写、边界检查和错误传播代码 |
| [runtime.ll](../naxos/runtime.ll) | 共享的原生内存管理、十进制格式化和标准输入输出循环 |
| [native.py](../naxos/native.py) | 运行 LLVM 优化管线，管理 JIT 代码生命周期，生成目标文件并链接 |
| [cli.py](../naxos/cli.py) | `check`、`run`、`build`、`emit`，按需加载 LLVM |
| [bootstrap/lexer.nax](../bootstrap/lexer.nax) | 使用 Naxos 实现的词法扫描实验 |

### 关键实现决策

1. **共享前端。** VM 和 LLVM 使用同一份带类型的字节码。短路运算、循环控制和函数调用在这里确定求值顺序。字节码清单供调试使用，尚未承诺跨版本兼容的字节码文件格式。
2. **寄存器和调用栈。** VM 的一帧持有当前函数、程序计数器、寄存器数组和返回值目标。解释函数调用通过压入和弹出帧完成。LLVM 在函数入口为寄存器建立带类型的槽位，优化管线可将适合的槽位提升为 SSA 值。
3. **原生执行。** Python 通过 llvmlite 构造 LLVM IR，合入 `runtime.ll`，经 LLVM PassBuilder 完成中端优化。JIT 使用 ORC 自选的地址模型，AOT 用 LLVM TargetMachine 直接发射当前主机的机器码。GCC 在本机负责链接。
4. **保持一致的失败行为。** 生成原生代码时显式检查零除、越界、分配长度和调用深度，单独处理最小整数除以 `-1` 的溢出。运行时错误沿调用链返回入口，释放内存并返回 70，避免直接终止 JIT 宿主。

## 0.1 已实现的语言功能

- 类型包括 `int`、`bool`、`str`、`[int]` 和函数返回用的 `void`。支持局部类型推断、显式类型标注、不可变绑定与 `let mut`。
- 控制流包括 `if / else if / else`、`while`、`break`、`continue` 和 `return`。支持前向调用、递归与相互递归。
- 表达式包括整数算术、大小与相等比较、布尔短路、字符串拼接和按字节比较、数组元素读写。
- 内置函数包括 `print`、`write`、`read`、`len`、`slice`、`text` 和 `ints`。
- 可诊断重名、未定义名字、不可变绑定赋值、参数错误、类型不匹配、缺少返回值、不可达语句及部分动态错误。

## 运行边界

以下为已发布的 0.1.0 基线，开发版变化见上文。

| 项目 | 当前规则 | 对自举的影响 |
| --- | --- | --- |
| 整数 | 有符号 64 位，补码回绕，除法向零截断 | 字节偏移和数组索引使用同一整数类型 |
| 文本 | `str` 是字节序列，源码字面量编码为 UTF-8 | 扫描器可以直接读取字节，显示列需单独处理 Unicode |
| 调用深度 | 最多 256 个活动的 Naxos 函数帧，包含入口 | 递归解析器需考虑嵌套深度。非常大的原生栈帧还受系统栈限制 |
| 输入 | `read()` 读到 EOF，一次最多 8 MiB | 目前通过管道输入源码，无文件路径 API |
| 动态分配 | 每次程序运行累计 64 MiB，原生程序在退出时统一释放 | 频繁字符串拼接会消耗预算，宜用切片保存词素 |
| 主机与目标 | LLVM 部分使用 64 位本机目标 | 已实测 Windows x64，尚无跨目标编译或其他平台验证 |
| 工具边界 | 编译器遇到首个错误即停止，极深的源码嵌套受 Python 递归深度影响 | 后续还需多错误恢复、调试信息和增量构建 |

动态分配按逻辑预算计费。`ints(n)` 计 `8 × n` 字节，拼接和 `read()` 计结果字节数，`text` 每次预留 20 字节。每次另计 8 字节分配头。字面量、切片和直接打印整数不计入该预算。它不代表整个进程的内存占用，LLVM、调用栈、临时输入缓冲区等另占内存。

目前没有浮点数、结构体、枚举、泛型、模块导入、动态数组、映射、通用文件系统 API、外部函数接口、垃圾回收和包管理器。首版适用于小型单文件程序与编译器实验。

## 验证记录

0.1.0 在 Windows 11 x64 上使用 Python 3.12.9、llvmlite 0.47.0、LLVM 20.1.8 和 MinGW-w64 GCC 15.2.0 验证。执行以下命令得到 **22 项通过，0 项失败**。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
```

| 验证项 | 结果 |
| --- | --- |
| [前端和 VM 单元测试](../tests/test_language.py) | 11 项通过，含 39 组非法源码、作用域和调用边界、README 与语法手册完整示例 |
| [端到端测试](../tests/test_backends.py) | 11 项通过，含三模式对照、不同 LLVM 优化级别、错误位置、退出码、导出与独立构建 |
| 独立程序 | 删除临时测试源码后，生成的程序仍能输出 `7` 并返回 23。另检查 `hello.exe`，仅导入 `KERNEL32.dll` 与 `msvcrt.dll` |
| 安装包 | 生成 wheel，安装到独立临时目录，确认包含 `runtime.ll`，三种模式均通过中文输出测试 |
| 词法自举实验 | 以当前 `bootstrap/lexer.nax` 为输入，三种模式各识别 827 个词法单元，与 Python 结果逐项一致，不含 EOF |

开发中曾发现 Windows 上给 ORC 传入 AOT 的小代码模型会触发重定位溢出。现由 ORC 选择 JIT 地址模型。测试套件覆盖 `-O0` 至 `-O3`，不同用例选择不同级别。

## 0.1.0 自举路线与验收标准

**0.1.0 基线**　[bootstrap/lexer.nax](../bootstrap/lexer.nax) 能识别标识符、关键字、整数、字符串、运算符及嵌套注释。它按行输出词法单元的起始字节偏移、类型、原文。Python 前端仍负责解析、转义校验和错误定位。当前实验只核对合法源码的词法结果。

| 阶段 | 需要实现的内容 | 可以判定完成的条件 |
| --- | --- | --- |
| 1. 扩展词法测试 | 增加带中文、转义、嵌套注释及非法输入的语料，统一错误位置格式 | 全部语料与 Python 基准逐项相符 |
| 2. 完成 Naxos 解析器 | 选择整数索引节点表或增加结构体和动态容器，构造语法树 | 同一源码生成的规范化语法树一致 |
| 3. 实现语义检查与字节码生成 | 迁移作用域、签名收集、类型检查与控制流生成，定义可交换的字节码格式 | 新前端生成的字节码能在已有 VM 运行，并通过正反例 |
| 4. 建立原生编译链 | 增加文件与命令行支持，通过输出 LLVM IR 或绑定 LLVM 接口连接原生后端，复用运行时 | 用 Naxos 编写的编译器能独立编译、链接并运行样例 |
| 5. 验证完整自举 | Python 版编译器编译 Naxos 版编译器得到第一代。第一代重新编译同一份源码得到第二代，再重复得到第三代 | 第二代与第三代均通过一致性测试，规范化 IR 相同，构建链不再需要 Python 前端 |

后续版本增加语法或修改语义时，同步更新 [语法文档](syntax.md)、需求编号对应的验收记录和三模式测试。

## 开发版自举前端

R08 采用 [scan.nax](../bootstrap/scan.nax) 生成词法单元，保留原始字节偏移。[parse.nax](../bootstrap/parse.nax) 生成带词法位置的节点树，按优先级解析表达式，在首个错误处停止。两个命令从标准输入读取无 BOM 的 UTF-8 文本，使用 LF 换行。

```sh
python -m naxos run bootstrap/lexer.nax < bootstrap/scan.nax
python -m naxos run bootstrap/parser.nax < examples/types.nax
```

词法输出为偏移、种类、原文。语法输出为前序遍历，每行包含节点标签、子节点个数、值（保留字面量拼写）。字段用制表符分隔。诊断写到标准输出，格式为 `行:列: error: 原因`，退出码为 1。位置从 1 计数，列按 Unicode 码点。此阶段不检查入口或解析导入。

`test_bootstrap_parser` 对所有示例及自举文件比较 Python 与 Naxos 的规范化语法树。`test_bootstrap_errors` 对照非法转义、Unicode、未闭合注释与字符串和缺失分号。源码解码、极端字面量与资源边界仍受各实现限制。

## 开发版自举验收

R09 的实现见[自举指南](../bootstrap/README.md)。`tests/test_bootstrap.py` 对照已有 VM 的输出和退出码，覆盖跨文件调用、循环导入与非法程序。Linux x86-64 上提供 Clang 时还会执行 `bootstrap/verify.sh`。本地验证使用 Python 3.12、llvmlite 0.47、Zig 0.14.1 内置 Clang 和 GCC 14。第一代之后的编译不调用 Python，第二代与第三代生成的 LLVM IR 逐字节相同。自举路径仍不包含包清单和 Python 驱动的全部工具选项。

## 开发版扩展验收

- 泛型结构体与枚举。两套前端检查类型实参、嵌套推断与字段替换，见 tests/test_features.py。
- 携带数据的枚举。见语法手册与 tests/test_features.py。
- 模式匹配与解构。见语法手册与 tests/test_features.py。
- Option、Result 和可恢复读取。见语法手册与 tests/test_features.py。
- 函数值与高阶函数。见语法手册与 tests/test_features.py。
- 匿名函数与闭包。见语法手册与 tests/test_features.py。
- 结构体方法与接口约束。见语法手册与 tests/test_features.py。
- 模块别名与可见性。见语法手册与 tests/test_features.py。
- 映射删除和遍历、UTF-8 长度与数值转换。见语法手册与 tests/test_features.py。
- 基础标准库与测试框架。见语法手册与 tests/test_features.py。
- 字节码优化与模块级增量构建。见语法手册与 tests/test_features.py。
- 自举前端接入完整工具链。见语法手册与 tests/test_features.py。
- 格式化、交互会话与语言服务器。见语法手册与 tests/test_tools.py。
- 泛型分隔符与声明检查。见语法手册与 tests/test_features.py。
- 文件级常量与类型别名。见语法手册与 tests/test_features.py。
- 元组、多返回值与解构。见语法手册与 tests/test_features.py。
- 数组字面量、切片和带索引遍历。见语法手册与 tests/test_features.py。
- 位运算、进制与科学计数法。见语法手册与 tests/test_features.py。
- 固定位宽数值。见语法手册与 tests/test_features.py。
- 泛型方法与组合约束。见语法手册与 tests/test_features.py。
- 匹配守卫和闭包连用。见语法手册与 tests/test_features.py。
- 自定义键与集合。见语法手册与 tests/test_features.py。
- 字符、UTF-8 与插值。见语法手册与 tests/test_features.py。
- 捕获运行时错误和追踪调用点。见语法手册与 tests/test_features.py。
- 六个基础模块的扩展。见语法手册与 tests/test_features.py。
- 系统库、时间、路径和随机数。见语法手册与 tests/test_host.py。
- JSON。见语法手册与 tests/test_features.py。
- 二进制流与文件系统。见语法手册与 tests/test_host.py。
- 远程依赖与版本约束。见语法手册与 tests/test_registry.py。
- SSA 与数据流分析。见语法手册与 tests/test_ir.py。
- 三级优化。见语法手册与 tests/test_ir.py。
- GC 活跃根与资源配置。见语法手册与 tests/test_ir.py。
- 独立字节码 NXB v1。见语法手册与 tests/test_ir.py。
- 独立自举与跨目标生成。见语法手册与 tests/test_bootstrap.py。
- 静态检查、API 文档和编辑器。见语法手册与 tests/test_tools.py。
- VS Code 与虚拟机调试。见语法手册与 tests/test_tools.py。
- TCP 网络库。见语法手册与 tests/test_host.py。
- 多线程分叉和汇合。见语法手册与 tests/test_features.py。
- 协程与协作式异步运行时。见语法手册与 tests/test_features.py。
