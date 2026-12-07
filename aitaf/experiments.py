"""Matriz de experimentos: configuraciones C1–C4 × APIs × repeticiones (apartado 3.5 de la memoria).

Cada ejecución:
1. recrea el contenedor del servicio (base de datos y cobertura limpias);
2. ejecuta la configuración (C1–C3 con AI-TAF, C4 con EvoMaster en caja negra);
3. mide igual para todas las herramientas: JaCoCo para el código y el proxy para la especificación;
4. añade una fila a results.csv (reanudable: las filas ya hechas se saltan).
"""
from __future__ import annotations

import csv
import json
import shlex
import subprocess
import time
from pathlib import Path

import httpx
import yaml

from .covscan import SpecCoverage, make_backend
from .orchestrator import Orchestrator, RunConfig
from .proxy import TrafficProxy, read_traffic
from .spec import ApiSpec

FIELDS = ["api", "config", "rep", "line_coverage", "branch_coverage", "method_covered", "operation_coverage",
          "status_coverage", "faults_5xx", "unmatched_requests", "tests", "executable_ratio_first_attempt",
          "executable_ratio_final", "suite_line_coverage", "input_tokens", "output_tokens", "cost_usd",
          "seconds", "stop_reason", "run_dir"]


def _sh(cmd: list[str] | str, timeout: int = 900) -> str:
    cmd = shlex.split(cmd) if isinstance(cmd, str) else cmd
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"Falló: {' '.join(cmd)}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p.stdout


