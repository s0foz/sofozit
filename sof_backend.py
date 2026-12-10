"""Direct LLVM IR backend for the Sofozit compiler (no C source generation)."""
from __future__ import annotations

import json
from typing import Any

from sofozit import BUILTINS, SofozitError, array_info


IR_TYPES = {"i32": "i32", "i64": "i64", "f64": "double", "bool": "i1", "str": "i8*", "void": "void"}


class LLVMCompiler:
    def __init__(self, program: dict[str, Any] | list[dict[str, Any]]):
        if isinstance(program, list):
            program = {"functions": program, "structs": {}, "externs": {}, "constants": {}}
        self.constants: dict[str, tuple[str, dict[str, Any]]] = {}
        self.functions: dict[str, dict[str, Any]] = {}
        self.structs: dict[str, list[tuple[str, str]]] = {}
        self.externs: dict[str, dict[str, Any]] = {}
        self.lines: list[str] = []
        self.scopes: list[dict[str, tuple[str, bool, str]]] = []
        self.temp = 0
        self.label = 0
        self.terminated = False
        self.current_block_label = ""
        self.current_ret = "void"
        self.current_fn = ""
        self.local_slots: dict[int, str] = {}
        self.entry_alloca_pos = 0
        self.strings: dict[str, tuple[str, int]] = {}

        self.collect_strings({"kind": "string", "value": json.dumps("true")})
        self.collect_strings({"kind": "string", "value": json.dumps("false")})

        for name, (typ, value) in program.get("constants", {}).items():
            if name in IR_TYPES or name in self.constants:
                raise SofozitError(f"constant name {name!r} is reserved or duplicated")
            if value["kind"] not in ("number", "string", "bool"):
                raise SofozitError(f"constant {name!r} must be a literal number, string, or bool")
            self.ir_type(typ)
            self.collect_strings(value)
            _, actual = self.expr(value)
            if not self.compatible(typ, actual):
                raise SofozitError(f"constant {name!r} is {typ}, value is {actual}")
            self.constants[name] = (typ, value)

        for name, fields in program["structs"].items():
            if name in IR_TYPES:
                raise SofozitError(f"struct name {name!r} is reserved")
            names = [field for field, _ in fields]
            if len(names) != len(set(names)):
                raise SofozitError(f"struct {name!r} has duplicate fields")
            self.structs[name] = fields

        for kind, entries in (("function", program["functions"]), ("extern", program["externs"].values())):
            for entry in entries:
                name = entry["name"]
                if name in self.functions or name in self.externs or name in BUILTINS or name in ("print", "println", "len"):
                    raise SofozitError(f"{kind} name {name!r} is already defined or reserved")
                if name in self.structs:
                    raise SofozitError(f"{kind} name {name!r} conflicts with a struct")
                for _, typ in entry["params"]:
                    self.ir_type(typ)
                self.ir_type(entry["ret"])
                names = [param for param, _ in entry["params"]]
                if len(names) != len(set(names)):
                    raise SofozitError(f"{kind} {name!r} has duplicate parameters")
                if kind == "extern":
                    self.externs[name] = entry
                else:
                    self.functions[name] = entry

        if "main" not in self.functions:
            raise SofozitError("program must define fn main()")
        if self.functions["main"]["params"]:
            raise SofozitError("fn main must not take parameters")
        for fn in self.functions.values():
            if fn["ret"] != "void" and not self.always_returns(fn["body"]):
                raise SofozitError(f"function {fn['name']!r} may finish without returning {fn['ret']}")
        for fn in program["functions"]:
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
                data = value.encode("utf-8") + bytes([0])
                name = f"@.str.{len(self.strings)}"
                self.strings[node["value"]] = (name, len(data))
            for value in node.values():
                self.collect_strings(value)
        elif isinstance(node, (list, tuple)):
            for value in node:
                self.collect_strings(value)

    def emit(self, line: str) -> None:
        self.lines.append("  " + line)

    def value(self, instruction: str) -> str:
        name = f"%t{self.temp}"
        self.temp += 1
        self.emit(f"{name} = {instruction}")
        return name

    def new_slot(self, typ: str) -> str:
        name = f"%v{len(self.local_slots)}"
        self.local_slots[id(typ) + len(self.local_slots)] = name
        self.lines.insert(self.entry_alloca_pos, f"  {name} = alloca {self.ir_type(typ)}")
        self.entry_alloca_pos += 1
        return name

    def new_label(self, prefix: str) -> str:
        name = f"{prefix}.{self.label}"
        self.label += 1
        return name

    def label_line(self, name: str) -> None:
        self.lines.append(f"{name}:")
        self.current_block_label = name
        self.terminated = False

    def ir_type(self, typ: str) -> str:
        if typ in IR_TYPES:
            return IR_TYPES[typ]
        info = array_info(typ)
        if info:
            element, count = info
            return f"[{count} x {self.ir_type(element)}]"
        if typ in self.structs:
            return "{" + ", ".join(self.ir_type(field_type) for _, field_type in self.structs[typ]) + "}"
        raise SofozitError(f"unknown type {typ!r}")

    @staticmethod
    def compatible(expected: str, actual: str) -> bool:
        return (expected == actual or (expected == "i64" and actual == "i32")
                or (expected == "f64" and actual in ("i32", "i64")))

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
        return self.value(f"{op} {self.ir_type(actual)} {value} to {self.ir_type(expected)}")

    def string_ptr(self, token: str) -> str:
        name, size = self.strings[token]
        return self.value(f"getelementptr inbounds [{size} x i8], [{size} x i8]* {name}, i64 0, i64 0")

    def lvalue(self, node: dict[str, Any]) -> tuple[str, str, bool]:
        kind = node["kind"]
        if kind == "name":
            if node["value"] in self.constants:
                raise SofozitError(f"cannot assign to constant {node['value']!r}")
            typ, mutable, ptr = self.lookup(node["value"])
            return ptr, typ, mutable
        if kind == "index":
            base_ptr, base_typ, mutable = self.lvalue(node["value"])
            info = array_info(base_typ)
            if info is None:
                raise SofozitError(f"cannot index a value of type {base_typ}")
            element, count = info
            index, index_typ = self.expr(node["index"])
            index = self.cast(index, index_typ, "i64")
            element_ir = self.ir_type(element)
            ptr = self.value(
                f"getelementptr inbounds [{count} x {element_ir}], [{count} x {element_ir}]* {base_ptr}, i64 0, i64 {index}")
            return ptr, element, mutable
        if kind == "field":
            base_ptr, base_typ, mutable = self.lvalue(node["value"])
            if base_typ not in self.structs:
                raise SofozitError(f"cannot access field {node['field']!r} on type {base_typ}")
            fields = self.structs[base_typ]
            for i, (name, typ) in enumerate(fields):
                if name == node["field"]:
                    struct_ir = self.ir_type(base_typ)
                    ptr = self.value(
                        f"getelementptr inbounds {struct_ir}, {struct_ir}* {base_ptr}, i32 0, i32 {i}")
                    return ptr, typ, mutable
            raise SofozitError(f"struct {base_typ!r} has no field {node['field']!r}")
        raise SofozitError("assignment target must be a variable, array element, or struct field")

    def struct_value(self, name: str, args: list[tuple[str, str]]) -> tuple[str, str]:
        fields = self.structs[name]
        if len(fields) != len(args):
            raise SofozitError(f"struct {name!r} expects {len(fields)} field(s), got {len(args)}")
        struct_ir = self.ir_type(name)
        value = "undef"
        for i, ((_, field_type), (arg, actual)) in enumerate(zip(fields, args)):
            if not self.compatible(field_type, actual):
                raise SofozitError(f"struct {name!r} field {i} expects {field_type}, got {actual}")
            value = self.value(f"insertvalue {struct_ir} {value}, {self.ir_type(field_type)} "
                               f"{self.cast(arg, actual, field_type)}, {i}")
        return value, name

    def expr(self, node: dict[str, Any]) -> tuple[str, str]:
        kind = node["kind"]
        if kind == "number":
            val = node["value"]
            if "." in val:
                return format(float(val), ".17e"), "f64"
            return (str(int(val, 0)) if val.lower().startswith("0x") else val), "i32"
        if kind == "string":
            return self.string_ptr(node["value"]), "str"
        if kind == "bool":
            return ("true" if node["value"] == "true" else "false"), "bool"
        if kind == "name" and node["value"] in self.constants:
            typ, value_node = self.constants[node["value"]]
            value, actual = self.expr(value_node)
            return self.cast(value, actual, typ), typ
        if kind in ("name", "index", "field"):
            ptr, typ, _ = self.lvalue(node)
            return self.value(f"load {self.ir_type(typ)}, {self.ir_type(typ)}* {ptr}"), typ
        if kind in ("array", "array_repeat"):
            return self.array_value(node)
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
            name, args = node["name"], node["args"]
            if name in ("print", "println"):
                if len(args) != 1:
                    raise SofozitError(f"{name} expects exactly one argument")
                val, typ = self.expr(args[0])
                return self.emit_print(name, val, typ), "void"
            if name == "len":
                if len(args) != 1:
                    raise SofozitError("len expects exactly one argument")
                val, typ = self.expr(args[0])
                if typ == "str":
                    return self.value(f"call i64 @strlen(i8* {val})"), "i64"
                info = array_info(typ)
                if info is None:
                    raise SofozitError(f"len expects an array or str, got {typ}")
                return str(info[1]), "i64"
            typed = [self.expr(arg) for arg in args]
            if name in self.structs:
                return self.struct_value(name, typed)
            if name in BUILTINS:
                ret, params = BUILTINS[name]
                if len(typed) != len(params):
                    raise SofozitError(f"{name} expects {len(params)} argument(s)")
                converted = []
                for (value, actual), expected in zip(typed, params):
                    if not self.compatible(expected, actual):
                        raise SofozitError(f"{name} expects {expected}, got {actual}")
                    converted.append(f"double {self.cast(value, actual, expected)}")
                target = {"sin": "sin", "cos": "cos", "sqrt": "sqrt", "abs": "fabs",
                          "exp": "exp", "tanh": "tanh", "min": "fmin", "max": "fmax"}[name]
                return self.value(f"call double @{target}(" + ", ".join(converted) + ")"), ret
            target_fn = self.functions.get(name) or self.externs.get(name)
            if target_fn is None:
                raise SofozitError(f"unknown function {name!r}")
            if len(typed) != len(target_fn["params"]):
                raise SofozitError(f"{name} expects {len(target_fn['params'])} argument(s)")
            converted = []
            for (value, actual), (_, expected) in zip(typed, target_fn["params"]):
                if not self.compatible(expected, actual):
                    raise SofozitError(f"{name} expects {expected}, got {actual}")
                converted.append(f"{self.ir_type(expected)} {self.cast(value, actual, expected)}")
            ret_ir = "i32" if name == "main" and target_fn["ret"] == "void" else self.ir_type(target_fn["ret"])
            call = f"call {ret_ir} @{name}(" + ", ".join(converted) + ")"
            return (self.value(call) if ret_ir != "void" else call), target_fn["ret"]
        raise SofozitError(f"internal error: unsupported expression {kind}")

    def emit_print(self, name: str, val: str, typ: str) -> str:
        if typ == "void":
            raise SofozitError("cannot print void")
        suffix = "\n" if name == "println" else ""
        if typ == "str":
            fmt = "@.fmt.strline" if suffix else "@.fmt.str"
            fmt_size = 4 if suffix else 3
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, i8* {val})")
        elif typ == "bool":
            yes = self.string_ptr('"true"')
            no = self.string_ptr('"false"')
            choice = self.value(f"select i1 {val}, i8* {yes}, i8* {no}")
            return self.emit_print(name, choice, "str")
        elif typ in ("i32", "i64"):
            fmt = "@.fmt.intline" if suffix else "@.fmt.int"
            fmt_size = 6 if suffix else 5
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, i64 {self.cast(val, typ, 'i64')})")
        elif typ == "f64":
            fmt = "@.fmt.floatline" if suffix else "@.fmt.float"
            fmt_size = 5 if suffix else 4
            fmt_ptr = self.value(f"getelementptr inbounds [{fmt_size} x i8], [{fmt_size} x i8]* {fmt}, i64 0, i64 0")
            self.value(f"call i32 (i8*, ...) @printf(i8* {fmt_ptr}, double {val})")
        else:
            raise SofozitError(f"cannot print values of type {typ}; print a field or element instead")
        return ""

    def array_value(self, node: dict[str, Any]) -> tuple[str, str]:
        if node["kind"] == "array_repeat":
            item, actual = self.expr(node["value"])
            element, count = actual, node["count"]
            typed = [(item, actual)] * count
        else:
            typed = [self.expr(item) for item in node["items"]]
            types = {typ for _, typ in typed}
            if len(types) == 1:
                element = typed[0][1]
            elif all(typ in ("i32", "i64", "f64") for _, typ in typed):
                element = "f64" if "f64" in types else ("i64" if "i64" in types else "i32")
            else:
                raise SofozitError("array elements must have compatible types")
            count = len(typed)
        typ = f"[{element}; {count}]"
        element_ir = self.ir_type(element)
        ptr = self.new_slot(typ)
        for i, (item, actual) in enumerate(typed):
            slot = self.value(
                f"getelementptr inbounds [{count} x {element_ir}], [{count} x {element_ir}]* {ptr}, i64 0, i64 {i}")
            self.emit(f"store {element_ir} {self.cast(item, actual, element)}, {element_ir}* {slot}")
        return self.value(f"load {self.ir_type(typ)}, {self.ir_type(typ)}* {ptr}"), typ

    def initialize_array(self, ptr: str, typ: str, value: dict[str, Any]) -> None:
        element, count = array_info(typ)
        element_ir = self.ir_type(element)
        if value["kind"] == "array_repeat":
            item, actual = self.expr(value["value"])
            item = self.cast(item, actual, element)
            values = [item] * count
            if value["count"] != count:
                raise SofozitError(f"array expects {count} elements, got repeat count {value['count']}")
        elif value["kind"] == "array":
            if len(value["items"]) != count:
                raise SofozitError(f"array expects {count} elements, got {len(value['items'])}")
            values = []
            for item_node in value["items"]:
                item, actual = self.expr(item_node)
                values.append(self.cast(item, actual, element))
        else:
            raise SofozitError("array initializer must be a literal like [1.0, 2.0] or [0.0; 8]")
        for i, item in enumerate(values):
            slot = self.value(
                f"getelementptr inbounds [{count} x {element_ir}], [{count} x {element_ir}]* {ptr}, i64 0, i64 {i}")
            self.emit(f"store {element_ir} {item}, {element_ir}* {slot}")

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
                typ = st["type"]
                ptr = self.new_slot(typ)
                if array_info(typ):
                    self.initialize_array(ptr, typ, st["value"])
                else:
                    value, actual = self.expr(st["value"])
                    if not self.compatible(typ, actual):
                        raise SofozitError(f"{st['name']} is {typ}, initializer is {actual}")
                    self.emit(f"store {self.ir_type(typ)} {self.cast(value, actual, typ)}, {self.ir_type(typ)}* {ptr}")
                self.scopes[-1][st["name"]] = (typ, st["mutable"], ptr)
            elif kind == "assign":
                ptr, typ, mutable = self.lvalue(st["target"])
                if not mutable:
                    raise SofozitError(f"cannot assign to immutable target; declare the variable with 'let mut'")
                value, actual = self.expr(st["value"])
                if st["op"] != "=":
                    if typ not in ("i32", "i64", "f64"):
                        raise SofozitError(f"operator {st['op']!r} requires a numeric target")
                    old = self.value(f"load {self.ir_type(typ)}, {self.ir_type(typ)}* {ptr}")
                    rhs = self.cast(value, actual, typ)
                    op = st["op"][0]
                    opcode = ({"+": "fadd", "-": "fsub", "*": "fmul", "/": "fdiv"} if typ == "f64" else
                              {"+": "add", "-": "sub", "*": "mul", "/": "sdiv"})[op]
                    value = self.value(f"{opcode} {self.ir_type(typ)} {old}, {rhs}")
                else:
                    if not self.compatible(typ, actual):
                        raise SofozitError(f"cannot assign {actual} to {typ}")
                    value = self.cast(value, actual, typ)
                self.emit(f"store {self.ir_type(typ)} {value}, {self.ir_type(typ)}* {ptr}")
            elif kind == "return":
                if st["value"] is None:
                    if self.current_ret != "void":
                        raise SofozitError(f"expected a {self.current_ret} return value")
                    self.emit("ret i32 0" if self.current_fn == "main" else "ret void")
                else:
                    value, typ = self.expr(st["value"])
                    if not self.compatible(self.current_ret, typ):
                        raise SofozitError(f"function returns {self.current_ret}, got {typ}")
                    ret_ir = "i32" if self.current_fn == "main" and self.current_ret == "void" else self.ir_type(self.current_ret)
                    self.emit(f"ret {ret_ir} {self.cast(value, typ, self.current_ret)}")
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
                self.label_line(end_label)
                if yes_term and no_term:
                    self.emit("unreachable")
                    self.terminated = True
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
            elif kind == "for":
                self.compile_for(st)
        if new_scope:
            self.scopes.pop()

    def compile_for(self, st: dict[str, Any]) -> None:
        cond_label = self.new_label("for.cond")
        body_label = self.new_label("for.body")
        end_label = self.new_label("for.end")
        if st["iter"] == "range":
            start, start_typ = self.expr(st["start"])
            end, end_typ = self.expr(st["end"])
            if start_typ not in ("i32", "i64") or end_typ not in ("i32", "i64"):
                raise SofozitError("for ranges must use integer bounds")
            loop_type = "i32" if start_typ == "i32" and end_typ == "i32" else "i64"
            loop_ir = self.ir_type(loop_type)
            start = self.cast(start, start_typ, loop_type)
            end = self.cast(end, end_typ, loop_type)
            var_ptr = self.new_slot(loop_type)
            self.emit(f"store {loop_ir} {start}, {loop_ir}* {var_ptr}")
            self.emit(f"br label %{cond_label}")
            self.terminated = True
            self.label_line(cond_label)
            current = self.value(f"load {loop_ir}, {loop_ir}* {var_ptr}")
            keep = self.value(f"icmp slt {loop_ir} {current}, {end}")
            self.emit(f"br i1 {keep}, label %{body_label}, label %{end_label}")
            self.terminated = True
            self.label_line(body_label)
            self.scopes.append({st["var"]: (loop_type, False, var_ptr)})
            self.block(st["body"], new_scope=False)
            self.scopes.pop()
            if not self.terminated:
                current = self.value(f"load {loop_ir}, {loop_ir}* {var_ptr}")
                nxt = self.value(f"add {loop_ir} {current}, 1")
                self.emit(f"store {loop_ir} {nxt}, {loop_ir}* {var_ptr}")
                self.emit(f"br label %{cond_label}")
                self.terminated = True
        else:
            array_ptr, array_typ, _ = self.lvalue(st["value"])
            info = array_info(array_typ)
            if info is None:
                raise SofozitError("for ... in requires an array")
            element, count = info
            element_ir = self.ir_type(element)
            var_ptr = self.new_slot(element)
            index_ptr = self.new_slot("i64")
            self.emit(f"store i64 0, i64* {index_ptr}")
            self.emit(f"br label %{cond_label}")
            self.terminated = True
            self.label_line(cond_label)
            index = self.value(f"load i64, i64* {index_ptr}")
            keep = self.value(f"icmp slt i64 {index}, {count}")
            self.emit(f"br i1 {keep}, label %{body_label}, label %{end_label}")
            self.terminated = True
            self.label_line(body_label)
            index = self.value(f"load i64, i64* {index_ptr}")
            slot = self.value(
                f"getelementptr inbounds [{count} x {element_ir}], [{count} x {element_ir}]* {array_ptr}, i64 0, i64 {index}")
            item = self.value(f"load {element_ir}, {element_ir}* {slot}")
            self.emit(f"store {element_ir} {item}, {element_ir}* {var_ptr}")
            self.scopes.append({st["var"]: (element, False, var_ptr)})
            self.block(st["body"], new_scope=False)
            self.scopes.pop()
            if not self.terminated:
                index = self.value(f"load i64, i64* {index_ptr}")
                nxt = self.value(f"add i64 {index}, 1")
                self.emit(f"store i64 {nxt}, i64* {index_ptr}")
                self.emit(f"br label %{cond_label}")
                self.terminated = True
        self.label_line(end_label)

    def compile_function(self, fn: dict[str, Any]) -> list[str]:
        self.lines = []
        self.temp = 0
        self.label = 0
        self.terminated = False
        self.local_slots = {}
        self.current_fn = fn["name"]
        self.current_ret = fn["ret"]
        ret_ir = "i32" if fn["name"] == "main" and fn["ret"] == "void" else self.ir_type(fn["ret"])
        params = ", ".join(f"{self.ir_type(typ)} %arg{i}" for i, (_, typ) in enumerate(fn["params"]))
        self.lines.append(f"define {ret_ir} @{fn['name']}({params}) {{")
        self.label_line("entry")
        self.entry_alloca_pos = len(self.lines)
        self.scopes = [{}]
        for i, (name, typ) in enumerate(fn["params"]):
            ptr = f"%arg.slot.{i}"
            self.scopes[0][name] = (typ, False, ptr)
        for i, (_, typ) in enumerate(fn["params"]):
            self.emit(f"%arg.slot.{i} = alloca {self.ir_type(typ)}")
        for i, (_, typ) in enumerate(fn["params"]):
            self.emit(f"store {self.ir_type(typ)} %arg{i}, {self.ir_type(typ)}* %arg.slot.{i}")
        self.block(fn["body"], new_scope=False)
        if not self.terminated:
            if ret_ir == "void":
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
            "declare i32 @printf(i8*, ...)", "declare i32 @strcmp(i8*, i8*)",
            "declare i64 @strlen(i8*)", "declare double @sin(double)", "declare double @cos(double)",
            "declare double @sqrt(double)", "declare double @fabs(double)",
            "declare double @exp(double)", "declare double @tanh(double)",
            "declare double @fmin(double, double)", "declare double @fmax(double, double)",
        ]
        for entry in self.externs.values():
            params = ", ".join(self.ir_type(typ) for _, typ in entry["params"])
            declarations.append(f"declare {self.ir_type(entry['ret'])} @{entry['name']}({params})")
        pieces = globals_ir + [""] + declarations + [""]
        for fn in self.functions.values():
            pieces.extend(self.compile_function(fn))
            pieces.append("")
        return "\n".join(pieces)


def compile_llvm(program: dict[str, Any] | list[dict[str, Any]]) -> str:
    return LLVMCompiler(program).compile()
