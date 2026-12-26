// Render recorded relationships only. The raw chronological trace remains available.
function graphLabel(value) {
  return title(value).replace(/\b(sql|api|http|rca)\b/gi,word=>word.toUpperCase())
}

function graphSummary(source, records) {
  const rows = records.map(e => e.payload || {})
  const data = rows[0]
  if (source === 'schema_history') {
    const versions = [...rows].sort((a,b)=>a.version-b.version)
    const first = versions[0], last = versions.at(-1)
    const changes = (first.columns || []).flatMap(col => {
      const next = last.columns?.find(x=>x.position===col.position)
      return next && next.name !== col.name ? [col.name+' → '+next.name] : []
    })
    return changes.join(', ') || 'Version '+versions.map(x=>x.version).join(' → ')
  }
  if (data.sqlstate) return data.sqlstate+' · '+data.message
  if (data.errors?.length && Array.isArray(data.errors))
    return data.errors.map(x=>[x.field,x.rule].filter(Boolean).join(' · ')).join(', ')
  if (data.checks?.issues) return Object.values(data.checks.issues).join(" ")
  if (data.value_alerts?.length) return data.value_alerts.map(valueText).join(' ')
  if (data.http_status) {
    const original = data.body?.current, copy = data.validation_copy?.current
    const dropped = original && copy ? Object.keys(original).filter(key=>!Object.hasOwn(copy,key)) : []
    return 'HTTP '+data.http_status+(dropped.length?' / Only in original: '+dropped.join(', '):'')
  }
  if (source === "code_location") return data.path+":"+(data.sql_source_line || data.line)+" · "+data.function+"() · "+data.comparison
  if (data.deployed_sha) return [data.base_sha,data.deployed_sha].filter(Boolean).map(x=>x.slice(0,9)).join(' → ')
  return [data.task,data.status || data.outcome || data.summary].filter(Boolean).join(' · ') ||
    records.length+' record'+(records.length===1?'':'s')
}

