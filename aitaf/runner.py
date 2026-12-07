"""TestRunner: ejecuta ficheros de test con pytest y clasifica el resultado de cada test (RF4)."""
from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .proxy import TEST_HEADER, read_traffic

# Excepciones que indican que el test se ejecutó y su oráculo falló (posible fallo del servicio o aserción errónea).
ORACLE_ERRORS = {"AssertionError", "KeyError", "IndexError", "JSONDecodeError", "assert"}
# Excepciones que indican un error en el código del propio test: motivan la reparación (RF5).
CODE_ERRORS = {"SyntaxError", "NameError", "ImportError", "ModuleNotFoundError", "TypeError", "AttributeError",
               "UnboundLocalError", "IndentationError", "fixture", "collection"}

CONFTEST = f'''"""Generado por AI-TAF: etiqueta cada petición con el test que la envía. No editar."""
import os
import httpx

_original_send = httpx.Client.send


def _send(self, request, *args, **kwargs):
    current = os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0]
    request.headers["{TEST_HEADER}"] = current
    return _original_send(self, request, *args, **kwargs)


httpx.Client.send = _send
'''


@dataclass
class TestResult:
    __test__ = False  # evita que pytest la recoja como clase de test
    name: str
    outcome: str  # passed | failed | error | skipped | xfailed
    error_type: str = ""
    message: str = ""
    requests: int = 0

    @property
    def code_error(self) -> bool:
        return self.outcome in ("failed", "error") and not self.oracle_failure

    @property
    def oracle_failure(self) -> bool:
        return self.outcome == "failed" and self.error_type in ORACLE_ERRORS

    @property
    def executable(self) -> bool:
        """El test se ejecutó, envió al menos una petición y no falló por un error de su propio código."""
        return self.requests > 0 and (self.outcome in ("passed", "xfailed") or self.oracle_failure)


@dataclass
class FileResult:
    path: Path
    tests: list[TestResult] = field(default_factory=list)
    collection_error: str = ""
    output: str = ""
    seconds: float = 0.0

    @property
    def has_code_errors(self) -> bool:
        return bool(self.collection_error) or any(t.code_error for t in self.tests)

    @property
    def executable(self) -> int:
        return sum(t.executable for t in self.tests)

    def error_digest(self, limit: int = 6000) -> str:
        parts = []
        if self.collection_error:
            parts.append(f"COLLECTION ERROR:\n{self.collection_error}")
        for t in self.tests:
            if t.code_error:
                parts.append(f"{t.name}: {t.error_type}: {t.message}")
        text = "\n\n".join(parts) or self.output
        return text[-limit:]


class TestRunner:
    __test__ = False

    def __init__(self, tests_dir: Path, base_url: str, traffic_log: Path, timeout: int = 600):
        self.tests_dir = Path(tests_dir).resolve()
        self.tests_dir.mkdir(parents=True, exist_ok=True)
        (self.tests_dir / "conftest.py").write_text(CONFTEST, encoding="utf-8")
        self.base_url = base_url
        self.traffic_log = Path(traffic_log).resolve()
        self.timeout = timeout

    def run(self, test_file: Path) -> FileResult:
        import time

        test_file = Path(test_file).resolve()
        junit_dir = self.tests_dir.parent / "junit"
        junit_dir.mkdir(parents=True, exist_ok=True)
        junit = junit_dir / f"{test_file.stem}.xml"
        junit.unlink(missing_ok=True)
        before = len(read_traffic(self.traffic_log))
        env = {**os.environ, "BASE_URL": self.base_url, "PYTHONDONTWRITEBYTECODE": "1"}
        t0 = time.time()
        try:
            p = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(self.tests_dir),
                 f"--junitxml={junit}", "-o", "junit_family=xunit1", str(test_file)],
                capture_output=True, text=True, env=env, cwd=self.tests_dir, timeout=self.timeout,
            )
            output = p.stdout + p.stderr
        except subprocess.TimeoutExpired as e:
            output = f"TIMEOUT tras {self.timeout}s\n{e.stdout or ''}"
        result = FileResult(test_file, output=output[-20000:], seconds=time.time() - t0)
        traffic = read_traffic(self.traffic_log, since_line=before)
        per_test: dict[str, int] = {}
        for rec in traffic:
            name = rec.get("test", "").split("::")[-1]
            per_test[name] = per_test.get(name, 0) + 1
        result.tests, result.collection_error = _parse_junit(junit, per_test)
        if not result.tests and not result.collection_error and "TIMEOUT" in output:
            result.collection_error = output[-3000:]
        if not junit.exists() and not result.collection_error:
            result.collection_error = output[-3000:] or "pytest no generó informe"
        return result


def _error_type(node: ET.Element) -> str:
    t = node.get("type") or ""
    msg = node.get("message") or ""
    if "fixture" in msg and "not found" in msg:
        return "fixture"
    if t:
        return t.split(".")[-1]
    head = msg.split(":", 1)[0].strip()
    return head.split(".")[-1] if head else "unknown"


def _parse_junit(junit: Path, per_test: dict[str, int]) -> tuple[list[TestResult], str]:
    if not junit.exists():
        return [], ""
    root = ET.parse(junit).getroot()
    tests: list[TestResult] = []
    collection_error = ""
    for case in root.iter("testcase"):
        name = case.get("name", "")
        failure, error, skipped = case.find("failure"), case.find("error"), case.find("skipped")
        if error is not None and not case.get("classname"):
            collection_error += (error.get("message", "") + "\n" + (error.text or ""))[-3000:]
            continue
        if error is not None and "collection failure" in (error.get("message") or ""):
            collection_error += (error.text or "")[-3000:]
            continue
        node = failure if failure is not None else error
        if node is not None:
            outcome = "failed" if failure is not None else "error"
            tests.append(TestResult(name, outcome, _error_type(node), (node.get("message") or "")[:500], per_test.get(name, 0)))
        elif skipped is not None:
            # Un xfail que envía peticiones es un test ejecutable cuyo oráculo falla como se esperaba
            # (p. ej. un 401 declarado en la especificación que no se puede provocar).
            kind = "xfailed" if (skipped.get("type") or "") == "pytest.xfail" else "skipped"
            tests.append(TestResult(name, kind, message=(skipped.get("message") or "")[:500], requests=per_test.get(name, 0)))
        else:
            tests.append(TestResult(name, "passed", requests=per_test.get(name, 0)))
    return tests, collection_error
