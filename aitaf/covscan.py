"""CovScan: cobertura de la especificación a partir del tráfico, fallos 5xx y cobertura de código (RF6, RF8)."""
from __future__ import annotations

import re
import time
import uuid
import shlex
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from .spec import ApiSpec

# ------------------------------------------------------------------ especificación


@dataclass
class SpecCoverage:
    spec: ApiSpec
    observed: dict[str, set[str]] = field(default_factory=dict)  # op_id -> códigos observados
    succeeded: set[str] = field(default_factory=set)  # op_id con alguna respuesta 2xx
    faults: dict[tuple[str, int], dict] = field(default_factory=dict)  # (op_id, código) -> ejemplo
    unmatched: dict[str, int] = field(default_factory=dict)  # "MÉTODO ruta" sin operación (alucinaciones)
    requests: int = 0

    def update(self, traffic: list[dict]) -> None:
        for rec in traffic:
            self.requests += 1
            path = rec["path"].split("?", 1)[0]
            op = self.spec.match(rec["method"], path)
            status = int(rec["status"])
            if op is None:
                key = f"{rec['method']} {path}"
                self.unmatched[key] = self.unmatched.get(key, 0) + 1
                continue
            self.observed.setdefault(op.op_id, set()).add(str(status))
            if 200 <= status < 300:
                self.succeeded.add(op.op_id)
            if 500 <= status < 599 and (op.op_id, status) not in self.faults:
                self.faults[(op.op_id, status)] = {"test": rec.get("test", ""), "path": rec["path"],
                                                  "excerpt": rec.get("body_excerpt", "")}

    @property
    def operation_coverage(self) -> float:
        n = len(self.spec.operations)
        return len(self.observed) / n if n else 0.0

    @property
    def success_coverage(self) -> float:
        n = len(self.spec.operations)
        return len(self.succeeded) / n if n else 0.0

    def status_pairs(self) -> tuple[int, int]:
        """(códigos documentados observados, códigos documentados) sobre todas las operaciones."""
        covered = total = 0
        for op in self.spec.operations:
            docs = set(op.documented_statuses)
            total += len(docs)
            covered += len(docs & self.observed.get(op.op_id, set()))
        return covered, total

    @property
    def status_coverage(self) -> float:
        c, t = self.status_pairs()
        return c / t if t else 0.0

    def uncovered_operations(self) -> list[str]:
        return [op.op_id for op in self.spec.operations if op.op_id not in self.succeeded]

    def uncovered_statuses(self) -> list[tuple[str, str]]:
        out = []
        for op in self.spec.operations:
            for code in op.documented_statuses:
                if code not in self.observed.get(op.op_id, set()):
                    out.append((op.op_id, code))
        return out

    def summary(self) -> dict:
        c, t = self.status_pairs()
        return {
            "operation_coverage": round(self.operation_coverage, 4),
            "operation_success_coverage": round(self.success_coverage, 4),
            "status_coverage": round(self.status_coverage, 4),
            "status_covered": c, "status_total": t,
            "faults_5xx": len(self.faults),
            "unmatched_requests": sum(self.unmatched.values()),
            "requests": self.requests,
        }


# ------------------------------------------------------------------------ código


@dataclass
class UncoveredUnit:
    where: str  # clase.método o fichero:función
    lines: list[int]
    snippet: str
    missed: int


@dataclass
class CodeCoverage:
    line_covered: int
    line_total: int
    branch_covered: int | None = None
    branch_total: int | None = None
    method_covered: int | None = None
    method_total: int | None = None
    uncovered: list[UncoveredUnit] = field(default_factory=list)

    @property
    def line_ratio(self) -> float:
        return self.line_covered / self.line_total if self.line_total else 0.0

    @property
    def branch_ratio(self) -> float | None:
        if not self.branch_total:
            return None
        return (self.branch_covered or 0) / self.branch_total

    def summary(self) -> dict:
        return {
            "line_coverage": round(self.line_ratio, 4),
            "line_covered": self.line_covered, "line_total": self.line_total,
            "branch_coverage": None if self.branch_ratio is None else round(self.branch_ratio, 4),
            "branch_covered": self.branch_covered, "branch_total": self.branch_total,
            "method_covered": self.method_covered, "method_total": self.method_total,
        }


