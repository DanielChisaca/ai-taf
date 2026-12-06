#!/usr/bin/env bash
# Uso: scripts/coverage.sh <etiqueta>
# Vuelca la cobertura acumulada desde el agente JaCoCo del SUT, la resetea y genera CSV + resumen.
set -euo pipefail
LABEL=${1:?etiqueta requerida, p. ej. llm o evomaster}
cd "$(dirname "$0")/.."
docker compose exec -T sut java -jar /jacoco/jacococli.jar dump --address localhost --port 6300 --destfile /out/${LABEL}.exec --reset
docker compose exec -T sut java -jar /jacoco/jacococli.jar report /out/${LABEL}.exec --classfiles /sut/classes --csv /out/${LABEL}.csv --html /out/${LABEL}-html
python3 scripts/coverage_summary.py out/${LABEL}.csv | tee out/${LABEL}-resumen.txt
