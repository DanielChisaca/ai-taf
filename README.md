# Prueba técnica de viabilidad de AI-TAF

Este kit hace, con un solo comando, la prueba técnica que pidió el director para descartar pronto el mayor riesgo del TFM:

1. Despliega una API de EMB (por defecto **rest-ncs**) en Docker con el agente **JaCoCo** conectado.
2. Genera con **Claude Haiku 5.5** un primer fichero de tests **pytest + httpx** a partir del OpenAPI del servicio, lo ejecuta y, si falla por un error del propio código, hace un intento de reparación.
3. Lanza **EvoMaster** en caja negra contra el mismo servicio.
4. Mide con JaCoCo la cobertura de líneas, ramas y métodos de cada uno por separado.

Tiempo estimado: 15–25 minutos la primera vez (la compilación de EMB es lo más lento) y unos 7 minutos las siguientes. Coste estimado del LLM: menos de 0,05 USD.

## Requisitos

- Docker Desktop (o Docker Engine) con `docker compose` v2. En Windows, usa WSL2.
- Python 3.10 o superior.
- Una clave de la API de Anthropic: `export ANTHROPIC_API_KEY=...`

## Ejecución

```bash
cd ai-taf-spike
export ANTHROPIC_API_KEY=sk-ant-...
scripts/run_all.sh
```

Variables opcionales:

| Variable | Por defecto | Para qué |
|---|---|---|
| `OPS` | `5` | Número de operaciones del OpenAPI que se envían al LLM |
| `EVO_TIME` | `300s` | Presupuesto de EvoMaster (en los experimentos será `1h`) |
| `SUT_DIR` | `cs/rest/artificial/ncs` | Otra API de EMB: ruta de su módulo relativa a `jdk_8_maven` (consúltala en el repositorio de EMB) |

También se puede ir paso a paso: `scripts/01_levantar_sut.sh`, `python3 scripts/03_llm_test.py`, `scripts/coverage.sh llm`, `scripts/02_evomaster.sh 300s`.

## Qué produce

| Fichero | Contenido |
|---|---|
| `generated/test_llm.py` | Tests generados por el LLM |
| `generated/evomaster/` | Tests generados por EvoMaster |
| `out/llm-informe.json` | Tests superados o fallidos, si hubo reparación, tokens, coste y tiempo |
| `out/llm-resumen.txt`, `out/evomaster-resumen.txt` | Cobertura de líneas, ramas y métodos |
| `out/*-html/index.html` | Informe de JaCoCo navegable |

## Criterios de éxito (go / no-go)

La prueba se considera superada si:

- [ ] El SUT arranca con JaCoCo y el OpenAPI es accesible.
- [ ] EvoMaster termina y genera tests.
- [ ] El LLM genera un fichero que pytest recoge y al menos un test se ejecuta contra la API (se acepten o no sus aserciones).
- [ ] JaCoCo reporta cobertura distinta de cero para el LLM y para EvoMaster.

Anota en el apartado 5.2 de la memoria: tiempos de cada paso, tokens y coste, tests superados o fallidos, si hizo falta reparar, la cobertura de cada herramienta y los problemas encontrados. Estos datos sirven también para calibrar los topes de tokens del presupuesto (Tabla 3.4).

## Si algo falla

- **La compilación de EMB falla:** comprueba la ruta del módulo en el repositorio de EMB (`jdk_8_maven/cs/...`) y pásala en `SUT_DIR`. Si el jar no se encuentra, mira qué genera `target/` y ajusta el `find` del `Dockerfile.sut`.
- **El OpenAPI no aparece:** abre `http://localhost:8080/v2/api-docs` en el navegador; algunas APIs lo exponen en otra ruta, que puedes escribir en `out/spec_path.txt`.
- **La imagen `webfuzzing/evomaster` no está disponible:** descarga `evomaster.jar` de las releases de GitHub (necesita Java 17 o superior) y ejecútalo con los mismos parámetros, cambiando `http://sut:8080` por `http://localhost:8080`.
- **El dump de JaCoCo no conecta:** el puerto 6300 debe estar expuesto y el servicio, arrancado con el agente (`docker compose logs sut`).
