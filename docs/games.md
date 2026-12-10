# Game development with Sofozit

Sofozit compiles to native code, so tight simulation loops run without a VM. There are two ways to build a game today: a pure-Sofozit simulation you can run in the terminal, or a windowed game using native libraries through `extern fn`.

## Pure Sofozit simulation

`examples/game.sof` models a moving player with a `Vec2`-style struct, an array of position history, and fixed time steps:

```sofozit
struct Player { x: f64, y: f64, vx: f64 }

fn step(player: Player, dt: f64, dt2: f64) -> Player {
    let mut next: Player = player;
    next.x += next.vx * dt;
    if next.x > 1.0 {
        next.x = 1.0;
        next.vx = -next.vx;
    }
    next.y += dt2;
    return next;
}
```

Run it with `./sof examples/game.sof`.

## Windowed games with raylib

`libs/raylib.sof` declares the C ABI for a small subset of raylib 5.x: window setup, drawing, text, circles, rectangles, and key input. Import it and link raylib:

```sofozit
use "../libs/raylib.sof";

fn main() -> i32 {
    InitWindow(800, 450, "Hello from Sofozit");
    SetTargetFPS(60);
    while WindowShouldClose() == 0 {
        BeginDrawing();
        ClearBackground(0x181818FF);
        DrawText("Hello", 20, 20, 24, 0xFFFFFFFF);
        EndDrawing();
    }
    CloseWindow();
    return 0;
}
```

```sh
./sof build my_game.sof -o my_game -lraylib
```

Install raylib with your package manager first (for example `brew install raylib` on macOS or `apt install libraylib-dev` on Ubuntu). If the library lives somewhere nonstandard, add `-L/path/to/lib`.

`examples/raylib_game.sof` is a complete movable-circle demo.

## FFI rules

- Declare exactly: `extern fn Name(args) -> ret;`. The linker looks up `Name` verbatim.
- Pass strings as `str` (`i8*`), integers as `i32`/`i64`, floats as `f64`.
- C `bool` is one byte, while Sofozit `bool` is `i1`. Declare C predicates as returning `i32` and compare with `== 0` / `== 1`, as the raylib library does.
- Colors in the raylib example are `0xRRGGBBAA` integer literals.

## Useful patterns

- **Fixed timestep:** accumulate elapsed time and call your `step` function at a constant `dt`.
- **Arrays for state:** `[f64; N]` holds particle positions or scores; `for value in array` updates them.
- **Structs for entities:** group position, velocity, and health into one value and return updated copies from update functions.
- **Constants:** define key codes, colors, and tuning values once with `const`.

## Limits

No pointer arithmetic, no dynamic allocation, no closures, and no `break`/`continue` yet. Array indexing is not bounds-checked. Use fixed-size arrays and explicit loops for now.
