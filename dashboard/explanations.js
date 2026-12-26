// Only summarize cited facts. The saved diagnosis and evidence stay unchanged.
function fieldName(path){
  return "“"+path.at(-1)+"”"
}
function hasPath(obj,path){
  for(const key of path){
    if(!obj || !Object.hasOwn(obj,key))return false
    obj=obj[key]
  }
  return true
}
function traceStory(run,p){
  const ev=p.evidence||[], ids=new Set((p.rca?.causal_chain||[]).flatMap(s=>s.evidence_ids||[]))
  const cited=ev.filter(e=>ids.has(e.evidence_id))
  const one=(source,rid=run.run_id)=>cited.find(e=>e.run_id===rid&&e.source===source)?.payload
  const raw=one("raw_api_response"), loc=one("code_location")
  const old=loc?.previous_path, next=loc?.requested_path
  const past=one("raw_api_response",one("deployment_metadata")?.baseline_run_id || "")
  const proven=p.status==="confirmed" && p.rca?.verification?.passed && ids.size>0 &&
    [...ids].every(id=>ev.some(e=>e.evidence_id===id))
  let cause=p.root_cause, signal=p.symptom||title(run.task), fields=null
  if(p.is_false_alarm)return {cause,signal:"The alert was checked and ruled out."}
  if(proven && p.failure_class==="framework_app_code_defect" && old?.length && next?.length &&
     [raw,past].every(r=>r?.http_status===200&&hasPath(r.body,old)&&!hasPath(r.body,next))){
    fields={old:fieldName(old),next:fieldName(next)}
    signal="The data arrived, but the pipeline stopped while reading it."
    cause="The updated code looked for "+fields.next+". The API still sent "+fields.old+", so the pipeline could not read the value."
  }else if(proven && p.failure_class==="schema_contract_change"){
    const versions=cited.filter(e=>e.run_id===run.run_id&&e.source==="schema_history").map(e=>e.payload).sort((a,b)=>a.version-b.version)
    const sql=one("sql_errors")
    for(const a of versions[0]?.columns||[]){
      const b=versions.at(-1).columns.find(x=>x.position===a.position)
      if(b && a.name!==b.name && sql?.message?.includes('"'+a.name+'"')){
        signal="The data arrived, but the database rejected the new record."
        cause="The database column changed from “"+a.name+"” to “"+b.name+"”. The pipeline still used the old name, so the database could not save the record."
        break
      }
    }
  }else if(proven && raw?.validation_copy){
    const gap=one("quality_checks")?.errors?.find(e=>e.field&&e.rule==="missing"&&hasPath(raw.body,e.field.split("."))&&!hasPath(raw.validation_copy,e.field.split(".")))
    if(gap){
      signal="A required value was missing when the data was checked."
      cause="The API sent "+fieldName(gap.field.split("."))+", but it was missing from the copy the pipeline checked. The pipeline stopped before saving the record."
    }
  }else if(!proven && run.http_status>=400 && run.status==="failed"){
    signal="The pipeline could not fetch data."
    cause="The service returned HTTP "+run.http_status+(run.http_status===503?" (service unavailable)":"")+". The evidence does not establish why."
  }else if(run.status==="success"&&run.issues){
    signal=Object.keys(run.issues).length===1?"The load completed, but a monitoring check flagged a problem.":"The load completed, but "+Object.keys(run.issues).length+" checks flagged problems."
  }
  return {cause,signal,fields,proven}
}
function plainGit(git,story){
  const sha=git.responsible_sha?.slice(0,10), head=git.deployed_sha?.slice(0,10)
  if(git.status==="confirmed" && sha && story.fields)
    return ["Which change caused it?", "Commit "+sha+" changed the field the code reads from "+story.fields.old+" to "+story.fields.next+".",
      head&&head!==sha?"The later deployed version "+head+" included this edit.":"This change was running when the job failed."]
  if(git.status==="confirmed")return ["Code change identified",git.reason,sha?"Commit "+sha:""]
  if(git.status==="unrelated")return ["Did the code change?",git.base_sha&&git.base_sha===git.deployed_sha?
    "The same code version worked earlier. No new version was deployed.":"The versions differ, but the files checked by the reviewer are identical.","No new code change was linked to this incident."]
  if(git.status==="not_applicable")return ["No failure to explain",git.reason,""]
  return ["Could a code change explain it?",git.reason,git.status==="probable"?"Possible link. No single commit was verified.":"There is not enough evidence to name a commit."]
}
function plainProof(source,data,story){
  const labels={raw_api_response:"What the service sent",prefect_logs:"What the pipeline recorded",
    code_location:"Where the code stopped",git_diff:"What changed in the code",deployment_metadata:"Which version ran",
    sql_errors:"Why the database refused the record",quality_checks:"Which check failed",schema_history:"Database columns",
    pipeline_runs:"Earlier runs",metrics:"Task measurements",git_history:"Recent code versions",
    git_baseline:"Last working version",git_changes:"Changed files",git_config:"Settings checked",
    git_no_changes:"Version comparison",git_source:"Source file",git_symbol:"Function checked"}
  let body
  if(source==="git_history"&&data.commits?.length)body="The reviewer checked "+data.commits.length+(data.commits.length===1?" recent commit.":" recent commits.")
  if(source==="git_baseline"&&data.base_sha)body="The earlier successful run used "+data.base_sha.slice(0,10)+"."
  if(source==="git_no_changes")body="The files compared were identical."
  if(source==="git_config"||source==="git_changes")body=data.files?.length?"Changed files: "+data.files.join(", ")+".":"No changes were found in the files checked."
  if((source==="git_source"||source==="git_symbol")&&data.path)body="Checked "+data.path.split("/").at(-1)+(data.line?", line "+data.line:"")+"."
  if(source==="pipeline_runs")body=data.status==="success"?"This earlier run completed successfully.":"Recorded status: "+title(data.status)
  if(source==="prefect_logs"&&data.status)body=data.status==="success"?"The pipeline finished successfully.":"The recorded task ended with status "+data.status+"."
  if(source==="metrics"&&data.duration_ms!=null)body=title(data.stage)+" took "+data.duration_ms+" milliseconds."
  if(source==="quality_checks"&&data.errors?.length)body=data.errors.map(e=>e.rule==="missing"?"The data check could not find “"+e.field+"”.":"The check for “"+e.field+"” reported "+title(e.rule)+".").join(" ")
  if(source==="code_location"&&data.path)body=data.path.split("/").at(-1)+", line "+(data.sql_source_line||data.line)+" in "+data.function+"()."
  if(source==="raw_api_response"&&data.http_status>=400)body="The request failed with HTTP "+data.http_status+"."
  if(source==="raw_api_response"&&story.fields)body="The response contained "+story.fields.old+". It did not contain "+story.fields.next+"."
  if(source==="git_diff"&&data.files?.length)body="Files changed: "+data.files.map(x=>x.split("/").at(-1)).join(", ")+"."
  if(source==="prefect_logs"&&data.application_frame?.missing_key)body="The pipeline could not find “"+data.application_frame.missing_key+"”."
  if(source==="deployment_metadata"&&data.deployed_sha)body="This run used version "+data.deployed_sha.slice(0,10)+"."
  if(source==="sql_errors"&&data.sqlstate==="42703")body="The query used a column the database could not find."
  if(source==="raw_api_response"&&!body&&data.http_status===200&&!data.checks?.issues&&!data.validation_copy)body="The service returned data successfully (HTTP 200)."
  return {label:labels[source]||graphLabel(source),body}
}
