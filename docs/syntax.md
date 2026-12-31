# Naxos 语法文档（开发版）

本手册描述 [当前编译器](../naxos/compiler.py) 接受的语言。每段标记为 `naxos` 的完整程序都可以单独保存为 `.nax` 文件。运行方法见 [快速开始](../README.md)。

## 1. 一个完整程序

```naxos
fn main() {
    let answer = sum_to(9);
    print("sum = " + text(answer));
}

fn sum_to(n: int) -> int {
    let mut total = 0;
    let mut i = 1;
    while i <= n {
        total = total + i;
        i = i + 1;
    }
    return total;
}
```

程序输出 `sum = 45`。文件顶层允许函数定义和导入。函数可以先调用后定义，也可以递归或相互调用。

入口是无参数的 `main`。省略返回类型等价于 `-> void`，此时正常退出码为 0。`fn main() -> int` 使用返回值的低 8 位作为退出码，例如 `return -1;` 对应 255。

## 2. 源文件与词法

- 文件名以 `.nax` 结尾。源码采用 UTF-8，可以有 BOM。标识符区分大小写，满足 `[A-Za-z_][A-Za-z0-9_]*`。
- 空格、换行和制表符分隔词法单元，不会自动插入分号。声明、赋值、调用、跳转和返回语句以 `;` 结束。函数、分支和循环的花括号后不加分号。
- `//` 注释到行末。`/* ... */` 可以嵌套。
- 整数字面量为十进制数字序列，前导零不改变进制。负号是前缀运算符。`-9223372036854775808` 可以直接书写。
- 字符串用双引号包围，不能跨行。支持中文等 UTF-8 文本。没有独立的字符字面量或字符串插值。
- 关键字为 `import`、 `fn`、`let`、`mut`、`if`、`else`、`while`、`for`、`in`、`break`、`continue`、`return`、`true`、`false`、`int`、`bool`、`str`、`void`。

| 字符串转义 | 含义 |
| --- | --- |
| `\n` | 换行 LF |
| `\r` | 回车 CR |
| `\t` | 水平制表符 |
| `\0` | 零字节 |
| `\"` | 双引号 |
| `\\` | 反斜杠 |

## 3. 类型、绑定与作用域

| 类型 | 值和表示 | 示例 |
| --- | --- | --- |
| `int` | 有符号 64 位整数 | `42`、`-7` |
| `bool` | 仅有两个值 | `true`、`false` |
| `str` | 不可变的字节序列，可以包含零字节 | `"你好"`、`"A\0B"` |
| `[int]` | 固定长度、元素可写的整数数组 | `ints(10)` |
| `void` | 仅用于函数返回类型，调用不产生值 | `fn log() -> void { }` |

`let` 在声明时必须初始化。类型标注可省略，省略时由初始化表达式决定。类型一经确定就不能改变。整数、布尔和字符串之间没有隐式转换。

```naxos
fn main() {
    let mut n: int = 3;
    let saved = n;
    n = n + 1;
    if n > saved {
        let n = "inner";
        print(n);
    }
    print(n);
    print(saved);
}
```

上例依次输出 `inner`、`4`、`3`。`let mut` 允许给绑定重新赋值。普通 `let` 和函数形参不可重新赋值。初始化表达式在新名字生效之前求值。

函数参数与函数体最外层共享作用域。每个分支体和循环体各有一层作用域。同一层不能重复声明，内层可以遮蔽外层名字。函数名与局部绑定分别查找，内置函数名不能用作自定义函数名。

## 4. 函数与控制流

形参逐一标注类型，实参按从左到右的顺序求值。参数个数和类型必须匹配。调用可单独成为语句，此时返回值被丢弃。`void` 调用不能参与赋值或表达式计算。

```naxos
fn classify(n: int) -> str {
    if n < 0 {
        return "negative";
    } else if n == 0 {
        return "zero";
    } else {
        return "positive";
    }
}

fn main() {
    let mut i = -3;
    while true {
        i = i + 1;
        if i == -1 { continue; }
        if i > 1 { break; }
        print(classify(i));
    }
}
```

