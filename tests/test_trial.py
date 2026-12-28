import json
import os

import httpx
import pytest

import trial


def test_local_key_precedence(monkeypatch, tmp_path):
    monkeypatch.setattr(trial, "__file__", str(tmp_path / "trial.py"))
    monkeypatch.delenv("QUBRID_API_KEY", raising=False)
    (tmp_path / ".env").write_text("QUBRID_API_KEY=local-test\nROUTER_MODE=qubrid\n")
    assert trial.trial_key() == "local-test"
    assert os.environ["ROUTER_MODE"] == "simulation"
    monkeypatch.setenv("QUBRID_API_KEY", "process-test")
    assert trial.trial_key() == "process-test"


@pytest.mark.parametrize("status", [200, 402, 429])
def test_single_stream(monkeypatch, capsys, status):
    calls = []

    async def send(self, request, **kwargs):
        calls.append(request)
        assert request.url == "https://api.qubrid.com/api/v1/chat/completions"
        body = json.loads(request.content)
        assert body["stream_options"] == {"include_usage": True}
        assert body["max_tokens"] == 256
        assert body["stream"]
        return httpx.Response(
            status,
            request=request,
            text=(
                'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":2}}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    if status == 200:
        trial.run_check("placeholder")
        assert "12 total tokens" in capsys.readouterr().out
    else:
        with pytest.raises(RuntimeError, match=f"qubrid:{status}"):
            trial.run_check("placeholder")
    assert len(calls) == 1
    assert os.environ["ROUTER_MODE"] == "simulation"


def test_cancel_before_key(monkeypatch):
    monkeypatch.setattr(trial.sys, "argv", ["trial.py", "--live"])
    monkeypatch.setattr(trial.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    monkeypatch.setattr(
        trial.getpass, "getpass", lambda prompt: pytest.fail("asked for key")
    )
    with pytest.raises(SystemExit, match="Cancelled"):
        trial.main()
