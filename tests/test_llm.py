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


def _fake_claude(tmp_path, payload: dict):
    """Ejecutable 'claude' simulado: guarda argumentos y stdin, y responde con el JSON dado."""
    import json
    import stat

    script = tmp_path / "claude"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(tmp_path / 'args.json')!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'stdin': sys.stdin.read()}}))\n"
        f"print({json.dumps(json.dumps(payload))})\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_claude_code_client_uses_subscription_cli(tmp_path):
    import json

    from aitaf.llm import ClaudeCodeLLM

    payload = {"type": "result", "is_error": False, "result": "```python\nx = 1\n```",
               "usage": {"input_tokens": 1000, "cache_creation_input_tokens": 150, "cache_read_input_tokens": 50,
                         "output_tokens": 300}}
    llm = ClaudeCodeLLM(model="claude-haiku-5-5", effort="medium", binary=str(_fake_claude(tmp_path, payload)))
    r = llm.complete("sys prompt", "user prompt")
    assert r.text == "```python\nx = 1\n```" and r.input_tokens == 1200 and r.output_tokens == 300
    sent = json.loads((tmp_path / "args.json").read_text())
    argv = sent["argv"]
    assert sent["stdin"] == "user prompt"  # el prompt va por stdin, sin límite de longitud de argumentos
    assert argv[argv.index("--model") + 1] == "claude-haiku-5-5" and argv[argv.index("--effort") + 1] == "medium"
    assert argv[argv.index("--system-prompt") + 1] == "sys prompt" and argv[argv.index("--tools") + 1] == ""


def test_claude_code_client_reports_missing_login(tmp_path):
    from aitaf.llm import ClaudeCodeLLM

    payload = {"type": "result", "is_error": True, "result": "Authentication error: not logged in"}
    llm = ClaudeCodeLLM(binary=str(_fake_claude(tmp_path, payload)), backoff=0)
    with pytest.raises(RuntimeError, match="sesión"):
        llm.complete("s", "u")
