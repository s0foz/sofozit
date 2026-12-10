"""Direct LLVM IR backend for the Sofozit compiler (no C source generation)."""
from __future__ import annotations

import json
from typing import Any

from sofozit import BUILTINS, SofozitError


IR_TYPES = {"i32": "i32", "i64": "i64", "f64": "double", "bool": "i1", "str": "i8*", "void": "void"}


class LLVMCompiler:
    def __init__(self, functions: list[dict[str, Any]]):
        self.functions: dict[str, dict[str, Any]] = {}
        self.lines: list[str] = []
        self.scopes: list[dict[str, tuple[str, bool, str]]] = []
        self.temp = 0
        self.label = 0
        self.terminated = False
        self.current_block_label = ""
        self.current_ret = "void"
        self.current_fn = ""
        self.local_slots: dict[int, str] = {}
        self.strings: dict[str, tuple[str, int]] = {}
        self.collect_strings({"kind": "string", "value": json.dumps("true")})
        self.collect_strings({"kind": "string", "value": json.dumps("false")})
        if "main" not in {f["name"] for f in functions}:
            raise SofozitError("program must define fn main()")
        for fn in functions:
            if fn["name"] in self.functions:
                raise SofozitError(f"function {fn['name']!r} is defined more than once")
            if fn["name"] in BUILTINS or fn["name"] in ("print", "println"):
                raise SofozitError(f"function name {fn['name']!r} is reserved")
            self.functions[fn["name"]] = fn
        if self.functions["main"]["params"]:
            raise SofozitError("fn main must not take parameters")
        for fn in functions:
            names = [name for name, _ in fn["params"]]
            if len(names) != len(set(names)):
                raise SofozitError(f"function {fn['name']!r} has duplicate parameters")
            if fn["ret"] != "void" and not self.always_returns(fn["body"]):
                raise SofozitError(f"function {fn['name']!r} may finish without returning {fn['ret']}")
            self.collect_strings(fn["body"])

    @staticmethod
    def always_returns(statements: list[dict[str, Any]]) -> bool:
        for st in statements:
            if st["kind"] == "return":
                return True
            if st["kind"] == "if" and st["no"] is not None:
                if LLVMCompiler.always_returns(st["yes"]) and LLVMCompiler.always_returns(st["no"]):
                    return True
        return False

    def collect_strings(self, node: Any) -> None:
        if isinstance(node, dict):
            if node.get("kind") == "string" and node["value"] not in self.strings:
                value = json.loads(node["value"])
                data = value.encode("utf-8") + b"\x00"
                name = f"@.str.{len(self.strings)}"
                self.strings[node["value"]] = (name, len(data))
            for value in node.values():
                self.collect_strings(value)
        elif isinstance(node, list):
            for value in node:
                self.collect_strings(value)
        elif isinstance(node, tuple):
            for value in node:
                self.collect_strings(value)

    def emit(self, line: str) -> None:
        self.lines.append("  " + line)

    def value(self, instruction: str) -> str:
        name = f"%t{self.temp}"
        self.temp += 1
        self.emit(f"{name} = {instruction}")
        return name

    def new_label(self, prefix: str) -> str:
        name = f"{prefix}.{self.label}"
        self.label += 1
        return name

    def label_line(self, name: str) -> None:
        self.lines.append(f"{name}:")
        self.current_block_label = name
        self.terminated = False

    @staticmethod
    def ir_type(typ: str) -> str:
        return IR_TYPES[typ]

    @staticmethod
    def compatible(expected: str, actual: str) -> bool:
        return expected == actual or (expected == "i64" and actual == "i32") or (expected == "f64" and actual in ("i32", "i64"))

    def lookup(self, name: str) -> tuple[str, bool, str]:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise SofozitError(f"unknown variable {name!r}")

    def cast(self, value: str, actual: str, expected: str) -> str:
        if actual == expected:
            return value
        if not self.compatible(expected, actual):
            raise SofozitError(f"cannot convert {actual} to {expected}")
        op = "sitofp" if expected == "f64" else "sext"
        target = self.ir_type(expected)
        source = self.ir_type(actual)
        return self.value(f"{op} {source} {value} to {target}")

    def string_ptr(self, token: str) -> str:
        name, size = self.strings[token]
        return self.value(f"getelementptr inbounds [{size} x i8], [{size} x i8]* {name}, i64 0, i64 0")

    def expr(self, node: dict[str, Any]) -> tuple[str, str]:
        kind = node["kind"]
        if kind == "number":
            val = node["value"]
            if "." not in val:
                return val, "i32"
            return format(float(val), ".17e"), "f64"
        if kind == "string":
            return self.string_ptr(node["value"]), "str"
        if kind == "bool":
            return ("true" if node["value"] == "true" else "false"), "bool"
        if kind == "name":
            typ, _, ptr = self.lookup(node["value"])
            return self.value(f"load {self.ir_type(typ)}, {self.ir_type(typ)}* {ptr}"), typ
        if kind == "unary":
            val, typ = self.expr(node["value"])
            if node["op"] == "!":
                if typ != "bool":
                    raise SofozitError("operator '!' requires bool")
                return self.value(f"xor i1 {val}, true"), "bool"
            if typ not in ("i32", "i64", "f64"):
                raise SofozitError("unary '-' requires a number")
            if typ == "f64":
                return self.value(f"fneg double {val}"), typ
            return self.value(f"sub {self.ir_type(typ)} 0, {val}"), typ
        if kind == "binary":
            left, lt = self.expr(node["left"])
            op = node["op"]
            if op in ("&&", "||"):
                if lt != "bool":
                    raise SofozitError(f"operator {op!r} requires bool operands")
                left_block = self.current_block_label
                rhs_label = self.new_label("logic.rhs")
                end_label = self.new_label("logic.end")
                if op == "&&":
                    self.emit(f"br i1 {left}, label %{rhs_label}, label %{end_label}")
                    short_value = "false"
                else:
                    self.emit(f"br i1 {left}, label %{end_label}, label %{rhs_label}")
                    short_value = "true"
                self.terminated = True
                self.label_line(rhs_label)
                right, rt = self.expr(node["right"])
                if rt != "bool":
                    raise SofozitError(f"operator {op!r} requires bool operands")
                rhs_block = self.current_block_label
                self.emit(f"br label %{end_label}")
                self.terminated = True
                self.label_line(end_label)
                return self.value(f"phi i1 [ {short_value}, %{left_block} ], [ {right}, %{rhs_block} ]"), "bool"
            right, rt = self.expr(node["right"])
            if op in ("==", "!=", "<", "<=", ">", ">="):
                if not self.compatible(lt, rt) and not self.compatible(rt, lt):
                    raise SofozitError(f"cannot compare {lt} and {rt}")
                if lt == "str" and rt == "str":
                    comparison = self.value(f"call i32 @strcmp(i8* {left}, i8* {right})")
                    pred = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}[op]
                    return self.value(f"icmp {pred} i32 {comparison}, 0"), "bool"
                common = "f64" if "f64" in (lt, rt) else ("i64" if "i64" in (lt, rt) else lt)
                left = self.cast(left, lt, common)
                right = self.cast(right, rt, common)
                if common == "f64":
                    pred = {"==": "oeq", "!=": "une", "<": "olt", "<=": "ole", ">": "ogt", ">=": "oge"}[op]
                    inst = f"fcmp {pred} double {left}, {right}"
                else:
                    pred = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}[op]
                    inst = f"icmp {pred} {self.ir_type(common)} {left}, {right}"
                return self.value(inst), "bool"
            if lt not in ("i32", "i64", "f64") or rt not in ("i32", "i64", "f64"):
                raise SofozitError(f"operator {op!r} requires numeric operands")
            common = "f64" if "f64" in (lt, rt) else ("i64" if "i64" in (lt, rt) else "i32")
            left = self.cast(left, lt, common)
            right = self.cast(right, rt, common)
            if op == "%" and common == "f64":
                raise SofozitError("operator '%' requires integer operands")
            opcode = ({"+": "fadd", "-": "fsub", "*": "fmul", "/": "fdiv"} if common == "f64" else
                      {"+": "add", "-": "sub", "*": "mul", "/": "sdiv", "%": "srem"})[op]
            return self.value(f"{opcode} {self.ir_type(common)} {left}, {right}"), common
        if kind == "call":
            name = node["name"]
            args = node["args"]
            if name in ("print", "println"):
                if len(args) != 1:
                    raise SofozitError(f"{name} expects exactly one argument")
                val, typ = self.expr(args[0])
                return self.emit_print(name, val, typ), "void"
            typed = [self.expr(arg) for arg in args]
            if name in BUILTINS:
                ret, params = BUILTINS[name]
                if len(typed) != len(params):
                    raise SofozitError(f"{name} expects {len(params)} argument(s)")
                converted = []
                for (value, actual), expected in zip(typed, params):
                    if not self.compatible(expected, actual):
                        raise SofozitError(f"{name} expects {expected}, got {actual}")
                    converted.append((self.cast(value, actual, expected), expected))
                target = {"sin": "sin", "cos": "cos", "sqrt": "sqrt", "abs": "fabs", "min": "fmin", "max": "fmax"}[name]
                call = f"call double @{target}(" + ", ".join(f"double {v}" for v, _ in converted) + ")"
                return self.value(call), ret
            if name not in self.functions:
                raise SofozitError(f"unknown function {name!r}")
            fn = self.functions[name]
            if len(typed) != len(fn["params"]):
                raise SofozitError(f"{name} expects {len(fn['params'])} argument(s)")
            converted = []
            for (value, actual), (_, expected) in zip(typed, fn["params"]):
                if not self.compatible(expected, actual):
                    raise SofozitError(f"{name} expects {expected}, got {actual}")
                converted.append(f"{self.ir_type(expected)} {self.cast(value, actual, expected)}")
            ret = "i32" if name == "main" and fn["ret"] == "void" else self.ir_type(fn["ret"])
            call = f"call {ret} @{name}(" + ", ".join(converted) + ")"
            return (self.value(call) if ret != "void" else call), fn["ret"]
        raise SofozitError(f"internal error: unsupported expression {kind}")

    def emit_print(self, name: str, val: str, typ: str) -> str:
        if typ == "void":
            raise SofozitError("cannot print void")
        fmt_suffix = "\n" if name == "println" else ""
        if typ == "str":
            fmt = "@.fmt.strline" if fmt_suffix else "@.fmt.str"
            fmt_size = 4 if fmt_suffix else 3
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, i8* {val})")
        elif typ == "bool":
            yes = self.string_ptr('"true"')
            no = self.string_ptr('"false"')
            choice = self.value(f"select i1 {val}, i8* {yes}, i8* {no}")
            return self.emit_print("println" if name == "println" else "print", choice, "str")
        elif typ in ("i32", "i64"):
            fmt = "@.fmt.intline" if fmt_suffix else "@.fmt.int"
            fmt_size = 6 if fmt_suffix else 5
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            arg = self.cast(val, typ, "i64")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, i64 {arg})")
        elif typ == "f64":
            fmt = "@.fmt.floatline" if fmt_suffix else "@.fmt.float"
            fmt_size = 5 if fmt_suffix else 4
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, double {val})")
        else:
            raise SofozitError(f"cannot print values of type {typ}")
        return ""

    def allocate_locals(self, statements: list[dict[str, Any]]) -> None:
        def visit(items: list[dict[str, Any]]) -> None:
            for st in items:
                if st["kind"] == "let":
                    self.local_slots[id(st)] = f"%v{len(self.local_slots)}"
                if st["kind"] == "if":
                    visit(st["yes"])
                    if st["no"] is not None:
                        visit(st["no"])
                elif st["kind"] == "while":
                    visit(st["body"])
        visit(statements)

    def block(self, statements: list[dict[str, Any]], new_scope: bool = True) -> None:
        if new_scope:
            self.scopes.append({})
        for st in statements:
            if self.terminated:
                break
            kind = st["kind"]
            if kind == "let":
                if st["name"] in self.scopes[-1]:
                    raise SofozitError(f"variable {st['name']!r} is already declared in this scope")
                val, actual = self.expr(st["value"])
                if not self.compatible(st["type"], actual):
                    raise SofozitError(f"{st['name']} is {st['type']}, initializer is {actual}")
                ptr = self.local_slots[id(st)]
                self.emit(f"store {self.ir_type(st['type'])} {self.cast(val, actual, st['type'])}, {self.ir_type(st['type'])}* {ptr}")
                self.scopes[-1][st["name"]] = (st["type"], st["mutable"], ptr)
            elif kind == "assign":
                if st["target"]["kind"] != "name":
                    raise SofozitError("assignment target must be a variable")
                name = st["target"]["value"]
                typ, mutable, ptr = self.lookup(name)
                if not mutable:
                    raise SofozitError(f"cannot assign to immutable variable {name!r}; declare it with 'let mut'")
                val, actual = self.expr(st["value"])
                if not self.compatible(typ, actual):
                    raise SofozitError(f"cannot assign {actual} to {typ}")
                if st["op"] != "=":
                    if typ not in ("i32", "i64", "f64"):
                        raise SofozitError(f"operator {st['op']!r} requires a numeric variable")
                    old = self.value(f"load {self.ir_type(typ)}, {self.ir_type(typ)}* {ptr}")
                    rhs = self.cast(val, actual, typ)
                    op = st["op"][0]
                    opcode = ({"+": "fadd", "-": "fsub", "*": "fmul", "/": "fdiv"} if typ == "f64" else
                              {"+": "add", "-": "sub", "*": "mul", "/": "sdiv"})[op]
                    val = self.value(f"{opcode} {self.ir_type(typ)} {old}, {rhs}")
                else:
                    val = self.cast(val, actual, typ)
                self.emit(f"store {self.ir_type(typ)} {val}, {self.ir_type(typ)}* {ptr}")
            elif kind == "return":
                if st["value"] is None:
                    if self.current_ret != "void":
                        raise SofozitError(f"expected a {self.current_ret} return value")
                    self.emit("ret i32 0" if self.current_fn == "main" else "ret void")
                else:
                    val, typ = self.expr(st["value"])
                    if not self.compatible(self.current_ret, typ):
                        raise SofozitError(f"function returns {self.current_ret}, got {typ}")
                    ret_type = "i32" if self.current_fn == "main" and self.current_ret == "void" else self.ir_type(self.current_ret)
                    self.emit(f"ret {ret_type} {self.cast(val, typ, self.current_ret)}")
                self.terminated = True
            elif kind == "expr":
                self.expr(st["value"])
            elif kind == "if":
                cond, typ = self.expr(st["condition"])
                if typ != "bool":
                    raise SofozitError("if condition must be bool")
                yes_label = self.new_label("if.yes")
                no_label = self.new_label("if.no")
                end_label = self.new_label("if.end")
                self.emit(f"br i1 {cond}, label %{yes_label}, label %{no_label}")
                self.terminated = True
                self.label_line(yes_label)
                self.block(st["yes"])
                yes_term = self.terminated
                if not yes_term:
                    self.emit(f"br label %{end_label}")
                    self.terminated = True
                self.label_line(no_label)
                if st["no"] is not None:
                    self.block(st["no"])
                no_term = self.terminated
                if not no_term:
                    self.emit(f"br label %{end_label}")
                    self.terminated = True
                if yes_term and no_term:
                    self.label_line(end_label)
                    self.emit("unreachable")
                    self.terminated = True
                else:
                    self.label_line(end_label)
            elif kind == "while":
                cond_label = self.new_label("while.cond")
                body_label = self.new_label("while.body")
                end_label = self.new_label("while.end")
                self.emit(f"br label %{cond_label}")
                self.terminated = True
                self.label_line(cond_label)
                cond, typ = self.expr(st["condition"])
                if typ != "bool":
                    raise SofozitError("while condition must be bool")
                self.emit(f"br i1 {cond}, label %{body_label}, label %{end_label}")
                self.terminated = True
                self.label_line(body_label)
                self.block(st["body"])
                if not self.terminated:
                    self.emit(f"br label %{cond_label}")
                    self.terminated = True
                self.label_line(end_label)
        if new_scope:
            self.scopes.pop()

    def compile_function(self, fn: dict[str, Any]) -> list[str]:
        self.lines = []
        self.temp = 0
        self.label = 0
        self.terminated = False
        self.current_fn = fn["name"]
        self.current_ret = fn["ret"]
        ret_type = "i32" if fn["name"] == "main" and fn["ret"] == "void" else self.ir_type(fn["ret"])
        params = ", ".join(f"{self.ir_type(typ)} %arg{i}" for i, (_, typ) in enumerate(fn["params"]))
        self.lines.append(f"define {ret_type} @{fn['name']}({params}) {{")
        self.label_line("entry")
        self.scopes = [{}]
        self.local_slots = {}
        self.allocate_locals(fn["body"])
        param_slots = []
        for i, (name, typ) in enumerate(fn["params"]):
            ptr = f"%arg.slot.{i}"
            param_slots.append((name, typ, ptr, i))
            self.scopes[0][name] = (typ, False, ptr)
        for _, typ, ptr, _ in param_slots:
            self.emit(f"{ptr} = alloca {self.ir_type(typ)}")
        # All local slots have their declared type discovered from the AST.
        local_types: dict[str, str] = {}
        def collect(items: list[dict[str, Any]]) -> None:
            for st in items:
                if st["kind"] == "let":
                    local_types[self.local_slots[id(st)]] = st["type"]
                elif st["kind"] == "if":
                    collect(st["yes"])
                    if st["no"] is not None:
                        collect(st["no"])
                elif st["kind"] == "while":
                    collect(st["body"])
        collect(fn["body"])
        for ptr, typ in local_types.items():
            self.emit(f"{ptr} = alloca {self.ir_type(typ)}")
        for name, typ, ptr, index in param_slots:
            self.emit(f"store {self.ir_type(typ)} %arg{index}, {self.ir_type(typ)}* {ptr}")
        self.block(fn["body"], new_scope=False)
        if not self.terminated:
            if ret_type == "void":
                self.emit("ret void")
            elif fn["name"] == "main" and fn["ret"] == "void":
                self.emit("ret i32 0")
            else:
                raise SofozitError(f"function {fn['name']!r} may finish without returning {fn['ret']}")
        self.lines.append("}")
        return self.lines

    def compile(self) -> str:
        globals_ir = [
            'source_filename = "sofozit"',
            '@.fmt.str = private unnamed_addr constant [3 x i8] c"%s\\00"',
            '@.fmt.strline = private unnamed_addr constant [4 x i8] c"%s\\0A\\00"',
            '@.fmt.int = private unnamed_addr constant [5 x i8] c"%lld\\00"',
            '@.fmt.intline = private unnamed_addr constant [6 x i8] c"%lld\\0A\\00"',
            '@.fmt.float = private unnamed_addr constant [3 x i8] c"%g\\00"',
            '@.fmt.floatline = private unnamed_addr constant [4 x i8] c"%g\\0A\\00"',
        ]
        for token, (name, size) in self.strings.items():
            raw = json.loads(token).encode("utf-8") + bytes([0])
            encoded = "".join(chr(b) if 32 <= b <= 126 and b not in (34, 92) else f"\\{b:02X}" for b in raw)
            globals_ir.append(f'{name} = private unnamed_addr constant [{size} x i8] c"{encoded}"')
        declarations = [
            "declare i32 @printf(i8*, ...)", "declare i32 @strcmp(i8*, i8*)", "declare double @sin(double)", "declare double @cos(double)",
            "declare double @sqrt(double)", "declare double @fabs(double)", "declare double @fmin(double, double)",
            "declare double @fmax(double, double)",
        ]
        pieces = globals_ir + [""] + declarations + [""]
        for fn in self.functions.values():
            pieces.extend(self.compile_function(fn))
            pieces.append("")
        return "\n".join(pieces)


def compile_llvm(functions: list[dict[str, Any]]) -> str:
    return LLVMCompiler(functions).compile()
