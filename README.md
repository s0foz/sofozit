# Sofozit

Sofozit is a small, statically typed programming language designed around two goals: native-speed code for games, and a clean foundation for AI/data workloads. The custom compiler parses and type-checks `.sof` source, generates LLVM IR directly (not C), and uses LLVM/Clang to produce a native executable.

> **Status:** experimental v0.1. The compiler, scalar types, functions, control flow, and math/printing built-ins work. This is a starting point, not yet a full game engine or an AI ecosystem.

## Quick start

Requirements: Python 3 and Clang (with LLVM IR support).

```sh
./sof examples/game.sof                 # compile and run
./sof build examples/game.sof -o game  # create a native executable
./game
./sof emit-llvm examples/ai.sof > ai.ll
```

The `sof` launcher runs a `.sof` program by default. To type `sof` without `./`, add this project directory to your PATH (for the current terminal: `export PATH="$PWD:$PATH"`). `SOFOZIT_CC` can select a Clang command, such as `SOFOZIT_CC="clang -target ..."`.

## Language tour

```sofozit
fn clamp(value: f64, low: f64, high: f64) -> f64 {
    if value < low {
        return low;
    } else {
        if value > high {
            return high;
        } else {
            return value;
        }
    }
}

fn main() -> i32 {
    let mut x: f64 = 0.0;
    while x < 3.0 {
        println(sin(x));
        x = x + 0.5;
    }
    return 0;
}
```

### Current features

- Types: `i32`, `i64`, `f64`, `bool`, `str`, and `void` return types.
- Functions with typed parameters and return values.
- Immutable `let` bindings and mutable `let mut` bindings.
- `if`/`else`, `while`, `return`, and arithmetic/comparison/logical operators.
- `print`/`println` for strings, booleans, integers, and floats.
- Math functions: `sin`, `cos`, `sqrt`, `abs`, `min`, and `max`.
- Direct LLVM IR generation and native compilation with `-O2` by default; choose `-O0` through `-O3` with `build -O`.

Comments start with `#` or `//`. Statements end in `;`. A program starts at `fn main() -> i32`.

## Direction

The compiler targets LLVM IR to produce optimized native code without translating Sofozit into C. Near-term language work should add fixed/dynamic arrays, structs, modules, an FFI/package story, and bindings to Python-based AI tooling (so users can combine native kernels with the Python ML ecosystem). The current AI example demonstrates a training loop, but does not claim to replace Python's mature AI libraries yet.