class CoverageBackend(Protocol):
    def reset(self) -> None: ...

    def snapshot(self) -> CodeCoverage: ...


class NoCoverage:
    """Sin cobertura de código (APIs remotas): el bucle usa solo la cobertura de la especificación."""

    def reset(self) -> None:
        pass

    def snapshot(self) -> CodeCoverage:
        return CodeCoverage(0, 0)


class JacocoBackend:
    """Cobertura de servicios JVM con el agente JaCoCo en modo tcpserver.

    `exec_prefix` permite ejecutar jacococli dentro del contenedor del servicio, p. ej.
    ["docker", "compose", "-f", "infra/docker-compose.yml", "exec", "-T", "ncs"].
    En ese caso `remote_dir` es la carpeta del contenedor montada en `local_dir` del anfitrión.
    """

    def __init__(self, jacococli: str, classfiles: str, sourcefiles: str | None = None, address: str = "localhost",
                 port: int = 6300, exec_prefix: list[str] | str | None = None, local_dir: str = "out/jacoco",
                 remote_dir: str | None = None, include: str | None = None, java: str = "java"):
        self.jacococli = jacococli
        self.classfiles = classfiles
        self.sourcefiles = sourcefiles
        self.address = address
        self.port = port
        self.exec_prefix = shlex.split(exec_prefix) if isinstance(exec_prefix, str) else list(exec_prefix or [])
        self.local_dir = Path(local_dir)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.remote_dir = remote_dir or str(self.local_dir.resolve())
        self.include = re.compile(include) if include else None
        self.java = java
        self._n = 0
        self._resets = 0
        self._extra = 0
        self._run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self._local_sources = Path(sourcefiles) if sourcefiles and not self.exec_prefix else None

    def _cli(self, *args: str) -> None:
        cmd = self.exec_prefix + [self.java, "-jar", self.jacococli, *args]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            raise RuntimeError(f"jacococli falló ({' '.join(cmd)}):\n{p.stdout}\n{p.stderr}")

    def _fresh(self, name: str) -> tuple[str, str]:
        """Ruta remota y nombre de un fichero nuevo, exclusivo de esta instancia.

        ``jacococli dump`` AÑADE los datos a un .exec existente. Con nombres fijos en una carpeta
        persistente, una ejecución heredaba la cobertura de las anteriores. Cada instancia usa
        su propio identificador y se borra cualquier fichero previo con el mismo nombre.
        """
        fname = f"{self._run_id}-{name}"
        local = self.local_dir / fname
        if local.exists():
            try:
                local.unlink()
            except OSError:  # p. ej. creado por root dentro del contenedor: se usa otro nombre
                self._extra += 1
                fname = f"{self._run_id}-x{self._extra}-{name}"
        return f"{self.remote_dir}/{fname}", fname

    def reset(self) -> None:
        self._resets += 1
        dest, _ = self._fresh(f"reset{self._resets}.exec")  # nombre nuevo en cada reinicio
        self._cli("dump", "--address", self.address, "--port", str(self.port), "--reset", "--destfile", dest)

    def snapshot(self) -> CodeCoverage:
        self._n += 1
        exec_file, _ = self._fresh(f"snap{self._n}.exec")
        xml_file, xml_name = self._fresh(f"snap{self._n}.xml")
        self._cli("dump", "--address", self.address, "--port", str(self.port), "--destfile", exec_file)
        args = ["report", exec_file, "--classfiles", self.classfiles, "--xml", xml_file]
        if self.sourcefiles:
            args += ["--sourcefiles", self.sourcefiles]
        self._cli(*args)
        return parse_jacoco_xml(self.local_dir / xml_name, self._local_sources_dir(), self.include)

    def _local_sources_dir(self) -> Path | None:
        if self._local_sources:
            return self._local_sources
        cand = self.local_dir / "sources"  # el Dockerfile copia aquí las fuentes, si se monta
        return cand if cand.exists() else None


