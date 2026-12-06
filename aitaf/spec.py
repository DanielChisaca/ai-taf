"""Carga y normalización de especificaciones OpenAPI 3.x y Swagger 2.0 (RF1)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")


@dataclass
class Parameter:
    name: str
    location: str  # path | query | header | cookie
    required: bool
    schema: dict[str, Any]


@dataclass
class Operation:
    op_id: str
    method: str  # mayúsculas
    path: str  # plantilla relativa a la URL base del servidor, p. ej. /products/{id}
    full_path: str  # con basePath / ruta del servidor, para emparejar tráfico
    summary: str
    parameters: list[Parameter]
    request_body: dict[str, Any] | None
    responses: dict[str, dict[str, Any] | None]  # código -> esquema
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def documented_statuses(self) -> list[str]:
        return [c for c in self.responses if c != "default"]

    @property
    def key(self) -> str:
        return f"{self.method} {self.path}"

    @property
    def resource(self) -> str:
        """Primer segmento de ruta que no es parámetro: agrupa operaciones del mismo recurso."""
        segs = [s for s in self.path.split("/") if s and not s.startswith("{")]
        return segs[0] if segs else "/"


class ApiSpec:
    """Especificación normalizada con utilidades para prompts y para emparejar tráfico."""

    def __init__(self, doc: dict[str, Any]):
        self.doc = doc
        self.is_swagger2 = str(doc.get("swagger", "")).startswith("2")
        self.base_path = self._base_path()
        self.operations: list[Operation] = self._parse_operations()
        self._matchers = [(self._compile(op.full_path), op) for op in self.operations]
        # Las rutas más específicas (menos parámetros) se prueban primero.
        self._matchers.sort(key=lambda m: m[1].full_path.count("{"))

    # ------------------------------------------------------------------ carga
    @classmethod
    def load(cls, source: str, timeout: float = 15.0) -> "ApiSpec":
        if source.startswith(("http://", "https://")):
            resp = httpx.get(source, timeout=timeout)
            resp.raise_for_status()
            text = resp.text
        else:
            text = Path(source).read_text(encoding="utf-8")
        doc = yaml.safe_load(text)  # YAML es superconjunto de JSON
        if not isinstance(doc, dict) or "paths" not in doc:
            raise ValueError(f"{source} no parece un documento OpenAPI/Swagger (falta 'paths')")
        return cls(doc)

    # -------------------------------------------------------------- normalizar
    def _base_path(self) -> str:
        if self.is_swagger2:
            bp = self.doc.get("basePath", "") or ""
        else:
            servers = self.doc.get("servers") or []
            bp = urlparse(servers[0].get("url", "")).path if servers else ""
        bp = bp.rstrip("/")
        return "" if bp in ("", "/") else bp

    def resolve(self, obj: Any, depth: int = 0) -> Any:
        """Resuelve un $ref local de primer nivel (no recursivo en profundidad)."""
        if isinstance(obj, dict) and "$ref" in obj and depth < 10:
            ref = obj["$ref"]
            if ref.startswith("#/"):
                node: Any = self.doc
                for part in ref[2:].split("/"):
                    node = node.get(part.replace("~1", "/").replace("~0", "~"), {})
                return self.resolve(node, depth + 1)
        return obj

    def _parse_operations(self) -> list[Operation]:
        ops: list[Operation] = []
        used_ids: set[str] = set()
        for path, item in (self.doc.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            common = item.get("parameters", [])
            for method in HTTP_METHODS:
                raw = item.get(method)
                if not isinstance(raw, dict):
                    continue
                params: list[Parameter] = []
                body = None
                for p in list(common) + list(raw.get("parameters", [])):
                    p = self.resolve(p)
                    loc = p.get("in", "query")
                    if loc == "body":  # Swagger 2.0
                        body = p.get("schema", {})
                        continue
                    if loc == "formData":
                        body = body or {"type": "object", "properties": {}}
                        body.setdefault("properties", {})[p.get("name")] = {"type": p.get("type", "string")}
                        continue
                    schema = p.get("schema") or {k: p[k] for k in ("type", "format", "enum", "minimum", "maximum", "items") if k in p}
                    params.append(Parameter(p.get("name", ""), loc, bool(p.get("required", loc == "path")), schema))
                if "requestBody" in raw:
                    rb = self.resolve(raw["requestBody"])
                    content = rb.get("content", {})
                    media = content.get("application/json") or next(iter(content.values()), {})
                    body = media.get("schema", {})
                responses: dict[str, dict[str, Any] | None] = {}
                for code, r in (raw.get("responses") or {}).items():
                    r = self.resolve(r)
                    schema = r.get("schema") if self.is_swagger2 else None
                    if not self.is_swagger2:
                        content = r.get("content", {})
                        media = content.get("application/json") or next(iter(content.values()), {}) if content else {}
                        schema = media.get("schema") if media else None
                    responses[str(code)] = schema
                op_id = raw.get("operationId") or f"{method}_" + re.sub(r"\W+", "_", path).strip("_")
                base_id, n = op_id, 2
                while op_id in used_ids:
                    op_id, n = f"{base_id}_{n}", n + 1
                used_ids.add(op_id)
                ops.append(Operation(
                    op_id=op_id, method=method.upper(), path=path, full_path=self.base_path + path,
                    summary=raw.get("summary") or raw.get("description", "") or "",
                    parameters=params, request_body=body, responses=responses, raw=raw,
                ))
        return ops

    # ----------------------------------------------------------- emparejamiento
    @staticmethod
    def _compile(template: str) -> re.Pattern[str]:
        pattern = re.sub(r"\\\{[^/]+?\\\}", r"[^/]+", re.escape(template.rstrip("/")))
        return re.compile(f"^{pattern}/?$")

    def match(self, method: str, url_path: str) -> Operation | None:
        method = method.upper()
        path = url_path.split("?", 1)[0]
        for rx, op in self._matchers:
            if op.method == method and rx.match(path):
                return op
        return None

    def by_id(self, op_id: str) -> Operation:
        for op in self.operations:
            if op.op_id == op_id:
                return op
        raise KeyError(op_id)

    # ------------------------------------------------------------- fragmentos
    def _collect_refs(self, obj: Any, acc: set[str]) -> None:
        if isinstance(obj, dict):
            ref = obj.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/") and ref not in acc:
                acc.add(ref)
                node: Any = self.doc
                for part in ref[2:].split("/"):
                    node = node.get(part, {}) if isinstance(node, dict) else {}
                self._collect_refs(node, acc)
            for v in obj.values():
                self._collect_refs(v, acc)
        elif isinstance(obj, list):
            for v in obj:
                self._collect_refs(v, acc)

    def fragment(self, ops: list[Operation]) -> dict[str, Any]:
        """Subconjunto de la especificación con las operaciones dadas y los esquemas que referencian (RF3)."""
        paths: dict[str, Any] = {}
        for op in ops:
            item = self.doc["paths"][op.path]
            entry = paths.setdefault(op.path, {})
            if "parameters" in item:
                entry["parameters"] = item["parameters"]
            entry[op.method.lower()] = op.raw
        refs: set[str] = set()
        self._collect_refs(paths, refs)
        frag: dict[str, Any] = {k: v for k, v in self.doc.items() if k in ("openapi", "swagger", "basePath", "servers", "info")}
        frag["paths"] = paths
        for ref in sorted(refs):
            parts = ref[2:].split("/")
            node: Any = self.doc
            dst = frag
            for i, part in enumerate(parts):
                node = node.get(part, {}) if isinstance(node, dict) else {}
                if i < len(parts) - 1:
                    dst = dst.setdefault(part, {})
                else:
                    dst[part] = node
        return frag

    def fragment_json(self, ops: list[Operation], max_chars: int = 60_000) -> str:
        text = json.dumps(self.fragment(ops), indent=1, ensure_ascii=False)
        return text if len(text) <= max_chars else text[:max_chars] + "\n... (recortado)"

    def summary_lines(self) -> str:
        """Lista compacta de todas las operaciones: útil cuando el fragmento completo no cabe."""
        out = []
        for op in self.operations:
            params = ", ".join(f"{p.name}:{p.location}" for p in op.parameters)
            body = " +body" if op.request_body else ""
            codes = ",".join(op.documented_statuses)
            out.append(f"{op.op_id}: {op.method} {op.full_path} ({params}{body}) -> [{codes}]")
        return "\n".join(out)
