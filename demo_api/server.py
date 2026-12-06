"""Arranca la API de demostración midiendo su cobertura con coverage.py.

Expone /__coverage__ (GET: cobertura acumulada y código no cubierto; POST .../reset), el
equivalente al agente JaCoCo en modo tcpserver para servicios JVM.

Uso: python -m uvicorn demo_api.server:app --port 8765
"""
from __future__ import annotations

import inspect
import threading
from pathlib import Path

import coverage

_SRC = Path(__file__).with_name("shop.py")
_cov = coverage.Coverage(include=[str(_SRC)], branch=True, data_file=None)
_cov.start()
from demo_api import shop  # noqa: E402  (importado tras arrancar la medición)

_cov.stop()  # las líneas que solo se ejecutan al importar se excluyen del cálculo
_lock = threading.Lock()
app = shop.app


def _functions() -> list[tuple[str, int, int]]:
    out = []
    for name, obj in vars(shop).items():
        if inspect.isfunction(obj) and obj.__module__ == shop.__name__:
            lines, start = inspect.getsourcelines(obj)
            out.append((name, start, start + len(lines) - 1))
    return sorted(out, key=lambda f: f[1])


def _body_lines(start: int, end: int, src: list[str]) -> set[int]:
    """Líneas del cuerpo de la función (sin decoradores ni firma), que solo se ejecutan al llamarla."""
    i = start
    while i <= end and not src[i - 1].lstrip().startswith("def "):
        i += 1
    while i <= end and not src[i - 1].rstrip().endswith(":"):
        i += 1
    return set(range(i + 1, end + 1))


@app.get("/__coverage__", include_in_schema=False)
def coverage_report() -> dict:
    with _lock:
        _cov.stop()
        try:
            analysis = _cov._analyze(str(_SRC))  # API interna estable en coverage 7
            nums = analysis.numbers
            statements = set(analysis.statements)
            missing = set(analysis.missing)
            partial = set(analysis.missing_branch_arcs().keys())
        finally:
            _cov.start()
    src = _SRC.read_text(encoding="utf-8").splitlines()
    uncovered = []
    l_cov = l_tot = m_cov = m_tot = 0
    for name, start, end in _functions():
        if name == "reset_state":
            continue
        body = _body_lines(start, end, src) & statements
        miss = body & missing
        m_tot += 1
        l_tot += len(body)
        l_cov += len(body) - len(miss)
        if len(miss) < len(body):
            m_cov += 1
        flagged = sorted(miss | (partial & body))
        if flagged:
            snippet = "\n".join(f"{i:4d} {src[i - 1]}" for i in range(start, end + 1))
            uncovered.append({"where": f"shop.py:{name}", "lines": flagged, "snippet": snippet})
    return {
        "totals": {
            "line_covered": l_cov, "line_total": l_tot,
            "branch_covered": nums.n_branches - nums.n_missing_branches, "branch_total": nums.n_branches,
            "method_covered": m_cov, "method_total": m_tot,
        },
        "uncovered": uncovered,
    }


@app.post("/__coverage__/reset", include_in_schema=False)
def coverage_reset() -> dict:
    with _lock:
        _cov.stop()
        _cov.erase()
        shop.reset_state()
        _cov.start()
    return {"ok": True}


_cov.start()
