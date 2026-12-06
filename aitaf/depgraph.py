"""Grafo de dependencias productor-consumidor entre operaciones (RF2).

Heurística ligera, sin análisis del código del servicio:
- una operación POST/PUT *produce* un recurso si su respuesta 2xx tiene un campo identificador;
- una operación *consume* un recurso si tiene parámetros de ruta;
- hay arista P -> C si la ruta de C extiende la de P (POST /products -> GET /products/{id})
  o si el nombre de un parámetro de C coincide con un campo de la respuesta de P (productId).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .spec import ApiSpec, Operation

METHOD_ORDER = {"POST": 0, "PUT": 1, "GET": 2, "PATCH": 3, "HEAD": 4, "OPTIONS": 5, "DELETE": 6}
ID_FIELD = re.compile(r"(^id$|Id$|_id$|^uuid$|^key$)", re.IGNORECASE)


@dataclass(frozen=True)
class Edge:
    producer: str
    consumer: str
    via: str  # campo o parámetro que conecta ambas operaciones


def _response_fields(spec: ApiSpec, op: Operation) -> set[str]:
    fields: set[str] = set()
    for code, schema in op.responses.items():
        if not code.startswith("2") or not schema:
            continue
        s = spec.resolve(schema)
        if s.get("type") == "array" and "items" in s:
            s = spec.resolve(s["items"])
        fields.update((s.get("properties") or {}).keys())
    return fields


def build_edges(spec: ApiSpec) -> list[Edge]:
    edges: list[Edge] = []
    producers = [op for op in spec.operations if op.method in ("POST", "PUT")]
    for c in spec.operations:
        path_params = [p.name for p in c.parameters if p.location == "path"]
        if not path_params:
            continue
        for p in producers:
            if p is c:
                continue
            fields = _response_fields(spec, p)
            prefix = p.path.rstrip("/")
            if c.path.startswith(prefix + "/{") and any(ID_FIELD.search(f) for f in fields | {"id"}):
                edges.append(Edge(p.op_id, c.op_id, next((f for f in fields if ID_FIELD.search(f)), "id")))
                continue
            for name in path_params:
                if name in fields and ID_FIELD.search(name):
                    edges.append(Edge(p.op_id, c.op_id, name))
                    break
    return edges


def ordered_operations(spec: ApiSpec) -> list[Operation]:
    """Agrupa por recurso y, dentro del recurso, productores antes que consumidores y DELETE al final."""
    return sorted(spec.operations, key=lambda op: (op.resource, METHOD_ORDER.get(op.method, 9), op.path.count("{"), op.path))


def batches(spec: ApiSpec, size: int) -> list[list[Operation]]:
    """Lotes de operaciones del mismo recurso, de tamaño máximo `size`, para un prompt cada uno."""
    out: list[list[Operation]] = []
    current: list[Operation] = []
    for op in ordered_operations(spec):
        if current and (len(current) >= size or current[0].resource != op.resource):
            out.append(current)
            current = []
        current.append(op)
    if current:
        out.append(current)
    return out


def hints_for(ops: list[Operation], edges: list[Edge]) -> list[str]:
    ids = {op.op_id for op in ops}
    return [f"{e.consumer} uses the '{e.via}' value produced by {e.producer}" for e in edges if e.consumer in ids or e.producer in ids]
