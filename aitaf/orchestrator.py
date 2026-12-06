"""ResultAI: orquesta generación, reparación y bucle guiado por cobertura (RF3, RF5, RF7, RF9).

Configuraciones:
- C1: generación + reparación + bucle guiado por cobertura (activado al detectar estancamiento).
- C2: generación + reparación + más generación sin información de cobertura (ablación).
- C3: una sola pasada, sin reparación ni bucle (línea base de RQ1).
"""
from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import prompts
from .codeutil import extract_code, forbidden_imports, syntax_error, test_names
from .covscan import CodeCoverage, CoverageBackend, SpecCoverage
from .depgraph import batches, build_edges, hints_for
from .llm import BudgetExhausted, LLMClient, MeteredLLM, Usage
from .proxy import TrafficProxy, read_traffic
from .runner import FileResult, TestRunner
from .spec import ApiSpec, Operation


@dataclass
class RunConfig:
    mode: str = "C1"
    budget_seconds: int = 3600
    max_input_tokens: int = 1_000_000
    max_output_tokens: int = 300_000
    ops_per_prompt: int = 4
    max_repairs: int = 2
    plateau_epsilon: float = 0.005
    plateau_patience: int = 2
    stop_after_no_gain: int = 6
    max_target_attempts: int = 2
    max_code_targets: int = 3
    max_iterations: int | None = None
    replay_suite: bool = True

    def __post_init__(self):
        self.mode = self.mode.upper()
        if self.mode not in ("C1", "C2", "C3"):
            raise ValueError("mode debe ser C1, C2 o C3")
        if self.mode == "C3":
            self.max_repairs = 0


@dataclass
class FileRecord:
    file: str
    kind: str
    tests: int
    executable_first: int
    executable_final: int
    tests_first: int
    repairs: int
    kept: bool
    seconds: float


@dataclass
class Iteration:
    t: float
    kind: str
    file: str
    progress: float
    gain: float
    line_coverage: float | None
    status_coverage: float
    operation_coverage: float
    input_tokens: int
    output_tokens: int


@dataclass
class RunResult:
    config: dict
    files: list[FileRecord] = field(default_factory=list)
    iterations: list[Iteration] = field(default_factory=list)
    summary: dict = field(default_factory=dict)


