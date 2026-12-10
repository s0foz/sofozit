# Sofozit language reference (v0.2)

Sofozit source files use the `.sof` extension. A program is a sequence of top-level declarations: `const`, `struct`, `extern fn`, `use`, and `fn`. Execution begins at `fn main`, which takes no parameters and may return `i32` or nothing.

## Lexical structure

- Comments: `# ...` or `// ...` to end of line.
- Whitespace is insignificant; statements end with `;`.
- Integers: `42`, `0xFF`. Floats: `0.5`, `1.0`.
- Strings: `"hello\n"`, with C-style escapes.
- Keywords: `fn`, `let`, `mut`, `if`, `else`, `while`, `for`, `in`, `return`, `struct`, `extern`, `const`, `use`, `true`, `false`.
- Identifiers: letters and `_`, followed by letters, digits, or `_`.

## Types

| Type | Meaning |
| --- | --- |
| `i32`, `i64` | Signed 32/64-bit integers |
| `f64` | 64-bit float |
| `bool` | Boolean (`true`, `false`) |
| `str` | Immutable string (`i8*` in LLVM IR) |
| `void` | No value; only valid as a return type |
| `[T; N]` | Fixed array of `N` elements of type `T` |
| `Name` | A declared struct type |

Widening is automatic for `i32` → `i64` and `i32`/`i64` → `f64`. Narrowing is rejected at compile time.

## Declarations

### Functions

```sofozit
fn clamp(value: f64, low: f64, high: f64) -> f64 {
    if value < low { return low; }
    if value > high { return high; }
    return value;
}
```

Functions may call each other regardless of declaration order. Parameters are immutable. A non-`void` function must return on every path. `main` is special: it takes no parameters, and a bare `return;` is compiled as `return 0`.

### Constants

```sofozit
const MAX_HEALTH: i32 = 100;
const TITLE: str = "Sofozit";
```

Constants must be literal numbers, strings, or booleans. They are substituted at compile time and cannot be assigned to.

### Structs

```sofozit
struct Vec2 { x: f64, y: f64 }
```

Construct with a positional call: `Vec2(1.0, 2.0)`. Read fields with `point.x`. Write fields with `point.y = 3.0;` when the base variable is `let mut`. Structs are values: passing one to a function copies it.

### Imports

```sofozit
use "../libs/ai.sof";
```

Paths are relative to the importing file. Imports merge functions, structs, externs, and constants. Cycles are an error. Imported files need not define `main`.

### External functions

```sofozit
extern fn atoi(text: str) -> i32;
```

Declares a C symbol. The name must match the linker symbol exactly. Link the library with `./sof build program.sof -o program -lfoo`.

## Statements and expressions

### Variables

```sofozit
let health: i32 = 100;        # immutable
let mut score: i64 = 0;       # mutable
score += 10;
```

Redeclaring a name in the same scope is an error. Shadowing in a nested block is allowed. Assignment targets may be variables, array elements (`scores[i] = 3;`), or struct fields (`player.x = 1.0;`).

### Arrays

```sofozit
let values: [f64; 4] = [1.0, 2.0, 3.0, 4.0];
let zeros: [f64; 8] = [0.0; 8];
let n: i64 = len(values);
let first: f64 = values[0];
```

Array literals are allowed anywhere an expression is allowed. The size is part of the type and must match exactly. `len` returns `i64`. Indexing uses `i32` or `i64` values. Bounds are not checked at runtime yet.

### Control flow

```sofozit
if condition {
    ...
} else {
    ...
}

while condition { ... }

for i in 0..10 { ... }          # exclusive integer range
for item in values { ... }      # array iteration
```

Range bounds must be integers. The loop variable is immutable and is `i32` when both bounds are `i32`, otherwise `i64`. Array iteration gives an immutable binding of the element type. `break` and `continue` are not implemented yet.

### Operators

Precedence, highest first: unary `-` and `!`; `* / %`; `+ -`; comparisons; `== !=`; `&&`; `||`.

- `&&` and `||` short-circuit.
- Arithmetic works on numeric types; `%` requires integers.
- Strings support all comparison operators via C `strcmp`.
- `!` requires `bool`.

### Builtins

| Builtin | Signature |
| --- | --- |
| `print(v)`, `println(v)` | Print a `str`, `bool`, integer, or `f64`. `println` adds a newline. |
| `len(v)` | Length of an array or string, as `i64`. |
| `sin`, `cos`, `sqrt`, `abs`, `exp`, `tanh` | `f64 -> f64` |
| `min`, `max` | `(f64, f64) -> f64` |

## Compilation model

`sof` parses source, checks types, and emits textual LLVM IR. Clang compiles that IR to native machine code with `-O2` by default. Inspect the IR with:

```sh
./sof emit-llvm examples/game.sof
```

The compiler is `sofozit.py` (lexer/parser/CLI) and `sof_backend.py` (type checker/IR emitter). Generated code calls only libc and math functions unless you declare externs yourself.
