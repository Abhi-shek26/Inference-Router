import pytest

from gateway.free_demo import configure


@pytest.fixture
def settings():
    return {
        "ADMIN_KEY": "a" * 40,
        "DATABASE_URL": "postgresql://user:p%40ss@db.example/demo?sslmode=require&channel_binding=require",
        "REDIS_URL": "rediss://default:fake-secret-90210@cache.example:6379",
    }


def test_render_config(settings):
    assert configure(settings) == 10000
    assert settings["DATABASE_URL"] == (
        "postgresql+psycopg://user:p%40ss@db.example/demo?sslmode=require&channel_binding=require"
    )
    settings["PORT"] = "9001"
    assert configure(settings) == 9001


@pytest.mark.parametrize(
    "key,value",
    [
        ("ADMIN_KEY", ""),
        ("DATABASE_URL", ""),
        ("DATABASE_URL", "postgresql://db.example/demo?sslmode=disable"),
        ("REDIS_URL", ""),
        ("REDIS_URL", "redis://cache.example"),
        ("REDIS_URL", "rediss://cache.example?ssl_cert_reqs=none"),
        ("ROUTER_MODE", "qubrid"),
        ("CONSOLE_TRIAL_LIMIT", "1"),
        ("QUBRID_API_KEY", "fake-secret-90210"),
    ],
)
def test_reject_unsafe_config(settings, key, value):
    settings[key] = value
    with pytest.raises(ValueError) as error:
        configure(settings)
    assert "fake-secret-90210" not in str(error.value)
