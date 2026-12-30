import React,{useEffect,useState} from "react"

type Counts={requests:number,ok:number,failed:number,pending:number,tokens:number,unmetered:number,charge:number,avg_ms:number|null,fallbacks:number}
type Bucket=Counts&{start:number}
type Report={end:number,width:number,buckets:Bucket[],targets:Record<string,Counts>,total:Counts}
const metrics={requests:"Requests",tokens:"Reported tokens",avg_ms:"Mean latency",charge:"Recorded cost",failed:"Failures"}
type Metric=keyof typeof metrics
const cash=(n:number)=>"$"+(n/1e6).toFixed(6)
const format=(n:number|null,m:Metric)=>n===null?"—":m==="charge"?cash(n):m==="avg_ms"?Math.round(n).toLocaleString()+" ms":n.toLocaleString()
function success(c:Counts){
  const finished=c.ok+c.failed
  return finished?(100*c.ok/finished).toFixed(1)+"%":"—"
}
const stamp=(time:number)=>new Date(time*1000).toLocaleString(undefined,{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"})

export function Trend({data}:{data:Report}){
  const [metric,setMetric]=useState<Metric>("requests")
  const [index,select]=useState<number|null>(null)
  const buckets=data.buckets
  const peak=Math.max(0,...buckets.map(b=>b[metric]??0))
  const current=buckets[index??-1]||buckets[buckets.length-1]
  return <div className="panel">
    <div className="line"><h2>Activity</h2>
      <select aria-label="Chart metric" value={metric} onChange={e=>setMetric(e.target.value as Metric)}>
        {(Object.keys(metrics) as Metric[]).map(k=><option key={k} value={k}>{metrics[k]}</option>)}
      </select>
    </div>
    {!data.total.requests?<p>No requests in this window. Try a longer time range.</p>:<>
      <div className="trend-details"><span>{stamp(current.start)} to {stamp(current.start+data.width)}</span><b>{format(current[metric],metric)}</b></div>
      <div className="trend" aria-label={metrics[metric]}>
        {buckets.map((b,i)=><button type="button" key={i} aria-label={stamp(b.start)+" "+metrics[metric]+" "+format(b[metric],metric)}
          aria-pressed={b===current} onFocus={()=>select(i)} onClick={()=>select(i)} onMouseEnter={()=>select(i)}>
          <span style={{height:peak?100*(b[metric]??0)/peak+"%":"0%"}}/>
        </button>)}
      </div>
      <div className="trend-details"><span>{stamp(buckets[0].start)}</span><span>Peak {format(peak,metric)}</span><span>{stamp(data.end)}</span></div>
    </>}
  </div>
}

export function Analytics({pid,revision}:{pid:string,revision:number}){
  const [range,setRange]=useState("24h")
  const [data,setData]=useState<Report|null>(null)
  const [error,setError]=useState(false)
  useEffect(()=>{
    const controller=new AbortController()
    let timer:number
    const load=async()=>{
      try{
        const response=await fetch("/admin/projects/"+pid+"/analytics?window="+range,{
          headers:{"X-IR-Console":"1"},cache:"no-store",signal:controller.signal
        })
        if(response.status===401){location.reload();return}
        if(!response.ok)throw Error()
        const report=await response.json()
        if(!controller.signal.aborted){setData(report);setError(false)}
      }catch{if(!controller.signal.aborted)setError(true)}
      if(!controller.signal.aborted)timer=window.setTimeout(load,30000)
    }
    void load()
    return ()=>{controller.abort();window.clearTimeout(timer)}
  },[pid,range,revision])
  const total=data?.total
  return <div className="analytics">
    <div className="line"><h2>Project analytics</h2>
      <span>{data?"Updated "+new Date(data.end*1000).toLocaleTimeString():""} · Every 30 seconds</span>
      <select value={range} aria-label="Time range" onChange={e=>{setData(null);setRange(e.target.value)}}>
        <option value="1h">Last hour</option><option value="24h">Last 24 hours</option>
        <option value="7d">Last 7 days</option><option value="30d">Last 30 days</option>
      </select>
    </div>
    {error&&<p role="alert">Could not refresh analytics. Retrying in 30 seconds.</p>}
    {!error&&!data&&<p role="status">Loading activity…</p>}
    {data&&total&&<>
      <section>{[["Requests",total.requests.toLocaleString()],["Success rate",success(total)],["Reported tokens",total.tokens.toLocaleString()],["Recorded cost",cash(total.charge)]].map(([title,value])=><article key={title}><span>{title}</span><b>{value}</b></article>)}</section>
      <Trend data={data}/>
      <div className="panel"><h2>Performance by final route</h2>
        <p>{total.ok} successful · {total.failed} failed · {total.pending} pending · {total.fallbacks} with fallback</p>
        <div className="scroll"><table><thead><tr>{["Final route","Requests","Success","Mean latency","Tokens","Cost","Fallbacks"].map(t=><th key={t}>{t}</th>)}</tr></thead>
          <tbody>{Object.entries(data.targets).sort((a,b)=>b[1].requests-a[1].requests).map(([name,c])=>
            <tr key={name}><td>{name}</td><td>{c.requests}</td><td>{success(c)}</td><td>{format(c.avg_ms,"avg_ms")}</td><td>{c.tokens.toLocaleString()}</td><td>{cash(c.charge)}</td><td>{c.fallbacks}</td></tr>)}</tbody>
        </table></div>
        <p>Each finished request counts once. Latency includes fallback time. Costs include simulated charges and exclude pending holds. {total.unmetered>0&&total.unmetered+" finished requests lack token counts."}</p>
      </div>
    </>}
  </div>
}
