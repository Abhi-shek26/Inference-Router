import React, {useState} from "react"
import {createRoot} from "react-dom/client"

type Project={id:string,name:string,prefix:string|null,used:number,budget:number,rpm:number,preferred:string}
type Entry={id:string,started:number,ms:number|null,charge:number,tokens:number|null,outcome:string,route:string}
const money=(n:number)=>"$"+(n/1e6).toFixed(6)

function Console(){
  const [admin,setAdmin]=useState("")
  const [projects,setProjects]=useState<Project[]|null>(null)
  const [pid,setPid]=useState("")
  const [rows,setRows]=useState<Entry[]>([])
  const [key,setKey]=useState("")
  const [revealed,reveal]=useState(false)
  const [error,setError]=useState("")
  const [busy,setBusy]=useState(false)
  const [adding,setAdding]=useState(false)
  const [reply,setReply]=useState("")
  const [mode,setMode]=useState("")
  const project=projects?.find(p=>p.id===pid)
  const base="/admin/projects"
  async function api(path:string,data?:unknown,token=admin){
    const res=await fetch(path,{method:data?"POST":"GET",headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},body:data?JSON.stringify(data):undefined})
    const value=await res.json()
    if(!res.ok) throw Error(typeof value.detail==="string"?value.detail:"Check your request settings.")
    return value
  }
  async function run(action:()=>Promise<void>){
    if(busy)return
    setBusy(true);setError("")
    try{await action()}catch(e){setError(String(e))}finally{setBusy(false)}
  }
  async function refresh(id=pid){
    const all:Project[]=await api(base)
    const next=id||all[0]?.id||""
    const history=next?await api(base+"/"+next+"/requests"):[]
    if(next!==pid){setReply("");setKey("")}
    setRows(history);setProjects(all);setPid(next)
  }
  async function rotate(revoke:boolean){
    if(!confirm("The existing key will stop working immediately. Continue?"))return
    const result=await api(base+"/"+pid+"/key?revoke="+revoke,{})
    reveal(false);setKey(result.key||"");await refresh()
  }
  const times=rows.flatMap(r=>r.ms===null?[]:[r.ms]).sort((a,b)=>a-b)
  const stats=[
    ["Monthly use",project?money(project.used):"—"],
    ["Recent requests",rows.length],
    ["P95 latency",times.length?Math.round(times[Math.ceil(.95*times.length)-1])+" ms":"—"],
    ["Fallback attempts",rows.filter(r=>r.route?.includes(">")).length]
  ]
  return <main>
    <header><strong><i>⇄</i> InferenceRouter</strong><small>OPERATOR CONSOLE</small>{projects&&<button onClick={()=>location.reload()}>Sign out</button>}</header>
    {error&&<p role="alert">{error}</p>}
    {!projects?<form className="login" onSubmit={e=>{e.preventDefault();run(async()=>{setMode((await api("/admin/status")).mode);await refresh()})}}>
      <small>RESTRICTED ACCESS</small><h1>Gateway operations</h1><p>Enter the operator key from your server session.</p>
      <label>Operator key<input autoFocus required type="password" value={admin} onChange={e=>setAdmin(e.target.value)}/></label>
      <button className="primary" disabled={busy}>Open console →</button>
    </form>:<>
      <div className="line"><h1>Overview</h1><small>{mode}</small><button disabled={busy} onClick={()=>run(()=>refresh())}>Refresh</button>
      <button className="primary" onClick={()=>setAdding(!adding)}>{adding?"Cancel":"+ New project"}</button></div>
      {(adding||!projects.length)&&<form className="panel line" onSubmit={e=>{
        e.preventDefault()
        const fields=new FormData(e.currentTarget)
        run(async()=>{
          const created=await api(base,{name:fields.get("name"),budget:Math.round(Number(fields.get("budget"))*1e6),rpm:Number(fields.get("rpm")),preferred:fields.get("preferred")})
          await refresh(created.id);reveal(false);setKey(created.key);setAdding(false)
        })
      }}>
        <label>Project<input name="name" placeholder="SolveAI" maxLength={64} required/></label>
        <label>Monthly USD<input name="budget" type="number" defaultValue={10} min=".01" step=".01" required/></label>
        <label>Requests / min<input name="rpm" type="number" defaultValue={60} min="1" required/></label>
        <label>First choice<select name="preferred"><option>primary</option><option>secondary</option></select></label>
        <button className="primary" disabled={busy}>Create project</button>
      </form>}
      {project&&<>
        <div className="line"><select aria-label="Active project" disabled={busy} value={pid} onChange={e=>run(()=>refresh(e.target.value))}>{projects.map(p=><option key={p.id} value={p.id}>{p.name} · {p.id.slice(0,6)}</option>)}</select>
        <span>{project.preferred} first · {project.rpm} RPM · {money(project.budget)} limit</span></div>
        <section>{stats.map(([label,value])=><article key={label}><span>{label}</span><b>{value}</b></article>)}</section>
        <div className="panel">
          <div className="line"><h2>Project access</h2><code>{project.prefix?project.prefix+"…":"Revoked"}</code><button disabled={busy} onClick={()=>run(()=>rotate(false))}>Rotate key</button><button disabled={busy||!project.prefix} onClick={()=>run(()=>rotate(true))}>Revoke</button></div>
          {key&&<p>Save this key before leaving. <code>{revealed?key:"••••••••"}</code> <button onClick={()=>reveal(!revealed)}>{revealed?"Hide":"Reveal"}</button> <button onClick={()=>run(()=>navigator.clipboard.writeText(key))}>Copy key</button></p>}
          <form className="line" onSubmit={e=>{
            e.preventDefault()
            const fields=new FormData(e.currentTarget)
            run(async()=>{
              setReply("")
              try{
                const data=await api("/v1/chat/completions",{model:"default-chat",messages:[{role:"user",content:fields.get("message")}]},String(fields.get("key")||key))
                setReply(data.choices[0].message.content)
              }finally{await refresh()}
            })
          }}>
            {!key&&<input name="key" placeholder="Project API key" aria-label="Project API key" type="password" required/>}
            <input name="message" aria-label="Test prompt" placeholder={mode==="Simulation"?"Try /fail to test fallback":mode==="Qubrid trial"?"Uses a Qubrid trial call":"Enter a prompt (uses provider credits)"} required/>
            <button className="primary" disabled={busy}>Send request</button>
          </form>{reply&&<p>{reply}</p>}
        </div>
        <div className="panel"><h2>Request history</h2><p>Latest 100 requests · Local time · Costs in USD · No prompts stored</p>
        <div className="scroll"><table><thead><tr>{["Time","Outcome","Provider path","Latency","Tokens","Charge / hold"].map(t=><th key={t}>{t}</th>)}</tr></thead>
        <tbody>{rows.map(r=><tr key={r.id} title={r.id}><td>{new Date(r.started*1000).toLocaleTimeString()}</td><td><em className={r.outcome}>{r.outcome}</em></td><td>{r.route||"—"}</td><td>{r.ms===null?"—":r.ms+" ms"}</td><td>{r.tokens??"—"}</td><td>{money(r.charge)}</td></tr>)}</tbody></table></div>
        {!rows.length&&<p>Send a request above to see its route and latency.</p>}</div>
      </>}
    </>}
  </main>
}
createRoot(document.getElementById("root")!).render(<Console/>)
