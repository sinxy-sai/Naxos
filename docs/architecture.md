# Naxos 内核架构

适用版本 **0.1.0**　·　[语法手册](syntax.md)　·　[功能与实现记录](requirements.md)　·　[运行命令](../README.md)

Naxos 有三种执行模式，架构上有两处分流。**第一处在寄存器字节码**，虚拟机直接取指，原生编译路径将指令翻译为 LLVM IR。**第二处在 LLVM 优化之后**，JIT 在当前进程中运行机器码，AOT 生成目标文件并链接成可执行程序。

要理解这种分工，可以追踪一个问题。`fib(2)` 调用 `fib(1)` 后，返回的 `1` 放在哪里？下面先看各层传递的数据，再用项目中真实的指令回答。

## 1. 架构总览

图中的实线表示编译产物或执行控制的流向，虚线表示原生运行时的接入点。[单独打开架构图](diagrams/architecture.svg)

```mermaid
flowchart TB
    cli["驱动层 · cli.py<br/>读取 .nax 源文件并选择命令"]
    front["共享前端 · lexer.py / parser.py / ast.py<br/>源码 → 词法单元 → 抽象语法树"]
    lower["语义检查与指令生成 · compiler.py<br/>绑定名字、检查类型、确定控制流"]
    program[["共享中间表示 · bytecode.py<br/>Program · 带类型的寄存器字节码"]]
    vm["寄存器虚拟机 · vm.py<br/>取指、更新寄存器、管理调用帧"]
    native["LLVM IR 生成 · llvm_backend.py<br/>划分基本块并合入运行时"]
    runtime["原生运行时 · runtime.ll<br/>内存、输入输出、整数格式化"]
    opt["LLVM 中端 · native.py<br/>校验 → 优化 → 再校验"]
    jit["JIT · ORC LLJIT<br/>生成机器码并在内存中链接"]
    aot["AOT · TargetMachine<br/>生成目标文件并交给系统链接驱动"]
    vmout(["当前进程解释执行字节码"])
    jitout(["当前进程调用原生入口"])
    aotout(["独立可执行文件"])

    cli --> front --> lower --> program
    program --> vm --> vmout
    program --> native
    runtime -.-> native
    native --> opt
    opt --> jit --> jitout
    opt --> aot --> aotout

    classDef shared fill:#edf3fc,stroke:#5373a0,color:#183660
    classDef contract fill:#20385b,stroke:#20385b,color:#ffffff,stroke-width:2px
    classDef interpreted fill:#e0f5ee,stroke:#2d826b,color:#124d40
    classDef compiled fill:#f1ecfc,stroke:#8162b3,color:#47297a
    classDef support fill:#fff4df,stroke:#b57b30,color:#744514
    class cli,front,lower shared
    class program contract
    class vm,vmout interpreted
    class native,opt,jit,aot,jitout,aotout compiled
    class runtime support
```

上图按数据流分层。`cli.py` 负责调度，`native.py` 负责组织 LLVM 的优化、机器码生成和链接。实际执行优化与机器码生成的是 LLVM。Python 通过 llvmlite 调用它。图中的 VM 路径只依赖 Python 标准库。

### 每个命令走到哪一层

[`__main__.py`](../naxos/__main__.py) 调用 [`cli.main()`](../naxos/cli.py)。`dispatch()` 检查扩展名，以 UTF-8 读取文件，再调用 `compile_source()`。下表按每条命令得到的最后一个结果排列。

| 命令 | 处理到哪一步 | 可观察的结果 |
| --- | --- | --- |
| `check` | 完成前端检查并构造 `Program` | 成功提示或首个编译错误 |
| `emit --kind bytecode` | 调用 `Program.listing()` | 可读的寄存器指令清单 |
| `run --mode vm` | 把 `Program` 交给 `vm.execute()` | Python 进程中的 VM 执行结果 |
| `emit --kind llvm` | 合入运行时，执行所选级别的 LLVM 优化与校验 | LLVM IR 文本 |
| `emit --kind asm` 或 `obj` | LLVM 针对主机生成汇编或目标文件 | 原生代码产物，尚未链接成程序 |
| `run --mode jit` | ORC 解析外部符号并导出 `main` | 在当前进程中调用机器码 |
| `build` | 写目标文件并调用系统链接驱动 | 保留可执行文件，不启动它 |
| `run --mode aot` | 在临时目录完成构建，再启动子进程 | 子进程的输出和退出码 |

## 2. 共享前端

### 从源文件到语法树

