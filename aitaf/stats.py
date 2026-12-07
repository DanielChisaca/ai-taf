"""Análisis estadístico: prueba U de Mann-Whitney y tamaño del efecto Â12 de Vargha-Delaney.

Siguiendo a Arcuri y Briand (2011): comparación por API, bilateral, α = 0,05.
Â12 = probabilidad de que una ejecución de A obtenga un valor mayor que una de B
(0,5 = sin diferencia; ≥ 0,64 efecto medio; ≥ 0,71 grande).
"""
from __future__ import annotations

import csv
import statistics
from collections import defaultdict
from pathlib import Path

from scipy.stats import mannwhitneyu, rankdata

COMPARISONS = [("C1", "C2"), ("C1", "C4"), ("C2", "C3"), ("C1", "C3")]
METRICS = ["line_coverage", "branch_coverage", "status_coverage", "faults_5xx", "executable_ratio_final", "cost_usd"]


def a12(a: list[float], b: list[float]) -> float:
    m, n = len(a), len(b)
    ranks = rankdata(list(a) + list(b))
    r1 = sum(ranks[:m])
    return (r1 / m - (m + 1) / 2) / n


def magnitude(x: float) -> str:
    d = abs(x - 0.5)
    return "despreciable" if d < 0.06 else "pequeño" if d < 0.14 else "medio" if d < 0.21 else "grande"


def load(paths) -> dict[tuple[str, str, str], list[float]]:
    """Lee uno o varios results.csv (p. ej. uno por API lanzada en paralelo)."""
    if isinstance(paths, (str, Path)):
        paths = [paths]
    data: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for path in paths:
        with Path(path).open() as f:
            for r in csv.DictReader(f):
                for metric in METRICS:
                    v = r.get(metric, "")
                    if v not in ("", "None", None):
                        data[(r["api"], r["config"], metric)].append(float(v))
    return data


def compare(data, api: str, metric: str, a: str, b: str) -> dict | None:
    xa, xb = data.get((api, a, metric), []), data.get((api, b, metric), [])
    if len(xa) < 2 or len(xb) < 2:
        return None
    if len(set(xa + xb)) == 1:
        p = 1.0
    else:
        p = mannwhitneyu(xa, xb, alternative="two-sided").pvalue
    e = a12(xa, xb)
    return {"api": api, "metric": metric, "A": a, "B": b, "median_A": statistics.median(xa), "median_B": statistics.median(xb),
            "n_A": len(xa), "n_B": len(xb), "p": p, "A12": e, "magnitude": magnitude(e), "significant": p < 0.05}


def analyse(path) -> list[dict]:
    data = load(path)
    apis = sorted({k[0] for k in data})
    rows = []
    for api in apis:
        for metric in METRICS:
            for a, b in COMPARISONS:
                r = compare(data, api, metric, a, b)
                if r:
                    rows.append(r)
    return rows


def to_markdown(rows: list[dict]) -> str:
    out = ["| API | Métrica | A vs B | Mediana A | Mediana B | p | Â12 | Efecto |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        star = " *" if r["significant"] else ""
        out.append(f"| {r['api']} | {r['metric']} | {r['A']} vs {r['B']} | {r['median_A']:.4f} | {r['median_B']:.4f} | "
                   f"{r['p']:.4f}{star} | {r['A12']:.3f} | {r['magnitude']} |")
    return "\n".join(out) + "\n\n\\* p < 0,05 (Mann-Whitney U bilateral)\n"


def to_latex(rows: list[dict], metric: str = "line_coverage") -> str:
    lines = [r"\begin{tabular}{@{}llrrrrl@{}}", r"\toprule",
             r"API & Comparación & Mediana A & Mediana B & $p$ & $\hat{A}_{12}$ & Efecto \\", r"\midrule"]
    for r in rows:
        if r["metric"] != metric:
            continue
        p = f"{r['p']:.3f}".replace(".", ",") + ("$^{*}$" if r["significant"] else "")
        lines.append(f"{r['api']} & {r['A']} vs {r['B']} & {r['median_A']:.3f} & {r['median_B']:.3f} & {p} & "
                     f"{r['A12']:.2f} & {r['magnitude']} \\\\".replace(".", ","))
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines) + "\n"


def main(a) -> int:
    results = a.results if isinstance(a.results, list) else [a.results]
    rows = analyse([Path(r) for r in results])
    md = to_markdown(rows)
    print(md)
    out = Path(a.out) if a.out else Path(results[0]).parent.parent if len(results) > 1 else Path(results[0]).parent
    out.mkdir(parents=True, exist_ok=True)
    (out / "stats.md").write_text(md, encoding="utf-8")
    for metric in ("line_coverage", "branch_coverage", "status_coverage", "faults_5xx"):
        (out / f"stats_{metric}.tex").write_text(to_latex(rows, metric), encoding="utf-8")
    with (out / "stats.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["api"])
        w.writeheader()
        w.writerows(rows)
    print(f"Escrito en {out}/stats.md, stats.csv y stats_*.tex")
    return 0
