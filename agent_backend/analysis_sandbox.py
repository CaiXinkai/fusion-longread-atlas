"""Small fail-closed Python sandbox for analysis of already-returned JSON data.

It is not a general code runner: imports, file/network/process access, dunder
attributes, exceptions, classes and function definitions are rejected.  The
program receives ``data`` and must assign JSON-serializable ``result``.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ALLOWED_NODES = {
    ast.Module, ast.Assign, ast.AnnAssign, ast.Expr, ast.Name, ast.Load, ast.Store,
    ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.If, ast.For,
    ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.comprehension,
    ast.Call, ast.keyword, ast.Attribute, ast.Add, ast.Sub, ast.Mult, ast.Div,
    ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
}
ALLOWED_CALLS = {
    "len", "sum", "min", "max", "sorted", "range", "enumerate", "zip",
    "round", "abs", "all", "any", "list", "dict", "set", "tuple",
}
ALLOWED_METHODS = {"get", "items", "keys", "values", "count", "index"}


class SandboxViolation(ValueError):
    pass


@dataclass(frozen=True)
class SandboxResult:
    result: Any
    duration_ms: float
    output_bytes: int


def validate_program(program: str) -> ast.Module:
    if not program or len(program) > 20_000:
        raise SandboxViolation("Program is empty or exceeds the source limit")
    tree = ast.parse(program, mode="exec")
    assigned_result = False
    for node in ast.walk(tree):
        if type(node) not in ALLOWED_NODES:
            raise SandboxViolation(f"Disallowed syntax: {type(node).__name__}")
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            assigned_result = assigned_result or any(isinstance(target, ast.Name) and target.id == "result" for target in targets)
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise SandboxViolation("Dunder names are forbidden")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in ALLOWED_METHODS:
                raise SandboxViolation("Attribute access is not allowlisted")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id not in ALLOWED_CALLS:
                raise SandboxViolation(f"Call is not allowlisted: {node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr not in ALLOWED_METHODS:
                raise SandboxViolation("Method call is not allowlisted")
    if not assigned_result:
        raise SandboxViolation("Program must assign a result value")
    return tree


class AnalysisSandbox:
    def __init__(self, timeout_seconds: float = 5.0, max_output_bytes: int = 1_000_000):
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.max_output_bytes = max(1024, int(max_output_bytes))

    def run(self, program: str, data: Any) -> SandboxResult:
        validate_program(program)
        import time
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="fusion-analysis-") as directory:
            root = Path(directory)
            input_path = root / "input.json"
            program_path = root / "program.txt"
            output_path = root / "output.json"
            input_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            program_path.write_text(program, encoding="utf-8")
            runner = (
                "import json,sys\n"
                "inp,prog,out=sys.argv[1:4]\n"
                "data=json.load(open(inp,encoding='utf-8'))\n"
                "source=open(prog,encoding='utf-8').read()\n"
                "safe={'len':len,'sum':sum,'min':min,'max':max,'sorted':sorted,'range':range,"
                "'enumerate':enumerate,'zip':zip,'round':round,'abs':abs,'all':all,'any':any,"
                "'list':list,'dict':dict,'set':set,'tuple':tuple,'data':data}\n"
                "exec(compile(source,'<analysis>','exec'),{'__builtins__':safe},safe)\n"
                "payload=json.dumps(safe['result'],ensure_ascii=False).encode('utf-8')\n"
                "open(out,'wb').write(payload)\n"
            )
            environment = {key: value for key, value in os.environ.items() if key in {"SYSTEMROOT", "WINDIR", "TMP", "TEMP"}}
            completed = subprocess.run(
                [sys.executable, "-I", "-c", runner, str(input_path), str(program_path), str(output_path)],
                cwd=root, env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=self.timeout_seconds, shell=False, check=False,
            )
            if completed.returncode != 0:
                raise SandboxViolation("Sandboxed analysis failed")
            size = output_path.stat().st_size
            if size > self.max_output_bytes:
                raise SandboxViolation("Sandboxed result exceeds the output limit")
            result = json.loads(output_path.read_text(encoding="utf-8"))
        return SandboxResult(result, round((time.monotonic() - started) * 1000, 2), size)
