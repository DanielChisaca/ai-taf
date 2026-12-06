from pathlib import Path

from aitaf.depgraph import batches, build_edges, ordered_operations
from aitaf.spec import ApiSpec

DATA = Path(__file__).parent / "data"


def test_producer_consumer_edges():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    edges = {(e.producer, e.consumer) for e in build_edges(spec)}
    assert ("addPet", "getPet") in edges
    assert ("addPet", "deletePet") in edges


def test_order_puts_producers_first_and_delete_last():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    pets = [op.op_id for op in ordered_operations(spec) if op.resource == "pets"]
    assert pets[0] == "addPet" and pets[-1] == "deletePet"


def test_batches_respect_size_and_resource():
    spec = ApiSpec.load(str(DATA / "petstore_swagger2.json"))
    bs = batches(spec, 2)
    assert all(len(b) <= 2 for b in bs)
    assert all(len({op.resource for op in b}) == 1 for b in bs)
    assert sum(len(b) for b in bs) == len(spec.operations)