class Orchestrator:
    def __init__(self, cfg: RunConfig, spec: ApiSpec, llm: LLMClient, coverage: CoverageBackend,
                 base_url: str, out_dir: Path, log=print):
        self.cfg = cfg
        self.spec = spec
        self.coverage = coverage
        self.base_url = base_url
        self.out = Path(out_dir).resolve()
        self.tests_dir = self.out / "tests"
        self.rejected_dir = self.out / "rejected"
        self.traffic_log = self.out / "traffic.jsonl"
        self.log = log
        self.usage = Usage(llm.model, cfg.max_input_tokens, cfg.max_output_tokens)
        self.llm = MeteredLLM(llm, self.usage)
        self.edges = build_edges(spec)
        self.batches = batches(spec, cfg.ops_per_prompt)
        self.spec_cov = SpecCoverage(spec)
        self.code_cov: CodeCoverage | None = None
        self.result = RunResult(config=asdict(cfg))
        self._traffic_seen = 0
        self._n = 0
        self._attempts: dict[str, int] = {}
        self._rr = 0
        self._t0 = 0.0
        self._guided = False  # C1 pasa a modo guiado al detectar el primer estancamiento

    # ------------------------------------------------------------------ utilidades
    def _elapsed(self) -> float:
        return time.time() - self._t0

    def _time_left(self) -> float:
        return self.cfg.budget_seconds - self._elapsed()

    def _measure(self) -> float:
        self.spec_cov.update(read_traffic(self.traffic_log, since_line=self._traffic_seen))
        self._traffic_seen = self.spec_cov.requests
        try:
            self.code_cov = self.coverage.snapshot()
        except Exception as e:  # la cobertura de código no debe tumbar la ejecución
            self.log(f"[aviso] no se pudo leer la cobertura de código: {e}")
        return self._progress()

    def _progress(self) -> float:
        """Señal de progreso: cobertura de líneas si existe; si no, cobertura de códigos de estado."""
        if self.code_cov and self.code_cov.line_total:
            return self.code_cov.line_ratio
        return self.spec_cov.status_coverage

    def _existing_tests(self) -> list[str]:
        names: list[str] = []
        for f in sorted(self.tests_dir.glob("test_*.py")):
            names += test_names(f.read_text(encoding="utf-8"))
        return names

    def _ops_fragment(self, ops: list[Operation]) -> str:
        return self.spec.fragment_json(ops)

    # ---------------------------------------------------------- un fichero de tests
    def _generate_file(self, kind: str, prompt: str, ops: list[Operation]) -> FileResult | None:
        self._n += 1
        path = self.tests_dir / f"test_{self._n:03d}_{kind}.py"
        t0 = time.time()
        code = extract_code(self.llm.ask(kind, prompts.SYSTEM, prompt))
        path.write_text(code, encoding="utf-8")
        first = res = self._run(path, code)
        repairs = 0
        fragment = self._ops_fragment(ops)
        while res.has_code_errors and repairs < self.cfg.max_repairs and self._time_left() > 0:
            repairs += 1
            fixed = extract_code(self.llm.ask("repair", prompts.SYSTEM, prompts.repair(code, res.error_digest(), fragment)))
            path.write_text(fixed, encoding="utf-8")
            res2 = self._run(path, fixed)
            if res2.executable >= res.executable and (not res2.collection_error or res.collection_error):
                code, res = fixed, res2
            else:
                path.write_text(code, encoding="utf-8")  # se conserva la versión anterior, que era mejor
        kept = not res.collection_error and res.executable > 0
        if not kept:
            self.rejected_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), self.rejected_dir / path.name)
        self.result.files.append(FileRecord(path.name, kind, len(res.tests), first.executable, res.executable,
                                            len(first.tests), repairs, kept, round(time.time() - t0, 1)))
        self.log(f"  {path.name}: {res.executable}/{len(res.tests)} ejecutables"
                 f" (1.er intento {first.executable}/{len(first.tests)}, reparaciones {repairs}){'' if kept else ' -> descartado'}")
        return res

    def _run(self, path: Path, code: str) -> FileResult:
        err = syntax_error(code)
        bad = forbidden_imports(code)
        if err or bad:
            fr = FileResult(path, collection_error=err or f"Importaciones no permitidas: {bad}")
            return fr
        runner = TestRunner(self.tests_dir, self.proxy.url, self.traffic_log,
                            timeout=int(max(60, min(600, self._time_left() + 60))))
        return runner.run(path)

    def _record_iteration(self, kind: str, file: str, before: float) -> float:
        progress = self._measure()
        gain = progress - before
        self.result.iterations.append(Iteration(
            round(self._elapsed(), 1), kind, file, round(progress, 4), round(gain, 4),
            None if not (self.code_cov and self.code_cov.line_total) else round(self.code_cov.line_ratio, 4),
            round(self.spec_cov.status_coverage, 4), round(self.spec_cov.operation_coverage, 4),
            self.usage.input_tokens, self.usage.output_tokens))
        return progress

    # -------------------------------------------------------------- objetivos C1
    def _plateau(self) -> bool:
        its = self.result.iterations
        p = self.cfg.plateau_patience
        return len(its) >= p and all(i.gain < self.cfg.plateau_epsilon for i in its[-p:])

    def _take(self, key: str) -> bool:
        if self._attempts.get(key, 0) >= self.cfg.max_target_attempts:
            return False
        self._attempts[key] = self._attempts.get(key, 0) + 1
        return True

    def _select_targets(self) -> dict | None:
        ops = [o for o in self.spec_cov.uncovered_operations() if self._take(f"op:{o}")][:3]
        statuses = [(o, c) for o, c in self.spec_cov.uncovered_statuses() if self._take(f"st:{o}:{c}")][:6]
        code = []
        if self.code_cov:
            for u in self.code_cov.uncovered:
                if len(code) >= self.cfg.max_code_targets:
                    break
                if self._take(f"code:{u.where}:{','.join(map(str, u.lines))}"):
                    code.append({"where": u.where, "lines": u.lines, "snippet": u.snippet or "(source not available)"})
        if not (ops or statuses or code):
            return None
        op_ids = list(dict.fromkeys(ops + [o for o, _ in statuses]))
        involved = [self.spec.by_id(o) for o in op_ids]
        # Los productores de las operaciones implicadas también entran en el fragmento.
        producers = {e.producer for e in self.edges if e.consumer in op_ids}
        involved += [self.spec.by_id(p) for p in producers if p not in op_ids]
        if code or not involved:
            involved = self.spec.operations  # el código puede pertenecer a cualquier endpoint
        return {
            "operations": [f"{o} ({self.spec.by_id(o).method} {self.spec.by_id(o).full_path})" for o in ops],
            "statuses": [f"{o} ({self.spec.by_id(o).method} {self.spec.by_id(o).full_path}) -> {c}" for o, c in statuses],
            "code": code, "op_ids": op_ids, "_ops": involved,
        }

    # ------------------------------------------------------------------ ejecución
    def run(self) -> RunResult:
        self.out.mkdir(parents=True, exist_ok=True)
        self.tests_dir.mkdir(parents=True, exist_ok=True)
        self._t0 = time.time()
        self.proxy = TrafficProxy(self.base_url, self.traffic_log).start()
        stop_reason = "fin del bucle"
        try:
            self.coverage.reset()
            progress = self._measure()
            self.log(f"[{self.cfg.mode}] {len(self.spec.operations)} operaciones, {len(self.batches)} lotes, "
                     f"{len(self.edges)} dependencias detectadas")
            # Fase 1: generación inicial por lotes
            for batch in self.batches:
                if self._time_left() <= 0:
                    stop_reason = "presupuesto de tiempo"
                    break
                ids = [o.op_id for o in batch]
                prompt = prompts.generate(self._ops_fragment(batch), ids, hints_for(batch, self.edges))
                self._generate_file("generate", prompt, batch)
                progress = self._record_iteration("generate", f"test_{self._n:03d}", progress)
            # Fase 2: bucle (C1 guiado por cobertura, C2 sin guía)
            no_gain = 0
            while self.cfg.mode != "C3" and self._time_left() > 0:
                if self.cfg.max_iterations is not None and len(self.result.iterations) >= self.cfg.max_iterations:
                    stop_reason = "máximo de iteraciones"
                    break
                if no_gain >= self.cfg.stop_after_no_gain:
                    stop_reason = f"sin mejora en {no_gain} iteraciones"
                    break
                kind = "more"
                if self.cfg.mode == "C1" and (self._guided or self._plateau()):
                    if not self._guided:
                        self.log("  estancamiento detectado: se activa el bucle guiado por cobertura")
                    self._guided = True
                    targets = self._select_targets()
                    if targets is not None:
                        kind = "targeted"
                        ops = targets.pop("_ops")
                        prompt = prompts.targeted(self._ops_fragment(ops), targets, self._existing_tests())
                if kind == "more":
                    batch = self.batches[self._rr % len(self.batches)]
                    self._rr += 1
                    ops = batch
                    prompt = prompts.more(self._ops_fragment(batch), [o.op_id for o in batch], self._existing_tests())
                self._generate_file(kind, prompt, ops)
                before = progress
                progress = self._record_iteration(kind, f"test_{self._n:03d}", progress)
                no_gain = 0 if progress - before >= self.cfg.plateau_epsilon else no_gain + 1
            else:
                if self.cfg.mode != "C3" and self._time_left() <= 0:
                    stop_reason = "presupuesto de tiempo"
        except BudgetExhausted as e:
            stop_reason = str(e)
        finally:
            self._measure()
            process_code = self.code_cov
            process_spec = self.spec_cov.summary()
            suite = self._replay() if self.cfg.replay_suite else {}
            self.proxy.stop()
        self.result.summary = self._summary(stop_reason, process_spec, process_code, suite)
        self._write_reports()
        return self.result

    def _replay(self) -> dict:
        """Ejecuta la suite final completa, con la cobertura a cero, para medir la cobertura de la suite."""
        files = sorted(self.tests_dir.glob("test_*.py"))
        if not files:
            return {}
        try:
            self.coverage.reset()
        except Exception as e:
            self.log(f"[aviso] no se pudo resetear la cobertura para la repetición final: {e}")
        replay_log = self.out / "traffic_replay.jsonl"
        runner = TestRunner(self.tests_dir, self.proxy.url, self.traffic_log, timeout=1800)
        start_line = len(read_traffic(self.traffic_log))
        res = runner.run(self.tests_dir)
        traffic = read_traffic(self.traffic_log, since_line=start_line)
        replay_log.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in traffic), encoding="utf-8")
        sc = SpecCoverage(self.spec)
        sc.update(traffic)
        try:
            code = self.coverage.snapshot()
        except Exception:
            code = None
        return {"tests": len(res.tests), "passed": sum(t.outcome == "passed" for t in res.tests),
                "executable": res.executable, "spec": sc.summary(), "code": code.summary() if code else None,
                "faults": [{"operation": k[0], "status": k[1], **v} for k, v in sc.faults.items()]}

    def _summary(self, stop_reason: str, spec_summary: dict, code: CodeCoverage | None, suite: dict) -> dict:
        files = self.result.files
        tests_first = sum(f.tests_first for f in files)
        exe_first = sum(f.executable_first for f in files)
        tests_final = sum(f.tests for f in files if f.kept)
        exe_final = sum(f.executable_final for f in files if f.kept)
        return {
            "mode": self.cfg.mode, "model": self.usage.model, "stop_reason": stop_reason,
            "seconds": round(self._elapsed(), 1), "files_generated": len(files),
            "files_kept": sum(f.kept for f in files), "repairs": sum(f.repairs for f in files),
            "tests_first_attempt": tests_first,
            "executable_ratio_first_attempt": round(exe_first / tests_first, 4) if tests_first else 0.0,
            "tests_final": tests_final,
            "executable_ratio_final": round(exe_final / tests_final, 4) if tests_final else 0.0,
            "llm_calls": self.usage.calls, "input_tokens": self.usage.input_tokens,
            "output_tokens": self.usage.output_tokens, "cost_usd": round(self.usage.cost_usd, 4),
            "process": {"spec": spec_summary, "code": code.summary() if code else None},
            "suite": suite,
        }

    def _write_reports(self) -> None:
        data = {"summary": self.result.summary, "config": self.result.config,
                "files": [asdict(f) for f in self.result.files],
                "iterations": [asdict(i) for i in self.result.iterations],
                "llm_calls": self.usage.log}
        (self.out / "report.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        (self.out / "report.md").write_text(render_markdown(data), encoding="utf-8")


def _pct(x) -> str:
    return "—" if x is None else f"{100 * x:.1f} %"


def render_markdown(data: dict) -> str:
    s = data["summary"]
    pc, ps = s["process"]["code"] or {}, s["process"]["spec"]
    su = s.get("suite") or {}
    lines = [
        f"# Informe AI-TAF — {s['mode']}", "",
        f"- Modelo: `{s['model']}` · llamadas: {s['llm_calls']} · tokens: {s['input_tokens']} entrada / {s['output_tokens']} salida · coste: {s['cost_usd']} USD",
        f"- Duración: {s['seconds']} s · motivo de parada: {s['stop_reason']}",
        f"- Ficheros: {s['files_generated']} generados, {s['files_kept']} conservados · reparaciones: {s['repairs']}",
        f"- Tests ejecutables: {_pct(s['executable_ratio_first_attempt'])} al primer intento → {_pct(s['executable_ratio_final'])} al final ({s['tests_final']} tests)",
        "", "| Métrica | Proceso completo | Suite final (repetición) |", "|---|---|---|",
        f"| Cobertura de líneas | {_pct(pc.get('line_coverage'))} | {_pct(((su.get('code') or {}).get('line_coverage')))} |",
        f"| Cobertura de ramas | {_pct(pc.get('branch_coverage'))} | {_pct(((su.get('code') or {}).get('branch_coverage')))} |",
        f"| Cobertura de operaciones | {_pct(ps['operation_coverage'])} | {_pct((su.get('spec') or {}).get('operation_coverage'))} |",
        f"| Cobertura de códigos de estado | {_pct(ps['status_coverage'])} | {_pct((su.get('spec') or {}).get('status_coverage'))} |",
        f"| Fallos 5xx distintos | {ps['faults_5xx']} | {(su.get('spec') or {}).get('faults_5xx', '—')} |",
        f"| Peticiones a endpoints inexistentes | {ps['unmatched_requests']} | {(su.get('spec') or {}).get('unmatched_requests', '—')} |",
        "", "## Iteraciones", "", "| t (s) | tipo | fichero | progreso | ganancia | tokens entrada |", "|---|---|---|---|---|---|",
    ]
    for it in data["iterations"]:
        lines.append(f"| {it['t']} | {it['kind']} | {it['file']} | {_pct(it['progress'])} | {100 * it['gain']:+.1f} p.p. | {it['input_tokens']} |")
    if su.get("faults"):
        lines += ["", "## Fallos 5xx (suite final)", ""]
        lines += [f"- `{f['operation']}` → {f['status']} (test `{f['test']}`)" for f in su["faults"]]
    return "\n".join(lines) + "\n"