def parse_jacoco_xml(xml_path: Path, sources: Path | None = None, include: re.Pattern | None = None,
                     max_units: int = 40) -> CodeCoverage:
    root = ET.parse(xml_path).getroot()
    tot: dict[str, list[int]] = {"LINE": [0, 0], "BRANCH": [0, 0], "METHOD": [0, 0]}
    units: list[UncoveredUnit] = []
    for pkg in root.iter("package"):
        pname = pkg.get("name", "")
        if include and not include.search(pname):
            continue
        for c in pkg.findall("counter"):
            if c.get("type") in tot:
                tot[c.get("type")][0] += int(c.get("covered"))
                tot[c.get("type")][1] += int(c.get("missed"))
        # Líneas no cubiertas por fichero fuente
        missed_lines: dict[str, list[int]] = {}
        for sf in pkg.findall("sourcefile"):
            missed_lines[sf.get("name")] = [int(l.get("nr")) for l in sf.findall("line") if int(l.get("mi", 0)) > 0 or int(l.get("mb", 0)) > 0]
        for cls in pkg.findall("class"):
            src = cls.get("sourcefilename", "")
            methods = sorted(cls.findall("method"), key=lambda m: int(m.get("line", 0)))
            starts = [int(m.get("line", 0)) for m in methods]
            for i, m in enumerate(methods):
                lc = next((c for c in m.findall("counter") if c.get("type") == "LINE"), None)
                if lc is None or int(lc.get("missed")) == 0 or m.get("name") in ("<clinit>",):
                    continue
                start = int(m.get("line", 0))
                end = starts[i + 1] - 1 if i + 1 < len(starts) else start + 60
                lines = [n for n in missed_lines.get(src, []) if start <= n <= end]
                snippet = _read_lines(sources, pname, src, start - 1, end) if sources else ""
                units.append(UncoveredUnit(f"{cls.get('name', '').replace('/', '.')}.{m.get('name')}", lines,
                                           snippet, int(lc.get("missed"))))
    units.sort(key=lambda u: -u.missed)
    return CodeCoverage(tot["LINE"][0], sum(tot["LINE"]), tot["BRANCH"][0], sum(tot["BRANCH"]),
                        tot["METHOD"][0], sum(tot["METHOD"]), units[:max_units])


def _read_lines(sources: Path, package: str, filename: str, start: int, end: int, max_lines: int = 60) -> str:
    for cand in (sources / package / filename, *sources.rglob(filename)):
        if cand.exists():
            lines = cand.read_text(encoding="utf-8", errors="replace").splitlines()
            lo, hi = max(start - 1, 0), min(end, len(lines), start - 1 + max_lines)
            return "\n".join(f"{i + 1:4d} {lines[i]}" for i in range(lo, hi))
    return ""


class HttpCoverageBackend:
    """Backend para la API de demostración (Python + coverage.py) que expone /__coverage__."""

    def __init__(self, admin_url: str):
        self.admin_url = admin_url.rstrip("/")

    def reset(self) -> None:
        httpx.post(f"{self.admin_url}/__coverage__/reset", timeout=30).raise_for_status()

    def snapshot(self) -> CodeCoverage:
        data = httpx.get(f"{self.admin_url}/__coverage__", timeout=60).json()
        units = [UncoveredUnit(u["where"], u["lines"], u["snippet"], len(u["lines"])) for u in data["uncovered"]]
        units.sort(key=lambda u: -u.missed)
        t = data["totals"]
        return CodeCoverage(t["line_covered"], t["line_total"], t.get("branch_covered"), t.get("branch_total"),
                            t.get("method_covered"), t.get("method_total"), units)


def make_backend(cfg: dict | None) -> CoverageBackend:
    cfg = dict(cfg or {})
    kind = cfg.pop("type", "none")
    if kind == "jacoco":
        return JacocoBackend(**cfg)
    if kind == "http":
        return HttpCoverageBackend(**cfg)
    return NoCoverage()
