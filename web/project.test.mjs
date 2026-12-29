import test from "node:test"
import assert from "node:assert/strict"
import {chooseProject,sample} from "./project.mjs"
const rows=[{id:"check",name:"Stack check 923fab",prefix:null},{id:"old",name:"SolveAI",prefix:"a"},{id:"live",name:"SolveAI Live",prefix:"b"}]
test("Open the authorized project first and respect a manual switch",()=>{
  assert.equal(chooseProject(rows,"","live","old"),"live")
  assert.equal(chooseProject(rows,"old","live"),"old")
  assert.equal(chooseProject(rows,"","missing","live"),"live")
  assert.equal(chooseProject(rows,"","gone","missing"),"old")
  assert.equal(chooseProject([]),"")
})
test("Examples require explicit live opt-in and read the project key at runtime",()=>{
  for(const python of [true,false]){
    const base="http://127.0.0.1:8100"
    const sim=sample(base,false,python)
    assert.ok(sim.includes(base+"/v1/chat/completions"))
    assert.ok(sim.includes("INFERENCE_ROUTER_KEY"))
    assert.ok(!sim.includes("X-Qubrid-Route"))
    assert.ok(sample(base,true,python).includes('"X-Qubrid-Route": "adaptive"'))
  }
})
