import pathlib
import subprocess
import tempfile
import unittest

import sofozit


ROOT = pathlib.Path(__file__).resolve().parents[1]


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

    def test_build_and_run(self):
        with tempfile.TemporaryDirectory() as temp:
            source = pathlib.Path(temp) / "hello.sof"
            source.write_text('''
fn main() {
    println("hello, Sofozit");
}
''')
            executable = pathlib.Path(temp) / "hello"
            sofozit.build(source, executable)
            result = subprocess.run([str(executable)], check=True, text=True, capture_output=True)
            self.assertEqual(result.stdout, "hello, Sofozit\n")

    def test_functions_booleans_and_integer_widening(self):
        with tempfile.TemporaryDirectory() as temp:
            source = pathlib.Path(temp) / "features.sof"
            source.write_text('''
fn double(value: i32) -> i64 {
    return value * 2;
}
fn main() -> i32 {
    let answer: i64 = double(21);
    let ready: bool = answer == 42;
    println(ready);
    return 0;
}
''')
            executable = pathlib.Path(temp) / "features"
            sofozit.build(source, executable)
            result = subprocess.run([str(executable)], check=True, text=True, capture_output=True)
            self.assertEqual(result.stdout, "true\n")

    def test_short_circuit_and_string_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            source = pathlib.Path(temp) / "logic.sof"
            source.write_text('''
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
''')
            executable = pathlib.Path(temp) / "logic"
            sofozit.build(source, executable)
            result = subprocess.run([str(executable)], check=True, text=True, capture_output=True)
            self.assertEqual(result.stdout, "false\nordered\n")

    def test_examples_compile(self):
        for path in (ROOT / "examples" / "game.sof", ROOT / "examples" / "ai.sof"):
            with self.subTest(path=path.name):
                sofozit.compile_source(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
