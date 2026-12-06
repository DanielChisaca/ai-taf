#!/usr/bin/env bash
# Prueba técnica completa: SUT + JaCoCo -> test generado por LLM -> EvoMaster -> resumen.
# Requiere: Docker (con compose v2), Python 3.10+, ANTHROPIC_API_KEY.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ANTHROPIC_API_KEY:?Exporta ANTHROPIC_API_KEY antes de ejecutar}"
python3 -m pip install -q -r requirements.txt
scripts/01_levantar_sut.sh
echo "== 1/2 Test generado por el LLM =="
python3 scripts/03_llm_test.py --base-url http://localhost:8080 --ops ${OPS:-5}
scripts/coverage.sh llm
echo "== 2/2 EvoMaster caja negra (${EVO_TIME:-300s}) =="
scripts/02_evomaster.sh "${EVO_TIME:-300s}"
echo
echo "================ RESUMEN ================"
echo "--- LLM ---";       cat out/llm-resumen.txt
echo "--- EvoMaster ---"; cat out/evomaster-resumen.txt
echo "Informe del LLM: out/llm-informe.json | HTML de cobertura: out/*-html/index.html"
