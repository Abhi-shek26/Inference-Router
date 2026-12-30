# Connect your backend to InferenceRouter

[Overview](README.md) · [Create a project and issue a key](OPERATIONS.md#project-access) · [API contract](gateway/providers.py)

Use this guide for a Node.js server, FastAPI service or any backend that can send JSON over HTTP. The [public guest dashboard](https://inference-router-demo.onrender.com/guest) is a simulator. To connect an application, use an instance you operate or one your team has given you access to.

## 1. Get the URL and project key

Ask your operator for the **gateway origin**, **project key** and **routing mode**. If you're running locally, [start the gateway](README.md#run-locally), create a project with primary first and copy its key in **Playground**. **Connect** also generates examples for the current gateway.

| Deployment | `INFERENCE_ROUTER_URL` |
| --- | --- |
| Local Python launcher | `http://127.0.0.1:8000` |
| Local `stack.py` Docker lab | `http://127.0.0.1:8100` |
| Remote service | Your own HTTPS origin, without `/v1` |

Set `INFERENCE_ROUTER_KEY` to the project's `ir_` key in the backend's secret settings. Only the gateway needs provider credentials. Never include keys in React bundles, mobile builds, public environment variables or source control.

For a temporary local test, open a second terminal in the checkout. Use PowerShell or Bash to enter the key without putting it in command history.

```powershell
$env:INFERENCE_ROUTER_URL = "http://127.0.0.1:8000"
$env:INFERENCE_ROUTER_KEY = (Get-Credential -UserName project -Message "Paste the project key as the password").GetNetworkCredential().Password
```

```bash
export INFERENCE_ROUTER_URL=http://127.0.0.1:8000
read -rsp 'Project key: ' INFERENCE_ROUTER_KEY
echo
export INFERENCE_ROUTER_KEY
```

A remote backend cannot reach your laptop through `127.0.0.1`. Inside a container, loopback points to that container. Use the reachable gateway address for the calling service.

## 2. Send a request

Both examples call `POST /v1/chat/completions`. Start with a simulated project. The first response should contain `Simulated response: hello` and a request ID you can search in **Activity**. In live mode the same call sends text to a provider and may incur charges.

### Node.js 20+

Save as `check.mjs` and run `node check.mjs`. The exported function also works from a server-side route handler. Remove the final test call when importing it into an app.

```js
export async function chat(prompt) {
  const { INFERENCE_ROUTER_URL: origin, INFERENCE_ROUTER_KEY: key } = process.env
  if (!origin || !key) throw new Error("Missing gateway URL or project key")
  const response = await fetch(new URL("/v1/chat/completions", origin), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + key
    },
    body: JSON.stringify({
      model: "default-chat",
      messages: [{ role: "user", content: prompt }],
      max_tokens: 128
    }),
    signal: AbortSignal.timeout(95000)
  })
  const requestId = response.headers.get("x-request-id")
  if (!response.ok) throw new Error("Gateway " + response.status + " / " + requestId)
  const body = await response.json()
  return {
    requestId,
    provider: response.headers.get("x-provider"),
    answer: body.choices[0].message.content
  }
}

console.log(await chat("hello"))
```

### Python 3.11+

Install `httpx` with `python -m pip install httpx` if needed. Save as `check.py` and run `python check.py`. In an async server use `httpx.AsyncClient` and await the request.

```python
import os
import httpx

def chat(prompt):
    origin = os.environ["INFERENCE_ROUTER_URL"].rstrip("/")
    key = os.environ["INFERENCE_ROUTER_KEY"]
    response = httpx.post(
        origin + "/v1/chat/completions",
        headers={"Authorization": "Bearer " + key},
        json={
            "model": "default-chat",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 128,
        },
        timeout=95,
    )
    request_id = response.headers.get("x-request-id")
    if not response.is_success:
        raise RuntimeError(f"Gateway {response.status_code} / {request_id}")
    return {
        "requestId": request_id,
        "provider": response.headers.get("x-provider"),
        "answer": response.json()["choices"][0]["message"]["content"],
    }

if __name__ == "__main__":
    print(chat("hello"))
```

### Move an existing app

For example, a React chat page can keep calling your Express `/api/chat` route. Authenticate the user and validate the prompt in Express, call `chat(prompt)` there, then return the answer and request ID. Keep end-user permissions and quotas in your app. All callers using one project key share its budget and request limit.

For a compatible client that appends `/chat/completions`, set the base URL to your gateway origin plus `/v1`, pass the project key as its API key and choose `default-chat`. Disable automatic retries during testing. Clients that send unsupported fields or require model discovery may need the direct HTTP examples above.

## 3. Verify routing

With a primary-first project in simulation, change `hello` to `/fail`. Expect HTTP 200 with `X-Provider: secondary`. Match `X-Request-ID` to the **Activity** row to see both attempts. Try `/outage` to see a failed request. Repeated failures can open the primary circuit for 15 seconds. These commands are ordinary prompt text for live models.

The public `/guest/run` endpoint has a different contract and cannot validate your application key, accounting or rate limits.

## Request and response reference

| Field | Accepted values |
| --- | --- |
| `model` | Required literal `default-chat`. The operator maps it to upstream models. |
| `messages` | 1–32 objects with `role` (`system`, `user` or `assistant`) and string `content` of 1–16,000 characters each |
| `max_tokens` | 1–4,096, default 256 |
| `temperature` | 0–2, default 0.7 |
| `stream` | Boolean, default `false` |

Unknown body and message fields are rejected. Provider presets can impose smaller limits. See `/docs` on your instance for the generated schema. On success, inspect `X-Provider` and `X-Request-ID`. Cost and complexity simulations also return `X-Routing-Decision`. When usage is present, read `usage.prompt_tokens`, `usage.completion_tokens` and `usage.total_tokens`.

### Streaming

Set `stream` to `true` and use a streaming HTTP reader. For each SSE `data:` line, handle `[DONE]` before parsing JSON. Check for `error`, append any `choices[0].delta.content` and allow usage-only packets with an empty choices array. A stream can start with HTTP 200 and still fail. Treat an error event or missing `[DONE]` as incomplete. Never append a second completion to a partial answer.

Test this with `/interrupt` in simulation. See the [console parser](web/stream.mjs) and [stream tests](web/stream.test.mjs).

### Troubleshooting

| Status | Check |
| --- | --- |
| 400 | Upstream rejected the input. Review the request before trying again. |
| 401 | Send `Authorization: Bearer <project key>`. Check the instance, rotation and revocation. |
| 402 | Check the monthly budget, outstanding holds or provider quota. |
| 403 | A restricted trial route was requested without authorization. Use the standard endpoint. |
| 409 | Switch the project from a simulation-only policy before using live providers. |
| 422 | Check the model alias, text roles, lengths, unknown fields and provider caps. |
| 429 | Check project RPM, provider throttling or trial ceiling. Respect `Retry-After` when present. |
| 502 or 503 | Inspect the request outcome, available routes, circuits and `/ready`. |

Log the status and request ID, keeping keys and prompt bodies out of logs. Requests rejected before reservation may have no Activity row. A client timeout can leave work running upstream. Replaying a POST may duplicate charges.
