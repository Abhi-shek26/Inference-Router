import React, {useEffect, useState} from "react"
import {Trend} from "./Analytics"

type Step = {name:string, status:number}
type Run = {id:string, steps:Step[], ms:number, charge:number, tokens:number, reason:string, reply:string}
type Entry = Omit<Run,"reply"> & {started:number, sample:boolean}
const money=(n:number)=>"$"+(n/1e6).toFixed(6)
const ok=(r:Entry)=>r.steps.at(-1)?.status===200
const recovered=(r:Entry)=>ok(r)&&r.steps.length>1
const route=(r:Entry)=>r.steps.map(s=>s.name+" "+s.status).join(" → ")
const presets=[
  ["Provider failure","primary","/fail Explain gravity"],
  ["Normal request","primary","Explain gravity"],
  ["Lowest cost","cost","Summarize the meeting"],
  ["Complex question","complexity","Design a queue and analyze its time complexity"],
  ["Full outage","primary","/outage Explain gravity"],
]
const samples=[{name:"Study assistant",budget:10000},{name:"Support desk",budget:5000}]
function seed(project:number):Entry[]{
  const now=Date.now()/1000
  return Array.from({length:project?14:24},(_,i)=>{
    const fallback=i%6===0
    const failed=i===10
    const steps=fallback||failed
      ?[{name:"primary",status:503},{name:"secondary",status:failed?503:200}]
      :[{name:i%3===2?"secondary":"primary",status:200}]
    const input=14+(i*7+project*3)%37
    return {id:"sample-"+(project+1)+"-"+String(24-i).padStart(2,"0"),steps,sample:true,
      started:now-90-i*i*135,ms:16+(i*13)%21+(fallback?12:0),tokens:failed?0:2*input+20,
      charge:failed?0:4*input+60,reason:"Example request"}
  })
}
function counts(rows:Entry[]){
  const good=rows.filter(ok).length
  return {requests:rows.length,ok:good,failed:rows.length-good,pending:0,unmetered:0,
    tokens:rows.reduce((n,r)=>n+r.tokens,0),charge:rows.reduce((n,r)=>n+r.charge,0),
    avg_ms:rows.length?rows.reduce((n,r)=>n+r.ms,0)/rows.length:null,
    fallbacks:rows.filter(r=>r.steps.length>1).length}
}
function GuestAnalytics({rows}:{rows:Entry[]}){
  const [hours,setHours]=useState(24)
  const [end,setEnd]=useState(()=>Date.now()/1000+.01)
  const width=hours===1?300:3600
  const current=rows.filter(r=>r.started>end-hours*3600)
  const total=counts(current)
  const buckets=Array.from({length:hours===1?12:24},(_,i)=>{
    const start=end-hours*3600+i*width
    return {start,...counts(current.filter(r=>r.started>=start&&r.started<start+width))}
  })
  return <div className="analytics">
    <div className="line"><h2>Project analytics</h2>
      <select aria-label="Time range" value={hours} onChange={e=>{setHours(Number(e.target.value));setEnd(Date.now()/1000+.01)}}>
        <option value={1}>Last hour</option><option value={24}>Last 24 hours</option>
      </select>
    </div>
    <section>{[["Requests",total.requests],["Success rate",total.requests?(100*total.ok/total.requests).toFixed(1)+"%":"—"],["Reported tokens",total.tokens],["Simulated cost",money(total.charge)]].map(([label,value])=><article key={label}><span>{label}</span><b>{value}</b></article>)}</section>
    <Trend key={hours} data={{end,width,buckets,total,targets:{}}}/>
    <div className="panel"><h2>Performance by final provider</h2>
      <div className="scroll"><table><thead><tr>{["Provider","Requests","Succeeded","Mean latency","Tokens","Simulated cost"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{["primary","secondary"].map(name=>{
          const c=counts(current.filter(r=>r.steps.at(-1)?.name===name))
          return <tr key={name}><td>{name}</td><td>{c.requests}</td><td>{c.ok}</td><td>{c.avg_ms===null?"—":c.avg_ms.toFixed(2)+" ms"}</td><td>{c.tokens}</td><td>{money(c.charge)}</td></tr>
        })}</tbody>
      </table></div>
    </div>
  </div>
}
function Trace({entry}:{entry:Entry}){
  return <div className="guest-trace">
    <small>{entry.sample?"SAMPLE TRACE":"SIMULATION TRACE"}</small>
    <div className="trace-path"><span>Gateway</span>{entry.steps.map(s=><React.Fragment key={s.name}>
      <span aria-hidden="true">→</span><strong className={s.status===200?"pass":"fail"}>{s.name} · {s.status}</strong>
    </React.Fragment>)}</div>
    <p>{recovered(entry)?"The primary failed before sending text. The secondary returned the answer.":ok(entry)?entry.reason+". The first provider returned the answer.":entry.steps.length===1?"The provider rejected the request. No retry was attempted.":"Both providers failed. No tokens were charged."}</p>
    <code>{entry.ms} ms · {entry.tokens} tokens · {money(entry.charge)} · {entry.id}</code>
  </div>
}
export function Guest(){
  const [projects,setProjects]=useState(()=>samples.map((_,i)=>seed(i)))
  const [project,select]=useState(0)
  const [view,setView]=useState("Activity")
  const [policy,setPolicy]=useState("primary")
  const [prompt,setPrompt]=useState(presets[0][2])
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState("")
  const [result,setResult]=useState<Run|null>(null)
  const [search,setSearch]=useState("")
  const [filter,setFilter]=useState("all")
  useEffect(()=>{document.title="InferenceRouter · Guest dashboard"},[])
  const rows=projects[project], info=samples[project], latest=rows[0]
  const totals=counts(rows)
  const p95=rows.map(r=>r.ms).sort((a,b)=>a-b)[Math.ceil(rows.length*.95)-1]
  const matches=rows.filter(r=>(r.id+" "+route(r)).toLowerCase().includes(search.trim().toLowerCase())
    &&(filter==="all"||(filter==="fallback"?recovered(r):filter==="ok"?ok(r):!ok(r))))
  function resetFilters(){setFilter("all");setSearch("")}
  function changeProject(i:number){
    select(i);resetFilters();setResult(null);setError("");setPrompt(presets[0][2]);setPolicy("primary")
  }
  async function run(text=prompt,preferred=policy){
    if(busy||!text.trim())return
    setBusy(true);setError("");setResult(null)
    try{
      const res=await fetch("/guest/run",{method:"POST",credentials:"omit",redirect:"error",
        signal:AbortSignal.timeout(90000),headers:{"Content-Type":"application/json"},
        body:JSON.stringify({prompt:text.trim(),policy:preferred})})
      if(!res.ok)throw Error()
      const data:Run=await res.json()
      const {reply,...entry}=data
      setProjects(all=>all.map((list,i)=>i===project?[{...entry,sample:false,started:Date.now()/1000},...list].slice(0,100):list))
      setResult(data);resetFilters()
    }catch{setError("The simulator did not respond. The service may be waking up. Try again shortly.")}
    finally{setBusy(false)}
  }
  return <main className="guest">
    <header><strong><i>⇄</i> InferenceRouter</strong><small>GUEST MODE</small>
      <button disabled={busy} onClick={()=>{setProjects(samples.map((_,i)=>seed(i)));changeProject(0);setView("Activity")}}>Reset demo</button>
      <a href="/">Operator console ↗</a>
    </header>
    <div className="line guest-heading"><div><h1>Gateway overview</h1>
      <p>Sample projects and simulated providers. Your runs stay in this tab until you reload.</p></div>
      <label>Active project<select value={project} disabled={busy} onChange={e=>changeProject(Number(e.target.value))}>
        {samples.map((p,i)=><option value={i} key={p.name}>{p.name}</option>)}
      </select></label></div>
    <div className="views" role="group" aria-label="Project view">
      {["Activity","Playground","Analytics","Monitoring"].map(name=><button key={name} disabled={busy} aria-pressed={view===name} onClick={()=>setView(name)}>{name}</button>)}
    </div>
    {error&&<p role="alert">{error}</p>}
    {view==="Activity"&&<>
      <section>
        <article><span>Recent simulated spend</span><b>{money(totals.charge)}</b>
          <progress aria-label="Example budget used" value={Math.min(info.budget,totals.charge)} max={info.budget}/><span>of {money(info.budget)} example budget</span></article>
        <article><span>Recent requests</span><b>{rows.length}</b><span>{totals.ok} succeeded · {totals.failed} failed</span></article>
        <article><span>P95 latency</span><b>{p95} ms</b><span>Across recent requests</span></article>
        <article><span>Fallback recoveries</span><b>{rows.filter(recovered).length}</b><span>Successful second attempts</span></article>
      </section>
      <div className="guest-feature">
        <div><h2>See fallback in action</h2><p>Trigger a 503 on the primary provider and follow the request into history.</p>
          <button className="primary" disabled={busy} onClick={()=>run(presets[0][2],"primary")}>{busy?"Routing…":"Run fallback test →"}</button>
        </div>
        <div role="status"><Trace entry={latest}/></div>
      </div>
    </>}
    {view==="Playground"&&<div className="panel">
      <h2>Routing playground</h2><p>Choose an example or type a short prompt. The gateway runs its routing logic against mock providers that echo your prompt. Use sample text only.</p>
      <div className="line">{presets.map(([label,p,t])=><button key={label} disabled={busy} aria-pressed={policy===p&&prompt===t} onClick={()=>{setPolicy(p);setPrompt(t);setResult(null)}}>{label}</button>)}</div>
      <form onSubmit={e=>{e.preventDefault();void run()}}>
        <label>Prompt<textarea required maxLength={500} rows={2} disabled={busy} value={prompt} onChange={e=>{setPrompt(e.target.value);setResult(null)}}/></label>
        <div className="line"><label>Routing policy<select disabled={busy} value={policy} onChange={e=>{setPolicy(e.target.value);setResult(null)}}>
          <option value="primary">Primary first</option><option value="secondary">Secondary first</option><option value="cost">Lowest estimated cost</option><option value="complexity">Complexity-aware</option>
        </select></label><button className="primary" disabled={busy||!prompt.trim()}>{busy?"Routing…":"Run simulation"}</button></div>
      </form>
      <div role="status">{result&&<><div className="answer">{result.reply}</div><Trace entry={latest}/></>}</div>
    </div>}
    {view==="Analytics"&&<GuestAnalytics key={project} rows={rows}/>}
    {view==="Monitoring"&&<div className="panel"><h2>Simulated provider health</h2>
      <p>Based on mock attempts for {info.name}. These results do not reflect live infrastructure.</p>
      <section>{["primary","secondary"].map(name=>{
        const attempts=rows.flatMap(r=>r.steps.filter(s=>s.name===name))
        const status=attempts[0]?.status
        return <article key={name}><small>{name.toUpperCase()}</small><b>{status?"Last response · "+status:"No attempts"}</b>
          <p>{attempts.filter(s=>s.status===200).length} successful responses across {attempts.length} attempts</p></article>
      })}</section>
      <button onClick={()=>{setPolicy("primary");setPrompt(presets[4][2]);setResult(null);setView("Playground")}}>Test a provider outage →</button>
    </div>}
    {(view==="Activity"||view==="Playground")&&<div className="panel">
      <div className="line"><h2>Request history</h2><span>Latest 100 · Local time · Simulated USD</span></div>
      <div className="line filters"><input type="search" value={search} placeholder="Route or request ID" aria-label="Search request history" onChange={e=>setSearch(e.target.value)}/>
        <select value={filter} aria-label="Filter requests" onChange={e=>setFilter(e.target.value)}><option value="all">All requests</option><option value="ok">Successful</option><option value="fallback">Recovered</option><option value="failed">Failed</option></select>
        <button disabled={!search&&filter==="all"} onClick={resetFilters}>Clear filters</button></div>
      <div className="scroll"><table><thead><tr>{["Time","Outcome","Provider path","Latency","Tokens","Cost","Request ID"].map(t=><th key={t}>{t}</th>)}</tr></thead>
        <tbody>{matches.map(r=><tr key={r.id}><td>{new Date(r.started*1000).toLocaleTimeString()}</td>
          <td><em className={ok(r)?"ok":""}>{recovered(r)?"Recovered":ok(r)?"OK":"Failed"}</em></td>
          <td>{route(r)}</td><td>{r.ms} ms</td><td>{r.tokens}</td><td>{money(r.charge)}</td>
          <td>{r.sample?r.id:<details className="request-id"><summary>{r.id.slice(0,8)}</summary><code>{r.id}</code></details>}</td></tr>)}</tbody>
      </table></div>{!matches.length&&<p>No matching requests.</p>}
    </div>}
  </main>
}
