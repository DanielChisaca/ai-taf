#!/usr/bin/env bash
# Busca la ruta del OpenAPI de un servicio: scripts/find_spec.sh http://localhost:8081
BASE=${1:?URL base}
for p in /v2/api-docs /v3/api-docs /swagger.json /openapi.json /api-docs /swagger/v1/swagger.json /api/swagger.json /openapi.yaml; do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$BASE$p")
  [ "$code" = "200" ] && echo "OK  $BASE$p" || echo "--  $p ($code)"
done
