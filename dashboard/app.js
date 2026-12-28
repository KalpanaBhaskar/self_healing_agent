const $=id=>document.getElementById(id)
let model, selected, report, trace, filter="lab", tab="Overview", newest, loading=false,follow=true
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))
const time=t=>t?new Date(t).toLocaleTimeString("en-GB",{hour12:false}):"—"
const date=t=>new Date(t).toLocaleDateString("en-GB",{day:"numeric",month:"short"})
const title=s=>String(s||"").replaceAll("_"," ").replace(/^./,x=>x.toUpperCase())
const tag=(t,c="")=>`<span class="tag ${c}">${esc(t)}</span>`
const env=r=>r.environment==="lab"?"Weather Lab":"Scheduled"
const alertName=r=>({duplicate_delivery:"Duplicate delivery",slow_run:"Slow load",silent_failure:"Multiple alerts"})[r.review_signal]
const state=r=>r.group&&r.review_id!==r.run_id?tag("Linked","gold"):r.group?tag(r.group.members.length+" alerts","red"):alertName(r)?tag(alertName(r),"gold"):r.value_alerts?tag("Value anomaly","gold"):r.volume_alert?tag("Volume "+r.volume.status,"gold"):r.stale?tag("Stale data","gold"):r.status==="success"?tag("Completed"):r.status==="failed"?tag("Failed","red"):tag("Running","gold")
const details=(label,data)=>`<details><summary>${esc(label)}</summary><pre>${esc(JSON.stringify(data,null,2))}</pre></details>`
const fact=(i,name,desc)=>`<div class="fact"><i>${i}</i><div><b>${esc(name)}</b><p>${esc(desc)}</p></div></div>`
function valueText(f){
 const value=f.label+" was "+f.value+" "+f.unit+". "
 return value+(f.rule==="range"?"The configured range is "+f.lower+" to "+f.upper+" "+f.unit+".":
   "The median of "+f.samples+" earlier readings was "+f.median+" "+f.unit+". The change exceeded "+f.limit+" "+f.unit+".")
}
function volumeText(v){
 const counts=Object.entries(v.counts).map(([city,n])=>city+" "+n).join(", ")
 return "Accepted "+v.actual+" observations. Expected "+v.expected+". "+counts+"."+
   (v.missing.length?" Missing from the batch: "+v.missing.join(", ")+".":"")
}
function freshnessText(r){
 return "The pipeline completed, but the observation was "+(r.source_age_seconds/60).toFixed(2)+" minutes old when received. The limit is "+r.freshness_limit_seconds/60+" minutes."
}
function overview(r,p){
 const records=p.evidence.filter(e=>e.run_id===r.run_id)
 const by=name=>records.find(e=>e.source===name)?.payload
 const sql=by("sql_errors"), quality=by("quality_checks"), api=by("raw_api_response")
 const history=records.filter(e=>e.source==="schema_history").map(e=>e.payload).sort((a,b)=>a.version-b.version)
 const facts=[]
 function explain(label,body,sources=[],note="",ids=null){
   const linked=ids?p.evidence.filter(e=>ids.includes(e.evidence_id)):records.filter(e=>sources.includes(e.source))
   const inspect=linked.length?'<details class="support"><summary>View supporting evidence ('+linked.length+')</summary><pre>'+esc(JSON.stringify(linked,null,2))+'</pre></details>':''
   facts.push('<div class="fact"><i>'+ (facts.length+1)+'</i><div><b>'+esc(label)+'</b><p>'+esc(body)+'</p>'+
     (note?'<small>'+esc(note)+'</small>':'')+inspect+'</div></div>')
 }
 if(r.duplicates)explain("Duplicate delivery",r.issues.duplicate_delivery,["raw_api_response"],
   "Repeated delivery does not prove duplicate storage. Run IDs: "+r.duplicates.flatMap(d=>d.run_ids).map(id=>id.slice(0,8)).join(", "))
 if(r.timing)explain("Slow load",r.issues.slow_run,["raw_api_response"],"HTTP request: "+r.duration_ms+" ms · Measured from load start to finish")
 for(const f of r.value_alerts||[])explain("Unusual reading",valueText(f),["raw_api_response"],"The pipeline completed. Verify the reading before using it.")
 if(r.volume)explain("Batch volume",volumeText(r.volume),["raw_api_response"],"Each accepted observation counts, even when the stored values are unchanged.")
 if(r.stale)explain("Completed with stale data",freshnessText(r),["raw_api_response"],
   "Observed "+new Date(r.observed_at).toISOString()+" · Received "+new Date(r.received_at).toISOString())
 const status=api?.http_status??r.http_status
 const city=r.partition_key||'this partition'
 if(status!=null){
   const ok=status>=200 && status<300
   const outcome=ok?'The API request for '+city+' succeeded. '+(api?.body!=null?'The original response is available for comparison.':'The original response is unavailable for comparison.'):
     'The API returned HTTP '+status+' for '+city+'. The response alone does not explain why the request failed.'
   explain(ok?'The source responded successfully':'The request returned an error',outcome,['raw_api_response'],
     'HTTP '+status+(r.duration_ms!=null?' · '+r.duration_ms+' ms':''))
 }else if(by("prefect_logs")){
   const attempts=(by("prefect_logs").log_text||'').split('\n').filter(l=>l.includes('Attempt '))
   explain('The response could not be verified','There is no recorded HTTP status for this run. '+
     (attempts.length?'The last recorded attempt was “'+attempts.at(-1)+'”.':'The task log is available for further investigation.'),['prefect_logs'])
 }
 const changes=[]
 const cited=new Set((p.rca?.causal_chain||[]).flatMap(step=>step.evidence_ids||[]))
 const schemaCited=records.some(e=>e.source==="schema_history" && cited.has(e.evidence_id))
 if(history.length>=2 && (sql||schemaCited)){
   const [before,after]=history.slice(-2)
   if(before.relation===after.relation){
     for(const col of before.columns||[]){
       const next=after.columns?.find(x=>x.position===col.position)
       if(next && col.name!==next.name)changes.push([col.name,next.name])
     }
     if(changes.length)explain('The database schema changed',
       'In '+(after.relation||'the recorded table')+', '+changes.map(([a,b])=>'“'+a+'” became “'+b+'”').join(' and ')+'.',
       ['schema_history'],'Schema version '+before.version+' → '+after.version)
   }
 }
 if(sql){
   const match=changes.find(([old])=>sql.message?.includes('"'+old+'"') && sql.version===history.at(-1).version)
   const message=match?'The SQL still referenced “'+match[0]+'”. PostgreSQL could not find that name in the new schema, so the statement failed.':
     'The statement failed. PostgreSQL reported “'+(sql.message||'No error message recorded')+'”.'
   explain('PostgreSQL rejected the statement',message,match?['sql_errors','schema_history']:['sql_errors'],sql.sqlstate?'SQLSTATE '+sql.sqlstate:'')
 }
 const has=(obj,path)=>path.split('.').every(key=>{
   if(!obj||typeof obj!=='object'||!Object.hasOwn(obj,key))return false
   obj=obj[key]
   return true
 })
 if(quality?.errors?.length){
   const why=quality.errors.map(e=>{
     const field=e.field||'the input'
     if(e.rule==='missing'){
       if(api?.validation_copy && has(api.body,field) && !has(api.validation_copy,field))
         return 'The original response contained “'+field+'”, but the copy sent for validation did not. The field disappeared between those steps.'
       return 'The validator could not find the required field “'+field+'”.'
     }
     return 'The value for “'+field+'” failed the '+title(e.rule||'validation').toLowerCase()+' check.'
   })
   explain(quality.outcome==='rejected'?'Validation stopped the load':'Validation found a problem',why.join(' '),['quality_checks','raw_api_response'])
 }
 const loc=by("code_location"), dep=by("deployment_metadata")
 if(loc){
   explain('Where the failure surfaced','The traceback points to '+loc.function+'() at line '+loc.line+' in '+loc.path+'.'+
     (loc.sql_source_line?' The SQL statement inside that function references '+(loc.column?'“'+loc.column+'” ':'')+'on line '+loc.sql_source_line+'.':''),
     ['code_location','prefect_logs','git_source'])
 }
 const current=loc?.deployed_sha||dep?.deployed_sha, base=loc?.base_sha||dep?.base_sha
 const changed=by('git_changes')?.files
 const attribution=p.git_attribution
 if(attribution){
   const note=[attribution.responsible_sha?"Introduced by "+attribution.responsible_sha.slice(0,10):"",
     current?"Deployed "+current.slice(0,10):"",base?"Previous healthy "+base.slice(0,10):""].filter(Boolean).join(" · ")
   const gitText=plainGit(attribution,traceStory(r,p))
   explain(gitText[0],gitText[1],
     [],note,attribution.evidence_ids)
 }else if(current){
   let comparison='There is no verified earlier revision to compare with this run.'
   if(base){
     if(current===base)comparison='This run used the same Git revision as the previous healthy load. Check the input and runtime conditions for other differences.'
     else if(loc?.comparison==='unchanged file')comparison='The deployed revision changed, but the file where the error surfaced was identical to the previous healthy version. The traceback alone does not establish a code defect.'
     else if(loc?.requested_path && loc?.previous_path)comparison='The lookup changed from “'+loc.previous_path.join('.')+'” to “'+loc.requested_path.join('.')+'”. Compare those names with the original response.'
     else if(loc?.comparison==='changed file')comparison='The file where the error surfaced changed since the previous healthy load. More evidence is needed to link an edit to the failure.'
     else if(changed?.length===0)comparison='The Git revisions differ, but none of the pipeline files inspected changed.'
     else comparison='The deployed revision differs from the previous healthy load. This alone does not establish that a code change caused the failure.'
   }
   explain('What changed in the code?',comparison,['deployment_metadata','git_baseline','git_changes','code_location'],
     'Deployed '+current.slice(0,10)+(base?' · Previous healthy '+base.slice(0,10):''))
 }
 if(p.impact)explain('What was affected?',p.impact)
 const gaps=p.missing_evidence||[]
 const limits='<details><summary>Confidence and limitations</summary><p>The evidence score describes how much support the investigation found. It is not the probability that the conclusion is correct.</p>'+
   (p.severity_justification?'<p>'+esc(p.severity_justification)+'</p>':'')+
   (gaps.length?'<p>Missing evidence</p><ul>'+gaps.map(g=>'<li>'+esc(typeof g==='string'?g:JSON.stringify(g))+'</li>').join('')+'</ul>':'')+
   details('Score calculation',p.rca?.confidence_breakdown||{})+'</details>'
 return facts.join('')+limits
}
function groupPanel(r){
 const g=r.group
 if(!g)return ""
 const lead=g.incident_id
 return '<section class="groupPanel"><b>'+g.members.length+' alerts · 1 investigation · '+g.partitions+' affected cities</b>'+
   '<p>'+esc(g.reason)+' Grouped within '+(g.window_seconds/60)+' minutes. Shared cause requires review.</p>'+
   '<small>'+esc(title(g.severity))+' severity · '+esc(g.severity_reason)+'</small><div>'+
   g.members.map(m=>'<button data-member="'+esc(m.run_id)+'" aria-pressed="'+(m.run_id===r.run_id)+'">'+
     esc(m.partition)+' · '+esc(m.run_id.slice(0,8))+(m.run_id===lead?' · Report':'')+'</button>').join("")+'</div></section>'
}
function render(){
 graphSizer?.disconnect()
 $("detail").classList.toggle("graphMode",tab==="Trace graph" && !!report)
 const r=model.runs.find(x=>x.run_id===selected)
 if(!r){$("detail").innerHTML=`<h2>No ${filter==="lab"?"lab":"scheduled"} runs yet</h2><p>Waiting for the next flow. This page refreshes automatically.</p>`;return}
 const p=report
 const header=groupPanel(r)+`<div class="flex"><span class="kicker">${env(r)} &nbsp; / &nbsp; ${esc(r.partition_key)}</span><div class="grow"></div>${state(r)}${p?tag(p.status==="confirmed"?"Cause confirmed":title(p.status),p.status==="confirmed"?"":"gold"):""}</div>`
 const meta=`<div class="muted runMeta">${date(r.started_at)} · ${time(r.started_at)} local &nbsp; / &nbsp; Run ${esc(selected.slice(0,8))} &nbsp; / &nbsp; ${esc(title(r.task))}${p?" · "+esc(p.usage.total_tokens)+" tokens":""}</div>`
 if(r.group && r.review_id!==r.run_id){
   $("detail").innerHTML=header+"<h2>Linked alert</h2>"+meta+fact(1,"This run",esc(r.partition_key)+" · "+esc(r.status)+" · "+esc(r.task))+
     fact(2,"Shared investigation","Select the city marked Report above to inspect the evidence and trace for the first run.")+
     details("Individual run record",r)
   return
 }
 if(!p && alertName(r)){
   $("detail").innerHTML=header+"<h2>"+alertName(r)+"</h2>"+meta+Object.entries(r.issues).map(([k,v],i)=>fact(i+1,title(k),esc(v))).join("")+"<p>Waiting for the investigation report.</p>"
   return
 }
 if(!p && r.value_alerts){
   $("detail").innerHTML=header+"<h2>Value anomaly</h2>"+meta+r.value_alerts.map((f,i)=>fact(i+1,"Unusual reading",valueText(f))).join("")+"<p>Waiting for the investigation report.</p>"
   return
 }
 if(!p && r.volume && !r.stale){
   $("detail").innerHTML=header+"<h2>Batch volume</h2>"+meta+fact(1,"Volume check",volumeText(r.volume))+
    fact(2,"Review",r.volume_alert?"Waiting for the investigation report.":"Expected volume received.")+details("Batch records",r.volume)
   return
 }
 if(!p && r.stale){$("detail").innerHTML=header+"<h2>Stale data</h2>"+meta+fact(1,"Freshness check",freshnessText(r))+fact(2,"Review","Waiting for the investigation report.")+details("Run record",r);return}
 if(!p){$("detail").innerHTML=header+`<h2>${r.status==="failed"?"Investigating failure…":r.status==="running"?"In progress":"Run completed"}</h2>`+meta+`<div class="finding"><p>${r.status==="failed"?"Collecting evidence and comparing alternative explanations.":r.status==="running"?"Waiting for task results.":"The pipeline completed without a recorded failure."}</p></div>`+fact(1,"HTTP response",r.http_status||"Pending")+fact(2,"Request duration",r.duration_ms?`${r.duration_ms} ms`:"Pending")+fact(3,"Prefect state",r.prefect||"Outside recent run window")+(r.elapsed_seconds!=null?fact(4,"Load duration",r.elapsed_seconds+" s"):"")+details("Run record",r);return}
 const titles={schema_contract_change:"Database schema mismatch",data_quality_source_anomaly:"Unexpected source data",framework_app_code_defect:"Application code error",sql_transformation_error:"SQL transformation error",data_pipeline_failure:"Pipeline failure",api_rate_limit_dependency:"Upstream request failure"}
 const stats=[["Confidence",Math.round(100*p.confidence)+"%"],["Evidence records",p.evidence.length],["Tool calls",p.usage.tool_calls],["Investigation",Number(p.usage.duration_seconds).toFixed(2)+" s"]]
 $("detail").innerHTML=header+`<h2>${esc(alertName(r)||(r.value_alerts?"Value anomaly":r.volume_alert?"Volume "+r.volume.status:r.stale?"Stale data":titles[p.failure_class]||title(p.failure_class)))}</h2>`+meta+
 `<section class="finding"><div class="kicker">${p.status==="confirmed"?"Root cause":"Assessment"} · ${esc(p.severity)} severity</div><p>${esc(traceStory(r,p).cause)}</p></section><div class="stats">${stats.map(([k,v])=>`<div><small>${k}</small><b>${esc(v)}</b></div>`).join("")}</div>
 <div class="reviewBar"><div><b>Level 2 review</b><small>Check affected components, proposed changes and risks.</small></div><a target="_blank" rel="noopener" href="/review/${encodeURIComponent(selected)}">Open review ↗</a></div>
 <div class="tabs">${["Overview","Trace graph","Evidence","Hypotheses","Trace"].map(t=>`<button class="${tab===t?"on":""}" data-tab="${t}">${t==="Trace"?"Activity log":t==="Hypotheses"?"Possible causes":t}</button>`).join("")}</div><div id="panel"></div>
 <div class="links"><a href="http://127.0.0.1:4200" target="_blank" rel="noopener">Open Prefect ↗</a><a download href="/api/context/${encodeURIComponent(selected)}">Download context ↓</a><button id="download">Download report ↓</button></div>`
 if(tab==="Trace graph") renderGraph(r,p,trace)
 else $("panel").innerHTML=tab==="Overview"?overview(r,p):tab==="Trace"?trace.map(t=>details(`${time(t.timestamp)}   ·   ${title(t.stage)} / ${title(t.event_type)}`,t.data)).join(""):tab==="Evidence"?p.evidence.map(e=>details(`${e.run_id===selected?"Incident":"Baseline"}   ·   ${title(e.source)}   ·   ${time(e.observed_at)}`,e)).join(""):p.hypotheses.map(h=>details(`${title(h.status)}   ·   ${h.claim}`,h)).join("")||"No hypotheses available."
 $("download").onclick=()=>{let a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(r.group?{...p,incident_group:r.group}:p,null,2)],{type:"application/json"}));a.download=selected+".json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),500)}
}
function showLabCase(){
 const code=$("labCase").value
 $("labCommand").textContent=".\\Run-FailureLab.ps1 -Case "+code
 $("labDescription").textContent=model.lab_cases[code]
 $("copyLab").textContent="Copy command"
}
$("labCase").onchange=showLabCase
$("copyLab").onclick=async()=>{
 try{await navigator.clipboard.writeText($("labCommand").textContent);$("copyLab").textContent="Copied"}
 catch{$("copyLab").textContent="Select command to copy"}
}
function historyList(){
 const items=(model.incidents||[]).filter(i=>i.environment===filter)
 const open=items.filter(i=>i.status==="open"||i.status==="partial").length
 $("historyTitle").textContent= (filter==="lab"?"Weather Lab":"Scheduled")+" · Incident history · "+open+" awaiting recovery · "+items.length+" total"
 if(!$("history").open)return
 const expanded=new Set([...$("historyRows").querySelectorAll("details[data-id][open]")].map(d=>d.dataset.id))
 const refs=new Set([...$("historyRows").querySelectorAll("details[data-id] details[open]")].map(d=>d.parentElement.dataset.id))
 const when=s=>new Date(s*1000).toLocaleString()
 const duration=i=>{
   if(i.status==="false alarm")return "—"
   const seconds=Math.max(0,Math.floor((i.end||Date.now()/1000)-i.opened))
   return (seconds>=3600?Math.floor(seconds/3600)+"h ":"")+Math.floor(seconds%3600/60)+"m "+seconds%60+"s"
 }
 $("historyRows").innerHTML=items.map(i=>{
   const done=i.cities.filter(c=>i.recovered[c])
   const link=model.runs.some(r=>r.run_id===i.id)?'<button data-open-run="'+esc(i.id)+'">Inspect run</button>':""
   const prev=i.previous_id?' · Recurrence '+i.occurrence+' · Previous '+esc(i.previous_id.slice(0,8)):''
   return '<details data-id="'+esc(i.id)+'" '+(expanded.has(i.id)?'open':'')+'><summary>'+
    tag(title(i.status),i.status==="open"?"red":i.status==="partial"?"gold":"")+
    ' '+esc(i.id.slice(0,8))+' · '+esc(title(i.kind))+' · '+esc(i.cities.join(", "))+' · '+duration(i)+prev+'</summary>'+
    '<p>First alert '+when(i.opened)+(i.end?' · Recovered '+when(i.end):'')+' · '+esc(title(i.severity))+' severity · Review '+esc(title(i.review))+'</p>'+
    (i.status==="false alarm"?"<p>Recovery not required.</p>":'<p>'+done.length+' of '+i.cities.length+' cities recovered. '+i.cities.map(c=>esc(c)+' — '+(i.recovered[c]?when(i.recovered[c].at)+' ('+esc(i.recovered[c].run_id.slice(0,8))+')':'awaiting a clean run')).join(' · ')+'</p>')+
    '<p>'+esc(i.impact||"Impact pending review")+'</p>'+link+details("Recorded run and evidence references",i)+'</details>'
 }).join("")||"<p>No incidents recorded.</p>"
 for(const d of $("historyRows").querySelectorAll("details[data-id] details"))d.open=refs.has(d.parentElement.dataset.id)
}
$("history").ontoggle=()=>{if(model)historyList()}
$("historyRows").onclick=e=>{if(e.target.dataset.openRun){
 follow=false;tab="Overview";choose(e.target.dataset.openRun);$("detail").scrollIntoView({block:"start"})
}}
function list(){
 historyList()
 $("labGuide").hidden=filter!=="lab"
 if(!$("labCase").options.length && model.lab_cases){
   for(const code of Object.keys(model.lab_cases))$("labCase").add(new Option(title(code),code))
   showLabCase()
 }
 const runs=model.runs.filter(r=>r.environment===filter)
 $("count").textContent=runs.length>50?"Latest 50 of "+runs.length:runs.length+" runs"
 $("runs").innerHTML=runs.slice(0,50).map(r=>`<button class="row ${r.run_id===selected?"on":""}" data-run="${esc(r.run_id)}"><div><b>${esc(r.partition_key)} · ${esc(title(r.task))}</b><small>${date(r.started_at)} · ${time(r.started_at)} · ${esc(r.run_id.slice(0,8))}</small></div>${state(r)}</button>`).join("")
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
 $("clock").textContent=`Updated ${time(model.checked)} local  ·  Scheduled every 5 min`
 const live=model.runs.filter(r=>r.environment==="live")
 const cities=[...new Set(live.map(r=>r.partition_key))].sort()
 let ok=0
 $("cities").innerHTML=cities.map(c=>{
 const events=live.filter(r=>r.partition_key===c).slice(0,14).reverse(),r=events.at(-1)
 const aged=Date.now()-Date.parse(r.started_at)>900000
 const issue=aged?"Schedule late":r.status==="failed"?"Failed":alertName(r)?alertName(r):r.value_alerts?"Value anomaly":r.stale?"Stale data":r.review_signal?"Needs review":r.status==="running"?"Running":r.status==="success"?"Healthy":title(r.status)
 if(issue==="Healthy")ok++
 return `<div class="city"><div class="flex"><b>${esc(c)}</b><span class="dot ${r.status==="failed"?"failed":issue==="Healthy"?"success":"running"}"></span></div><div class="bars">${'<i class="none"></i>'.repeat(14-events.length)}${events.map(e=>`<i title="${time(e.started_at)} ${e.status}" class="${e.status==="failed"?"failed":e.review_signal||e.stale||e.value_alerts?"running":e.status}"></i>`).join("")}</div><small>${esc(issue)} · ${time(r.started_at)}</small></div>`}).join("")
 $("health").classList.toggle("warn",!!model.errors.length||stale||ok!==cities.length||!cities.length)
 $("health").textContent=model.errors.length?model.errors.join(" · "):stale?"Monitor delayed":!cities.length?"Waiting for scheduled runs":`${ok} / ${cities.length} cities healthy`
 const runs=model.runs.filter(r=>r.environment===filter)
 const fail=runs.find(r=>r.review_signal||r.status==="failed")
 const target=filter==="live" && !selected ? runs[0] : fail||runs[0]
 if(!runs.some(r=>r.run_id===selected)||(follow&&fail&&newest!==fail.run_id)){
 newest=fail?.run_id;if(tab!=="Trace graph")tab="Overview";await choose(target?.run_id)
 }else{list();if(!report){
   const member=runs.find(x=>x.run_id===selected)
   if(!member?.group || member.review_id===selected || member.group.members.length!==document.querySelectorAll("[data-member]").length)await choose(selected)
 }
 else if((runs.find(x=>x.run_id===selected)?.group?.members.length||0)!==(report.incident_group?.members.length||0))await choose(selected)}
 }catch(e){$("health").classList.add("warn");$("health").textContent="Reconnecting…"}finally{loading=false}
}
$("filters").onclick=e=>{if(!e.target.dataset.filter)return;filter=e.target.dataset.filter;document.querySelectorAll("[data-filter]").forEach(b=>b.classList.toggle("on",b.dataset.filter===filter));selected=null;follow=true;newest=null;refresh()}
$("runs").onclick=e=>{const b=e.target.closest("[data-run]");if(b){follow=true;if(tab!=="Trace graph")tab="Overview";choose(b.dataset.run)}}
$("detail").onclick=e=>{if(e.target.dataset.member){follow=false;tab="Overview";choose(e.target.dataset.member);return}if(e.target.dataset.tab){tab=e.target.dataset.tab;render()}}
$("focus").onclick=()=>{$("focus").textContent=document.body.classList.toggle("present")?"Exit presentation":"Present"}
async function updateCoverage(){
 const badge=$("coverageCount")
 try{
  const res=await fetch("/api/coverage")
  if(!res.ok)throw Error()
  const {checked,total}=await res.json()
  badge.textContent=checked+" / "+total
  badge.title=checked+" of "+total+" failure classes have verified Groq reviews"
 }catch{badge.textContent="→"}
}
updateCoverage();setInterval(updateCoverage,30000)
refresh();setInterval(refresh,3500)
