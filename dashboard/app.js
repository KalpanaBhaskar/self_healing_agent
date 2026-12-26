const $=id=>document.getElementById(id)
let model, selected, report, trace, filter="lab", tab="Overview", newest, loading=false,follow=true
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))
const time=t=>t?new Date(t).toLocaleTimeString("en-GB",{hour12:false}):"—"
const date=t=>new Date(t).toLocaleDateString("en-GB",{day:"numeric",month:"short"})
const title=s=>String(s||"").replaceAll("_"," ").replace(/^./,x=>x.toUpperCase())
const tag=(t,c="")=>`<span class="tag ${c}">${esc(t)}</span>`
const env=r=>r.environment==="lab"?"Weather Lab":"Scheduled"
const state=r=>r.status==="success"?tag("Completed"):r.status==="failed"?tag("Failed","red"):tag("Running","gold")
const details=(label,data)=>`<details><summary>${esc(label)}</summary><pre>${esc(JSON.stringify(data,null,2))}</pre></details>`
const fact=(i,name,desc)=>`<div class="fact"><i>${i}</i><div><b>${esc(name)}</b><p>${esc(desc)}</p></div></div>`
function overview(r,p){
 const records=p.evidence.filter(e=>e.run_id===r.run_id)
 const by=name=>records.find(e=>e.source===name)?.payload
 const sql=by("sql_errors"), quality=by("quality_checks"), api=by("raw_api_response")
 const history=records.filter(e=>e.source==="schema_history").map(e=>e.payload).sort((a,b)=>a.version-b.version)
 const facts=[]
 if(api) facts.push(["Source responded",`HTTP ${api.http_status} · ${r.partition_key} · ${r.duration_ms} ms`])
 if(sql && history.length===2){
 const [before,after]=history
 for(const col of before.columns){
 const next=after.columns.find(x=>x.position===col.position)
 if(next && col.name!==next.name)facts.push(["Column changed",`Version ${before.version} → ${after.version}   ·   ${col.name} → ${next.name}`])
 }}
 if(sql)facts.push([`PostgreSQL ${sql.sqlstate}`,sql.message])
 if(quality?.errors?.length)facts.push(["Validation rejected the input",quality.errors.map(e=>e.field+" · "+e.rule).join(", ")])
 if(!api && by("prefect_logs"))facts.push(["Prefect task log",by("prefect_logs").log_text.split("\n").filter(l=>l.includes("Attempt ")).join(" · ")||"Inspect the recorded task logs in Evidence."])
 const loc=by("code_location")
 if(loc) {
   facts.push(["Deployed source",loc.path+":"+loc.line+" / "+loc.function+"()"+(loc.sql_source_line?" / SQL at line "+loc.sql_source_line:"")])
   facts.push(["Source comparison",loc.deployed_sha.slice(0,10)+" / "+loc.comparison+
     (loc.requested_path?" / "+loc.previous_path.join(".")+" → "+loc.requested_path.join("."):"")])
 }
 facts.push(["Impact",p.impact])
 return facts.map(([h,d],i)=>fact(i+1,h,d)).join("")+details("Confidence and limitations",{basis:"Evidence coverage, not a probability",severity:p.severity_justification,missing:p.missing_evidence,score:p.rca.confidence_breakdown})
}
function render(){
 graphSizer?.disconnect()
 $("detail").classList.toggle("graphMode",tab==="Trace graph" && !!report)
 const r=model.runs.find(x=>x.run_id===selected)
 if(!r){$("detail").innerHTML=`<h2>No ${filter==="lab"?"lab":"scheduled"} runs yet</h2><p>Waiting for the next flow. This page refreshes automatically.</p>`;return}
 const p=report
 const header=`<div class="flex"><span class="kicker">${env(r)} &nbsp; / &nbsp; ${esc(r.partition_key)}</span><div class="grow"></div>${state(r)}${p?tag(p.status==="confirmed"?"Cause confirmed":title(p.status),p.status==="confirmed"?"":"gold"):""}</div>`
 const meta=`<div class="muted">${date(r.started_at)} · ${time(r.started_at)} local &nbsp; / &nbsp; Run ${esc(selected.slice(0,8))} &nbsp; / &nbsp; ${esc(title(r.task))}${p?" / Report: "+esc(p.usage.model_provider)+" / "+esc(p.usage.model_name)+" / "+esc(p.usage.total_tokens)+" tokens":""}</div>`
 if(!p){$("detail").innerHTML=header+`<h2>${r.status==="failed"?"Investigating failure…":r.status==="running"?"In progress":"Run completed"}</h2>`+meta+`<div class="finding"><p>${r.status==="failed"?"Collecting evidence and comparing alternative explanations.":r.status==="running"?"Waiting for task results.":"The pipeline completed without a recorded failure."}</p></div>`+fact(1,"HTTP response",r.http_status||"Pending")+fact(2,"Request duration",r.duration_ms?`${r.duration_ms} ms`:"Pending")+fact(3,"Prefect state",r.prefect||"Outside recent run window")+details("Run record",r);return}
 const titles={schema_contract_change:"Database schema mismatch",data_quality_source_anomaly:"Missing field at validation",api_rate_limit_dependency:"Upstream request failure"}
 const stats=[["Evidence score",Math.round(100*p.confidence)+"%"],["Evidence",p.evidence.length],["Tool calls",p.usage.tool_calls],["Investigation",Number(p.usage.duration_seconds).toFixed(2)+" s"]]
 $("detail").innerHTML=header+`<h2>${esc(titles[p.failure_class]||title(p.failure_class))}</h2>`+meta+
 `<section class="finding"><div class="kicker">${p.status==="confirmed"?"Root cause":"Assessment"} · ${esc(p.severity)} severity</div><p>${esc(p.root_cause)}</p></section><div class="stats">${stats.map(([k,v])=>`<div><small>${k}</small><b>${esc(v)}</b></div>`).join("")}</div>
 <div class="tabs">${["Overview","Trace graph","Evidence","Hypotheses","Trace"].map(t=>`<button class="${tab===t?"on":""}" data-tab="${t}">${t}</button>`).join("")}</div><div id="panel"></div>
 <div class="links"><a href="http://127.0.0.1:4200" target="_blank" rel="noopener">Open Prefect ↗</a><button id="download">Download report ↓</button></div>`
 if(tab==="Trace graph") renderGraph(r,p,trace)
 else $("panel").innerHTML=tab==="Overview"?overview(r,p):tab==="Trace"?trace.map(t=>details(`${time(t.timestamp)}   ·   ${title(t.stage)} / ${title(t.event_type)}`,t.data)).join(""):tab==="Evidence"?p.evidence.map(e=>details(`${e.run_id===selected?"Incident":"Baseline"}   ·   ${title(e.source)}   ·   ${time(e.observed_at)}`,e)).join(""):p.hypotheses.map(h=>details(`${title(h.status)}   ·   ${h.claim}`,h)).join("")||"No hypotheses available."
 $("download").onclick=()=>{let a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(p,null,2)],{type:"application/json"}));a.download=selected+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),500)}
}
function list(){
 const runs=model.runs.filter(r=>r.environment===filter)
 $("count").textContent=runs.length+" runs"
 $("runs").innerHTML=runs.slice(0,50).map(r=>`<button class="row ${r.run_id===selected?"on":""}" data-run="${esc(r.run_id)}"><div><b>${esc(r.partition_key)} · ${esc(title(r.task))}</b><small>${date(r.started_at)} · ${time(r.started_at)}</small></div>${state(r)}</button>`).join("")
}
async function choose(id){
 selected=id;report=null;trace=[];list();render()
 if(id && model.reports.includes(id)){
 const res=await fetch("/api/run/"+encodeURIComponent(id));if(!res.ok)return
 const data=await res.json()
 if(id===selected){report=data.report;trace=data.trace;render()}
 }
}
async function refresh(){
 if(loading)return
 loading=true
 try{
 const resp=await fetch("/api/status");model=await resp.json()
 const stale=!model.checked||Date.now()-Date.parse(model.checked)>30000
 document.querySelector(".mode").textContent="Read-only / "+model.provider+" / "+model.model
 $("clock").textContent=`Updated ${time(model.checked)} local  ·  Five-minute schedule  ·  Bars show recent runs`
 const live=model.runs.filter(r=>r.environment==="live")
 const cities=[...new Set(live.map(r=>r.partition_key))].sort()
 let ok=0
 $("cities").innerHTML=cities.map(c=>{
 const events=live.filter(r=>r.partition_key===c).slice(0,14).reverse(),r=events.at(-1)
 const aged=Date.now()-Date.parse(r.started_at)>900000
 if(!aged&&r.status==="success")ok++
 return `<div class="city"><div class="flex"><b>${esc(c)}</b><span class="dot ${aged?"running":r.status}"></span></div><div class="bars">${'<i class="none"></i>'.repeat(14-events.length)}${events.map(e=>`<i title="${time(e.started_at)} ${e.status}" class="${e.status}"></i>`).join("")}</div><small>${aged?"Stale":title(r.status)} · ${time(r.started_at)}</small></div>`}).join("")
 $("health").textContent=model.errors.length?model.errors.join(" · "):stale?"Monitor delayed":`${ok} / ${cities.length} cities healthy`
 const runs=model.runs.filter(r=>r.environment===filter)
 const fail=runs.find(r=>r.status==="failed")
 const target=filter==="live" && !selected ? runs[0] : fail||runs[0]
 if(!runs.some(r=>r.run_id===selected)||(follow&&fail&&newest!==fail.run_id)){
 newest=fail?.run_id;if(tab!=="Trace graph")tab="Overview";await choose(target?.run_id)
 }else{list();if(!report)await choose(selected)}
 }catch(e){$("health").textContent="Reconnecting…"}finally{loading=false}
}
$("filters").onclick=e=>{if(!e.target.dataset.filter)return;filter=e.target.dataset.filter;document.querySelectorAll("[data-filter]").forEach(b=>b.classList.toggle("on",b.dataset.filter===filter));selected=null;follow=true;newest=null;refresh()}
$("runs").onclick=e=>{const b=e.target.closest("[data-run]");if(b){follow=true;if(tab!=="Trace graph")tab="Overview";choose(b.dataset.run)}}
$("detail").onclick=e=>{if(e.target.dataset.tab){tab=e.target.dataset.tab;render()}}
$("focus").onclick=()=>{$("focus").textContent=document.body.classList.toggle("present")?"Exit presentation":"Present"}
refresh();setInterval(refresh,3500)