def restart_sut(api: dict) -> None:
    if "compose_file" not in api:
        return
    _sh(["docker", "compose", "-f", api["compose_file"], "up", "-d", "--force-recreate", "--wait", api["service"]], timeout=900)
    deadline = time.time() + 300
    while time.time() < deadline:
        try:
            if httpx.get(api["spec"], timeout=5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(3)
    raise RuntimeError(f"El servicio {api['service']} no respondió en {api['spec']}")


def run_evomaster(api: dict, m: dict, rep: int, run_dir: Path) -> dict:
    """C4: EvoMaster en caja negra contra el proxy, con la misma medición de cobertura."""
    spec = ApiSpec.load(api["spec"])
    backend = make_backend(api.get("coverage"))
    backend.reset()
    log = run_dir / "traffic.jsonl"
    evo = m.get("evomaster", {})
    upstream = api["base_url"]
    t0 = time.time()
    with TrafficProxy(upstream, log, host="0.0.0.0") as proxy:
        target = f"http://host.docker.internal:{proxy.port}"
        spec_path = httpx.URL(api["spec"]).raw_path.decode()
        out = run_dir / "evomaster"
        out.mkdir(parents=True, exist_ok=True)
        cmd = ["docker", "run", "--rm", "--add-host=host.docker.internal:host-gateway",
               "-v", f"{out.resolve()}:/generated", evo.get("image", "webfuzzing/evomaster"),
               "--blackBox", "true", "--bbSwaggerUrl", target + spec_path, "--bbTargetUrl", target,
               "--outputFormat", evo.get("output_format", "PYTHON_UNITTEST"), "--outputFolder", "/generated",
               "--maxTime", f"{m['budget_seconds']}s", "--seed", str(rep)] + list(evo.get("extra_args", []))
        (run_dir / "evomaster_cmd.txt").write_text(" ".join(cmd))
        (run_dir / "evomaster.log").write_text(_sh(cmd, timeout=m["budget_seconds"] + 900))
    sc = SpecCoverage(spec)
    sc.update(read_traffic(log))
    code = backend.snapshot()
    s = sc.summary()
    return {"line_coverage": code.summary()["line_coverage"], "branch_coverage": code.summary()["branch_coverage"],
            "method_covered": code.method_covered, "operation_coverage": s["operation_coverage"],
            "status_coverage": s["status_coverage"], "faults_5xx": s["faults_5xx"],
            "unmatched_requests": s["unmatched_requests"], "tests": "", "executable_ratio_first_attempt": "",
            "executable_ratio_final": "", "suite_line_coverage": "", "input_tokens": 0, "output_tokens": 0,
            "cost_usd": 0, "seconds": round(time.time() - t0, 1), "stop_reason": "maxTime"}


def run_aitaf(api: dict, m: dict, config: str, rep: int, run_dir: Path, llm_factory) -> dict:
    spec = ApiSpec.load(api["spec"])
    cfg = RunConfig(mode=config, budget_seconds=m["budget_seconds"], max_input_tokens=m.get("max_input_tokens", 1_000_000),
                    max_output_tokens=m.get("max_output_tokens", 300_000), ops_per_prompt=m.get("ops_per_prompt", 4))
    orch = Orchestrator(cfg, spec, llm_factory(rep), make_backend(api.get("coverage")), api["base_url"], run_dir)
    s = orch.run().summary
    code = s["process"]["code"] or {}
    suite_code = (s.get("suite") or {}).get("code") or {}
    sp = s["process"]["spec"]
    return {"line_coverage": code.get("line_coverage"), "branch_coverage": code.get("branch_coverage"),
            "method_covered": code.get("method_covered"), "operation_coverage": sp["operation_coverage"],
            "status_coverage": sp["status_coverage"], "faults_5xx": sp["faults_5xx"],
            "unmatched_requests": sp["unmatched_requests"], "tests": s["tests_final"],
            "executable_ratio_first_attempt": s["executable_ratio_first_attempt"],
            "executable_ratio_final": s["executable_ratio_final"], "suite_line_coverage": suite_code.get("line_coverage"),
            "input_tokens": s["input_tokens"], "output_tokens": s["output_tokens"], "cost_usd": s["cost_usd"],
            "seconds": s["seconds"], "stop_reason": s["stop_reason"]}


def main(a) -> int:
    from .cli import make_llm

    m = yaml.safe_load(Path(a.matrix).read_text())
    out = Path(getattr(a, "output", None) or m.get("output", "results"))
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "results.csv"
    done = set()
    if csv_path.exists():
        with csv_path.open() as f:
            done = {(r["api"], r["config"], r["rep"]) for r in csv.DictReader(f)}
    apis = {k: v for k, v in m["apis"].items() if not a.only_api or k in a.only_api}
    configs = [c for c in m["configs"] if not a.only_config or c in a.only_config]
    plan = [(api, c, rep) for rep in range(1, m["repetitions"] + 1) for api in apis for c in configs
            if (api, c, str(rep)) not in done]
    print(f"{len(plan)} ejecuciones pendientes ({len(done)} ya hechas) en {csv_path}")
    if a.dry_run:
        for p in plan:
            print("  ", *p)
        return 0
    llm_factory = lambda rep: make_llm(m.get("llm", "claude-code"), m.get("model", "claude-haiku-5-5"), m.get("effort", "medium"), seed=rep)
    new_file = not csv_path.exists()
    with csv_path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for i, (api_name, config, rep) in enumerate(plan, 1):
            api = apis[api_name]
            run_dir = out / "runs" / api_name / config / f"rep{rep:02d}"
            run_dir.mkdir(parents=True, exist_ok=True)
            print(f"[{i}/{len(plan)}] {api_name} {config} rep {rep}", flush=True)
            try:
                restart_sut(api)
                row = run_evomaster(api, m, rep, run_dir) if config == "C4" else run_aitaf(api, m, config, rep, run_dir, llm_factory)
            except Exception as e:  # una ejecución fallida no detiene la matriz; queda registrada
                (run_dir / "error.txt").write_text(repr(e))
                print(f"   ERROR: {e}", flush=True)
                continue
            w.writerow({"api": api_name, "config": config, "rep": rep, "run_dir": str(run_dir), **row})
            f.flush()
            print("   " + json.dumps({k: row[k] for k in ("line_coverage", "status_coverage", "faults_5xx", "cost_usd")}), flush=True)
    return 0
