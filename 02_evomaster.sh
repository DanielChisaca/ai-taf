#!/usr/bin/env bash
# Lanza EvoMaster en caja negra contra el SUT y mide la cobertura alcanzada.
# Uso: scripts/02_evomaster.sh [tiempo]   (por defecto 300s; en los experimentos será 1h)
set -euo pipefail
cd "$(dirname "$0")/.."
TIME=${1:-300s}
SPEC_PATH=$(cat out/spec_path.txt 2>/dev/null || echo /v2/api-docs)
scripts/reset_coverage.sh
mkdir -p generated/evomaster
START=$(date +%s)
docker compose --profile evomaster run --rm evomaster \
  --blackBox true \
  --bbSwaggerUrl "http://sut:8080${SPEC_PATH}" \
  --bbTargetUrl "http://sut:8080" \
  --outputFormat PYTHON_UNITTEST \
  --outputFolder /generated \
  --maxTime "${TIME}"
echo "EvoMaster: $(( $(date +%s) - START )) s"
scripts/coverage.sh evomaster
