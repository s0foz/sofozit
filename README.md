# Sofozit

Sofozit is a small, statically typed language built for two things: **fast, native game code** and **practical AI/math code**. The compiler is written in Python and emits **LLVM IR directly** — it never translates your program into C. Clang then turns that IR into an optimized native executable.

> **Status:** experimental v0.2. The language has scalar and compound types, functions, structs, fixed arrays, loops, modules, constants, and C FFI. It is not yet a full game engine or a replacement for Python's ML stack.

## Install and run

Requirements: Python 3.9+ and Clang (with LLVM IR support).

```sh
# From the repository: run a program with no install step
./sof examples/game.sof

# Or make `sof` available on your PATH
python3 -m pip install .
sof examples/ai.sof
```

Other commands:

```sh
./sof build examples/game.sof -o game     # native executable
./sof run examples/ai.sof                 # compile and run
./sof emit-llvm examples/ai.sof > ai.ll   # inspect generated LLVM IR
./sof build examples/raylib_game.sof -o raylib_game -lraylib
```

Pass `-l`/`-L` to link native libraries (repeatable). `-O0` through `-O3` controls optimization, default `-O2`.

## Language at a glance

```sofozit
# Comments start with # (or //)
const GRAVITY: f64 = 9.81;

struct Vec2 {
    x: f64,
    y: f64,
}

fn step(pos: Vec2, velocity: Vec2, dt: f64) -> Vec2 {
    let mut next: Vec2 = pos;
    next.x += velocity.x * dt;
    next.y += velocity.y * dt;
    return next;
}

fn main() -> i32 {
    let mut positions: [f64; 5] = [0.0; 5];
    let pos: Vec2 = Vec2(0.0, 0.0);
    let velocity: Vec2 = Vec2(1.0, GRAVITY);

    for i in 0..len(positions) {
        let next: Vec2 = step(pos, velocity, 0.016);
        positions[i] = next.x;
    }
    for value in positions {
        println(value);
    }
    return 0;
}
```

- **Types:** `i32`, `i64`, `f64`, `bool`, `str`, fixed arrays `[T; N]`, and user structs.
- **Functions:** typed parameters, return types, recursion, forward references.
- **Variables:** `let name: T = ...` is immutable; `let mut name: T = ...` can be reassigned.
- **Control flow:** `if`/`else`, `while`, `for i in 0..n`, `for item in array`, `return`, `&&`/`||` with short-circuiting.
- **Operators:** `+ - * / %`, comparisons, `!`, and compound assignment `+= -= *= /=`.
- **Builtins:** `print`, `println`, `len`, `sin`, `cos`, `sqrt`, `abs`, `exp`, `tanh`, `min`, `max`.
- **Modules:** `use "path.sof";` merges another file's functions, structs, externs, and constants.
- **FFI:** `extern fn name(...) -> T;` declares a C symbol; link it with `-l`.
- **Literals:** decimal and `0x` hex integers, floats, strings with escapes, `true`/`false`.

See [docs/language-reference.md](docs/language-reference.md) for the full syntax.

## Libraries and examples

| File | Purpose |
| --- | --- |
| `libs/ai.sof` | Vector math, activations, linear-model training with gradient descent. |
| `libs/raylib.sof` | C ABI declarations for raylib 5.x. |
| `examples/game.sof` | Fixed-step 2D simulation using structs, arrays, and loops. |
| `examples/ai.sof` | Trains a linear model and reports error and predictions. |
| `examples/raylib_game.sof` | Windowed game with keyboard input (requires raylib). |

Guides: [AI with Sofozit](docs/ai.md) and [Game development](docs/games.md).

## Project layout

```
sofozit.py      lexer, parser, CLI, native build driver
sof_backend.py  type checker and LLVM IR emitter
libs/           reusable .sof libraries
examples/       runnable programs
tests/          unittest suite
docs/           language and topic guides
editors/vscode/ VS Code syntax highlighting extension
```

## Development

```sh
python3 -m unittest discover -s tests -v
```

A ready-to-use GitHub Actions workflow is included as `docs/ci.yml.example`. Copy it to `.github/workflows/ci.yml` to run the unit tests and build the examples on every push and pull request. Creating workflow files requires a GitHub token with `workflow` scope; if your token does not have it, add the file through GitHub's web interface instead. The VS Code extension in `editors/vscode/` can be installed with `code --install-extension editors/vscode`.

## Current limits

- Arrays are fixed-size and part of the type; no dynamic arrays or slices yet.
- No generics, closures, garbage collection, or classes. Structs hold data only.
- Numeric narrowing is rejected; widening (`i32` → `i64`/`f64`) is inserted automatically.
- `len` works on arrays and strings. Strings are immutable C strings.
- No bounds checking on array indexing yet.
- FFI declarations must match the C ABI; C `bool` is best declared as `i32` and compared to `0`.

## Roadmap

Dynamic arrays and slices, string manipulation, enums/pattern matching, a package manager for `.sof` libraries, Python interop for production ML, and more complete graphics/audio bindings.
