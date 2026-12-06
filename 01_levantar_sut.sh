#!/usr/bin/env bash
# Construye y arranca el SUT (rest-ncs por defecto) con JaCoCo. La primera vez tarda (compila EMB).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p out generated
START=$(date +%s)
docker compose up -d --build --wait sut
echo "SUT listo en http://localhost:8080 ($(( $(date +%s) - START )) s)"
for p in /v3/api-docs /v2/api-docs /openapi.json /swagger.json; do
  if curl -fsS "http://localhost:8080$p" -o out/openapi.json 2>/dev/null; then
    echo "$p" > out/spec_path.txt; echo "OpenAPI encontrado en $p"; break
  fi
done
scripts/reset_coverage.sh
