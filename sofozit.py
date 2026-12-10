#!/usr/bin/env python3
"""Sofozit v0.2: a typed language compiler that emits LLVM IR."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Any


class SofozitError(Exception):
    pass


@dataclass
class Token:
    kind: str
    value: str
    line: int
    col: int


TOKEN_RE = re.compile(
    r"(?P<space>[ \t\r]+)|(?P<newline>\n)|(?P<comment>//[^\n]*|\#[^\n]*)|"
    r'(?P<string>"(?:\\.|[^"\\])*")|'
    r"(?P<number>0[xX][0-9A-Fa-f]+|\d+(?:\.\d+)?)|(?P<ident>[A-Za-z_][A-Za-z_0-9]*)|"
    r"(?P<op>\.\.|->|==|!=|<=|>=|&&|\|\||\+=|-=|\*=|/=|[{}()\[\]:;,=+\-*/%!<>.])"
)

SCALAR_TYPES = {"i32", "i64", "f64", "bool", "str", "void"}
BUILTINS = {
    "sin": ("f64", ["f64"]), "cos": ("f64", ["f64"]), "sqrt": ("f64", ["f64"]),
    "abs": ("f64", ["f64"]), "exp": ("f64", ["f64"]), "tanh": ("f64", ["f64"]),
    "min": ("f64", ["f64", "f64"]), "max": ("f64", ["f64", "f64"]),
}


def lex(source: str) -> list[Token]:
    result: list[Token] = []
    pos, line, col = 0, 1, 1
    while pos < len(source):
        match = TOKEN_RE.match(source, pos)
        if not match:
            raise SofozitError(f"{line}:{col}: unexpected character {source[pos]!r}")
        kind, value = match.lastgroup, match.group()
        if kind not in ("space", "newline", "comment"):
            result.append(Token(kind or "", value, line, col))
        lines = value.split("\n")
        if len(lines) > 1:
            line += len(lines) - 1
            col = len(lines[-1]) + 1
        else:
            col += len(value)
        pos = match.end()
    result.append(Token("eof", "", line, col))
    return result


class Parser:
    def __init__(self, source: str, base_dir: pathlib.Path | None = None, seen: set[pathlib.Path] | None = None):
        self.tokens = lex(source)
        self.i = 0
        self.base_dir = base_dir
        self.seen = seen if seen is not None else set()

    @property
    def t(self) -> Token:
        return self.tokens[self.i]

    def error(self, message: str) -> SofozitError:
        return SofozitError(f"{self.t.line}:{self.t.col}: {message}")

    def take(self, value: str | None = None, kind: str | None = None) -> Token:
        if value is not None and self.t.value != value:
            raise self.error(f"expected {value!r}, got {self.t.value!r}")
        if kind is not None and self.t.kind != kind:
            raise self.error(f"expected {kind}, got {self.t.value!r}")
        token = self.t
        self.i += 1
        return token

    def accept(self, value: str) -> bool:
        if self.t.value == value:
            self.i += 1
            return True
        return False

    def parse(self) -> dict[str, Any]:
        program: dict[str, Any] = {"functions": [], "structs": {}, "externs": {}, "constants": {}}
        while self.t.kind != "eof":
            if self.accept("struct"):
                name, fields = self.struct_declaration()
                program["structs"][name] = fields
            elif self.accept("const"):
                name = self.take(kind="ident").value
                self.take(":")
                typ = self.type_name()
                self.take("=")
                value = self.expression()
                self.take(";")
                program["constants"][name] = (typ, value)
            elif self.accept("extern"):
                self.take("fn")
                name, params, ret = self.signature()
                self.take(";")
                program["externs"][name] = {"name": name, "params": params, "ret": ret}
            elif self.accept("use"):
                for name, value in self.import_file().items():
                    if name == "functions":
                        program["functions"].extend(value)
                    else:
                        program[name].update(value)
            else:
                program["functions"].append(self.function())
        return program

    def import_file(self) -> dict[str, Any]:
        token = self.take(kind="string")
        self.take(";")
        if self.base_dir is None:
            raise self.error("'use' requires a source path; build the main .sof file instead")
        path = (self.base_dir / json.loads(token.value)).resolve()
        if not path.exists():
            raise self.error(f"imported file not found: {path}")
        if path.suffix != ".sof":
            raise self.error(f"imported files must use the .sof extension: {path}")
        if path in self.seen:
            raise self.error(f"circular import of {path}")
        self.seen.add(path)
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise self.error(f"cannot read {path}: {exc}") from exc
        return Parser(source, path.parent, self.seen).parse()

    def struct_declaration(self) -> tuple[str, list[tuple[str, str]]]:
        name = self.take(kind="ident").value
        self.take("{")
        fields: list[tuple[str, str]] = []
        if self.t.value != "}":
            while True:
                field_name = self.take(kind="ident").value
                self.take(":")
                fields.append((field_name, self.type_name()))
                if not self.accept(","):
                    break
                if self.t.value == "}":
                    break
        self.take("}")
        return name, fields

    def signature(self) -> tuple[str, list[tuple[str, str]], str]:
        name = self.take(kind="ident").value
        self.take("(")
        params: list[tuple[str, str]] = []
        if self.t.value != ")":
            while True:
                param_name = self.take(kind="ident").value
                self.take(":")
                params.append((param_name, self.type_name()))
                if not self.accept(","):
                    break
        self.take(")")
        ret = "void"
        if self.accept("->"):
            ret = self.type_name()
        return name, params, ret

    def function(self) -> dict[str, Any]:
        self.take("fn")
        name, params, ret = self.signature()
        body = self.block()
        return {"kind": "fn", "name": name, "params": params, "ret": ret, "body": body}

    def type_name(self) -> str:
        if self.accept("["):
            element = self.type_name()
            self.take(";")
            size = int(self.take(kind="number").value, 0)
            self.take("]")
            return f"[{element}; {size}]"
        name = self.take(kind="ident").value
        if name not in SCALAR_TYPES:
            # Struct names are validated by the compiler against declared structs.
            return name
        return name

    def block(self) -> list[dict[str, Any]]:
        self.take("{")
        statements = []
        while self.t.value != "}":
            if self.t.kind == "eof":
                raise self.error("unterminated block")
            statements.append(self.statement())
        self.take("}")
        return statements

    def statement(self) -> dict[str, Any]:
        if self.accept("let"):
            mutable = self.accept("mut")
            name = self.take(kind="ident").value
            self.take(":")
            typ = self.type_name()
            self.take("=")
            value = self.expression()
            self.take(";")
            return {"kind": "let", "name": name, "type": typ, "mutable": mutable, "value": value}
        if self.accept("return"):
            value = None if self.t.value == ";" else self.expression()
            self.take(";")
            return {"kind": "return", "value": value}
        if self.accept("if"):
            condition = self.expression()
            yes = self.block()
            no = self.block() if self.accept("else") else None
            return {"kind": "if", "condition": condition, "yes": yes, "no": no}
        if self.accept("while"):
            condition = self.expression()
            return {"kind": "while", "condition": condition, "body": self.block()}
        if self.accept("for"):
            name = self.take(kind="ident").value
            self.take("in")
            first = self.expression()
            if self.accept(".."):
                end = self.expression()
                return {"kind": "for", "var": name, "iter": "range", "start": first, "end": end,
                        "body": self.block()}
            return {"kind": "for", "var": name, "iter": "array", "value": first, "body": self.block()}
        expr = self.expression()
        if self.t.value in ("=", "+=", "-=", "*=", "/="):
            op = self.take().value
            value = self.expression()
            self.take(";")
            return {"kind": "assign", "target": expr, "op": op, "value": value}
        self.take(";")
        return {"kind": "expr", "value": expr}

    PRECEDENCE = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 4, "<=": 4, ">": 4, ">=": 4,
                  "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}

    def expression(self, min_precedence: int = 0) -> dict[str, Any]:
        left = self.unary()
        while self.t.value in self.PRECEDENCE and self.PRECEDENCE[self.t.value] >= min_precedence:
            op = self.take().value
            right = self.expression(self.PRECEDENCE[op] + 1)
            left = {"kind": "binary", "op": op, "left": left, "right": right}
        return left

    def unary(self) -> dict[str, Any]:
        token = self.t
        if token.value in ("!", "-"):
            self.take()
            return {"kind": "unary", "op": token.value, "value": self.unary()}
        return self.postfix()

    def postfix(self) -> dict[str, Any]:
        left = self.primary()
        while True:
            if self.accept("["):
                index = self.expression()
                self.take("]")
                left = {"kind": "index", "value": left, "index": index}
            elif self.accept("."):
                left = {"kind": "field", "value": left, "field": self.take(kind="ident").value}
            else:
                return left

    def primary(self) -> dict[str, Any]:
        token = self.t
        if self.accept("("):
            value = self.expression()
            self.take(")")
            return value
        if self.accept("["):
            first = self.expression()
            if self.accept(";"):
                count = int(self.take(kind="number").value, 0)
                self.take("]")
                return {"kind": "array_repeat", "value": first, "count": count}
            items = [first]
            while self.accept(","):
                if self.t.value == "]":
                    break
                items.append(self.expression())
            self.take("]")
            return {"kind": "array", "items": items}
        if token.kind == "number":
            self.take()
            return {"kind": "number", "value": token.value}
        if token.kind == "string":
            self.take()
            return {"kind": "string", "value": token.value}
        if token.kind == "ident":
            self.take()
            if token.value in ("true", "false"):
                return {"kind": "bool", "value": token.value}
            if self.accept("("):
                args = []
                if self.t.value != ")":
                    while True:
                        args.append(self.expression())
                        if not self.accept(","):
                            break
                self.take(")")
                return {"kind": "call", "name": token.value, "args": args}
            return {"kind": "name", "value": token.value}
        raise self.error("expected an expression")


ARRAY_TYPE_RE = re.compile(r"\[(.+); (\d+)\]")


def array_info(typ: str) -> tuple[str, int] | None:
    match = ARRAY_TYPE_RE.fullmatch(typ)
    if match:
        return match.group(1), int(match.group(2))
    return None


def compile_source(source: str, base_dir: pathlib.Path | None = None) -> str:
    from sof_backend import compile_llvm
    return compile_llvm(Parser(source, base_dir).parse())


def compiler_command() -> list[str]:
    override = os.environ.get("SOFOZIT_CC")
    if override:
        return shlex.split(override)
    from shutil import which
    if which("clang"):
        return ["clang"]
    raise SofozitError("clang is required to compile Sofozit LLVM IR")


def build(source_path: pathlib.Path, output: pathlib.Path, opt: str = "2",
          link: tuple[str, ...] = ()) -> None:
    try:
        source = source_path.read_text(encoding="utf-8")
        generated = compile_source(source, source_path.parent)
    except (OSError, SofozitError) as exc:
        raise SofozitError(f"{source_path}: {exc}") from exc
    with tempfile.TemporaryDirectory(prefix="sofozit-") as temp:
        ir_path = pathlib.Path(temp) / "program.ll"
        ir_path.write_text(generated, encoding="utf-8")
        command = compiler_command() + [f"-O{opt}", str(ir_path), *link, "-lm", "-o", str(output)]
        result = subprocess.run(command, text=True, capture_output=True)
        if result.returncode:
            raise SofozitError(result.stderr.strip() or "native compiler failed")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = {"build", "compile", "run", "emit-llvm", "-h", "--help"}
    if argv and argv[0] not in commands and not argv[0].startswith("-"):
        # `sof program.sof` is shorthand for `sof run program.sof`.
        argv.insert(0, "run")
    parser = argparse.ArgumentParser(prog="sof", description="Sofozit native language compiler")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "run", "emit-llvm"):
        aliases = ["compile"] if command == "build" else []
        p = sub.add_parser(command, aliases=aliases)
        p.add_argument("source", type=pathlib.Path, help="Sofozit source file (.sof)")
        p.add_argument("-l", "--link", action="append", default=[], metavar="FLAG",
                       help="pass a linker flag, e.g. -lraylib (repeatable)")
        p.add_argument("-L", "--link-dir", action="append", default=[], metavar="DIR",
                       help="add a library search directory (repeatable)")
        if command == "build":
            p.add_argument("-o", "--output", type=pathlib.Path)
            p.add_argument("-O", "--optimize", choices=("0", "1", "2", "3"), default="2")
    args = parser.parse_args(argv)
    link_flags = [f"-L{directory}" for directory in args.link_dir] + list(args.link)
    try:
        if args.source.suffix != ".sof":
            raise SofozitError(f"Sofozit source files must use the .sof extension: {args.source}")
        source = args.source.read_text(encoding="utf-8")
        if args.command == "emit-llvm":
            sys.stdout.write(compile_source(source, args.source.parent))
        elif args.command in ("build", "compile"):
            output = args.output or args.source.with_suffix("")
            build(args.source, output, args.optimize, tuple(link_flags))
            print(f"Built {output}")
        else:
            with tempfile.TemporaryDirectory(prefix="sofozit-run-") as temp:
                executable = pathlib.Path(temp) / "program"
                build(args.source, executable, "2", tuple(link_flags))
                return subprocess.run([str(executable)]).returncode
    except (OSError, SofozitError) as exc:
        print(f"sof: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
