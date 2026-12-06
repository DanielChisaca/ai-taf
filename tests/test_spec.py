from pathlib import Path

from aitaf.spec import ApiSpec

DATA = Path(__file__).parent / "data"


def test_swagger2_operations_and_base_path():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    assert spec.base_path == "/api"
    ids = {op.op_id for op in spec.operations}
    assert {"addPet", "listPets", "getPet", "deletePet"} <= ids
    add = spec.by_id("addPet")
    assert add.request_body == {"$ref": "#/definitions/Pet"}
    get = spec.by_id("getPet")
    assert [p.name for p in get.parameters] == ["petId"]  # heredado del nivel de ruta
    assert get.documented_statuses == ["200", "404"]
    # operationId ausente -> identificador derivado del método y la ruta
    assert any(op.op_id.startswith("get_owners") for op in spec.operations)


def test_match_traffic_to_operations():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    assert spec.match("GET", "/api/pets/42").op_id == "getPet"
    assert spec.match("GET", "/api/pets?limit=3").op_id == "listPets"
    assert spec.match("DELETE", "/api/pets/7/").op_id == "deletePet"
    assert spec.match("GET", "/api/unknown") is None
    assert spec.match("PATCH", "/api/pets/1") is None


def test_fragment_includes_only_referenced_schemas():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    frag = spec.fragment([spec.by_id("getPet")])
    assert set(frag["definitions"]) == {"Pet", "Tag"}  # Tag se alcanza a través de Pet
    assert list(frag["paths"]) == ["/pets/{petId}"]
    assert "parameters" in frag["paths"]["/pets/{petId}"]


def test_openapi3_from_running_demo(demo_api):
    spec = ApiSpec.load(demo_api + "/openapi.json")
    assert not spec.is_swagger2
    assert len(spec.operations) == 8
    create = next(op for op in spec.operations if op.method == "POST" and op.path == "/products")
    assert create.request_body and "$ref" in create.request_body
    assert "409" in create.documented_statuses
