from gateway.providers import Provider
from gateway.reliability import Circuit
from gateway.routing import Routing


def test_routing_window():
    now = [0]
    router = Routing(lambda: now[0])
    providers = [
        Provider(name, "mock://" + name, "demo") for name in ("primary", "secondary")
    ]
    circuits = {p.name: Circuit(lambda: now[0]) for p in providers}

    def choice():
        return router.order(providers, circuits, True, "adaptive")[0].name

    assert choice() == "primary"
    router.observe("primary", True, 0.1)
    assert choice() == "secondary"
    router.observe("secondary", True, 0.04)
    assert choice() == "secondary"
    router.observe("secondary", True, None)
    assert choice() == "primary"
    for _ in range(20):
        router.observe("secondary", True, 0.02)
    assert choice() == "secondary"
    circuit = circuits["secondary"]
    circuit.complete(circuit.acquire(), False, 45)
    assert choice() == "primary"
    now[0] = 46
    assert choice() == "secondary"
    now[0] = 65
    assert choice() == "primary"
    assert router.rank(providers, circuits, True)[0]["samples"] == 0


def test_single_provider():
    only = [Provider("qubrid", "mock://trial", "demo")]
    assert Routing().order(only, {}, True, "adaptive") == only
