/** @param {{id:string,name:string,prefix:string|null}[]} projects */
export function chooseProject(projects, current="", enabled="", saved=""){
  const valid=id=>projects.some(p=>p.id===id)
  const normal=projects.filter(p=>!isCheck(p))
  return [current,enabled,saved].find(id=>id&&valid(id))
    ||normal.find(p=>p.prefix)?.id||normal[0]?.id||projects[0]?.id||""
}

export function isCheck(p){
  return /^Stack check [0-9a-f]{6}$/.test(p.name)
}

export function sample(origin,trial,python){
  const url=JSON.stringify(origin+"/v1/chat/completions")
  const route=trial?', "X-Qubrid-Route": "adaptive"':''
  const payload='{"model":"default-chat","messages":[{"role":"user","content":"Explain gravity"}],"max_tokens":512}'
  if(python)return `import os, httpx

key = os.environ["INFERENCE_ROUTER_KEY"]
response = httpx.post(
    ${url},
    headers={"Authorization": "Bearer " + key${route}},
    json=${payload}, timeout=95
)
response.raise_for_status()
print(response.headers.get("x-request-id"))
print(response.json()["choices"][0]["message"]["content"])`

  return `// Node.js 20+ (.mjs)
const key = process.env.INFERENCE_ROUTER_KEY
if (!key) throw new Error("Missing project key")
const response = await fetch(${url}, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": "Bearer " + key${route}
  },
  body: JSON.stringify(${payload}),
  signal: AbortSignal.timeout(95000)
})
if (!response.ok) throw new Error("Gateway HTTP " + response.status)
console.log(response.headers.get("x-request-id"))
console.log((await response.json()).choices[0].message.content)`
}
