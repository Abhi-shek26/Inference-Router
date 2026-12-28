import json
from contextlib import asynccontextmanager
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from .providers import configured, Chat, Failure, packets


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=4)) as client:
        app.state.client = client
        app.state.providers = configured()
        yield


app = FastAPI(title="InferenceRouter", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/v1/chat/completions")
async def chat(body: Chat):
    for provider in app.state.providers:
        it = packets(app.state.client, provider, body)
        try:
            first = await anext(it)
        except Failure as exc:
            await it.aclose()
            if not exc.retryable:
                raise HTTPException(
                    400 if exc.status in (400, 422) else 502,
                    "Upstream rejected request",
                )
            continue
        headers = {"X-Provider": provider.name}
        if not body.stream:
            await it.aclose()
            return JSONResponse(first, headers=headers)

        async def events():
            try:
                yield "data: " + json.dumps(first) + "\n\n"
                async for item in it:
                    yield "data: " + json.dumps(item) + "\n\n"
                yield "data: [DONE]\n\n"
            except Failure:
                yield 'data: {"error":{"message":"stream interrupted"}}\n\n'
            finally:
                await it.aclose()

        return StreamingResponse(
            events(), media_type="text/event-stream", headers=headers
        )
    raise HTTPException(503, "No provider available")