- `if` 和 `while` 只接受 `bool` 条件。条件外层的圆括号可选，语句块必须带花括号。
- `break` 退出最近一层循环，`continue` 回到该循环的条件判断。
- `void` 函数可以用 `return;` 提前退出，也可执行到末尾。其余函数必须在所有可达路径返回匹配的值。
- 返回检查是保守的。编译器认为 `while` 可能执行零次，即便条件是 `true`。非 `void` 函数通常需要在循环后明确返回。
- 无条件 `return`、`break`、`continue` 之后，或者两侧都已退出的 `if ... else` 之后，同一块中不能再写语句。

### for 循环

[循环示例](../examples/loops.nax) 展示两种写法。循环变量是循环体作用域中的不可变绑定，允许遮蔽外层名字。支持 `break` 和 `continue`。

- `for i in a..b { ... }` 从左到右计算一次两个整数边界，依次产生 `a` 到 `b - 1`。当 `a >= b` 时不执行循环体。
- `for item in values { ... }` 遍历定长整数数组、动态数组或字符串（按字节）。进入循环时保存对象与长度，每轮读取当前元素。追加元素不会延长循环，缩短数组可能触发越界错误。映射按插入顺序遍历键。

## 5. 表达式

优先级从高到低排列。二元运算符均左结合，前缀运算符右结合。圆括号可改变分组。

| 优先级 | 写法 | 操作数和结果 |
| --- | --- | --- |
| 8 | `f(x)`、`a[i]` | 按名调用函数，或按整数下标读取 |
| 7 | `-x`、`!x` | 整数取负，或布尔取反 |
| 6 | `*`、`/`、`%` | 两个 `int` 产生 `int` |
| 5 | `+`、`-` | 整数加减，另支持 `str + str` 拼接 |
| 4 | `<`、`<=`、`>`、`>=` | 整数比较产生 `bool` |
| 3 | `==`、`!=` | 两个同类型的 `int`、`bool` 或 `str`，产生 `bool` |
| 2 | `&&` | 布尔短路与 |
| 1 | `\|\|` | 布尔短路或 |

**整数规则**　加、减、乘和取负按 64 位补码回绕。整数除法向零截断，余数与被除数同号或为零。例如 `-7 / 3` 为 `-2`，`-7 % 3` 为 `-1`。最小整数除以 `-1` 回绕为最小整数，取余得到 0。除数或模数为 0 会触发运行时错误。

**求值顺序**　先左后右。`false && rhs` 和 `true || rhs` 不会求值 `rhs`，但仍会检查其类型。可借此避免访问空字符串，例如 `len(s) > 0 && s[0] == 65`。

**赋值**　`x = value;` 和 `a[i] = value;` 是语句。给数组元素赋值时依次求值数组、下标、右侧表达式，然后执行边界检查和写入。复合赋值支持 `+=`、`-=`、`*=`、`/=`、`%=`，类型规则与相应二元运算相同。左侧的对象和下标只求值一次，先读取旧值，再计算右侧并写回。因此映射键必须已存在，读取越界时不执行右侧。

## 6. 字符串和数组

字符串字面量编码为 UTF-8。`len`、下标和切片都使用**字节**计数。`s[i]` 返回 0 到 255 之间的整数。字符串相等表示长度和每个字节均相同。切片可以截断 UTF-8 字符，输出该切片时仍会按原始字节写出。

```naxos
fn main() {
    let s = "A你B";
    print(len(s));          // 5
    print(s[0]);            // 65
    print(slice(s, 1, 4));  // 你
    print("A\0B" == "A");   // false
}
```

数组由 `ints(n)` 创建，元素初始为 0。下标从 0 开始，合法范围为 `0 <= i` 且 `i < len(a)`。数组赋值、传参和返回共享底层存储。`let` 限制的是绑定，元素仍可写。数组不支持相等比较、直接打印或动态扩容。

```naxos
fn update(a: [int]) {
    a[1] = 42;
}

fn main() {
    let a = ints(3);
    let alias = a;
    update(alias);
    print(a[0]);  // 0
    print(a[1]);  // 42
}
```

## 7. 内置函数

