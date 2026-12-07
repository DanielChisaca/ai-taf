# AI-TAF

Generación de pruebas para APIs REST a partir de OpenAPI con LLMs y mejora guiada por cobertura.
Es el artefacto del TFE del Máster Universitario en Inteligencia Artificial (UNIR).

AI-TAF lee la especificación OpenAPI de un servicio y pide a un LLM (Claude Haiku 5.5 por defecto) tests **pytest + httpx**. Los ejecuta contra el servicio, repara los que fallan por errores de su propio código y, cuando la cobertura se estanca, pide tests dirigidos a lo que aún no se ha probado:

- operaciones sin respuesta 2xx;
- códigos de estado documentados que nunca se han observado;
- métodos del servidor con líneas no ejecutadas, según JaCoCo.

## Módulos

| Módulo (memoria) | Código | Qué hace |
|---|---|---|
| TestGen | `aitaf/spec.py`, `aitaf/depgraph.py`, `aitaf/prompts.py`, `aitaf/llm.py` | Carga OpenAPI 3.x / Swagger 2.0, construye el grafo productor-consumidor, arma los prompts y llama al LLM con presupuesto de tokens |
| TestRunner | `aitaf/runner.py`, `aitaf/proxy.py` | Ejecuta cada fichero con pytest, clasifica cada test (pasa, fallo de oráculo o error de código) y registra el tráfico con un proxy inverso |
| CovScan | `aitaf/covscan.py` | Cobertura de operaciones y códigos de estado a partir del tráfico, fallos 5xx, peticiones a endpoints inexistentes y cobertura de código (JaCoCo o la API demo) |
| ResultAI | `aitaf/orchestrator.py` | Configuraciones C1, C2 y C3: reparación, detección de estancamiento, prompts dirigidos e informes |
| Experimentos | `aitaf/experiments.py`, `aitaf/stats.py` | Matriz C1–C4 × APIs × repeticiones (C4 = EvoMaster en caja negra), Mann-Whitney U y Â12 |

Configuraciones (apartado 3.5 de la memoria):

- **C1:** generación, reparación y bucle guiado por cobertura. El bucle se activa al detectar estancamiento: menos de 0,5 p.p. de mejora en 2 iteraciones seguidas.
- **C2:** igual que C1, pero sin información de cobertura (ablación).
- **C3:** una sola pasada, sin reparación.
- **C4:** EvoMaster en caja negra, con la misma medición.

## Instalación

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[demo]"
pytest -q            # 23 tests; arrancan la API demo automáticamente
```

## Prueba rápida sin Docker ni clave (API demo + LLM simulado)

```bash
python -m uvicorn demo_api.server:app --port 8765 &
aitaf run --spec http://127.0.0.1:8765/openapi.json --base-url http://127.0.0.1:8765 \
  --mode C1 --llm fake --coverage-config experiments/cov_demo.yaml --budget 120
aitaf experiment experiments/matrix_demo.yaml && aitaf stats results/demo/results.csv
```

`--llm fake` usa `ScriptedLLM`, un doble de prueba basado en plantillas. **No es un LLM y sus números no son resultados del TFM.** Solo sirve para comprobar el pipeline completo.

## Uso real con Claude y EMB

Por defecto AI-TAF llama a Claude a través de **Claude Code** (`--llm claude-code`), con la sesión de tu suscripción de claude.ai: no hace falta `ANTHROPIC_API_KEY`. Instálalo e inicia sesión una vez:

```bash
npm install -g @anthropic-ai/claude-code
claude          # inicia sesión con tu cuenta de claude.ai y sal con /exit
```

Claude Code se invoca sin herramientas, sin MCP ni ajustes del usuario y en un directorio vacío, así que el modelo solo recibe el prompt de AI-TAF. Si tienes una clave de la API, `--llm claude-api` (o `llm: claude-api` en la matriz) usa la API directamente.

```bash
docker compose -f infra/docker-compose.yml build          # compila las 3 APIs de EMB con JaCoCo
docker compose -f infra/docker-compose.yml up -d --wait
scripts/find_spec.sh http://localhost:8081                # confirma la URL del OpenAPI de cada API
```

Si la URL del OpenAPI de alguna API no coincide con la de `experiments/*.yaml`, corrígela allí. Después:

```bash
# Una ejecución suelta
aitaf run --spec http://localhost:8081/v2/api-docs --base-url http://localhost:8081 \
  --mode C1 --coverage-config experiments/cov_ncs.yaml --budget 600

# Piloto (1 API, C1–C4, 3 repeticiones de 10 min) y mínimo viable (3 APIs, 10 repeticiones de 30 min)
aitaf experiment experiments/matrix_pilot.yaml
# Mínimo viable: una API por proceso, en paralelo, cada una con su results.csv (reanudable)
aitaf experiment experiments/matrix_mvp.yaml --only-api rest-ncs --output results/mvp/ncs
aitaf experiment experiments/matrix_mvp.yaml --only-api features-service --output results/mvp/features
aitaf experiment experiments/matrix_mvp.yaml --only-api restcountries --output results/mvp/restcountries
aitaf stats results/mvp/*/results.csv                 # une los CSV: stats.md, stats.csv y tablas LaTeX
```

Cada ejecución deja en su carpeta:

- `tests/`: la suite generada, que solo depende de pytest y httpx;
- `rejected/`: los ficheros descartados;
- `traffic.jsonl`: el tráfico registrado;
- `report.json` y `report.md`: métricas, iteraciones, tokens y coste.

## Métricas

- **Tests ejecutables:** el test envió al menos una petición y no falló por un error de su propio código (`NameError`, `TypeError`, error de colección…). Un fallo de aserción cuenta como ejecutable. Se miden al primer intento y tras la reparación.
- **Cobertura del proceso:** la acumulada durante toda la ejecución, igual que se mide EvoMaster. Es la métrica de comparación.
- **Cobertura de la suite:** se reejecuta la suite final con la cobertura a cero.
- **Fallos 5xx:** pares distintos (operación, código 5xx).
- **Peticiones a endpoints inexistentes:** indicador de alucinaciones.

## Pendiente de verificar en el primer despliegue real

- Las rutas de los módulos de EMB en `infra/docker-compose.yml` (`cs/rest/artificial/ncs`, `cs/rest/original/features-service`, `cs/rest/original/restcountries`).
- La URL del OpenAPI de cada API.
- La imagen `webfuzzing/evomaster` y sus opciones.

Todo esto no se ha podido ejecutar en el entorno donde se desarrolló el código, que no tenía Docker.
