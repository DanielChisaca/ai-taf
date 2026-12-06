"""Acceso al LLM con presupuesto de tokens y registro de coste (RNF2, RNF3)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Protocol

# Precios en USD por millón de tokens (entrada, salida) para prompts de hasta 100k tokens.
# Fuente: documentación de precios de Anthropic, consultada el 7/11/2026.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}


class BudgetExhausted(RuntimeError):
    pass


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    seconds: float


@dataclass
class Usage:
    model: str
    max_input: int
    max_output: int
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    log: list[dict] = field(default_factory=list)

    def check(self) -> None:
        if self.input_tokens >= self.max_input or self.output_tokens >= self.max_output:
            raise BudgetExhausted(
                f"presupuesto de tokens agotado: entrada {self.input_tokens}/{self.max_input}, salida {self.output_tokens}/{self.max_output}"
            )

    def add(self, kind: str, r: LLMResponse) -> None:
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.calls += 1
        self.log.append({"kind": kind, "in": r.input_tokens, "out": r.output_tokens, "s": round(r.seconds, 2)})

    @property
    def cost_usd(self) -> float:
        pin, pout = PRICES.get(self.model, (0.0, 0.0))
        return self.input_tokens / 1e6 * pin + self.output_tokens / 1e6 * pout


class LLMClient(Protocol):
    model: str

    def complete(self, system: str, user: str) -> LLMResponse: ...


class AnthropicLLM:
    """Cliente de Claude. Los modelos 5.5 no aceptan temperatura: se fija el nivel de esfuerzo."""

    def __init__(self, model: str = "claude-haiku-5-5", effort: str = "medium", max_tokens: int = 16000, retries: int = 3):
        import anthropic  # import diferido: no es necesario para tests ni para el LLM simulado

        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.retries = retries
        self._client = anthropic.Anthropic()
        self._errors = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)

    def complete(self, system: str, user: str) -> LLMResponse:
        delay = 5.0
        for attempt in range(self.retries + 1):
            t0 = time.time()
            try:
                resp = self._client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=system,
                    messages=[{"role": "user", "content": user}],
                    output_config={"effort": self.effort},
                )
            except self._errors:
                if attempt == self.retries:
                    raise
                time.sleep(delay)
                delay *= 2
                continue
            text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
            return LLMResponse(text, resp.usage.input_tokens, resp.usage.output_tokens, time.time() - t0)
        raise RuntimeError("inalcanzable")


class ClaudeCodeLLM:
    """Claude a través de Claude Code en modo no interactivo (``claude -p``).

    Usa la sesión iniciada con la suscripción de claude.ai, así que no necesita
    ANTHROPIC_API_KEY. Se desactivan todas las herramientas, MCP y ajustes del
    usuario, y se ejecuta en un directorio vacío: el modelo solo recibe el prompt.
    """

    def __init__(self, model: str = "claude-haiku-5-5", effort: str = "medium", retries: int = 3,
                 timeout: int = 600, binary: str | None = None, backoff: float = 30.0):
        self.model = model
        self.effort = effort
        self.retries = retries
        self.timeout = timeout
        self.backoff = backoff
        self.binary = binary or os.environ.get("AITAF_CLAUDE_BIN") or shutil.which("claude")
        if not self.binary:
            raise RuntimeError("No se encuentra el ejecutable 'claude'. Instala Claude Code "
                               "(npm install -g @anthropic-ai/claude-code) e inicia sesión con 'claude'.")
        self._cwd = tempfile.mkdtemp(prefix="aitaf-cc-")

    def _command(self, system: str) -> list[str]:
        return [self.binary, "-p", "--output-format", "json", "--model", self.model, "--effort", self.effort,
                "--system-prompt", system, "--tools", "", "--no-session-persistence",
                "--strict-mcp-config", "--setting-sources", ""]

    def complete(self, system: str, user: str) -> LLMResponse:
        delay = self.backoff
        last = ""
        for attempt in range(self.retries + 1):
            t0 = time.time()
            try:
                proc = subprocess.run(self._command(system), input=user, capture_output=True, text=True,
                                      timeout=self.timeout, cwd=self._cwd)
                data = json.loads(proc.stdout)
            except (subprocess.TimeoutExpired, json.JSONDecodeError) as e:
                data, last = None, f"{type(e).__name__}: {(getattr(e, 'stdout', None) or '')[:300]}"
            if data is not None and not data.get("is_error"):
                u = data.get("usage") or {}
                tokens_in = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                             + u.get("cache_read_input_tokens", 0))
                return LLMResponse(data.get("result", ""), tokens_in, u.get("output_tokens", 0), time.time() - t0)
            if data is not None:
                last = str(data.get("result", ""))[:300]
                if any(k in last.lower() for k in ("authentication", "signed in", "not logged in", "/login")):
                    raise RuntimeError(f"Claude Code no tiene sesión iniciada: ejecuta 'claude' y haz login. ({last})")
            if attempt < self.retries:
                time.sleep(delay)
                delay *= 2
        raise RuntimeError(f"Claude Code falló tras {self.retries + 1} intentos: {last}")


class MeteredLLM:
    """Envuelve un cliente y aplica el presupuesto antes de cada llamada."""

    def __init__(self, client: LLMClient, usage: Usage):
        self.client = client
        self.usage = usage

    def ask(self, kind: str, system: str, user: str) -> str:
        self.usage.check()
        r = self.client.complete(system, user)
        self.usage.add(kind, r)
        return r.text