| 调用 | 返回 | 语义 |
| --- | --- | --- |
| `print(x)` | `void` | 写出一个 `int`、`bool` 或 `str`，追加一个 LF |
| `write(x)` | `void` | 接受相同类型，原样输出，不追加换行 |
| `read()` | `str` | 读取标准输入剩余字节直到 EOF，保留换行，已到 EOF 时返回空串 |
| `len(x)` | `int` | 字符串的字节数或数组的元素数 |
| `slice(s, begin, end)` | `str` | 字节区间 `[begin, end)`，要求 `0 <= begin <= end <= len(s)` |
| `text(n)` | `str` | 将整数转为带符号的十进制文本，非负数不带加号 |
| `ints(n)` | `[int]` | 创建含 `n` 个零的数组，长度不能为负 |

`print` 和 `write` 对布尔值输出小写 `true` 或 `false`。`read()` 会等到输入结束，适合配合管道或输入重定向使用。以下程序统计输入中的 ASCII 数字个数。

```naxos
fn main() {
    let input = read();
    let mut count = 0;
    let mut i = 0;
    while i < len(input) {
        let c = input[i];
        if c >= 48 && c <= 57 {
            count = count + 1;
        }
        i = i + 1;
    }
    print(count);
}
```

## 8. 语法速查

使用 EBNF，`[ ... ]` 表示可选，`{ ... }` 表示零次或多次，双引号内为源程序中的字面符号。`ident`、`number`、`string` 的词法规则见第 2 节。

```ebnf
program   = { function | "import", string, ";" } ;
function  = "fn", ident, "(", [ param, { ",", param } ], ")",
            [ "->", (type | "void") ], block ;
param     = ident, ":", type ;
type      = "int" | "bool" | "str" | "[", "int", "]" ;
block     = "{", { stmt }, "}" ;
stmt      = "let", [ "mut" ], ident, [ ":", type ], "=", expr, ";"
          | expr, [ ("=" | "+=" | "-=" | "*=" | "/=" | "%="), expr ], ";"
          | "for", ident, "in", expr, [ "..", expr ], block
          | ifStmt | "while", expr, block
          | "break", ";" | "continue", ";"
          | "return", [ expr ], ";" ;
ifStmt    = "if", expr, block, [ "else", (block | ifStmt) ] ;
expr      = andExpr, { "||", andExpr } ;
andExpr   = equality, { "&&", equality } ;
equality  = relation, { ("==" | "!="), relation } ;
relation  = sum, { ("<" | "<=" | ">" | ">="), sum } ;
sum       = product, { ("+" | "-"), product } ;
product   = unary, { ("*" | "/" | "%"), unary } ;
unary     = ("-" | "!"), unary | primary, { "[", expr, "]" } ;
primary   = number | string | "true" | "false" | "(", expr, ")"
          | ident, [ "(", [ expr, { ",", expr } ], ")" ] ;
```

语句中的 `expr;` 只接受函数调用。赋值左侧必须是可重新赋值的名字或可写数组的元素。参数和实参列表不支持尾逗号。

## 9. 错误和资源边界

编译错误会给出文件、行、列和出错行。行列均从 1 开始，列按源码字符计数。运行时错误写到标准错误流，退出码为 70。自举编译的原生程序也保留文件、行号和列号，跨文件调用出错时指向执行失败的表达式。运行时只报告首个错误，并停止后续执行。

