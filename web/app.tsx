import {Guest} from "./Guest"
import {Integration} from "./Integration"
import {chooseProject,isCheck} from "./project.mjs"
import {Analytics} from "./Analytics"
import {readReply} from "./stream.mjs"
import React, {useEffect,useState} from "react"
import {createRoot} from "react-dom/client"

type Project={id:string,name:string,prefix:string|null,used:number,budget:number,rpm:number,preferred:string}
type ProviderRank={name:string,blocked:boolean,samples:number,failures:number,latency_ms:number|null,score_ms:number|null}
const basePolicies=<><option value="primary">Primary first</option><option value="secondary">Secondary first</option><option value="adaptive">Adaptive</option></>
type Decision={policy:string,first:string,served:string,reason:string,path:string,max_tokens:number,costs:Record<string,number>}
type Entry={id:string,started:number,ms:number|null,charge:number,tokens:number|null,outcome:string,route:string}
const money=(n:number)=>"$"+(n/1e6).toFixed(6)

function Console(){
  const [monitor,setMonitor]=useState<{
    checks:Record<string,boolean>,requests:number,outcomes:Record<string,number>,
    fallbacks:number,mean_ms:number|null,circuits:Record<string,string>,checked:string
  }|null>(null)
  const [checking,setChecking]=useState(true)
  const [remember,setRemember]=useState(false)
  const [days,setDays]=useState(7)
  const [expires,setExpires]=useState(0)
  const [projects,setProjects]=useState<Project[]|null>(null)
  const [pid,setPid]=useState("")
  const [view,setView]=useState("Activity")
  const [updated,setUpdated]=useState("")
  const [stale,setStale]=useState(false)
  const [watch,setWatch]=useState(true)
  const [revision,bump]=useState(0)
  const [search,setSearch]=useState("")
  const [outcome,filterOutcome]=useState("")
  const [rows,setRows]=useState<Entry[]>([])
  const [key,setKey]=useState("")
  const [revealed,reveal]=useState(false)
  const [error,setError]=useState("")
  const [busy,setBusy]=useState(false)
  const [adding,setAdding]=useState(false)
  const [reply,setReply]=useState("")
  const [mode,setMode]=useState("")
  const [trial,setTrial]=useState<{limit:number,used:number,paused:boolean,project_id?:string|null,solveai_only?:boolean}|null>(null)
  const [simRanks,setRanks]=useState<ProviderRank[]>([])
  const [trialRanks,setTrialRanks]=useState<ProviderRank[]>([])
  const [model,setModel]=useState("gpt-oss")
  const [live,setLive]=useState(false)
  const ranks=live?trialRanks:simRanks
  const maxCalls=live&&model==="adaptive"&&trial&&trial.limit-trial.used>1?2:1
  const [sending,setSending]=useState(false)
  const blocked=!!trial&&(trial.paused||trial.used>=trial.limit)
  const project=projects?.find(p=>p.id===pid)
  const [decision,setDecision]=useState<Decision|null>(null)
  const connected=!!pid&&trial?.project_id===pid
  const policies=<>{basePolicies}{mode==="Simulation"&&<>
    <option value="cost">Cost-aware</option>
    <option value="complexity">Complexity-aware</option>
  </>}</>
  const explore=mode==="Simulation"&&!live&&(project?.preferred==="cost"||project?.preferred==="complexity")
  const base="/admin/projects"
  const consoleHeaders={"X-IR-Console":"1","Content-Type":"application/json"}
  async function api(path:string,data?:unknown,signal?:AbortSignal){
    const res=await fetch(path,{method:data?"POST":"GET",cache:"no-store",signal,headers:consoleHeaders,body:data?JSON.stringify(data):undefined})
    if(res.headers.has("X-Session-Expired"))location.reload()
    const value=await res.json()
    if(!res.ok) throw Error(typeof value.detail==="string"?value.detail:"Check your request settings.")
    return value
  }
  async function signIn(key:string){
    const res=await fetch("/admin/session",{method:"POST",headers:{...consoleHeaders,Authorization:"Bearer "+key},body:JSON.stringify({days:remember?days:0})})
    const value=await res.json()
    if(!res.ok)throw Error(value.detail||"Could not sign in.")
    setExpires(value.expires)
    await refresh()
  }
  async function signOut(){
    setMonitor(null)
    const res=await fetch("/admin/session",{method:"DELETE",headers:consoleHeaders})
    if(!res.ok)throw Error("Sign out failed. Check the gateway and retry.")
    if("BroadcastChannel" in window){
      const channel=new BroadcastChannel("ir-operator")
      channel.postMessage("logout")
      channel.close()
    }
    location.reload()
  }
  useEffect(()=>{
    async function restore(){
      try{
        const session=await api("/admin/session")
        if(session.expires){
          setExpires(session.expires)
          await refresh()
        }
      }catch(e){setError(String(e))}
      finally{setChecking(false)}
    }
    void restore()
    const channel="BroadcastChannel" in window?new BroadcastChannel("ir-operator"):null
    if(channel)channel.onmessage=event=>{if(event.data==="logout")location.reload()}
    return ()=>channel?.close()
  },[])
  useEffect(()=>{
    if(!expires)return
    // Long sessions can exceed the browser's maximum timeout.
    const check=()=>{if(Date.now()>=expires*1000)location.reload()}
    const timer=window.setInterval(check,10000)
    window.addEventListener("focus",check)
    return ()=>{window.clearInterval(timer);window.removeEventListener("focus",check)}
  },[expires])
  async function run(action:()=>Promise<void>){
    if(busy)return
    setBusy(true);setError("")
    try{await action()}catch(e){setError(String(e))}finally{setBusy(false)}
  }
  async function refresh(id=pid){
    const [info,ranking]=await Promise.all([api("/admin/status"),api("/admin/routing")])
    setTrialRanks(info.trial?await api("/admin/routing?trial=true"):[])
    setRanks(ranking)
    setMode(info.mode)
    setTrial(info.trial||null)
    if(!info.trial)setLive(false)
    const all:Project[]=await api(base)
    let saved=""
    try{saved=localStorage.getItem("ir-selected-project")||""}catch{}
    const next=chooseProject(all,id,info.trial?.project_id,saved)
    const history=next?await api(base+"/"+next+"/requests"):[]
    if(next!==pid){setSearch("");filterOutcome("");setReply("");setDecision(null);setKey("");setLive(false);setModel("gpt-oss");reveal(false)}
    try{localStorage.setItem("ir-selected-project",next)}catch{}
    setStale(false);setUpdated(new Date().toLocaleTimeString())
    bump(n=>n+1);setRows(history);setProjects(all);setPid(next)
  }
  // Never overwrite playground inputs, credentials or a later project selection.
  useEffect(()=>{
    if(!pid||busy||!watch)return
    const controller=new AbortController()
    const signal=controller.signal
    let pending=false
    const sync=async()=>{
      if(document.hidden||pending||signal.aborted)return
      pending=true
      try{
        const [history,all,info]=await Promise.all([
          api(base+"/"+pid+"/requests",undefined,signal),
          api(base,undefined,signal),api("/admin/status",undefined,signal)
        ])
        if(signal.aborted)return
        if(!all.some((p:Project)=>p.id===pid))throw Error("Project unavailable")
        setRows(history);setProjects(all);setTrial(info.trial||null);setMode(info.mode)
        if(!info.trial)setLive(false)
        setUpdated(new Date().toLocaleTimeString());setStale(false)
      }catch{if(!signal.aborted)setStale(true)}
      finally{pending=false}
    }
    const timer=window.setInterval(sync,5000)
    document.addEventListener("visibilitychange",sync)
    window.addEventListener("focus",sync)
    return ()=>{
      controller.abort();window.clearInterval(timer)
      document.removeEventListener("visibilitychange",sync)
      window.removeEventListener("focus",sync)
    }
  },[pid,busy,watch])
  async function rotate(revoke:boolean){
    if(!confirm("The existing key will stop working immediately. Continue?"))return
    const result=await api(base+"/"+pid+"/key?revoke="+revoke,{})
    reveal(false);setKey(result.key||"");await refresh()
  }
  const matches=rows.filter(r=>(!outcome||outcome===r.outcome)&&
    (r.id+" "+(r.route||"")).toLowerCase().includes(search.trim().toLowerCase()))
  const times=rows.flatMap(r=>r.ms===null?[]:[r.ms]).sort((a,b)=>a-b)
  const stats=[
    ["Monthly use",project?money(project.used):"—"],
    ["Recent requests",rows.length],
    ["P95 latency",times.length?Math.round(times[Math.ceil(.95*times.length)-1])+" ms":"—"],
    ["Fallback attempts",rows.filter(r=>r.route?.includes(">")).length]
  ]
  return <main>
    <header><strong><i>⇄</i> InferenceRouter</strong><small>OPERATOR CONSOLE</small>{projects&&<button disabled={busy} title={"Session expires "+new Date(expires*1000).toLocaleString()} onClick={()=>run(signOut)}>Sign out</button>}</header>
    {error&&<p role="alert">{error}</p>}
    {checking?<p role="status">Checking session…</p>:!projects?<form className="login" onSubmit={e=>{
      e.preventDefault()
      const field=e.currentTarget.elements.namedItem("operator") as HTMLInputElement
      const operator=field.value.trim()
      field.value=""
      run(()=>signIn(operator))
    }}>
      <small>PUBLIC PREVIEW</small><h1>Explore the gateway</h1>
      <p>Run simulated requests, trace provider failures and explore analytics. No key required.</p>
      <a className="guest-entry" href="/guest">Explore as guest →</a>
      <div className="operator-divider">Operator sign-in</div>
      <label>Operator key<input required type="password" name="operator" autoComplete="off" disabled={busy}/></label>
      <div className="remember">
        <label><input type="checkbox" checked={remember} onChange={e=>setRemember(e.target.checked)} disabled={busy}/>Remember me</label>
        {remember&&<select aria-label="Remember me duration" value={days} disabled={busy} onChange={e=>setDays(Number(e.target.value))}>
          <option value={1}>1 day</option><option value={7}>7 days</option><option value={30}>30 days</option>
        </select>}
      </div>
      <p className="session-note">{remember?"Use only on a trusted device.":"This browser session lasts up to 8 hours."}</p>
      <button className="primary" disabled={busy}>{busy?"Signing in...":"Open console"}</button>
      <a href="/demo">Try the public routing demo</a>
    </form>:<>
      <div className="line"><h1>Overview</h1><button disabled={busy} onClick={()=>run(()=>refresh())}>Refresh</button>
        <a href="/guest" target="_blank" rel="noreferrer">Guest dashboard</a>
        <a href="/demo" target="_blank" rel="noreferrer">Public demo ↗</a>
        <button disabled={busy} onClick={()=>run(async()=>{
          setMonitor(null)
          const data=await api("/admin/monitor")
          setMonitor({...data,checked:new Date().toLocaleTimeString()})
        })}>Check service health</button>
      <button className="primary" onClick={()=>setAdding(!adding)}>{adding?"Cancel":"+ New project"}</button></div>
      {monitor&&<section className="panel" aria-live="polite">
        <div className="line"><h2>Service health · {monitor.checked}</h2>
          <button onClick={()=>setMonitor(null)}>Close</button></div>
        <div className="line">{Object.entries(monitor.checks).map(([name,ok])=>
          <strong key={name} style={{color:ok?"#06705a":"#b32b32"}}>{name} · {ok?"Ready":"Unavailable"}</strong>)}</div>
        <p>Provider circuits · {Object.entries(monitor.circuits).map(([k,v])=>k+" "+v).join(" · ")}</p>
        <p>All projects on this worker since startup · {monitor.requests} requests · {monitor.fallbacks} fallbacks · mean latency {monitor.mean_ms===null?"—":monitor.mean_ms+" ms"}</p>
        <p>{Object.entries(monitor.outcomes).map(([k,v])=>k+" "+v).join(" · ")}</p>
      </section>}
      {(adding||!projects.length)&&<form className="panel line" onSubmit={e=>{
        e.preventDefault()
        const fields=new FormData(e.currentTarget)
        run(async()=>{
          const created=await api(base,{name:fields.get("name"),budget:Math.round(Number(fields.get("budget"))*1e6),rpm:Number(fields.get("rpm")),preferred:fields.get("preferred")})
          await refresh(created.id);setView("Playground");reveal(false);setKey(created.key);setAdding(false)
        })
      }}>
        <label>Project<input name="name" placeholder="SolveAI" maxLength={64} required/></label>
        <label>Monthly USD<input name="budget" type="number" defaultValue={10} min=".01" step=".01" required/></label>
        <label>Requests / min<input name="rpm" type="number" defaultValue={60} min="1" required/></label>
        <label>Routing<select name="preferred">{policies}</select></label>
        <button className="primary" disabled={busy}>Create project</button>
      </form>}
      {project&&<>
        <div className="line projectbar">
          <label>Active project<select aria-label="Active project" disabled={busy} value={pid} onChange={e=>run(()=>refresh(e.target.value))}>
            {projects.filter(p=>!isCheck(p)).map(p=><option key={p.id} value={p.id}>{p.name} · {p.id.slice(0,6)}{trial?.project_id===p.id?" / Live API":""}</option>)}
            {projects.some(isCheck)&&<optgroup label="Stack checks">{projects.filter(isCheck).map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</optgroup>}
          </select></label>
          <span>{project.rpm} RPM · {money(project.budget)} monthly limit</span>
          {connected&&trial&&<span className="enabled">Qubrid API enabled · {trial.paused?"Paused":Math.max(0,trial.limit-trial.used)+" shared attempts left"}</span>}
          {!connected&&trial?.project_id&&projects.some(p=>p.id===trial.project_id)&&<button disabled={busy} onClick={()=>run(()=>refresh(trial.project_id!))}>View live project</button>}
        </div>
        <div className="views" role="group" aria-label="Project view">
          {["Activity","Playground","Analytics","Connect"].map(name=><button key={name} disabled={busy} aria-pressed={view===name} onClick={()=>setView(name)}>{name}</button>)}
        </div>
        {view==="Analytics"&&<Analytics key={pid} pid={pid} revision={revision}/>}
        {view==="Connect"&&<Integration key={pid} enabled={connected&&!trial?.solveai_only} mode={mode} active={!!project.prefix}/>}
        {view==="Activity"&&<section>{stats.map(([label,value])=><article key={label}><span>{label}</span><b>{value}</b></article>)}</section>}
        <div hidden={view!=="Playground"}>
        <div className="line">
        <label>{mode==="Simulation"?"Simulation routing":"Routing"}<select disabled={busy||live||ranks.length<2} value={project.preferred} onChange={e=>{
          const preferred=e.target.value
          run(async()=>{await api(base+"/"+pid+"/routing",{preferred});setDecision(null);setReply("");await refresh()})
        }}>{policies}</select></label>
        <span>Playground · {live?"Qubrid trial":mode}</span></div>
        {(live?model==="adaptive":project.preferred==="adaptive")&&<div className="panel">
          <h2>Adaptive routing</h2>
          {ranks.length<2?<p>Single-provider route. Adaptive selection is inactive.</p>:<>
            <p>Next streaming choice: <strong>{ranks.find(r=>!r.blocked)?.name??"No provider available"}</strong></p>
            <div className="scroll"><table><thead><tr><th>Provider</th><th>First packet</th><th>Failures / samples</th><th>Score</th></tr></thead>
            <tbody>{ranks.map(r=><tr key={r.name}><td>{r.name}</td><td>{r.latency_ms===null?"-":r.latency_ms+" ms"}</td><td>{r.failures} / {r.samples}</td><td>{r.blocked?"Circuit open":r.score_ms===null?"Awaiting sample":r.score_ms+" ms"}</td></tr>)}</tbody></table></div>
            <p>Lower scores win. Each failure counts as 30 seconds. Uses up to 20 recent streams per provider across projects on this worker, within the last minute. Unsampled providers get a turn first.</p>
          </>}
        </div>}
        <div className="panel">
          <div className="line"><h2>Project access</h2><code>{project.prefix?project.prefix+"…":"Revoked"}</code><button disabled={busy} onClick={()=>run(()=>rotate(false))}>Rotate key</button><button disabled={busy||!project.prefix} onClick={()=>run(()=>rotate(true))}>Revoke</button></div>
          {key&&<p>Save this key before leaving. <code>{revealed?key:"••••••••"}</code> <button onClick={()=>reveal(!revealed)}>{revealed?"Hide":"Reveal"}</button> <button onClick={()=>run(()=>navigator.clipboard.writeText(key))}>Copy key</button></p>}
          <div className="line route">
            <h2>Prompt playground</h2>
            {trial&&!trial.solveai_only&&<label>Route<select disabled={busy} value={live?model:"sim"} onChange={e=>{
              const choice=e.target.value
              setLive(choice!=="sim");setModel(choice==="sim"?"gpt-oss":choice);setReply("");setDecision(null);setError("")
            }}>
              <option value="sim">Simulation</option>
              <option value="gpt-oss">Qubrid / GPT-OSS 120B</option>
              <option value="nemotron">Qubrid / Nemotron 3.5 Lightning</option>
              <option value="adaptive">Qubrid / Adaptive</option>
            </select></label>}
          </div>
          {trial?.solveai_only&&<p>Private SolveAI test only. Playground requests remain simulated. The ledger rounds token rates up to whole microdollars.</p>}
          {trial&&!trial.solveai_only&&<p className={live?"warning":""}>{trial.paused?"Provider quota paused.":Math.max(0,trial.limit-trial.used)+" of "+trial.limit+" local attempts left across both models and all projects."} {live?(model==="adaptive"?"The gateway chooses a model and can try the other once before output starts. Each attempt counts.":"Only the selected model will be called. Failed attempts count."):"Simulation uses no provider credits."}</p>}
          {explore&&<p>{project?.preferred==="cost"?"Compare simulated costs at the selected output limit. Short inputs usually favor secondary.":"Code blocks, reasoning keywords, long prompts and multiple questions favor primary. Other prompts favor secondary."} Both routes use example prices.</p>}
          <form key={pid} onSubmit={e=>{
            e.preventDefault()
            const fields=new FormData(e.currentTarget)
            const projectKey=String(fields.get("key")||key)
            if(live&&!confirm("Send to Qubrid ("+model+")? This can use up to "+maxCalls+" live attempt(s)."))return
            run(async()=>{
              setReply("");setDecision(null);setSending(true)
              try{
                const headers:Record<string,string>=live?{...consoleHeaders}:{"Content-Type":"application/json",Authorization:"Bearer "+projectKey}
                if(live)headers["X-Project-Key"]=projectKey
                const res=await fetch(live?base+"/"+pid+"/trial?model="+model:"/v1/chat/completions",{
                  method:"POST",headers,body:JSON.stringify({model:"default-chat",stream:true,max_tokens:explore?Number(fields.get("cap")):live&&model!=="gpt-oss"?1024:512,messages:[{role:"user",content:fields.get("message")}]})
                })
                if(res.headers.has("X-Session-Expired"))location.reload()
                const raw=res.headers.get("X-Routing-Decision")
                if(raw)setDecision(JSON.parse(raw))
                await readReply(res,(text:string)=>setReply(previous=>previous+text))
              }finally{setSending(false);await refresh()}
            })
          }}>
            {!key&&<input name="key" placeholder="Project API key" aria-label="Project API key" type="password" autoComplete="off" required/>}
            <textarea name="message" aria-label="Test prompt" placeholder={live?"Enter a prompt for Qubrid":mode==="Simulation"?"Try /fail to test fallback":"Enter a prompt (uses provider credits)"} rows={3} required/>
            {explore&&<label className="cap">Output limit (tokens)<input type="number" name="cap" min="1" max="4096" defaultValue="512" required/></label>}
            <button className="primary" disabled={busy||(live&&blocked)}>{sending?"Streaming…":live?"Send to Qubrid":mode==="Simulation"?"Run simulation":"Send request"}</button>
          </form>
          {explore&&decision&&<aside className="decision">
            <small>LAST SIMULATION</small>
            <h3>{decision.first===decision.served?decision.served:decision.first+" to "+decision.served}</h3>
            <div>{decision.reason}. {decision.first!==decision.served&&<>Fallback path: <code>{decision.path}</code></>}</div>
            <div className="estimates">{Object.entries(decision.costs).map(([name,amount])=>
              <span key={name}>{name} <strong>{money(amount)}</strong></span>)}</div>
            <div>Estimated at {decision.max_tokens} output tokens. History shows actual simulated usage.</div>
          </aside>}
          {(reply||sending)&&<div className="answer" role="status">{reply||"Waiting for first token…"}</div>}
        </div>
        </div>
        <div className="panel"><div className="line"><h2>Request history</h2>
          <span className={stale?"stale":"sync"}>{stale?"Refresh failed. Showing previous results.":"Updated "+updated}</span>
          <label className="watch"><input type="checkbox" checked={watch} onChange={e=>setWatch(e.target.checked)}/>Auto-refresh every 5s</label>
        </div><div className="line filters">
          <input type="search" placeholder="Route or request ID" aria-label="Search request history" value={search} onChange={e=>setSearch(e.target.value)}/>
          <select aria-label="Filter by outcome" value={outcome} onChange={e=>filterOutcome(e.target.value)}>
            <option value="">All outcomes</option>
            {Array.from(new Set([...rows.map(r=>r.outcome),outcome].filter(Boolean))).sort().map(o=><option key={o}>{o}</option>)}
          </select>
        <button disabled={!search&&!outcome} onClick={()=>{setSearch("");filterOutcome("")}}>Clear filters</button></div><p>Latest 100 requests · Local time · Costs in USD · No prompts stored</p>
        <div className="scroll"><table><thead><tr>{["Time","Outcome","Provider path","Latency","Tokens","Charge / hold","Request ID"].map(t=><th key={t}>{t}</th>)}</tr></thead>
        <tbody>{matches.map(r=><tr key={r.id} title={r.id}><td>{new Date(r.started*1000).toLocaleString()}</td><td><em className={r.outcome}>{r.outcome}</em></td><td>{r.route||"—"}</td><td>{r.ms===null?"—":r.ms+" ms"}</td><td>{r.tokens??"—"}</td><td>{money(r.charge)}</td><td><details className="request-id"><summary>{r.id.slice(0,8)}</summary><code>{r.id}</code></details></td></tr>)}</tbody></table></div>
        {rows.length>0&&!matches.length&&<p>No matching requests.</p>}{!rows.length&&<p>No requests recorded for this project. Use Connect to send a request from your backend or try Playground.</p>}</div>
      </>}
    </>}
  </main>
}
createRoot(document.getElementById("root")!).render(location.pathname==="/guest"?<Guest/>:<Console/>)