function renderGraph(run, report, events, technical=false) {
  graphSizer?.disconnect()
  const story=traceStory(run,report)
  const panel = $('panel')
  const chain = report.rca?.causal_chain || []
  const evidence = report.evidence || []
  const lookup = new Map(evidence.map(e=>[e.evidence_id,e]))
  const ids = new Set(chain.flatMap(step=>step.evidence_ids || []))
  const missing = [...ids].filter(id=>!lookup.has(id))
  const groups = new Map()
  const tools = events.filter(t=>t.data?.tool_name)
  const sourceCalls = entries => tools.filter(t=>entries.some(e=>t.data.evidence_ids?.includes(e.evidence_id)))
  for (const id of ids) {
    const e = lookup.get(id)
    if (!e) continue
    const name = (e.run_id===run.run_id?'':'Baseline · ')+graphLabel(e.source)
    if (!groups.has(name)) groups.set(name,[])
    groups.get(name).push(e)
  }
  const verified = report.status==='confirmed' && report.rca?.verification?.passed &&
    groups.size>0 && !missing.length
  const inspectors = []
  function node(kind,label,body,extra,records) {
    const idx = inspectors.push({label,records})-1
    return '<button class="gn '+kind+'" data-inspect="'+idx+'" aria-expanded="false"><b>'+
      esc(label)+'</b><span>'+esc(body)+'</span>'+(extra?'<small>'+esc(extra)+'</small>':'')+'</button>'
  }
  const signal = node('signal', technical?title(report.signal?.signal || run.status):run.status==="failed"?"Run failed":run.status==="success"?"Run completed":"Alert received",
    technical?report.symptom || report.signal?.task || run.task:story.signal, run.partition_key+' · '+time(run.started_at), [report.signal || run])
  const middle = [...groups].map(([name,items])=>{
    const calls = sourceCalls(items)
    const plain=plainProof(items[0].source,items[0].payload||{},story)
    const label=technical?name:(items[0].run_id===run.run_id?"":"Earlier run · ")+plain.label
    return node('proof',label,(!technical&&plain.body)||graphSummary(items[0].source,items),
      !technical?'View evidence':calls.length ? calls.map(t=>'#'+t.seq).join(', ')+' · '+graphLabel(calls[0].data.tool_name) : '',
      [...items,...calls])
  }).join('')
  const conclusion = node(verified?'confirmed':'uncertain',verified?'Root cause confirmed':
    report.is_false_alarm?'False alarm':'Assessment',(technical?report.root_cause:story.cause) || 'No conclusion recorded',
    missing.length?missing.length+' evidence links unavailable':verified?'Supported by the linked evidence':title(report.status),
    [report.root_cause,...chain,report.rca?.verification].filter(Boolean))
  const git = report.git_attribution
  const words=git&&!technical?plainGit(git,story):null
  const attribution = git ? node(git.status==='confirmed'?'confirmed':'other',
    words?words[0]:'Git attribution · '+title(git.status),words?words[1]:git.reason,
    words?words[2]:git.responsible_sha?'Introduced by '+git.responsible_sha.slice(0,10):'No commit assigned',
    [git,...git.evidence_ids.map(id=>lookup.get(id)).filter(Boolean)]) : ''
  const others = tools.filter(t=>!t.data.evidence_ids?.some(id=>ids.has(id)))
  const rejected = (report.hypotheses || []).filter(h=>h.status==='rejected')
  const rounds = events.filter(e=>e.event_type==='investigation_loop').length
  const extra = others.length ? node('other','Additional checks',
    [...new Set(others.map(t=>graphLabel(t.data.tool_name.replace(/^(get_|list_)/,''))))].join(' · '),
    others.length+' calls outside the cited chain',others) : ''
  const alternatives = rejected.map(h=>{
    const records=(h.contradicting_evidence||[]).map(id=>lookup.get(id)).filter(Boolean)
    const success=records.some(e=>e.run_id===run.run_id&&e.source==="raw_api_response"&&e.payload.http_status===200)
    if(!technical&&success&&h.id==="upstream")
      return node("other","Why the request was ruled out","The service returned data successfully (HTTP 200).","View the original explanation",[h,...records])
    return node("other","Ruled out",h.claim||h.statement,h.reasoning,[h,...records])
  }).join("")
  const stages = []
  for (const e of events) {
    if (!stages.length || stages.at(-1).name!==e.stage) stages.push({name:e.stage,items:[]})
    stages.at(-1).items.push(e)
  }
  const stagesText={select_playbook:"Choose relevant checks",plan_investigation:"Plan the investigation",
    generate_hypotheses:"List possible causes",triage:"Check the alert",classify:"Identify the failure type",collect_evidence:"Collect evidence",
    test_hypotheses:"Test possible causes",reconstruct_timeline:"Put events in order",diagnose:"Explain the cause",
    verify:"Check the conclusion",finalize:"Prepare the report",investigate:"Investigate",plan:"Plan checks"}
  const journey = stages.map(s=>node('step',(!technical&&stagesText[s.name])||graphLabel(s.name),s.items.length>1?
    '#'+s.items[0].seq+'–'+s.items.at(-1).seq:'#'+s.items[0].seq,'',s.items)).join('')
  panel.innerHTML = '<div class="graph"><div class="graphHead"><b>Investigation path</b><button id="traceMode">'+(technical?'Show plain English':'Show technical details')+'</button><small>'+
    events.length+' events · '+tools.length+' tool calls · '+rounds+' follow-up'+(rounds===1?'':'s')+
    '</small></div><div class="map"><svg aria-hidden="true"></svg>'+
    '<div class="lane"><strong>01 &nbsp; What happened?</strong>'+signal+'</div>'+
    '<div class="lane"><strong>02 &nbsp; What did we check?</strong>'+(middle || '<p class="emptyGraph">No linked evidence available</p>')+'</div>'+
    '<div class="lane"><strong>03 &nbsp; What did we learn?</strong>'+conclusion+'</div></div>'+
    '<div class="extras">'+attribution+alternatives+extra+'</div>'+
    (journey?'<div class="graphHead"><b>How the investigation unfolded</b><small>Select any step to see its recorded events</small></div><div class="journey">'+journey+'</div>':'')+
    '<section class="inspector" hidden></section></div>'

  $("traceMode").onclick=()=>renderGraph(run,report,events,!technical)
  const map = panel.querySelector('.map')
  const svg = map.querySelector('svg')
  function draw() {
    const bounds = map.getBoundingClientRect()
    const vertical = getComputedStyle(map).flexDirection==='column'
    const rect = el=>el.getBoundingClientRect()
    function connect(a,b) {
      const x = (vertical?a.left+a.width/2:a.right)-bounds.left
      const y = (vertical?a.bottom:a.top+a.height/2)-bounds.top
      const X = (vertical?b.left+b.width/2:b.left)-bounds.left
      const Y = (vertical?b.top:b.top+b.height/2)-bounds.top
      const mid = vertical ? (y+Y)/2 : (x+X)/2
      const curve = vertical ? [x,mid,X,mid,X,Y] : [mid,y,mid,Y,X,Y]
      return '<path d="M '+x+' '+y+' C '+curve.join(' ')+'"/><circle cx="'+x+'" cy="'+y+'" r="3"/>'+
        '<path class="arrow" transform="translate('+X+' '+Y+') rotate('+(vertical?90:0)+')" d="M-7 -4 L0 0 L-7 4Z"/>'
    }
    const lanes = [...map.querySelectorAll('.lane')]
    const start = rect(lanes[0].querySelector('button')), end = rect(lanes[2].querySelector('button'))
    const proofs = [...map.querySelectorAll('.proof')]
    svg.innerHTML = !proofs.length ? '' : vertical ?
      connect(start,rect(lanes[1]))+connect(rect(lanes[1]),rect(lanes[2])) :
      proofs.map(el=>connect(start,rect(el))+connect(rect(el),end)).join('')
  }
  graphSizer = new ResizeObserver(draw)
  graphSizer.observe(map)
  draw()
  const inspector = panel.querySelector('.inspector')
  panel.querySelector('.graph').onclick = event=>{
    const btn = event.target.closest('[data-inspect]')
    if (!btn) return
    const wasOpen = btn.getAttribute('aria-expanded')==='true'
    panel.querySelectorAll('[aria-expanded=true]').forEach(e=>e.setAttribute('aria-expanded','false'))
    inspector.hidden = wasOpen
    if (wasOpen) return
    btn.setAttribute('aria-expanded','true')
    const item = inspectors[Number(btn.dataset.inspect)]
    inspector.innerHTML = '<b>'+esc(item.label)+'</b><pre>'+esc(JSON.stringify(item.records,null,2))+'</pre>'
    inspector.scrollIntoView({block:'nearest'})
  }
}
let graphSizer
