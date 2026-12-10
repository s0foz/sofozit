#!/usr/bin/env python3
"""Sofozit v0.1: a typed language compiler that emits LLVM IR."""
from __future__ import annotations

import argparse
import os
import pathlib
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


TOKEN_RE = __import__("re").compile(
    r"(?P<space>[ \t\r]+)|(?P<newline>\n)|(?P<comment>//[^\n]*|\#[^\n]*)|"
    r'(?P<string>"(?:\\.|[^"\\])*")|'
    r"(?P<number>\d+(?:\.\d+)?)|(?P<ident>[A-Za-z_][A-Za-z_0-9]*)|"
    r"(?P<op>->|==|!=|<=|>=|&&|\|\||\+=|-=|\*=|/=|[{}()\[\]:;,=+\-*/%!<>])"
)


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
    def __init__(self, source: str):
        self.tokens = lex(source)
        self.i = 0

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

    def parse(self) -> list[dict[str, Any]]:
        functions = []
        while self.t.kind != "eof":
            functions.append(self.function())
        if not functions:
            raise self.error("a program must define at least one function")
        return functions

    def function(self) -> dict[str, Any]:
        self.take("fn")
        name = self.take(kind="ident").value
        self.take("(")
        params = []
        if self.t.value != ")":
            while True:
                p_name = self.take(kind="ident").value
                self.take(":")
                params.append((p_name, self.type_name()))
                if not self.accept(","):
                    break
        self.take(")")
        ret = "void"
        if self.accept("->"):
            ret = self.type_name()
        body = self.block()
        return {"kind": "fn", "name": name, "params": params, "ret": ret, "body": body}

    def type_name(self) -> str:
        name = self.take(kind="ident").value
        if name not in ("i32", "i64", "f64", "bool", "str", "void"):
            raise self.error(f"unknown type {name!r}; use i32, i64, f64, bool, or str")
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
        token = self.t
        if self.accept("!") or self.accept("-"):
            left = {"kind": "unary", "op": token.value, "value": self.expression(7)}
        elif self.accept("("):
            left = self.expression()
            self.take(")")
        elif token.kind == "number":
            self.take()
            left = {"kind": "number", "value": token.value}
        elif token.kind == "string":
            self.take()
            left = {"kind": "string", "value": token.value}
        elif token.kind == "ident":
            self.take()
            if token.value in ("true", "false"):
                left = {"kind": "bool", "value": token.value}
            elif self.accept("("):
                args = []
                if self.t.value != ")":
                    while True:
                        args.append(self.expression())
                        if not self.accept(","):
                            break
                self.take(")")
                left = {"kind": "call", "name": token.value, "args": args}
            else:
                left = {"kind": "name", "value": token.value}
        else:
            raise self.error("expected an expression")
        while self.t.value in self.PRECEDENCE and self.PRECEDENCE[self.t.value] >= min_precedence:
            op = self.take().value
            precedence = self.PRECEDENCE[op]
            right = self.expression(precedence + 1)
            left = {"kind": "binary", "op": op, "left": left, "right": right}
        return left


BUILTINS = {"sin": ("f64", ["f64"]), "cos": ("f64", ["f64"]), "sqrt": ("f64", ["f64"]),
            "abs": ("f64", ["f64"]), "min": ("f64", ["f64", "f64"]), "max": ("f64", ["f64", "f64"])}


def compile_source(source: str) -> str:
    from sof_backend import compile_llvm
    return compile_llvm(Parser(source).parse())


def compiler_command() -> list[str]:
    override = os.environ.get("SOFOZIT_CC")
    if override:
        return shlex.split(override)
    from shutil import which
    if which("clang"):
        return ["clang"]
    raise SofozitError("clang is required to compile Sofozit LLVM IR")


def build(source_path: pathlib.Path, output: pathlib.Path, opt: str = "2") -> None:
    try:
        source = source_path.read_text(encoding="utf-8")
        generated = compile_source(source)
    except (OSError, SofozitError) as exc:
        raise SofozitError(f"{source_path}: {exc}") from exc
    with tempfile.TemporaryDirectory(prefix="sofozit-") as temp:
        ir_path = pathlib.Path(temp) / "program.ll"
        ir_path.write_text(generated, encoding="utf-8")
        command = compiler_command() + [f"-O{opt}", str(ir_path), "-lm", "-o", str(output)]
        result = subprocess.run(command, text=True, capture_output=True)
        if result.returncode:
            raise SofozitError(result.stderr.strip() or "native compiler failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sof", description="Sofozit native language compiler")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "run", "emit-llvm"):
        aliases = ["compile"] if command == "build" else []
        p = sub.add_parser(command, aliases=aliases)
        p.add_argument("source", type=pathlib.Path, help="Sofozit source file (.sof)")
        if command == "build":
            p.add_argument("-o", "--output", type=pathlib.Path)
            p.add_argument("-O", "--optimize", choices=("0", "1", "2", "3"), default="2")
    args = parser.parse_args(argv)
    try:
        if args.source.suffix != ".sof":
            raise SofozitError(f"Sofozit source files must use the .sof extension: {args.source}")
        source = args.source.read_text(encoding="utf-8")
        if args.command == "emit-llvm":
            sys.stdout.write(compile_source(source))
        elif args.command in ("build", "compile"):
            output = args.output or args.source.with_suffix("")
            build(args.source, output, args.optimize)
            print(f"Built {output}")
        else:
            with tempfile.TemporaryDirectory(prefix="sofozit-run-") as temp:
                executable = pathlib.Path(temp) / "program"
                build(args.source, executable)
                return subprocess.run([str(executable)]).returncode
    except (OSError, SofozitError) as exc:
        print(f"sof: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
