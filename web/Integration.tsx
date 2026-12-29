import React,{useState} from "react"
import {sample} from "./project.mjs"

export function Integration({enabled,mode,active}:{enabled:boolean,mode:string,active:boolean}){
  const [python,setPython]=useState(false)
  const [trial,setTrial]=useState(false)
  const [message,setMessage]=useState("")
  const useTrial=enabled&&trial
  const code=sample(location.origin,useTrial,python)
  return <div className="panel connect">
    <h2>Connect a backend</h2>
    <p>Set <code>INFERENCE_ROUTER_KEY</code> on your server to this project's API key. Keep the operator key and provider keys out of your app.</p>
    {!active&&<p className="warning">Project access is revoked. Issue a new key in Playground before testing.</p>}
    <div className="line">
      <label>Language<select value={python?"py":"js"} onChange={e=>{setPython(e.target.value==="py");setMessage("")}}>
        <option value="js">Node.js 20+</option><option value="py">Python + httpx</option>
      </select></label>
      <label>Destination<select value={useTrial?"trial":"default"} onChange={e=>{setTrial(e.target.value==="trial");setMessage("")}}>
        <option value="default">{mode}</option>
        {enabled&&<option value="trial">Qubrid / Adaptive</option>}
      </select></label>
      <button onClick={async()=>{try{await navigator.clipboard.writeText(code);setMessage("Copied")}catch{setMessage("Select and copy the code below.")}}}>Copy code</button>
      <span role="status">{message}</span>
    </div>
    {useTrial||mode!=="Simulation"?<p className="warning">Running this example sends text to a live provider. {useTrial?"Adaptive routing can use two shared attempts.":"Provider charges may apply."}</p>:<p>Simulation echoes the prompt. No provider call is made.</p>}
    <pre><code>{code}</code></pre>
    <p>For an app on another host, replace the local address with your gateway's HTTPS address. After running the example, search Activity for the printed request ID.</p>
  </div>
}
