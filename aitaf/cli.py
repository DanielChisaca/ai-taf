"""Línea de órdenes de AI-TAF.

  aitaf run --spec URL|fichero --base-url URL --mode C1 [--coverage-config cov.yaml] [--llm claude-code|claude-api|fake]
  aitaf experiment experiments/matrix.yaml
  aitaf stats results/results.csv
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import yaml

from .covscan import make_backend
from .orchestrator import Orchestrator, RunConfig
from .spec import ApiSpec


def make_llm(kind: str, model: str, effort: str, seed: int = 0):
    if kind == "fake":
        from .fake_llm import ScriptedLLM

        return ScriptedLLM(seed)
    if kind == "claude-code":
        from .llm import ClaudeCodeLLM

        return ClaudeCodeLLM(model=model, effort=effort)
    from .llm import AnthropicLLM  # kind == "claude-api": requiere ANTHROPIC_API_KEY

    return AnthropicLLM(model=model, effort=effort)


def cmd_run(a: argparse.Namespace) -> int:
    spec = ApiSpec.load(a.spec)
    cov_cfg = yaml.safe_load(Path(a.coverage_config).read_text()) if a.coverage_config else None
    cfg = RunConfig(mode=a.mode, budget_seconds=a.budget, max_input_tokens=a.max_input_tokens,
                    max_output_tokens=a.max_output_tokens, ops_per_prompt=a.ops_per_prompt,
                    max_iterations=a.max_iterations)
    out = Path(a.out) / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{a.mode}"
    orch = Orchestrator(cfg, spec, make_llm(a.llm, a.model, a.effort, a.seed), make_backend(cov_cfg), a.base_url, out)
    res = orch.run()
    print(json.dumps(res.summary, indent=2, ensure_ascii=False))
    print(f"\nInforme: {out / 'report.md'}\nSuite generada: {out / 'tests'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="aitaf", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="genera y mejora una suite para una API")
    r.add_argument("--spec", required=True, help="URL o fichero del OpenAPI")
    r.add_argument("--base-url", required=True, help="URL base del servicio bajo prueba")
    r.add_argument("--mode", default="C1", choices=["C1", "C2", "C3"])
    r.add_argument("--coverage-config", help="YAML con el backend de cobertura (jacoco, http o none)")
    r.add_argument("--llm", default="claude-code", choices=["claude-code", "claude-api", "fake"])
    r.add_argument("--model", default="claude-haiku-5-5")
    r.add_argument("--effort", default="medium")
    r.add_argument("--seed", type=int, default=0, help="semilla del LLM simulado")
    r.add_argument("--budget", type=int, default=3600, help="segundos")
    r.add_argument("--max-input-tokens", type=int, default=1_000_000)
    r.add_argument("--max-output-tokens", type=int, default=300_000)
    r.add_argument("--ops-per-prompt", type=int, default=4)
    r.add_argument("--max-iterations", type=int)
    r.add_argument("--out", default="out/runs")
    r.set_defaults(func=cmd_run)

    e = sub.add_parser("experiment", help="ejecuta la matriz de experimentos (C1–C4 × APIs × repeticiones)")
    e.add_argument("matrix")
    e.add_argument("--only-api", action="append")
    e.add_argument("--only-config", action="append")
    e.add_argument("--dry-run", action="store_true")
    e.add_argument("--output", default=None, help="carpeta de resultados (sustituye a 'output' de la matriz); "
                   "permite lanzar cada API en paralelo con su propio results.csv")
    e.set_defaults(func=lambda a: __import__("aitaf.experiments", fromlist=["main"]).main(a))

    s = sub.add_parser("stats", help="análisis estadístico (Mann-Whitney U y Â12) de results.csv")
    s.add_argument("results", nargs="+", help="uno o varios results.csv (p. ej. uno por API)")
    s.add_argument("--out", default=None)
    s.set_defaults(func=lambda a: __import__("aitaf.stats", fromlist=["main"]).main(a))

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