1. [`lexer.lex()`](../naxos/lexer.py) 跳过空白和注释，生成 `Token` 序列。每个词法单元保存种类、原文、行号和列号。最后一个单元标记文件结束。
2. [`Parser.parse()`](../naxos/parser.py) 逐个读取函数定义。语句使用递归下降解析，表达式按运算符优先级组合。例如 `n - 1` 会生成一个 `Binary` 节点，左右子节点分别是 `Name` 与 `Literal`。
3. [`ast.py`](../naxos/ast.py) 定义抽象语法树（AST）的节点。每个节点保留一个相关的 `Token`。解析器输出 `list[ast.Function]`，其中仍保留函数名、变量名和嵌套语句块。

### 从语法树到寄存器指令

[`compiler.compile_source()`](../naxos/compiler.py) 先登记文件内的全部函数，检查重名和 `main` 签名，再为每个函数建立一个 `Lowerer`。这让排在文件前面的函数也能调用后面定义的函数。

`Lowerer` 遍历语法树时同时完成语义检查和指令生成。它维护四组状态。

| 状态 | 保存内容 | 使用场景 |
| --- | --- | --- |
| `scopes` | 逐层嵌套的名字表。每个 `Binding` 包含寄存器编号和可变性 | 查找变量、处理遮蔽、阻止向不可变绑定赋值 |
| `loops` | 每层循环的条件起点和等待填入目标的跳转 | `continue` 跳回条件，`break` 在循环结束位置确定后填入目标 |
| `types` | 每个虚拟寄存器的静态类型 | 检查操作数、函数参数和返回值，供 LLVM 选择表示 |
| `code` | 按执行顺序生成的指令 | 把条件、循环和短路表达式转换为可跳转的指令序列 |

例如 `a && b` 会先把 `a` 复制到结果寄存器。如果 `a` 为假，`br_false` 直接跳过计算 `b` 的指令。两个执行后端因此遵循相同的短路规则。编译时仍会检查 `b` 的类型。

## 3. 核心数据结构

[`bytecode.py`](../naxos/bytecode.py) 定义前端与两个后端之间共享的数据结构。下图将编译完成后就存在的 `Program`、`Function` 和 `Instruction`，与程序运行时才创建的 VM 调用帧 `Frame` 放在一起。[单独打开数据结构图](diagrams/bytecode.svg)

```mermaid
classDiagram
    direction LR
    class Program {
        path
        functions
        listing()
        error()
    }
    class Function {
        name
        arity
        result
        types
        code
    }
    class Instruction {
        token
        op
        dst
        args
        data
    }
    class Token {
        kind
        text
        line
        column
    }
    class Frame {
        fn
        registers
        destination
        pc
        enter()
    }
    Program *-- Function : functions
    Function *-- Instruction : code
    Instruction --> Token : token
    Frame --> Function : fn
```

- **`Program`** 按名字索引函数并保存源文件路径。`listing()` 输出的清单供人阅读。当前后端直接接收 Python 对象，尚无从清单重新加载程序的接口。
- **`Function`** 保存签名、类型表和指令序列。`arity` 是参数个数，前 `arity` 个寄存器用来接收参数。`types[i]` 记录编号为 `i` 的寄存器类型。虚拟寄存器在函数内编号，原生编译时由 LLVM 决定值最终存放在机器寄存器还是内存中。
- **`Instruction`** 的 `op` 指定操作，`args` 是源寄存器编号，`dst` 是可选的结果寄存器。`data` 按操作保存常量、被调用函数名或函数内的绝对跳转地址。`token` 把错误关联回源码位置。
- **`Frame`** 引用一份 `Function`，持有本次调用的值和执行位置。递归调用共享函数的指令序列，每次调用各有自己的寄存器数组。

## 4. 解释执行与原生编译

### 4.1 自制寄存器虚拟机

[`vm.execute()`](../naxos/vm.py) 用一个 Python 列表保存调用栈，最初只有 `main` 的帧。主循环从栈顶帧读取 `fn.code[pc]`，先把 `pc` 加一，再根据 `op` 分派。

| 操作 | VM 更新的状态 |
| --- | --- |
| `const`、`copy`、算术和比较 | 读取常量或源寄存器，把结果写到当前帧的 `registers[dst]` |
| `jump`、`br_true`、`br_false` | 需要跳转时用 `data` 覆盖已递增的 `pc` |
| `call` | 从调用方读取实参，以 `dst` 作为新帧的 `destination`，压入新帧 |
| `ret` | 弹出当前帧。有返回值时，按 `destination` 写入调用方的寄存器。最后一帧返回时结束执行 |
| `read`、`print`、`write` 等内置操作 | 直接执行对应逻辑，使用传给 `execute()` 的二进制流 |

每次 Naxos 调用只需管理自己的帧。执行递归程序时，Python 仍在同一个取指循环里。

