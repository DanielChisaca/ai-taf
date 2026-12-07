import csv

from aitaf.stats import a12, analyse


def test_a12_extremes_and_tie():
    assert a12([3, 4, 5], [0, 1, 2]) == 1.0
    assert a12([0, 1, 2], [3, 4, 5]) == 0.0
    assert a12([1, 2, 3], [1, 2, 3]) == 0.5


def test_analyse_detects_significant_difference(tmp_path):
    path = tmp_path / "results.csv"
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["api", "config", "rep", "line_coverage"])
        w.writeheader()
        for rep in range(10):
            w.writerow({"api": "x", "config": "C1", "rep": rep, "line_coverage": 0.6 + rep / 1000})
            w.writerow({"api": "x", "config": "C2", "rep": rep, "line_coverage": 0.4 + rep / 1000})
    row = next(r for r in analyse(path) if r["metric"] == "line_coverage" and (r["A"], r["B"]) == ("C1", "C2"))
    assert row["significant"] and row["A12"] == 1.0 and row["magnitude"] == "grande"


def test_analyse_merges_one_csv_per_api(tmp_path):
    """Las APIs se lanzan en paralelo, cada una con su results.csv; el análisis las une."""
    paths = []
    for api in ("a", "b"):
        path = tmp_path / api / "results.csv"
        path.parent.mkdir()
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["api", "config", "rep", "line_coverage"])
            w.writeheader()
            for rep in range(10):
                w.writerow({"api": api, "config": "C1", "rep": rep, "line_coverage": 0.6 + rep / 1000})
                w.writerow({"api": api, "config": "C2", "rep": rep, "line_coverage": 0.4 + rep / 1000})
        paths.append(path)
    rows = [r for r in analyse(paths) if r["metric"] == "line_coverage" and (r["A"], r["B"]) == ("C1", "C2")]
    assert {r["api"] for r in rows} == {"a", "b"} and all(r["significant"] for r in rows)
