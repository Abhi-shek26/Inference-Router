import asyncio
import json
import os
from dataclasses import dataclass, replace
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=16000)


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: Literal["default-chat"]
    messages: list[Message] = Field(min_length=1, max_length=32)
    max_tokens: int = Field(default=256, ge=1, le=4096)
    temperature: float = Field(default=0.7, ge=0, le=2)
    stream: bool = False


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    model: str
    key: str = ""
    input_rate: int = 1
    output_rate: int = 3


def console_models():
    base = configured("qubrid")[0]
    return [
        replace(base, name="gpt-oss"),
        replace(
            base,
            name="nemotron",
            model="nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16",
        ),
    ]


def configured(mode=None):
    mode = mode or os.getenv("ROUTER_MODE", "simulation")
    if mode == "simulation":
        return [
            Provider(n, "mock://" + n, "simulator") for n in ("primary", "secondary")
        ]
    if mode == "qubrid":
        key = os.getenv("QUBRID_API_KEY", "").strip()
        if not key or os.getenv("QUBRID_NO_PAID_BALANCE") != "confirmed":
            raise ValueError(
                "Confirm an unfunded Qubrid account with free calls and set QUBRID_API_KEY"
            )
        return [
            Provider(
                "qubrid",
                "https://api.qubrid.com/api/v1/chat/completions",
                "openai/gpt-oss-120b",
                key,
                0,
                0,
            )
        ]
    if mode != "custom":
        raise ValueError("Unknown ROUTER_MODE")
    result = []
    for name in ("PRIMARY", "SECONDARY"):
        url = os.getenv(name + "_URL")
        if url:
            if not url.startswith("https://") and not url.startswith(
                "http://127.0.0.1:"
            ):
                raise ValueError("Use HTTPS or a loopback HTTP upstream")
            p = Provider(
                name.lower(),
                url,
                os.environ[name + "_MODEL"],
                os.getenv(name + "_KEY", ""),
                int(os.environ[name + "_INPUT_RATE"]),
                int(os.environ[name + "_OUTPUT_RATE"]),
            )
            if min(p.input_rate, p.output_rate) < 0:
                raise ValueError("Rates must be nonnegative")
            result.append(p)
    if not result:
        raise ValueError("custom mode needs at least one provider URL")
    return result


class Failure(Exception):
    retry_after = 0

    def __init__(self, status, retryable=True):
        self.status = status
        self.retryable = retryable


async def simulate(provider, body):
    text = body.messages[-1].content
    if text.startswith("/outage") or (
        provider.name == "primary" and text.startswith("/fail")
    ):
        raise Failure(503)
    if text.startswith("/invalid"):
        raise Failure(400, False)
    await asyncio.sleep(0.015)
    reply = ("Simulated response: " + text)[: body.max_tokens]
    usage = {
        "prompt_tokens": sum(len(m.content) for m in body.messages),
        "completion_tokens": len(reply),
    }
    usage["total_tokens"] = sum(usage.values())
    base = {"id": "chatcmpl-local", "model": provider.model}
    if not body.stream:
        yield {
            **base,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": reply},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage,
        }
        return
    for i in range(0, len(reply), 12):
        yield {
            **base,
            "object": "chat.completion.chunk",
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": reply[i : i + 12]},
                    "finish_reason": None,
                }
            ],
        }
        if text.startswith("/interrupt"):
            raise Failure(502)
        await asyncio.sleep(0.005)
    yield {
        **base,
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": usage,
    }


async def packets(client, provider, body):
    if provider.url.startswith("mock://"):
        async for item in simulate(provider, body):
            yield item
        return
    data = body.model_dump()
    data["model"] = provider.model
    if provider.name == "nemotron":
        # Qubrid counts reasoning and visible text against the same output cap.
        data["reasoning_effort"] = "none"
    if body.stream:
        data["stream_options"] = {"include_usage": True}
    headers = {"Authorization": "Bearer " + provider.key} if provider.key else {}
    try:
        async with client.stream(
            "POST", provider.url, headers=headers, json=data
        ) as resp:
            if resp.status_code != 200:
                code = resp.status_code
                exc = Failure(code, code in (408, 429) or code >= 500)
                after = resp.headers.get("retry-after", "")
                if after.isascii() and after.isdigit() and len(after) < 10:
                    exc.retry_after = int(after)
                raise exc
            if not body.stream:
                value = json.loads(await resp.aread())
                if not isinstance(value["choices"], list) or not isinstance(
                    value["choices"][0]["message"]["content"], str
                ):
                    raise Failure(502)
                yield value
                return
            seen = False
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]" and seen:
                    return
                item = json.loads(raw)
                if not isinstance(item, dict) or not isinstance(
                    item.get("choices"), list
                ):
                    raise Failure(502)
                seen = seen or bool(item["choices"])
                yield item
            raise Failure(502)
    except httpx.TimeoutException:
        raise Failure(504) from None
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        raise Failure(502) from None
