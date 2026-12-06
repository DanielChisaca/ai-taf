"""LLM simulado (doble de prueba) para ejecutar el pipeline sin clave de API.

NO es un modelo de lenguaje y sus resultados no tienen valor experimental: genera tests con
plantillas a partir del fragmento de especificación que recibe en el prompt. Sirve para
comprobar de principio a fin la fontanería (proxy, ejecución, reparación, cobertura, informes).
En la primera generación introduce a propósito un error de código para ejercitar la reparación.
"""
from __future__ import annotations

import json
import random
import re

from .llm import LLMResponse


class ScriptedLLM:
    model = "scripted-fake"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)
        self.calls = 0

    def complete(self, system: str, user: str) -> LLMResponse:
        self.calls += 1
        task = re.search(r"^TASK: (\w+)", user, re.M).group(1)
        if task == "repair":
            code = re.search(r"Current file:\n```python\n(.*?)```", user, re.S).group(1)
            text = code.replace("clientt", "client")
        else:
            frag = json.loads(user.split("Specification fragment", 1)[1].split(":", 1)[1].strip().split("\n... (recortado)")[0])
            ops = json.loads(re.search(r"^OPS: (.*)$", user, re.M).group(1))
            statuses = re.findall(r"-> (\d{3})", user)
            text = self._tests(frag, ops, task, statuses, broken=(self.calls == 1))
        tokens_in = len(system + user) // 4
        return LLMResponse(f"```python\n{text}```", tokens_in, len(text) // 4, 0.01)

    # ------------------------------------------------------------------ plantillas
    def _schema(self, frag: dict, s: dict | None) -> dict:
        s = s or {}
        while "$ref" in s:
            node = frag
            for part in s["$ref"][2:].split("/"):
                node = node.get(part, {})
            s = node
        return s

    def _example(self, frag: dict, s: dict | None, variant: int) -> object:
        s = self._schema(frag, s)
        if "anyOf" in s:
            s = self._schema(frag, next((x for x in s["anyOf"] if x.get("type") != "null"), {}))
        t = s.get("type", "object" if "properties" in s else "string")
        if t == "object":
            return {k: self._example(frag, v, variant) for k, v in (s.get("properties") or {}).items()
                    if k in s.get("required", []) or variant % 2 == 0}
        if t == "integer":
            return [1, 2, 10, 13, 0, 5][variant % 6] if variant else int(s.get("default", 3) or 3)
        if t == "number":
            return [9.5, 20.0, 1.0, 100.0][variant % 4]
        if t == "boolean":
            return variant % 2 == 0
        if t == "array":
            return [self._example(frag, s.get("items"), variant)]
        if "enum" in s:
            return s["enum"][variant % len(s["enum"])]
        return ["item", "WELCOME10", "VIP-1234", "clearance", "general"][variant % 5] + ("" if variant < 5 else str(variant))

    def _operations(self, frag: dict) -> dict[str, tuple[str, str, dict, dict]]:
        out = {}
        for path, item in frag.get("paths", {}).items():
            for method, op in item.items():
                if method in ("get", "post", "put", "patch", "delete") and isinstance(op, dict):
                    out[op.get("operationId", f"{method}_{path}")] = (method, path, op, item)
        return out

    def _call(self, frag: dict, method: str, path: str, op: dict, variant: int, invalid: bool) -> str:
        url = path
        query = {}
        for p in op.get("parameters", []):
            val = self._example(frag, p.get("schema"), variant)
            if invalid and isinstance(val, (int, float)):
                val = -abs(val) - 1
            if p.get("in") == "path":
                url = url.replace("{" + p["name"] + "}", str(999999 if invalid else val))
            elif p.get("in") == "query":
                query[p["name"]] = val
        args = [repr(url)]
        if query:
            args.append(f"params={query!r}")
        body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
        if body is not None:
            payload = {} if invalid else self._example(frag, body, variant)
            args.append(f"json={payload!r}")
        return f"client.{method}({', '.join(args)})"

    def _tests(self, frag: dict, ops: list[str], task: str, statuses: list[str], broken: bool) -> str:
        allops = self._operations(frag)
        chosen = [o for o in ops if o in allops] or list(allops)
        lines = [
            "import os", "", "import httpx", "import pytest", "",
            'BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")', "", "",
            '@pytest.fixture(scope="module")', "def client():",
            "    with httpx.Client(base_url=BASE_URL, timeout=10) as c:", "        yield c", "",
        ]
        n = 0
        rounds = {"generate": 1, "more": 2, "targeted": 3}.get(task, 1)
        for op_id in chosen:
            method, path, op, _ = allops[op_id]
            for r in range(rounds):
                variant = self.rng.randint(0, 12) if task != "generate" else 0
                for invalid in (False, True):
                    n += 1
                    fixture = "clientt" if broken and n == 1 else "client"
                    kind = "invalid" if invalid else "valid"
                    lines += [
                        "", f"def test_{op_id}_{kind}_{task}_{n}({fixture}):",
                        f"    response = {self._call(frag, method, path, op, variant, invalid)}",
                        "    assert response.status_code < 500",
                    ]
        return "\n".join(lines) + "\n"
