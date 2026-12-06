import sys
import types

import pytest

from aitaf.llm import BudgetExhausted, MeteredLLM, Usage


class _FakeMessages:
    def __init__(self):
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        block = types.SimpleNamespace(type="text", text="```python\nx = 1\n```")
        thinking = types.SimpleNamespace(type="thinking", thinking="...")
        return types.SimpleNamespace(content=[thinking, block], usage=types.SimpleNamespace(input_tokens=1200, output_tokens=300))


def test_anthropic_client_sends_effort_and_reads_usage(monkeypatch):
    messages = _FakeMessages()
    fake = types.ModuleType("anthropic")
    fake.Anthropic = lambda: types.SimpleNamespace(messages=messages)
    for name in ("APIConnectionError", "RateLimitError", "InternalServerError"):
        setattr(fake, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    from aitaf.llm import AnthropicLLM

    llm = AnthropicLLM(model="claude-haiku-5-5", effort="medium")
    r = llm.complete("sys", "user")
    assert r.text == "```python\nx = 1\n```" and r.input_tokens == 1200
    assert messages.kwargs["output_config"] == {"effort": "medium"}
    assert "temperature" not in messages.kwargs  # los modelos 5.5 no la admiten


def test_usage_cost_and_budget():
    u = Usage("claude-haiku-5-5", max_input=1_000_000, max_output=300_000)
    u.input_tokens, u.output_tokens = 1_000_000, 300_000
    assert u.cost_usd == pytest.approx(0.25)  # cota por ejecución de la Tabla 3.4
    with pytest.raises(BudgetExhausted):
        MeteredLLM(object(), u).ask("generate", "s", "u")
