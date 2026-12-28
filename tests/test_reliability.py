import asyncio

import httpx
import pytest

from gateway.providers import Chat, Failure, Provider, packets
from gateway.reliability import Circuit


def test_only_one_probe():
    now = [100]
    c = Circuit(lambda: now[0])
    for _ in range(3):
        c.complete(c.acquire(), False)
    assert c.acquire() is None
    now[0] += 16
    ticket = c.acquire()
    assert ticket is not None and c.acquire() is None
    c.complete(ticket, True)
    assert c.acquire() is not None


def test_http_contract():
    async def check():
        def handler(req):
            assert req.headers["authorization"] == "Bearer test"
            return httpx.Response(
                200,
                text='data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n',
            )

        p = Provider("example", "https://example.test/chat", "demo", "test")
        body = Chat(
            model="default-chat",
            messages=[{"role": "user", "content": "hi"}],
            stream=True,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert len([v async for v in packets(client, p, body)]) == 1
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(429, headers={"Retry-After": "45"})
            )
        ) as client:
            with pytest.raises(Failure) as e:
                await anext(packets(client, p, body))
            assert e.value.retry_after == 45

    asyncio.run(check())
