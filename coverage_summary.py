"""Resume un CSV de JaCoCo: cobertura de líneas, ramas y métodos de las clases del SUT."""
import csv, sys

def summary(path):
    tot = {k: [0, 0] for k in ("LINE", "BRANCH", "METHOD", "INSTRUCTION")}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            for k in tot:
                tot[k][0] += int(row[f"{k}_COVERED"])
                tot[k][1] += int(row[f"{k}_MISSED"])
    out = {}
    for k, (cov, mis) in tot.items():
        n = cov + mis
        out[k] = (cov, n, 100.0 * cov / n if n else 0.0)
    return out

if __name__ == "__main__":
    for k, (cov, n, pct) in summary(sys.argv[1]).items():
        print(f"{k:<12} {cov:>6}/{n:<6} {pct:6.2f} %")
