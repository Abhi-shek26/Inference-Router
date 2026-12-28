export async function readReply(response, append) {
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw Error(typeof error.detail === "string" ? error.detail : "Request failed (HTTP " + response.status + ")")
  }
  if (!response.body) throw Error("Missing response stream")
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  let visible = false
  try {
    while (true) {
      const {value, done} = await reader.read()
      if (done) throw Error("Stream ended before completion")
      buffer += value
      const lines = buffer.split("\n")
      buffer = lines.pop()
      for (const line of lines) {
        if (!line.startsWith("data:")) continue
        const data = line.slice(5).trim()
        if (data === "[DONE]") {
          if (!visible) throw Error("The model returned no answer text.")
          return
        }
        const event = JSON.parse(data)
        if (event.error?.code === "empty_limit") throw Error("The model reached its output limit before returning an answer. No automatic retry was made.")
        if (event.error?.code === "empty") throw Error("Qubrid finished without an answer. No automatic retry was made.")
        if (event.error) throw Error("Stream interrupted. Any text shown is partial.")
        const text = event.choices?.[0]?.delta?.content
        if (typeof text === "string" && text) {
          if (text.trim()) visible = true
          append(text)
        }
      }
    }
  } finally {
    await reader.cancel()
  }
}