### 4.2 LLVM 代码生成与优化

[`llvm_backend.py`](../naxos/llvm_backend.py) 将字节码翻译为 LLVM 中间表示（IR）。[`native.py`](../naxos/native.py) 负责选择目标平台、组织优化和生成最终产物。

1. **建立函数声明。** `Module` 为程序中的每个函数创建名为 `nax.函数名` 的内部 LLVM 函数。第一个隐藏参数是 `i32` 类型的当前调用深度。对外导出的 `main` 负责调用 `nax.main`、释放运行时内存并返回退出码。
2. **划分基本块。** `FunctionEmitter.emit()` 把首条指令、跳转目标和条件跳转后的下一条指令标为基本块起点。基本块内的指令顺序执行，末尾的分支决定进入哪个后继块。错误检查还会引入额外的块。
3. **翻译指令。** 在函数入口用 `alloca` 给虚拟寄存器分配带类型的槽位，读取与写回分别对应 `load` 和 `store`。LLVM 优化时可以将符合条件的槽位提升为静态单赋值（SSA）形式，用值之间的依赖直接表示计算。
4. **组合与校验。** `Module.linked()` 解析生成的 IR，将 [`runtime.ll`](../naxos/runtime.ll) 合入同一模块并校验。`NativeCode` 通过 LLVM PassBuilder 执行所选的优化管线，再次校验。默认级别为 `-O2`。

### 4.3 JIT 与 AOT 如何交付机器码

| | JIT | AOT |
| --- | --- | --- |
| 入口 | `NativeCode.jit()` | `NativeCode.build()` |
| 生成和链接 | ORC LLJIT 在内存中生成并链接机器码，解析宿主符号 | LLVM `TargetMachine.emit_object()` 生成目标文件，再用 `CC` 指定的驱动或 `gcc`、`clang`、`cc` 链接 |
| 启动 | 用 `ctypes` 调用 ORC 导出的 `main` 地址 | 操作系统加载可执行文件并启动新进程 |
| 生命周期 | 调用期间保留 ORC 的资源跟踪器，调用结束后释放 | `build` 保留程序，`run --mode aot` 在临时目录中运行后清理 |

两种路径都先处理整个模块。当前 JIT 由命令行显式选择，VM 没有热点计数或运行途中切换到 JIT 的机制。

## 5. 运行时如何保持语义一致

前端确定类型和控制流。实际的算术、内存读写和错误处理仍需要 VM 与原生代码各自实现。下表列出两种表示需要对齐的地方。

| 语言概念 | VM 表示 | LLVM 与原生运行时表示 |
| --- | --- | --- |
| `int` | Python 整数，通过 `signed()` 回绕到有符号 64 位范围 | `i64`。除法和取余前检查零除，并处理最小整数除以 `-1` 的溢出 |
| `bool` | Python 布尔值 | `i1` |
| `str` | `bytes` 或只读 `memoryview` 切片 | 数据指针与 `i64` 字节数。按长度比较和输出，可包含零字节 |
| `[int]` | 共享的 `array("q")` | 数据指针与 `i64` 元素数。访问前检查下标，再按 8 字节整数寻址 |
| `void` | 指令没有目标寄存器 | LLVM `void` 返回类型 |

### 内存与输入输出

`str` 和 `[int]` 在 LLVM 层使用相同的“指针、长度”结构，但长度的单位不同。`FunctionEmitter` 读取 `Function.types` 来决定按字节还是按整数取值。复制数组绑定会共享底层存储，字符串切片只调整视图的起点和长度。

原生运行时的 `nx_alloc` 把分配块串成链表。函数返回后，调用方仍可以使用返回的数组或字符串切片。最外层 `main` 在正常或出错退出时调用 `nx_release` 统一释放。VM 由 Python 管理对象，并用 `reserve()` 记录相同的累计分配预算。

`nx_read` 和 `nx_write` 通过 `Module.io_adapters()` 生成的平台适配函数访问文件描述符。`nx_decimal` 负责将整数格式化为十进制字节。VM 则通过 Python 二进制流完成输入输出。

### 错误如何返回

- **编译时**　词法、语法或类型检查失败会抛出 `Diagnostic`。驱动用源文件路径、行列和原文显示错误，停止编译并返回 1。
- **VM 执行时**　遇到越界等运行错误会抛出 `Fault`。`execute()` 根据当前指令的 `token` 生成消息，写入标准错误流并返回 70。
- **原生执行时**　`FunctionEmitter.guard()` 生成失败分支。该分支写出带源码位置的消息，设置 `failed` 标记并跳到本函数的 `abort` 块。调用方检查标记并逐层返回，最外层入口清理内存后返回 70。JIT 宿主可以继续运行。

