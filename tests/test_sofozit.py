import pathlib
import subprocess
import tempfile
import unittest

import sofozit


ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_source(source: str, filename: str = "program.sof") -> str:
    with tempfile.TemporaryDirectory() as temp:
        root = pathlib.Path(temp)
        path = root / filename
        path.write_text(source, encoding="utf-8")
        executable = root / "program"
        sofozit.build(path, executable)
        return subprocess.check_output([str(executable)], text=True)


class CompilerTests(unittest.TestCase):
    def test_emits_llvm_ir(self):
        ir_source = sofozit.compile_source('''
fn main() -> i32 {
    let answer: i32 = 6 * 7;
    println(answer);
    return 0;
}
''')
        self.assertIn("define i32 @main()", ir_source)
        self.assertIn("call i32 (i8*, ...) @printf", ir_source)
        self.assertNotIn("#include", ir_source)

    def test_rejects_assignment_to_immutable(self):
        with self.assertRaisesRegex(sofozit.SofozitError, "immutable"):
            sofozit.compile_source('''
fn main() -> i32 {
    let value: i32 = 1;
    value = 2;
    return 0;
}
''')

    def test_rejects_missing_return(self):
        with self.assertRaisesRegex(sofozit.SofozitError, "may finish without returning"):
            sofozit.compile_source('''
fn value(flag: bool) -> i32 {
    if flag { return 1; }
}
fn main() -> i32 { return 0; }
''')

    def test_rejects_unknown_type(self):
        with self.assertRaisesRegex(sofozit.SofozitError, "unknown type"):
            sofozit.compile_source('''
fn main() -> i32 {
    let value: Widget = Widget();
    return 0;
}
''')

    def test_build_and_run(self):
        self.assertEqual(run_source('''
fn main() {
    println("hello, Sofozit");
}
'''), "hello, Sofozit\n")

    def test_functions_booleans_and_integer_widening(self):
        self.assertEqual(run_source('''
fn double(value: i32) -> i64 {
    return value * 2;
}
fn main() -> i32 {
    let answer: i64 = double(21);
    let ready: bool = answer == 42;
    println(ready);
    return 0;
}
'''), "true\n")

    def test_short_circuit_and_string_comparison(self):
        self.assertEqual(run_source('''
fn side_effect() -> bool {
    println("should not print");
    return true;
}
fn main() -> i32 {
    let value: bool = false && side_effect();
    println(value);
    if "alpha" < "beta" {
        println("ordered");
    }
    return 0;
}
'''), "false\nordered\n")

    def test_arrays_indexing_len_and_repeat(self):
        self.assertEqual(run_source('''
fn main() -> i32 {
    let mut scores: [i32; 4] = [1, 2, 3, 4];
    scores[0] = 10;
    println(len(scores));
    for value in scores {
        print(value);
        print(" ");
    }
    println(0);
    let zeros: [f64; 3] = [0.0; 3];
    print(zeros[2]);
    println("");
    return 0;
}
'''), "4\n10 2 3 4 0\n0\n")

    def test_rejects_wrong_array_size(self):
        with self.assertRaisesRegex(sofozit.SofozitError, "expects 3 elements"):
            sofozit.compile_source('''
fn main() -> i32 {
    let values: [i32; 3] = [1, 2];
    return 0;
}
''')

    def test_structs_and_field_assignment(self):
        self.assertEqual(run_source('''
struct Vec2 { x: f64, y: f64 }
fn magnitude(v: Vec2) -> f64 {
    return sqrt(v.x * v.x + v.y * v.y);
}
fn main() -> i32 {
    let mut point: Vec2 = Vec2(3.0, 4.0);
    println(magnitude(point));
    point.y = 12.0;
    println(point.y);
    return 0;
}
'''), "5\n12\n")

    def test_for_range_loop(self):
        self.assertEqual(run_source('''
fn main() -> i32 {
    let mut total: i32 = 0;
    for i in 0..5 {
        total += i;
    }
    println(total);
    return 0;
}
'''), "10\n")

    def test_imports_and_extern_ffi(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            (root / "numbers.sof").write_text("fn triple(x: i32) -> i32 { return x * 3; }")
            (root / "program.sof").write_text('''
use "numbers.sof";
extern fn atoi(text: str) -> i32;

fn main() -> i32 {
    let number: i32 = atoi("21");
    println(triple(number));
    return 0;
}
''')
            executable = root / "program"
            sofozit.build(root / "program.sof", executable)
            result = subprocess.check_output([str(executable)], text=True)
            self.assertEqual(result, "63\n")

    def test_constants_and_hex_literals(self):
        self.assertEqual(run_source('''
const KEY_A: i32 = 0x41;
const TITLE: str = "Sofozit";

fn main() -> i32 {
    println(KEY_A);
    println(TITLE);
    return 0;
}
'''), "65\nSofozit\n")

    def test_rejects_constant_assignment(self):
        with self.assertRaisesRegex(sofozit.SofozitError, "constant"):
            sofozit.compile_source('''
const LIMIT: i32 = 10;
fn main() -> i32 {
    LIMIT = 5;
    return 0;
}
''')

    def test_raylib_library_emits_declarations(self):
        source = (ROOT / "examples" / "raylib_game.sof").read_text(encoding="utf-8")
        ir = sofozit.compile_source(source, ROOT / "examples")
        self.assertIn("declare void @InitWindow(i32, i32, i8*)", ir)
        self.assertIn("declare i32 @WindowShouldClose()", ir)

    def test_examples_compile(self):
        for path in (ROOT / "examples" / "game.sof", ROOT / "examples" / "ai.sof",
                     ROOT / "examples" / "raylib_game.sof"):
            with self.subTest(path=path.name):
                sofozit.compile_source(path.read_text(encoding="utf-8"), path.parent)


if __name__ == "__main__":
    unittest.main()
