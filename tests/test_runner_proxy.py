from aitaf.covscan import SpecCoverage
from aitaf.proxy import TrafficProxy, read_traffic
from aitaf.runner import TestRunner
from aitaf.spec import ApiSpec

SAMPLE = '''import os
import httpx
import pytest

BASE_URL = os.environ["BASE_URL"]


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=BASE_URL, timeout=10) as c:
        yield c


def test_triangle_ok(client):
    assert client.get("/triangle", params={"a": 3, "b": 3, "c": 3}).json()["type"] == "equilateral"


def test_triangle_wrong_oracle(client):
    assert client.get("/triangle", params={"a": 0, "b": 1, "c": 1}).status_code == 200


def test_undefined_name(client):
    client.get("/products/1")
    assert undefined_variable == 1


def test_no_request():
    assert True


@pytest.mark.xfail(reason="401 declarado pero no provocable", raises=AssertionError, strict=False)
def test_unauthorized_expected_failure(client):
    assert client.get("/triangle", params={"a": 3, "b": 3, "c": 3}).status_code == 401
'''


def test_runner_classifies_outcomes_and_proxy_logs(demo_api, tmp_path):
    log = tmp_path / "traffic.jsonl"
    with TrafficProxy(demo_api, log) as proxy:
        runner = TestRunner(tmp_path / "tests", proxy.url, log)
        f = tmp_path / "tests" / "test_sample.py"
        f.write_text(SAMPLE)
        res = runner.run(f)
    by = {t.name: t for t in res.tests}
    assert by["test_triangle_ok"].outcome == "passed" and by["test_triangle_ok"].executable
    assert by["test_triangle_wrong_oracle"].oracle_failure and by["test_triangle_wrong_oracle"].executable
    assert by["test_undefined_name"].code_error and not by["test_undefined_name"].executable
    assert not by["test_no_request"].executable  # no envía peticiones
    xf = by["test_unauthorized_expected_failure"]
    assert xf.outcome == "xfailed" and xf.executable and not xf.code_error  # regresión del piloto
    assert res.has_code_errors and "NameError" in res.error_digest()

    traffic = read_traffic(log)
    assert {r["test"].split("::")[-1] for r in traffic} >= {"test_triangle_ok", "test_triangle_wrong_oracle"}
    cov = SpecCoverage(ApiSpec.load(demo_api + "/openapi.json"))
    cov.update(traffic)
    assert cov.observed["classify_triangle_triangle_get"] == {"200", "400"}
    assert cov.summary()["unmatched_requests"] == 0


def test_collection_error_is_reported(demo_api, tmp_path):
    log = tmp_path / "traffic.jsonl"
    with TrafficProxy(demo_api, log) as proxy:
        runner = TestRunner(tmp_path / "tests", proxy.url, log)
        f = tmp_path / "tests" / "test_broken.py"
        f.write_text("import httpx\nimport not_a_module\n\ndef test_x():\n    pass\n")
        res = runner.run(f)
    assert res.collection_error and res.has_code_errors and res.executable == 0