三种模式共用 [`bytecode.py`](../naxos/bytecode.py) 的限制常量。调用深度上限为 256 帧，单次读取上限为 8 MiB，累计动态分配预算为 64 MiB。计费细节见[运行边界](requirements.md#运行边界)。

## 6. 跟踪一次递归调用

[`examples/fibonacci.nax`](../examples/fibonacci.nax) 中的 `fib` 在 `n < 2` 时直接返回 `n`，否则计算 `fib(n - 1) + fib(n - 2)`。在项目根目录执行以下命令，可以分别看到 VM 指令与 LLVM IR。

```powershell
.\naxos.cmd emit examples\fibonacci.nax --kind bytecode
.\naxos.cmd emit examples\fibonacci.nax --kind llvm -O0
```

以下是第一条命令输出中的完整 `fib` 函数。`r0` 接收参数 `n`。`@4` 表示当前函数的第 `0004` 号指令。

```text
fn fib(int) -> int
  0000  r1 = const 2
  0001  r2 = < r0, r1
  0002  br_false r2, @4
  0003  ret r0
  0004  r3 = const 1
  0005  r4 = - r0, r3
  0006  r5 = call fib, r4
  0007  r6 = const 2
  0008  r7 = - r0, r6
  0009  r8 = call fib, r7
  0010  r9 = + r5, r8
  0011  ret r9
```

当 `main` 的循环变量等于 2 时，下面四条生命线分别代表四次调用。三个 `fib` 帧读取同一份字节码。[单独打开调用时序图](diagrams/fib-call.svg)

```mermaid
sequenceDiagram
    participant M as main
    participant F as fib(2)
    participant A as fib(1)
    participant B as fib(0)
    M->>F: 0010 调用，目标 r9
    activate F
    Note over F: 0002 条件为假，跳到 0004
    F->>A: 0006 调用，目标 r5
    activate A
    A-->>F: 0003 返回 1，写入 r5
    deactivate A
    F->>B: 0009 调用，目标 r8
    activate B
    B-->>F: 0003 返回 0，写入 r8
    deactivate B
    Note over F: 0010 计算 r9 = 1 + 0
    F-->>M: 0011 返回 1，写入 main 的 r9
    deactivate F
```

**VM 中的返回位置。** 执行 `0006` 时，`fib(2)` 的 `pc` 已经指向 `0007`。新帧 `fib(1)` 的 `destination` 为 5。它执行 `ret r0` 后弹栈，VM 把返回的 `1` 写入 `fib(2)` 的 `r5`，再从 `0007` 继续。`fib(2)` 自己的 `r9` 和 `main` 的 `r9` 也分属不同的帧。

**LLVM 中的返回位置。** 在 `-O0` 的 `@nax.fib` 中，`pc0` 对应比较与分支，条件为真进入 `pc3`，为假进入 `pc4`。第一次递归调用返回后，生成的代码先检查 `failed`。成功路径在 `resume` 块中将结果写入 `%r5` 槽位。提高优化级别后，LLVM 可能消除该槽位，直接将返回的值用于后续加法。此时应对照数据依赖和输出检查语义。

## 7. 修改内核时从哪里入手

| 目标 | 先看哪里 | 验证重点 |
| --- | --- | --- |
| 增加一种可用现有指令表达的语法 | `lexer.py`、`parser.py`、`ast.py`、`compiler.py` | 检查字节码中的求值顺序、跳转目标和错误位置 |
| 增加内置操作或一种新类型 | `compiler.py` 的 `BUILTINS` 与类型检查、`vm.py`、`llvm_backend.py`，必要时修改 `runtime.ll` | 用相同输入核对三种模式的输出、退出码和失败行为 |
| 定位 JIT 与 AOT 的差异 | `native.py` 的 `jit()`、`emit()` 和 `build()` | 先比较同一优化级别的 LLVM IR，再检查宿主符号与系统链接 |
| 用 Naxos 逐步改写前端 | [`bootstrap/lexer.nax`](../bootstrap/lexer.nax) 与 [`lexer.py`](../naxos/lexer.py) | 将起始字节偏移与 Python 版的行列位置换算到同一坐标，再核对种类和原文 |

当前自举词法分析器是独立实验，`compile_source()` 仍使用 Python 前端。将来若要让 Naxos 编写的前端直接复用现有 VM 和 LLVM 后端，需要约定如何传递函数签名、寄存器类型、指令和源码位置。`Program.listing()` 省略了部分元数据，无法单独承担这一任务。

对应的回归测试见[前端与 VM 测试](../tests/test_language.py)和[三模式端到端测试](../tests/test_backends.py)。
