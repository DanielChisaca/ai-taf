"""

Uso:
    export ANTHROPIC_API_KEY=...
    python3 scripts/03_llm_test.py --base-url http://localhost:8080 --ops 5

Requisitos: pip install -r requirements.txt
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "generated"
OUT = ROOT / "out"
SPEC_CANDIDATES = ["/v3/api-docs", "/v2/api-docs", "/openapi.json", "/swagger.json", "/api-docs"]

# Precios por millón de tokens (USD) consultados el 7/11/2026 en la documentación de Anthropic.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0)}

SYSTEM = (
    "Eres un ingeniero de QA experto en APIs REST. Escribes tests de integración con pytest y httpx, "
    "legibles y mantenibles. Solo usas operaciones, parámetros y campos que aparecen en la "
    "especificación que se te da; no inventes endpoints."
)

PROMPT = """Genera un único fichero Python de tests pytest para las operaciones de esta API.

Reglas:
- Lee la URL base de la variable de entorno BASE_URL (por defecto http://localhost:8080).
- Usa httpx.Client con timeout=10 en un fixture de pytest con scope="module".
- Al menos un test por operación: un caso válido (respuesta 2xx y cuerpo conforme al esquema) y,
  si tiene parámetros, un caso inválido (se espera 4xx, nunca 5xx).
- Nombres descriptivos: test_<operacion>_<escenario>.
- Aserciones sobre el código de estado y, cuando exista esquema, sobre los campos del cuerpo.
- Sin dependencias distintas de pytest y httpx.
- Responde SOLO con el código, dentro de un bloque ```python.

Especificación (fragmento con las operaciones seleccionadas):
{spec}
"""

REPAIR = """El fichero de tests que generaste falla por errores del propio código del test
(no por aserciones sobre la API). Corrígelo manteniendo los mismos casos. Responde SOLO con el
fichero completo en un bloque ```python.

Salida de pytest:
{error}

Fichero actual:
```python
{code}
```"""


def fetch_spec(base_url: str) -> tuple[dict, str]:
    with httpx.Client(timeout=10) as c:
        for path in SPEC_CANDIDATES:
            try:
                r = c.get(base_url + path)
                if r.status_code == 200 and ("paths" in r.text):
                    return r.json(), path
            except httpx.HTTPError:
                pass
    sys.exit(f"No se encontró el OpenAPI en {base_url} (probadas: {SPEC_CANDIDATES})")


def select_ops(spec: dict, n: int) -> dict:
    """Recorta la especificación a las n primeras operaciones y a las definiciones que usan."""
    paths, count = {}, 0
    for p, item in spec.get("paths", {}).items():
        for method, op in item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            paths.setdefault(p, {})[method] = op
            count += 1
            if count >= n:
                break
        if count >= n:
            break
    small = {k: v for k, v in spec.items() if k not in ("paths", "definitions", "components")}
    small["paths"] = paths
    text = json.dumps(paths)
    refs = set(re.findall(r"#/(?:definitions|components/schemas)/([\w.\-]+)", text))
    if "definitions" in spec:
        small["definitions"] = {k: v for k, v in spec["definitions"].items() if k in refs}
    if "components" in spec:
        schemas = spec["components"].get("schemas", {})
        small["components"] = {"schemas": {k: v for k, v in schemas.items() if k in refs}}
    return small


def call_llm(client, model: str, effort: str, messages: list[dict], usage: dict) -> str:
    resp = client.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=messages,
        output_config={"effort": effort},
    )
    usage["input"] += resp.usage.input_tokens
    usage["output"] += resp.usage.output_tokens
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    m = re.search(r"```python\n(.*?)```", text, re.S)
    return m.group(1) if m else text


def run_pytest(path: Path, base_url: str) -> tuple[int, str, dict]:
    junit = OUT / "llm-junit.xml"
    env = {**os.environ, "BASE_URL": base_url}
    p = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(path), f"--junitxml={junit}"],
        capture_output=True, text=True, env=env,
    )
    out = p.stdout + p.stderr
    stats = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|error|errors)", out)}
    return p.returncode, out, stats


def code_errors(output: str) -> bool:
    """True si hay errores del propio test (colección, NameError, TypeError...), no solo AssertionError."""
    if "ERROR collecting" in output or "SyntaxError" in output:
        return True
    return bool(re.search(r"\b(NameError|TypeError|AttributeError|ImportError|KeyError|fixture '.*' not found)\b", output))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8080")
    ap.add_argument("--ops", type=int, default=5, help="número de operaciones a incluir")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--effort", default="medium")
    args = ap.parse_args()

    import anthropic  # importado aquí para que --help funcione sin la dependencia

    GEN.mkdir(exist_ok=True)
    OUT.mkdir(exist_ok=True)
    spec, spec_path = fetch_spec(args.base_url)
    (OUT / "spec_path.txt").write_text(spec_path)
    small = select_ops(spec, args.ops)
    print(f"OpenAPI en {spec_path}: {sum(len(v) for v in small['paths'].values())} operaciones seleccionadas")

    client = anthropic.Anthropic()
    usage = {"input": 0, "output": 0}
    t0 = time.time()
    prompt = PROMPT.format(spec=json.dumps(small, indent=1)[:200_000])
    messages = [{"role": "user", "content": prompt}]
    code = call_llm(client, args.model, args.effort, messages, usage)
    test_file = GEN / "test_llm.py"
    test_file.write_text(code)

    rc, output, stats = run_pytest(test_file, args.base_url)
    repaired = False
    if code_errors(output):
        print("Errores en el código del test: un intento de reparación...")
        repaired = True
        code = call_llm(client, args.model, args.effort,
                        [{"role": "user", "content": REPAIR.format(error=output[-6000:], code=code)}], usage)
        test_file.write_text(code)
        rc, output, stats = run_pytest(test_file, args.base_url)

    pin, pout = PRICES.get(args.model, (0, 0))
    cost = usage["input"] / 1e6 * pin + usage["output"] / 1e6 * pout
    report = {
        "modelo": args.model, "effort": args.effort, "spec_path": spec_path,
        "reparado": repaired, "pytest": stats, "tokens": usage,
        "coste_usd_estimado": round(cost, 4), "segundos": round(time.time() - t0, 1),
    }
    (OUT / "llm-informe.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(output[-2500:])
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
