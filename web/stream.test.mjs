import test from "node:test"
import assert from "node:assert/strict"
import {readReply} from "./stream.mjs"

test("UTF-8 split across chunks and a usage-only event", async () => {
  const data = 'data: {"choices":[{"delta":{"content":"hello 🌍"}}]}\n\ndata: {"choices":[],"usage":{}}\n\ndata: [DONE]\n\n'
  const body = new ReadableStream({start(c){
    for (const byte of new TextEncoder().encode(data)) c.enqueue(Uint8Array.of(byte))
    c.close()
  }})
  let output=""
  await readReply(new Response(body),text=>output+=text)
  assert.equal(output,"hello 🌍")
})

test("partial streams and rate limits are visible errors", async () => {
  await assert.rejects(readReply(new Response('data: {"error":{}}\n\n'),()=>{}),/interrupted/)
  await assert.rejects(readReply(new Response('data: {"choices":[]}\n\n'),()=>{}),/ended/)
  await assert.rejects(readReply(new Response('{"detail":"limit reached"}',{status:429}),()=>{}),/limit reached/)
})

test("empty model responses show a specific error without rendering reasoning", async () => {
  for (const [code, expected] of [["empty_limit", /output limit/], ["empty", /without an answer/]]) {
    const stream = 'data: {"choices":[{"delta":{"reasoning_content":"test"}}]}\n\ndata: ' + JSON.stringify({error:{code}}) + '\n\n'
    await assert.rejects(readReply(new Response(stream),()=>assert.fail()),expected)
  }
})

test("reasoning followed by answer renders only the answer", async () => {
  const stream = 'data: {"choices":[{"delta":{"reasoning_content":"test"}}]}\n\ndata: {"choices":[{"delta":{"content":"Answer"}}]}\n\ndata: [DONE]\n\n'
  let output = ""
  await readReply(new Response(stream),text=>output+=text)
  assert.equal(output,"Answer")
})