默认的实现上限为 256 层函数调用、每次 `read()` 8 MiB 输入，以及每次运行累计 64 MiB 的动态分配预算。具体计费与已知限制见 [功能需求与实现记录](requirements.md#运行边界)。

## 10. 多文件与本地包

在文件顶层写 `import "lib/math.nax";`。路径相对当前文件，允许嵌套导入。所有文件共享一个函数名空间，加载时按解析符号链接后的完整路径去重。循环导入、同名定义和在依赖中定义 `main` 都会报错。整个项目只有入口文件需要 `main`。内存接口 `compile_source` 不访问文件系统。

在项目目录中运行以下命令，将已有的本地目录登记为依赖。

```sh
python -m naxos pkg init
python -m naxos pkg add math ../math
python -m naxos pkg list
```

此时 `naxos.json` 保存 `{"dependencies":{"math":"../math"}}`，可以写 `import "@math/primes.nax";`。从导入文件所在目录逐级向上查找最近的清单。包目录相对清单解析，包内路径必须落在包目录中。用 `python -m naxos pkg remove math` 移除登记，保留目录。没有联网下载、安装脚本或版本解析。

### 锁定依赖

在项目目录执行 `python -m naxos pkg lock app.nax`，检查通过后生成或更新入口旁的 `app.nax.lock`。将它提交到版本库。可用 `python -m naxos run app.nax --locked` 复核后执行。`check`、`emit` 和 `build` 也接受 `--locked`。缺少锁文件、解析到不同文件或导入源码发生变化时命令失败，不自动更新锁文件。

锁文件保存相对入口目录的导入关系、直接和间接依赖的源码 SHA-256。摘要按编译器实际读取的 UTF-8 文本计算，忽略开头的 BOM 和平台换行差异。入口正文可以修改。它不下载依赖，也不锁定外部 C 库、工具链或未导入的文件。跨盘符的 Windows 项目无法生成相对路径锁文件。

### 诊断和构建

`check` 遇到语法错误从下一个顶层声明恢复，每个函数可报告一个语义错误。词法错误会停止解析当前文件。`emit -g` 提供带源码位置的字节码清单或 LLVM 行表，`build -g` 将行表编入程序。可用 `build --incremental` 在输出旁生成 `.nax-build` 指纹。源码、导入图、编译器、选项和产物一致时跳过 LLVM 与链接。它仍会做全项目前端检查，发生变化时按源文件缓存目标代码并重新链接。更新系统链接器或库后请省略该选项重建。

## 11. 开发版类型扩展

完整示例见 [types.nax](../examples/types.nax)。以下声明可与函数、导入并列。

- `float` 是双精度浮点数。十进制字面量的小数点两边都要有数字。支持取负、四则运算、比较和输出（15 位有效数字）。除数为零时报错，不支持取余或隐式整数转换。
- `enum Shape { Circle, Square }` 定义具名枚举。用 `Shape.Circle` 取值，同一枚举可比较相等或不等。成员不携带数据。
- `struct Item { kind: Shape, size: float }` 定义引用类型。按字段顺序调用 `Item(Shape.Circle, 1.5)`，用 `item.size` 读取或修改字段。与数组类似，赋值和传参共享对象。
- `fn id<T>(x: T) -> T { return x; }` 定义泛型函数。调用 `id(42)` 时从实参推断 `T`。多个类型参数用逗号分隔，如 [generics.nax](../examples/generics.nax) 中的 `replace<T, U>`。每个类型参数必须能从实参推断，重复出现的参数须取相同类型。形参也可写成 `vec[T]` 或 `map[T]`。按具体类型分别检查函数体并生成代码，未实例化的函数体也会检查未定义名称。类型实参最多嵌套 32 层。
- `vec[T]()` 创建空的动态数组。用 `push(v, x)` 追加、`pop(v)` 删除并返回末尾元素、`v[i]` 读写。空数组弹出和下标越界会报错。
- `map[T]()` 创建字符串键、值类型为 `T` 的映射。用 `m[key] = x;` 插入或替换，`has(m, key)` 判断键是否存在。读取不存在的键会报错。按字节比较，使用哈希索引。两种容器都支持嵌套、共享和 `len`。

```ebnf
declaration = "struct", ident, "{", [ param, { ",", param } ], "}"
            | "enum", ident, "{", ident, { ",", ident }, "}" ;
container   = ("vec" | "map"), "[", type, "]" ;
```

第 8 节的顶层项目也可写 `declaration`，函数名之后可加 `"<", ident, { ",", ident }, ">"`。类型增加 `float`、具名类型及 `container`。基本表达式增加小数与 `container, "(", ")"`，成员访问 `".", ident` 与下标同优先级。新增保留字为 `float`、`struct`、`enum`、`vec`、`map`。

## 12. 程序参数、文件与原生接口

`python -m naxos run app.nax --mode jit -- file.txt --verbose` 向程序传递两个参数。独立程序直接接受参数。新增内置函数如下。

| 调用 | 返回 | 语义 |
| --- | --- | --- |
| `argc()` | `int` | 参数个数，排除程序名 |
| `arg(i)` | `str` | 从零开始的第 i 个参数，越界报错 |
| `read_file(path)` | `str` | 二进制读取文件，上限 8 MiB |
| `write_file(path, data)` | `void` | 新建或覆盖文件，按原始字节写入 |
| `append_file(path, data)` | `void` | 新建文件或在末尾追加字节 |
| `collect()` | `void` | 主动回收不可达的动态分配 |

路径相对工作目录，不能含零字节。程序拥有宿主进程的读写权限，只运行可信程序。原生程序使用系统 C 运行时的窄字符路径和参数，Windows 上非 ASCII 字符受系统代码页限制。

新增关键字 `extern`。在顶层写 `extern fn ffi_sum(x: int, y: float) -> float;`，按普通函数调用。声明必须与 C 库的实际签名一致，如 `double ffi_sum(int64_t x, double y)`。只接受以 `ffi_` 开头的符号和固定参数列表。类型按下表映射。

| Naxos | C 类型 | 规则 |
| --- | --- | --- |
| `int` | `int64_t` | 参数或返回值 |
| `float` | `double` | 参数或返回值 |
| `bool` | `int32_t` | 参数为 0 或 1，返回非零表示真 |
| `str` | `const uint8_t *, int64_t` | 只作参数，展开为只读字节指针和字节长度，允许零字节 |
| `void` | `void` | 只作返回值 |

例如 `extern fn ffi_test(s: str, flag: bool) -> bool;` 对应 `int32_t ffi_test(const uint8_t *p, int64_t n, int32_t flag)`。字符串不保证有结束符，C 函数不能修改、释放或在调用后保存此指针。

用 `run` 或 `build` 的 `--lib PATH` 明确指定可信共享库。构建时链接此库，运行时仍需系统加载器能找到它。使用外部库时不复用增量构建结果。编译器不验证库的 ABI，错误声明或不可信库可能导致进程崩溃或执行任意代码。

**开发版内存规则**　64 MiB 为逻辑堆预算。分配将超出预算时先回收一次，再决定是否报错。所有活动调用帧中的引用寄存器都是根，包括尚未覆盖的临时值。引用经结构体、数组、映射及字符串切片保持有效。VM 使用 Python 管理实际内存并重算可达用量，原生运行时用非递归标记清扫，回收时不移动存活的对象。

开发版的 Python 前端在分词时即检查字符串转义。可用[自举前端](requirements.md#开发版自举前端)查看词法单元和语法树。

## 13. 泛型数据类型

用 `struct Box<T> { value: T }` 或 `enum Flag<T> { On, Off }` 声明。类型可嵌套，如 `Box<vec[int]>`。值表达式用双冒号区分比较运算，如 `Box::<int>(1)` 和 `Flag::<str>.On`。结构体也可以从字段推断，如 `Box(1)`。不同的实参产生不同的类型。

### 携带数据的枚举

用 `enum Event<T> { End, Value(T, str) }` 声明。构造时写 `Event::<int>.Value(1, "a")`。包含数据的枚举通过只读字段 `.tag` 取得从零开始的编号，不支持直接比较。

### 模式匹配与解构

`match` 对枚举表达式求值一次。各分支写作 `Value(x, y) => { ... }`，绑定只在分支内可见。下划线可忽略字段或匹配所有剩余成员。编译器检查穷尽性、重复项、绑定数量和返回路径。

### Option、Result 和可恢复读取

预定义 `Option<T>` 的 `Some(T)` 与 None、`Result<T,E>` 的 `Ok(T)` 与 `Err(E)`。后缀 ? 解包成功值，失败时从当前函数直接返回，要求返回同一类且错误类型相同。`try_read_file(path)` 返回 `Result<str,str>`，打开、读取失败或超过输入上限时返回 `Err("file read error")`。`read_file` 保持原有行为。

以下程序把解包后的整数捕获到闭包中，最终输出 `42`。

```naxos
fn twice(n: Option<int>) -> Option<int> {
    let value = n?;
    let apply = fn(x: int) -> int { return x + value; };
    return Option::<int>.Some(apply(value));
}

fn main() {
    match twice(Option::<int>.Some(21)) {
        Some(n) => { print(n); }
        None => { print("empty"); }
    }
}
```

### 函数值与高阶函数

函数类型写成 `fn(int, int) -> int`，也可以返回 void。普通函数可作为参数、局部值、容器元素或返回值。通过局部名字调用。泛型函数和外部函数可用普通函数包装。

### 匿名函数与闭包

形如 `fn(x:int) -> int { return x + delta; }` 的表达式创建闭包。捕获创建时的绑定值，在闭包内为只读，引用类型仍共享对象。可跨作用域返回，环境由垃圾回收器管理。

### 结构体方法与接口约束

在 `impl Item` 内声明 `fn size(self:Item) -> int { ... }`，调用 `item.size()`。`trait Sized { fn size(self:Self) -> int; }` 声明接口。`fn count<T:Sized>(x:T) -> int { return x.size(); }` 在实例化时按方法签名检查接口并静态分派。当前 impl 用于非泛型结构体。

### 模块别名与可见性

使用 `import "lib.nax" as lib;` 后可调用 `lib::run()`。此模式下文件内的函数、结构体、枚举和接口默认私有，公开声明加 `pub`。别名导入写在引用之前。旧式导入保留扁平名称空间，同一文件不能混用两种方式。

### 映射删除和遍历、UTF-8 长度与数值转换

`remove(m,key)` 返回是否删除。`for key in m` 按插入顺序遍历，进入循环时固定长度。删除会移动后续条目，避免遍历时删除。`rune_count(s)` 统计有效 UTF-8 中的码点数，按非续字节计数。`to_float(n)` 转为双精度，`to_int(x)` 向零截断，超范围时报错。

### 基础标准库与测试框架

导入格式为 `import "std/string.nax" as s;`。string 提供 trim、split、join、replace、chars，math 提供 min、max、clamp、sqrt、power，convert 提供 parse_int，collections 提供 sort、keys、transform，fs 提供 read_text、write_text 和 append_text，test 提供 equal。`naxos test [文件或目录] [--mode vm|jit|aot]` 递归查找 `*_test.nax`。每个无参数且返回 bool 的 `test_` 函数独立运行，测试文件不写 main。失败或没有测试时返回非零。自举工具从仓库根目录运行。

### 字节码优化与模块级增量构建

`-O1` 及以上在字节码阶段折叠整数与布尔常量、简化分支并移除不可达指令，`-O0` 保留原始清单。`build --incremental` 将目标文件与校验信息保存在产物旁的 `.nax-objects` 目录中。缓存键覆盖模块的类型化指令、调用签名、工具链与选项，命中时打印 `reuse`。仅使用可信的本地构建目录。外部库仍禁用缓存。

### 自举前端接入完整工具链

check、run、emit、build、test、pkg lock 均接受 `--bootstrap COMPILER`。仅传入可信的本机编译器。共享驱动处理本地包与锁文件，Naxos 前端生成寄存器指令，两种前端共用 VM、LLVM、调试行表、优化和模块缓存。独立自举链的边界见 [自举手册](../bootstrap/README.md)。

### 格式化、交互会话与语言服务器

`fmt PATH` 递归格式化 .nax，保留注释并核对词法单元，`--check` 只检查。repl 用 VM 保存绑定，支持多行函数与块。语句写分号，表达式直接回显，`:reset` 清空会话，`:quit` 退出。会话只接受内存源码，不能导入文件。lsp 使用标准输入输出与 UTF-16 位置，支持全文同步、发布诊断、当前文件顶层符号、定义跳转、悬停、补全和格式化。

### 泛型分隔符与声明检查

类型末尾的右尖括号可紧跟赋值符号，表达式中的大于等于运算保持不变。泛型模板声明时检查值和函数名的词法作用域，依赖类型参数的检查在实例化时进行。

### 文件级常量与类型别名

写 type Count = int 和 const SIZE: Count = 6 * 7，声明均以分号结束。定义在当前文件内从声明后生效。支持标量字面量、先前常量和整数算术表达式，编译期间计算并拒绝除零。

### 元组、多返回值与解构

元组类型写作 (int,str)，函数可返回 (n,s)。let (a,b) = pair() 顺序解构，_ 跳过字段。对已有可变变量写 (a,b) = (b,a) 即可交换，右侧只求值一次。

### 数组字面量、切片和带索引遍历

[1,2,3] 推断为 vec[int]，空向量继续用 vec[T]()。v[lo..hi] 使用半开区间，对向量与定长数组返回浅拷贝，对字符串按字节切片。for i,x in v 同时取得下标与元素。

### 位运算、进制与科学计数法

整数支持 0b、0o、0x 前缀和 &、|、^、~、<<、>>。移位量取低 6 位，右移保留符号。浮点数可写 1e3、2.5E-1。

### 固定位宽数值

i8、i16、i32、i64、u8、u16、u32、u64、f32 和 f64 既是类型也是显式转换函数。同类型参与运算，整数按位宽回绕。浮点转整数先检查有符号 64 位范围再截断，f32 每次运算舍入。to_int 和 to_float 转回默认数值类型。

### 泛型方法与组合约束

用 impl<T> Box<T> 为所有实例定义方法。接收者参数按声明顺序一一对应。T:Read+Show 要求同时满足两组方法签名，包括 Self 的替换。

### 匹配守卫和闭包连用

match 对 int、str 和 bool 支持字面量模式，最后用 _ 兜底。枚举和字面量分支均可在 => 前加 if 条件，可引用模式绑定。有守卫的分支不计入穷尽检查。函数返回的闭包和容器里的函数可以直接调用。

### 自定义键与集合

std/collections.nax 提供有序 Map<K,V>、Set<K> 和双栈 Queue<T>。构造时传入相等函数，如 c::Map(vec[int](),vec[str](),eq)。前两者保持插入顺序，查找为线性时间。字符串键的内置 map[V] 仍使用哈希表。get 和 dequeue 返回 Option。

### 字符、UTF-8 与插值

单引号字符如 '中' 的类型为 char。stringify 可将 char、int 和 str 转成字符串。f"你好 {name}" 插入同一作用域的变量。std/unicode.nax 提供严格 UTF-8 encode 和 decode，错误返回 None。byte_str 取参数低八位构造原始字节。

### 捕获运行时错误和追踪调用点

attempt 接收无参数且有返回值的函数，成功得到 Ok(value)，运行时错误得到 Err(reason)。它可以嵌套，保留之前发生的写操作。trace_calls(true) 让未捕获错误按调用顺序从内向外列出源码位置。编译错误、外部库进程崩溃与捕获前的分配失败不在保护范围。

### 六个基础模块的扩展

math 增加 gcd、取整与均值，string 支持查找、前后缀和 ASCII 大小写，convert 支持布尔解析和 2 到 36 进制格式化。collections 增加 filter、fold、reverse。fs 增加按行读取与可恢复写入。test 增加浮点容差与运行时错误断言。

### 系统库、时间、路径和随机数

std/time.nax 提供 Unix 毫秒、单调时钟与休眠，std/os.nax 读取环境、参数和工作目录。使用系统库前执行 naxos host -o host.so，run 或 build 时显式传 --lib ./host.so（Windows 使用 host.dll）。需要 C11 编译器。std/path.nax 使用 / 做词法路径解析，std/random.nax 生成可重复的模拟数据，两者无需系统库。

### JSON

std/json.nax 的 parse 和 stringify_json 返回 Option。Value 覆盖六种 JSON 值，Number 保留原始数字文本。支持 Unicode 转义与代理对，拒绝非法 UTF-8、重复键、非法数字和超过 96 层的嵌套。

### 二进制流与文件系统

std/filesystem.nax 使用可选 host 库，支持 r、w、a、r+，显式 close，seek/tell/flush，目录枚举、创建与删除，元数据、复制与重命名。最多同时打开 64 个流。单次 read 和目录名总量上限为 64 KiB。读取到末尾返回 Some(空串)，出错返回 None。copy 使用整文件读取上限。

### 远程依赖与版本约束

naxos pkg add util https://example.org/util.git --version ^1.2.3 选择最新兼容的稳定标签并在 naxos.json 固定提交。支持精确版本、^、~、* 和 file URI。pkg fetch 恢复固定版本，pkg update 重新求解直接依赖。仅导出普通 .nax 源文件，编译离线进行。导入图仍可通过 pkg lock 和 --locked 验证。

### SSA 与数据流分析

emit --kind ssa 输出带类型的 SSA、基本块边及活跃寄存器。先移除不可达块，按不动点求支配与活跃信息，在多前驱块为活跃输入添加 φ，再补齐回边。允许冗余 φ。-O0 可查看常量折叠前的版本。

### 三级优化

-O3 对小型无副作用叶函数内联，将直接尾递归的有值返回改写为参数并行赋值和回跳，并把不会触发错误的循环不变量移到已有前置块。被消除的调用不占用调用深度或出现在错误栈中。

### GC 活跃根与资源配置

VM 收集时只计入当前指令活跃的根，LLVM 生成的程序在最后一次使用后清除影子栈槽。run、build、emit 接受 --heap-limit、--input-limit（字节）和 --max-depth（帧数）。默认 64 MiB、8 MiB 和 256 帧。这些是语言运行时的逻辑限制，原生调用还受系统栈大小约束。

### 独立字节码 NXB v1

emit demo.nax --kind nxb -o demo.nxb 生成带版本和 SHA-256 完整性校验的程序，run demo.nxb 在 VM 中直接运行，保留类型、资源上限和源位置。加载时检查指令、寄存器、跳转、入口与初始化。只运行可信程序，校验和不能认证作者，VM 仍可访问文件系统。v1 不载入外部库。

### 独立自举与跨目标生成

sh bootstrap/standalone.sh build/naxc 通过仓库内 C 种子完成两代自举与 IR 比较。emit 的 --target 支持 x86_64 和 AArch64 Linux 目标的 LLVM、汇编和对象文件。用独立编译器链接其他 Linux 目标时需要配套 sysroot，见 bootstrap/README.md。

### 静态检查、API 文档和编辑器

lint FILE 或目录检查未使用、遮蔽和多余 mut，以下划线开头的变量可显式忽略。doc FILE -o api.md 从声明和 /// 注释生成接口文档。LSP 支持同文件按词法作用域跳转、查找引用和保守重命名。

### VS Code 与虚拟机调试

editors/vscode 是本地 VS Code 扩展，提供高亮、语言服务器和调试适配器。naxos dap 支持按行断点、暂停、继续、步入、步出、单步、调用栈与局部值预览。使用无优化 VM，标准输入为空，不加载外部库。

### TCP 网络库

std/net.nax 使用可选 host 库，提供 TCP 客户端、仅绑定本机回环地址的监听器、端口查询、收发超时与定长读取。端口 0 申请空闲端口。receive 返回 Some(空串) 表示连接关闭，错误返回 None。单次读取上限 65536 字节，使用后显式 close。连接和 accept 为阻塞调用，不提供 TLS。

### 多线程分叉和汇合

fork_join(worker, a, b) 在工作线程和调用线程分别执行 worker(a) 和 worker(b)，完成后按输入顺序返回二元组。worker 必须是独立的 fn(int)->int 叶函数，仅使用整数和布尔值、无陷阱运算与控制流，不能捕获环境、读写共享堆或调用其他函数。原生后端用 POSIX 或 Windows 线程。VM 使用 Python 工作线程，CPU 密集任务仍受 GIL 限制。

### 协程与协作式异步运行时

async fn f(x:int)->int 创建惰性 Task<int>，await task 取得并缓存结果。函数外层的 yield; 挂起一次，let x = await child; 保存子任务并在后续轮次轮询。其余表达式中的 await 同步驱动到完成。标准库 std/tasks.nax 提供轮询式 join、gather 和 race。跨挂起点捕获的局部变量服从闭包快照规则，需共享修改时用记录。当前要求显式返回类型，yield 只能出现在异步函数最外层，阻塞 I/O 会阻塞当前调度线程。
