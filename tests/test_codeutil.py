from aitaf.codeutil import extract_code, forbidden_imports, syntax_error
from aitaf.codeutil import test_names as names_of


def test_extract_largest_python_block():
    text = "Here:\n```python\nx = 1\n```\nand\n```python\nimport httpx\n\ndef test_a():\n    pass\n```"
    assert extract_code(text).startswith("import httpx")


def test_syntax_and_names():
    assert syntax_error("def test_x(:\n  pass") is not None
    assert syntax_error("def test_x():\n    pass\n") is None
    assert names_of("def test_a():\n    pass\n\ndef helper():\n    pass\n") == ["test_a"]


def test_forbidden_imports():
    code = "import os\nimport httpx\nimport requests\nfrom faker import Faker\n"
    assert forbidden_imports(code) == ["requests", "faker"]
