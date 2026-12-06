"""Extracción y validación del código devuelto por el LLM."""
from __future__ import annotations

import ast
import re

FENCE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)


def extract_code(text: str) -> str:
    blocks = FENCE.findall(text)
    if blocks:
        return max(blocks, key=len).strip() + "\n"
    return text.strip() + "\n"


def syntax_error(code: str) -> str | None:
    try:
        ast.parse(code)
    except SyntaxError as e:
        return f"SyntaxError: {e.msg} (line {e.lineno})"
    return None


def test_names(code: str) -> list[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return re.findall(r"def (test_\w+)", code)
    return [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")]


def forbidden_imports(code: str, allowed: set[str] | None = None) -> list[str]:
    """Importaciones de terceros no permitidas (RNF4: solo pytest y httpx más la biblioteca estándar)."""
    import sys

    allowed = (allowed or set()) | {"pytest", "httpx"} | set(sys.stdlib_module_names)
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bad += [a.name for a in n.names if a.name.split(".")[0] not in allowed]
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            if n.module.split(".")[0] not in allowed:
                bad.append(n.module)
    return bad
