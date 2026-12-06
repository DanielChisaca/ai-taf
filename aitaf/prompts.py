"""Plantillas de prompt. Cada prompt empieza con una línea TASK para trazabilidad en los registros."""
from __future__ import annotations

import json

SYSTEM = """You are a senior QA engineer who writes integration tests for REST APIs.
You write pytest tests that use only httpx. Tests must be readable and maintainable:
descriptive names, one behaviour per test, clear assertions.
Only use operations, parameters, fields and status codes that appear in the specification
you are given. Never invent endpoints or fields."""

RULES = """Rules for the test file:
- Read the base URL from the BASE_URL environment variable (default "http://localhost:8080").
  Paths in the specification are relative to that base URL (include any basePath or server path shown).
- Use a module-scoped pytest fixture that yields an httpx.Client(base_url=BASE_URL, timeout=10).
- Name tests test_<operation>_<scenario>.
- Assert on the status code and, when a response schema exists, on fields of the JSON body.
- A server error (5xx) is always a failure: assert status codes explicitly.
- When an operation needs an existing resource, create it in the test (or a fixture) through the
  producing operation and use the returned identifier.
- Use only pytest and httpx. No other imports apart from the standard library.
- Answer ONLY with the complete Python file inside a single ```python code block."""


def generate(fragment: str, ops: list[str], hints: list[str]) -> str:
    hint_text = "\n".join(f"- {h}" for h in hints) or "- (none detected)"
    return f"""TASK: generate
OPS: {json.dumps(ops)}

Write a pytest file that tests these operations of the API: {", ".join(ops)}.
For each operation include at least one valid request (expected 2xx, check the body) and, if it has
parameters or a body, at least one invalid request (expected 4xx, never 5xx).

Dependencies between operations:
{hint_text}

{RULES}

Specification fragment:
{fragment}
"""


def more(fragment: str, ops: list[str], existing_tests: list[str]) -> str:
    """Prompt sin información de cobertura (configuración C2): pide escenarios nuevos."""
    names = "\n".join(f"- {n}" for n in existing_tests[-60:]) or "- (none)"
    return f"""TASK: more
OPS: {json.dumps(ops)}

Write a NEW pytest file with additional, different scenarios for these operations: {", ".join(ops)}.
Think about boundary values, optional parameters, combinations of parameters and sequences of calls.
Do not repeat scenarios already covered by these existing tests:
{names}

{RULES}

Specification fragment:
{fragment}
"""


def targeted(fragment: str, targets: dict, existing_tests: list[str]) -> str:
    """Prompt guiado por cobertura (configuración C1): operaciones, códigos y código no cubiertos."""
    lines = []
    if targets.get("operations"):
        lines.append("Operations never exercised successfully:\n" + "\n".join(f"- {o}" for o in targets["operations"]))
    if targets.get("statuses"):
        lines.append("Documented status codes never observed:\n" + "\n".join(f"- {s}" for s in targets["statuses"]))
    if targets.get("code"):
        blocks = []
        for c in targets["code"]:
            blocks.append(f"### {c['where']} (uncovered lines {c['lines']})\n```\n{c['snippet']}\n```")
        lines.append("Server code that no test has executed yet. Infer which requests (endpoint, parameter values,\n"
                     "body, sequence of calls) would make the server execute it:\n" + "\n".join(blocks))
    names = "\n".join(f"- {n}" for n in existing_tests[-60:]) or "- (none)"
    return f"""TASK: targeted
OPS: {json.dumps(targets.get("op_ids", []))}

The current test suite has stopped increasing coverage. Write a NEW pytest file whose tests
specifically exercise the following uncovered behaviour:

{chr(10).join(lines)}

Existing tests (do not repeat them):
{names}

{RULES}

Specification fragment:
{fragment}
"""


def repair(code: str, errors: str, fragment: str) -> str:
    return f"""TASK: repair

The following pytest file has errors in the test code itself (not assertion failures about the API):
collection errors, undefined names, wrong fixture usage, type errors or similar.
Fix the code while keeping the same test scenarios. Keep tests whose only problem is an
assertion failure as they are.

pytest output:
```
{errors}
```

Current file:
```python
{code}
```

{RULES}

Specification fragment (for reference):
{fragment}
"""
