#!/usr/bin/env bash
# Pone a cero la cobertura acumulada (p. ej., tras el arranque del servicio).
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose exec -T sut java -jar /jacoco/jacococli.jar dump --address localhost --port 6300 --destfile /out/arranque.exec --reset >/dev/null
echo "Cobertura reseteada (lo ejecutado en el arranque queda en out/arranque.exec)"
