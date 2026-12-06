import json

from aitaf.covscan import HttpCoverageBackend
from aitaf.fake_llm import ScriptedLLM
from aitaf.orchestrator import Orchestrator, RunConfig
from aitaf.spec import ApiSpec


def _run(demo_api, tmp_path, mode, iterations=8, epsilon=0.005):
    spec = ApiSpec.load(demo_api + "/openapi.json")
    cfg = RunConfig(mode=mode, budget_seconds=120, max_iterations=iterations, plateau_epsilon=epsilon)
    orch = Orchestrator(cfg, spec, ScriptedLLM(seed=1), HttpCoverageBackend(demo_api), demo_api, tmp_path / mode, log=lambda *_: None)
    return orch.run(), tmp_path / mode


def test_c1_end_to_end_with_repair_and_guided_loop(demo_api, tmp_path):
    res, out = _run(demo_api, tmp_path, "C1", iterations=10, epsilon=0.2)  # fuerza el estancamiento
    s = res.summary
    assert s["repairs"] >= 1  # el LLM simulado introduce un error en el primer fichero
    assert s["executable_ratio_final"] >= s["executable_ratio_first_attempt"]
    assert s["process"]["code"]["line_coverage"] > 0.3
    assert any(i.kind == "targeted" for i in res.iterations)
    report = json.loads((out / "report.json").read_text())
    assert report["summary"]["suite"]["tests"] > 0
    assert (out / "report.md").exists() and list((out / "tests").glob("test_*.py"))


def test_c3_single_pass_without_repair(demo_api, tmp_path):
    res, _ = _run(demo_api, tmp_path, "C3")
    s = res.summary
    assert s["repairs"] == 0
    assert all(i.kind == "generate" for i in res.iterations)


def test_token_budget_stops_run(demo_api, tmp_path):
    spec = ApiSpec.load(demo_api + "/openapi.json")
    cfg = RunConfig(mode="C2", budget_seconds=120, max_input_tokens=2000)
    orch = Orchestrator(cfg, spec, ScriptedLLM(), HttpCoverageBackend(demo_api), demo_api, tmp_path / "b", log=lambda *_: None)
    s = orch.run().summary
    assert "presupuesto de tokens" in s["stop_reason"]


def test_relative_output_dir(demo_api, tmp_path, monkeypatch):
    """Regresión: con una carpeta de salida relativa los tests se ejecutaban desde otra ruta y no se encontraban."""
    monkeypatch.chdir(tmp_path)
    spec = ApiSpec.load(demo_api + "/openapi.json")
    orch = Orchestrator(RunConfig(mode="C3", budget_seconds=60), spec, ScriptedLLM(), HttpCoverageBackend(demo_api),
                        demo_api, "rel/out", log=lambda *_: None)
    assert orch.run().summary["tests_final"] > 0
