"""Admin-only HA ingress UI. All mutations are POST, CSRF checked, plan-bound."""
from __future__ import annotations
import base64, hashlib, hmac, html, json, os, secrets, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime,timezone
from urllib.parse import parse_qs
from catalog import *
from clients import GitHub, GitHubSources, Supervisor
from transaction import Engine, AUTO_RECHECK_INTERVAL, AUTO_RECHECK_LIMIT

def esc(value):return html.escape(str(value),quote=True)
def rowtext(obj):return esc(json.dumps(obj,indent=2,ensure_ascii=True))
# Only messages emitted by the reviewed V1.23 explanation builders or
# exact fixed UI refusals qualify. Never copy general exception text or logs.
_COPY_CONTEXT_CODES={"RECOVERY_NOT_VERIFIED","ORIGINAL_RUNTIME_NOT_VERIFIED","DEPENDENCY_RUNTIME_NOT_VERIFIED","PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED","SELECTION_NOT_ELIGIBLE","DEPENDENCY_CONFLICT","DEPENDENCY_UNAVAILABLE","FIRST_INSTALL_SINGLE_ONLY","LOCAL_BASELINE_SINGLE_ONLY","INSTALLED_CONSUMER_DEPENDENCY_CONFLICT","FIRST_INSTALL_EXPLICIT_RESTART_REQUIRED","LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED"}
_COPY_FIXED_CODES={
    "ROLLBACK_DOMAINS_MUST_BE_SELECTED":"Reselect all affected components in Managed components before reviewing rollback.",
    "FIRST_INSTALL_CONFIG_ENTRY_EXISTS":"A configuration entry exists. Preserve its settings and review before attempting the file update or rollback.",
    "CONFIG_ENTRY_REGISTRY_UNAVAILABLE":"Cannot verify the local configuration-entry registry; no file changes are authorised.",
    "STALE_CATALOGUE_SELECTION":"The catalogue or managed selection changed. Review the current checkboxes and save again.",
    "PREVIOUS_TRANSACTION_REQUIRES_REVIEW":"Resolve the current transaction before continuing.",
    "LEGACY_TRIAL_REQUIRES_V106_RECOVERY":"Finish legacy trial recovery before continuing.",
    "JOB_BUSY":"An update job is running. Wait for it to finish and review the current selection.",
    "NO_AUTOMATIC_BATCH_AVAILABLE":"No ordinary automatic batch is eligible. Review component statuses individually.",
    "STALE_OR_EMPTY_PLAN":"The reviewed plan is stale or empty. Refresh and preview again.",
    "SELECTION_INVALID":"The selection is invalid or exceeds the supported batch size. Adjust the selected releases and preview again.",
    "DEPENDENCY_CYCLE":"Catalogue dependency cycle. Review the dependency contracts before previewing.",
    "TWO_RELEASES_ONE_DOMAIN":"Select only one release per component.",
    "INSTALLED_CONSUMER_DEPENDENCY_UNPROVEN":"An installed consumer dependency cannot be verified. Review its installed version and catalogue contract.",
    "CORE_NOT_READY_OR_MIGRATION":"Home Assistant Core is not ready or a database migration is active. Wait for normal Core readiness before trying again.",
    "RESTART_NOT_VERIFIED":"The restart acknowledgement or activation evidence is incomplete. Review the transaction journal; do not issue another restart just to clear this error.",
    "NO_RESTORED_ORIGINAL_REVIEW":"No eligible restored-original recovery is available.",
    "ORIGINAL_REVIEW_UNSUPPORTED":"This transaction needs manual recovery because original runtime identity cannot be independently verified.",
    "STALE_ORIGINAL_REVIEW":"Recovery evidence changed. Review again; no files or restart changed.",
    "CONFIGURATION_NOT_VERIFIED":"The full HA configuration check did not pass; installed files cannot be kept automatically.",
    "GROUP_SELECTION_CHANGED":"The catalogue group or local inventory changed, or a companion is no longer eligible. Sync and review the full group again.",
}
_COPY_TX_DETAILS={
    "Core running; one or more versions, restart outcome or files not verified; review",
    "Core activation or migration uncertain after configuration review; no restart or restore",
    "Core version changed while restart pending",
    "External activation detected during failed/unverified configuration or dependency review; no restart or restore",
    "Pending runtime could not be established; inspect before any restart",
    "Pending configuration check failed or unknown; no restart",
    "Migration reported; no automatic restore/restart",
    "Original files restored; configuration check not verified",
    "Recovery restart not confirmed; no more restart attempts",
    "Core readiness or restart result unknown; stop rather than retry",
    "Recovery not verified; no further restarts",
    "Interrupted before any live swaps; safe stop",
    "Original files restored after interruption; inspect Core before manual restart",
    "Ambiguous restart/rollback state; no repeat",
    "Interrupted transaction requires manual inspection",
    "Restored files; configuration check failed or unknown",
    "Recovery restart not confirmed; no repeat",
    "Rollback stopped; inspect verified backups",
    "JOURNAL_INVALID",
}
def _bounded_copy(value):
    # Refuse oversized/ambiguous controls rather than copying a partial error.
    return value if isinstance(value,str) and 0<len(value)<=16384 and not any(ord(c)<32 and c not in "\n\t" or 127<=ord(c)<=159 for c in value) else None

def review_copy_text(exc):
    code=str(exc)
    if code in _COPY_FIXED_CODES:return _COPY_FIXED_CODES[code]+"\nTechnical reason: "+code
    tag,sep,owner=code.partition(":")
    if tag in {"INSTALLED_RUNTIME_NOT_VERIFIED","ORIGINAL_RUNTIME_NOT_RULED_OUT","TARGET_RUNTIME_NOT_RULED_OUT"} and sep:
        domain,sep2,result=owner.partition(":")
        if sep2 and DOMAIN.fullmatch(domain) and result in {"NOT_LOADED","STALE_RUNTIME","NOT_READY","NOT_VERIFIED","VERSION_MISMATCH","SERVICE_MISSING","MANUAL","LOADED_VERSION_VERIFIED"}:
            return "Recovery review cannot establish the expected runtime for "+domain+". Check the running status before retrying; no files changed.\nTechnical reason: "+code
    if tag in {"ORIGINAL_FILES_NOT_RESTORED","ORIGINAL_BASELINE_UNPROVEN","BACKUP_CORRUPT","UPDATER_UPDATE_REQUIRED"} and sep and DOMAIN.fullmatch(owner):
        return "Recovery evidence is incomplete for "+owner+". No files or restart changed.\nTechnical reason: "+code
    if (tag in _COPY_CONTEXT_CODES and (not sep or DOMAIN.fullmatch(owner))
            and isinstance(getattr(exc,"explanation",None),str)
            and exc.explanation.startswith(("Safety block:","Review warning:","Explicit review required"))):
        return _bounded_copy(explain_rejection(exc))
    return None

def transaction_copy_text(j):
    if not isinstance(j,dict) or j.get("phase") not in {"ABORTED","DEGRADED","MANUAL_RECOVERY","RESTART_PENDING"}:return None
    phase=j["phase"];detail=j.get("detail")
    if not isinstance(detail,str):return None
    candidate=detail if detail in _COPY_TX_DETAILS else None
    # A pending dependency journal may contain contextual explanation from
    # V1.23. Copy ONLY the exact validated technical reason, never its text.
    if candidate is None and phase=="RESTART_PENDING" and detail.startswith("Dependency review required; cancel or resolve before restarting; "):
        code=detail.split("Technical reason: ")[-1] if "Technical reason: " in detail else detail.rsplit("; ",1)[-1]
        tag,sep,owner=code.partition(":")
        if tag in {"PENDING_DEPENDENCY_CHANGED","PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED","PENDING_DEPENDENCY_GRAPH_CHANGED","PENDING_DEPENDENCY_SELECTED_CONFLICT","PENDING_DEPENDENCY_REVERSE_CONFLICT","PENDING_DEPENDENCY_REVERSE_UNPROVEN","PENDING_DEPENDENCY_REVERSE_CHANGED","PENDING_DEPENDENCY_REVERSE_ROLLBACK_CONFLICT","PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED","PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE","PENDING_DEPENDENCY_BASELINE_UNPROVEN","PENDING_DEPENDENCY_TARGET_UNPROVEN","PENDING_DEPENDENCY_REVIEW_INVALID"} and (not sep or DOMAIN.fullmatch(owner)):
            candidate="Dependency review required; cancel or resolve before restarting.\nTechnical reason: "+code
    if candidate is None:return None
    lines=["Transaction status: "+phase,candidate]
    updated=j.get("updated")
    if isinstance(updated,str) and len(updated)<=40:
        try:
            dt=datetime.fromisoformat(updated.replace("Z","+00:00"))
            if dt.tzinfo is not None:lines.append("Checked: "+dt.astimezone(timezone.utc).isoformat())
        except ValueError:pass
    rows=j.get("versions")
    if isinstance(rows,list):
        for row in rows[:50]:
            if not isinstance(row,dict):continue
            domain=row.get("domain");before=row.get("from");after=row.get("to")
            if isinstance(domain,str) and DOMAIN.fullmatch(domain):
                if before is None and isinstance(after,str) and len(after)<=32 and VERSION.fullmatch(after):
                    lines.append(domain+": Not installed → "+after)
                elif all(isinstance(x,str) and len(x)<=32 and VERSION.fullmatch(x) for x in (before,after)):
                    lines.append(domain+": "+before+" → "+after)
    return _bounded_copy("\n".join(lines))

def copy_error_html(value):
    value=_bounded_copy(value)
    if value is None:return ""
    return ('<div class="copy-error-control"><button type="button" class="secondary copy-error-button" aria-label="Copy error">Copy error</button>'
            '<span class="copy-feedback" role="status" aria-live="polite"></span>'
            '<textarea class="copy-error-text" aria-label="Error text for manual copy" readonly hidden rows="5">'+esc(value)+'</textarea></div>')

def compatible_catalogue_groups(entries,installed,core):
    """Explicit named groups. Never infer/hide closure or choose a partial group."""
    groups={}
    for ident,e in entries.items():
        name=e.get("install_group")
        if isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}",name) and e.get("status")!="withdrawn":
            groups.setdefault(name,{}).setdefault(e["domain"],[]).append(ident)
    out={}
    for name,domains in groups.items():
        selected=[];blocked=False
        for domain,ids in domains.items():
            newest=max(ids,key=lambda ident:version(entries[ident]["manifest_version"]))
            row=installed.get(domain,{})
            try:
                if row.get("installed_version") and version(row["installed_version"])>=version(entries[newest]["manifest_version"]):continue
            except Rejected:blocked=True;break
            # Exact group only: if newest remaining domain is blocked, do not
            # silently choose an older release or a subset of the group.
            if eligible(entries[newest],row,core):blocked=True;break
            if sum(not eligible(entries[i],row,core) for i in ids)!=1:blocked=True;break
            selected.append(newest)
        if blocked or not 2<=len(selected)<=50:continue
        try:
            plan=build_plan(entries,installed,core,selected)
            if set(plan)!=set(selected):continue
            # Same conservative unresolved installed-consumer check as the
            # cached ordinary planner review, not runtime or approval evidence.
            targets={entries[i]["domain"] for i in plan}
            for d,row in installed.items():
                if d in targets or row.get("state")=="ABSENT" or baseline_id(row) is not None:continue
                try:candidates=[e for e in entries.values() if e["domain"]==d and version(e["manifest_version"])==version(row.get("installed_version"))]
                except Rejected:candidates=[e for e in entries.values() if e["domain"]==d]
                require(not any(dep["domain"] in targets for e in candidates for dep in e["dependencies"]),"INSTALLED_CONSUMER_DEPENDENCY_UNPROVEN")
        except Rejected:continue
        out[name]=plan
    return out

def inventory_return_identity(installed):
    if not all(r.get("state")=="ABSENT" or r.get("fingerprint") for r in installed.values()):return None
    return {d:{"fingerprint":r.get("fingerprint"),"state":r.get("state"),"baseline":baseline_id(r)} for d,r in sorted(installed.items())}

def requirements_html(r,individual,excluded,*,apply_enabled,transaction_clear,kind,reason_help):
    # Status is informational only. Use the *same* existing eligibility and
    # planner results as the update buttons; no independent eligibility logic.
    if kind not in {"blocked","review"} or r.get("status")=="withdrawn":return ""
    if r.get("relationship")!="Newer release available" and r.get("local_state")!="ABSENT":return ""
    reasons=set(r.get("reasons") or [])
    rows=[]
    def group(label,codes,*,action=(),met=None):
        matched=[code for code in codes if code in reasons]
        if matched:
            for code in matched:
                rows.append(("action" if code in action else "failed",label,reason_help.get(code,code),code))
        elif met is not None:rows.append(("met",label,met,None))
    group("Source / managed",["SOURCE_READ_ONLY","DOMAIN_NOT_ALLOWED"],action=("SOURCE_READ_ONLY","DOMAIN_NOT_ALLOWED"),met="Source trusted for installs; CC selected")
    group("Release approval",["NOT_APPROVED"],met="Files-only/first-install qualification recorded" if r.get("unconfigured_install") or r.get("first_install") else "Catalogue release approved")
    group("Manual acceptance",["MANUAL_GATE"],action=("MANUAL_GATE",),met=None if r.get("unconfigured_install") or r.get("first_install") else "No catalogue manual gate")
    group("Rollback qualification",["NOT_ROLLBACK_APPROVED"],met="Catalogue rollback qualification recorded")
    group("HA compatibility",["HA_VERSION_NOT_VERIFIED"],met="Running HA version listed in catalogue")
    group("Updater compatibility",["UPDATER_UPDATE_REQUIRED"],action=("UPDATER_UPDATE_REQUIRED",))
    group("Installed baseline / lineage",["LOCAL_DRIFT_OR_UNKNOWN","LOCAL_VERSION_INVALID","LINEAGE_NOT_APPROVED","DOWNGRADE_OR_SAME","ALREADY_INSTALLED"],met=None if r.get("local_baseline") else "Catalogue baseline accepted (files not yet rechecked)" if r.get("local_state")!="ABSENT" else "Catalogue permits absent baseline")
    if r.get("local_baseline"):rows.append(("action","Local file baseline","Differences present; review exact comparison and backup",None))
    if r.get("local_dependencies"):rows.append(("action","Local dependency baseline","Review local differences: "+", ".join(r["local_dependencies"]),None))
    group("Restart policy",["UNSUPPORTED_NO_RESTART_RELEASE"],met=None if r.get("unconfigured_install") or r.get("first_install") or r.get("local_baseline") or r.get("local_dependencies") else "Catalogue restart policy accepted")
    if r.get("unconfigured_install") or r.get("first_install") or r.get("local_baseline") or r.get("local_dependencies"):
        rows.append(("action","Explicit review / restart","Select required CCs, review plan and restart separately","EXPLICIT_REVIEW_REQUIRED" if excluded=="EXPLICIT_REVIEW_REQUIRED" else None))
    if not apply_enabled:rows.append(("action","Enable installs","Production updates disabled in App Configuration", "APPLY_DISABLED"))
    if not transaction_clear:rows.append(("action","Previous transaction","Resolve current transaction before continuing","PREVIOUS_TRANSACTION_REQUIRES_REVIEW"))
    single_reason=individual.get("reason")
    # This is a cached catalogue-only dry plan. Even success is not a running
    # dependency probe; when not evaluated, explicitly leave it unchecked.
    if single_reason:
        action_codes={"FIRST_INSTALL_SINGLE_ONLY","LOCAL_BASELINE_SINGLE_ONLY","AUTOMATIC_DEPENDENCY_REQUIRES_EXPLICIT_REVIEW"}
        rows.append(("action" if single_reason in action_codes else "failed","Dependency / selection plan",individual.get("explanation") or reason_help.get(single_reason,single_reason),single_reason))
    elif individual.get("ids"):rows.append(("met","Dependency plan","Cached catalogue plan compatible; runtime not checked",None))
    else:rows.append(("unknown","Dependency plan","Not evaluated; resolve catalogue requirements first",None))
    if excluded and excluded!=single_reason and excluded!="EXPLICIT_REVIEW_REQUIRED":
        rows.append(("action","Batch selection",reason_help.get(excluded,excluded),excluded))
    if "RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED" in reasons:
        rows.append(("failed","Runtime probe","Catalogue runtime version/health check missing","RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED"))
    elif r.get("unconfigured_install"):
        rows.append(("unknown","Runtime / inactivity","Configuration-entry and inactive-owner checks run at preview; not yet verified",None))
    elif r.get("first_install"):
        rows.append(("unknown","Configuration / runtime","Configuration-entry and original-runtime checks run at preview/apply; not yet verified",None))
    else:rows.append(("unknown","Runtime health","Required runtime check has not been verified by this checklist",None))
    rows.append(("unknown","File verification / backup","Exact target download, current files and backup checked by installer",None))
    recognized={"SOURCE_READ_ONLY","DOMAIN_NOT_ALLOWED","NOT_APPROVED","MANUAL_GATE","NOT_ROLLBACK_APPROVED","HA_VERSION_NOT_VERIFIED","LOCAL_DRIFT_OR_UNKNOWN","LOCAL_VERSION_INVALID","LINEAGE_NOT_APPROVED","DOWNGRADE_OR_SAME","ALREADY_INSTALLED","UNSUPPORTED_NO_RESTART_RELEASE","RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED"}
    for code in sorted(reasons-recognized):rows.append(("unknown","Additional requirement",reason_help.get(code,code),code))
    status={"met":("✓","Met"),"action":("☐","Needs action"),"failed":("✕","Failed"),"unknown":("–","Not checked")}
    counts={key:sum(row[0]==key for row in rows) for key in status}
    out='<details class="requirements-checklist" open><summary>Installation requirements · '+esc(str(counts["failed"])+" failed, "+str(counts["action"])+" need action")+'</summary><p class="muted">Informational checklist only. Runtime and exact-file checks remain separate; no override.</p><ul class="requirements-list">'
    for key,label,detail,code in rows:
        icon,state=status[key]
        out+='<li class="requirement requirement-'+key+'"><span aria-hidden="true">'+icon+'</span> <b>'+esc(label)+'</b> <small class="requirement-state">'+esc(state)+'</small><div class="requirement-detail">'+esc(detail)+((' <code>'+esc(code)+'</code>') if code else '')+'</div></li>'
    return out+'</ul></details>'

_FILE_COMPARISON_REASONS={"EXTRA_LOCAL_FILE":"Extra local file","MISSING_LOCAL_FILE":"Missing local file","SIZE_MISMATCH":"Size differs","CONTENT_HASH_MISMATCH":"Content differs (same size)"}
# Only typed, bounded inventory metadata; no file contents, configuration,
# exception messages, arbitrary report error text, credentials or journal.
def file_report_copy_text(report):
    if not isinstance(report,dict):return None
    domain,local,expected,pin=(report.get(k) for k in ("domain","installed_version","comparison_version","comparison_commit"))
    if not isinstance(domain,str) or not DOMAIN.fullmatch(domain):return None
    rows=report.get("mismatches")
    if not isinstance(rows,list) or not rows or len(rows)>MAX_FILES*2:return None
    if not all(isinstance(x,str) and len(x)<=32 and VERSION.fullmatch(x) for x in (local,expected)):return None
    if not isinstance(pin,str) or not SHA.fullmatch(pin):return None
    lines=[domain,"Local "+local+" compared with GitHub "+expected+" (original installed version, not the update target).","Pinned source: "+pin,"Differences: "+str(len(rows))]
    seen=set()
    for item in rows:
        if not isinstance(item,dict):return None
        path,reason=item.get("path"),item.get("reason")
        try:path_parts(path)
        except Rejected:return None
        if path.casefold() in seen or not isinstance(reason,str) or reason not in _FILE_COMPARISON_REASONS:return None
        # An anomalous credential-shaped filename is not a shareable report.
        if re.search(r"(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]{20,}",path,re.I):return None
        seen.add(path.casefold())
        pair=[]
        for prefix in ("expected","local"):
            size,digest=item.get(prefix+"_size"),item.get(prefix+"_sha256")
            if size is None and digest is None:pair.append(None)
            elif type(size) is int and 0<=size<=MAX_FILE and isinstance(digest,str) and DIGEST.fullmatch(digest):pair.append((size,digest))
            else:return None
        a,b=pair
        if reason=="EXTRA_LOCAL_FILE":valid=a is None and b is not None
        elif reason=="MISSING_LOCAL_FILE":valid=a is not None and b is None
        elif reason=="SIZE_MISMATCH":valid=a is not None and b is not None and a[0]!=b[0]
        else:valid=a is not None and b is not None and a[0]==b[0] and a[1]!=b[1]
        if not valid:return None
        lines.extend(["",path,_FILE_COMPARISON_REASONS[reason],"GitHub: "+(str(a[0])+" bytes" if a else "not present")+" · Local: "+(str(b[0])+" bytes" if b else "not present"),"GitHub SHA-256: "+(a[1] if a else "—"),"Local SHA-256: "+(b[1] if b else "—")])
    # Maximum union of two allowed 2048-file trees, including 512-char paths.
    # Refuse rather than silently truncate exceptional metadata.
    text="\n".join(lines)
    return text if len(text)<=4*1024*1024 else None

def file_report_copy_html(report):
    value=file_report_copy_text(report)
    if value is None:
        return '<p class="muted">No complete verified comparison available to copy.</p>'
    return ('<div class="copy-file-control"><button type="button" class="secondary copy-file-button" aria-label="Copy file comparison">Copy file comparison</button>'
            '<span class="copy-feedback" role="status" aria-live="polite"></span>'
            '<textarea class="copy-file-text" aria-label="File comparison text for manual copy" readonly hidden rows="8">'+esc(value)+'</textarea></div>')

def file_report_html(report):
    out='<p><b>'+esc(report["domain"])+'</b><br>'
    if not report.get("mismatches"):
        return out+esc(report.get("error") or "No unique registered version to compare; installed files cannot be verified.")+'</p>'+file_report_copy_html(report)
    out+='Local '+esc(report["installed_version"])+' compared with GitHub '+esc(report["comparison_version"])+' (original installed version, not the update target).<br><small class="muted">Pinned source: <code>'+esc(report["comparison_commit"])+'</code></small></p>'
    out+=file_report_copy_html(report)
    for item in report["mismatches"]:
        names={"EXTRA_LOCAL_FILE":"Extra local file","MISSING_LOCAL_FILE":"Missing local file","SIZE_MISMATCH":"Size differs","CONTENT_HASH_MISMATCH":"Content differs (same size)"}
        actual="not present" if item["local_size"] is None else str(item["local_size"])+" bytes"
        expected="not present" if item["expected_size"] is None else str(item["expected_size"])+" bytes"
        out+='<div class="event"><b>'+esc(item["path"])+'</b><br><span class="muted">'+esc(names[item["reason"]])+'</span><br>GitHub: '+esc(expected)+' · Local: '+esc(actual)
        out+='<br><small>GitHub SHA-256: <code>'+esc(item["expected_sha256"] or "—")+'</code></small><small>Local SHA-256: <code>'+esc(item["local_sha256"] or "—")+'</code></small></div>'
    return out
def readiness_html(model,selected,primary=False):
    result=project_readiness(model,selected)
    colour={"green":"good","orange":"warn","red":"major"}[result["severity"]]
    title="Ready · requirement covered by selection" if result["ready"] and result["covered"] else "Good to go" if result["ready"] else "Major issue · review" if result["severity"]=="red" else "Issue · review"
    out=['<div class="update-readiness" data-primary="'+("yes" if primary else "no")+'" data-model="'+esc(json.dumps(model,separators=(",",":")))+'"><b class="readiness-title '+colour+'" aria-live="polite">'+title+'</b>']
    if model["rows"]:
        out.append('<ul class="readiness-list">')
        for i,(row,state) in enumerate(zip(model["rows"],result["rows"])):
            original="good" if row["ok"] else "major" if row.get("severity")=="red" else "warn"
            label="Covered by selection" if state["state"]=="covered" else "Selected version matches" if state["picked"] and state["state"]=="match" else "Selected version does not match" if state["picked"] else ""
            hide=row["kind"]=="consumer"
            out.append('<li data-readiness-row="'+str(i)+'"'+(" hidden" if hide else "")+'><span class="'+original+'">'+esc(row["text"])+'</span> <b class="readiness-projection '+({"green":"good","orange":"warn","red":"major"}[state["severity"]])+'">'+esc(label)+'</b></li>')
        out.append('</ul>')
    if model.get("checked_at"):out.append('<small class="muted">Checked '+esc(model["checked_at"][11:16])+' UTC</small>')
    return "".join(out)+"</div>"

def reviewed_versions_html(versions,entries,warning_domains=(),major_domains=()):
    """Display only exact reviewed apply rows; a tick describes preview, not installation."""
    out=['<section class="review-versions" id="review-versions" aria-label="Updates in reviewed plan"><h3>Updates in this plan · '+esc(len(versions))+'</h3><p class="muted">Plan checked · not installed yet</p><ul>']
    for row in versions:
        domain=row["domain"]
        ident=domain+"@"+str(row["to"])
        name=entries.get(ident,{}).get("name") or domain
        if name.startswith("TOFOS "):name=name[6:]
        controlled=any(row.get(k) for k in ("first_install","unconfigured_install","local_baseline","local_dependencies"))
        advisory=domain in warning_domains or domain in major_domains
        major=domain in major_domains
        status="red" if major else "orange" if controlled or advisory else "green"
        before="Not installed" if row.get("original_absent") else (version_label(row.get("from")) or "Unknown")
        after=version_label(row.get("to")) or "Unknown"
        out.append('<li class="review-row-'+status+'"><span class="review-version-name">'+esc(name)+'</span><span class="review-version-change">'+esc(before)+' → '+esc(after)+'</span><span class="'+('major' if major else 'warn' if controlled or advisory else 'good')+'" aria-label="'+('Warning to review' if advisory else 'Explicit review required' if controlled else 'Plan checked')+'">'+('✕ Major issue' if major else '⚠ Issue' if advisory else '⚠ Review' if controlled else '✓')+'</span></li>')
    out.append('</ul></section>')
    return ''.join(out)

def default_options():
    return {"github_token":"","github_repository":REPO,"catalog_ref":"tofos-updater-v1-00","catalogue_path":CATALOG_PATH,"primary_allow_approved_installs":False,"additional_sources":[],"enable_apply":False,
            "allowed_domains":[], # legacy migration seed only; not a visible option
            "startup_timeout_seconds":600}

def configured_sources(opts):
    extra=opts["additional_sources"]
    require(isinstance(extra,list) and len(extra)<=4,"SOURCE_COUNT_INVALID")
    clients=[GitHub(opts["github_token"],opts["catalog_ref"],opts["github_repository"],opts["catalogue_path"],opts["primary_allow_approved_installs"],restrict_tofos_roots=True)]
    for r in extra:
        require(isinstance(r,dict) and set(r)=={"repository","branch","catalogue_path","github_token","allow_approved_installs"},"SOURCE_OPTIONS_INVALID")
        clients.append(GitHub(r["github_token"],r["branch"],r["repository"],r["catalogue_path"],r["allow_approved_installs"]))
    return GitHubSources(clients)


CSS="""
.update-readiness{margin:9px 0;padding:9px 10px;border:1px solid var(--u-border);border-radius:7px;overflow-wrap:anywhere}
.readiness-title{display:block;margin-bottom:4px;font-weight:700}
.readiness-list{list-style:none;margin:6px 0 0;padding:0;font-size:.9rem}
.readiness-list li{padding:4px 0;border-top:1px solid var(--u-border)}
.readiness-projection{white-space:normal;font-size:.86rem}

:root{color-scheme:light dark;font:15px system-ui,sans-serif}*{box-sizing:border-box}
body{margin:0;background:#151b25;color:#f3f6fa}main{max-width:1500px;margin:auto;padding:20px}.layout{display:grid;grid-template-columns:minmax(0,2fr) minmax(330px,1fr);gap:18px;align-items:start}.inventory{min-width:0}.side{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;min-width:0}.side .panel{margin:0 0 12px}.events{max-height:35vh;overflow:auto;margin:8px 0}.event{border-bottom:1px solid #3d495c;padding:7px 0}.event small{display:block}.restart-banner{border-left:4px solid #fbd38d;padding:8px 12px;color:#fbd38d}.section-label{margin-top:24px} .affected{grid-column:1/-1}.status-output{overflow-wrap:anywhere}.status-drawer{margin:0;min-width:0}.status-summary{display:none}.card>*{min-width:0;overflow-wrap:anywhere}.release-card{grid-template-areas:"heading versions" "actions versions"}.card-heading{grid-area:heading}.card-versions{grid-area:versions}.card-actions{grid-area:actions}
h1{font-size:1.8rem;margin:8px 0}h2{font-size:1.25rem;margin:18px 0 9px}p{line-height:1.5}
.panel{background:#202a39;border:1px solid #3d495c;border-radius:10px;padding:16px;margin:12px 0}
.message{border-left:4px solid #8ab4f8;padding:8px 12px;white-space:pre-wrap;overflow-wrap:anywhere;background:#253449}
.warn{color:#fbd38d}.muted{color:#b7c6d6}.good{color:#9ce0c1}.update-available{display:inline-flex;align-items:center;gap:5px;color:#7de0a5}
button{font:inherit;padding:10px 15px;border:1px solid #7aa0d9;border-radius:8px;color:white;background:#34588c;cursor:pointer;margin:4px}
a{color:#a9cfff}button.secondary{background:#273549}.badge{border-radius:5px;font-size:0.82rem;padding:3px 6px;background:#344256}
.review-versions{margin:14px 0;padding:10px;border:1px solid var(--u-border);border-radius:8px}.review-versions h3{margin:0 0 4px;font-size:1rem}.review-versions p{margin:4px 0;font-size:.86rem}.review-versions ul{list-style:none;margin:6px 0 0;padding:0}.review-versions li{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap;padding:6px 0;border-top:1px solid var(--u-border)}.review-version-name{flex:1 1 110px;font-weight:600;min-width:0;overflow-wrap:anywhere}.review-version-change{white-space:normal;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.review-versions .good,.review-versions .warn{font-weight:700}.inline-review{min-width:0;grid-column:1/-1;border-left:4px solid #8ab4f8}.cc-action{margin-top:8px}.card{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:8px;padding:12px 0;border-bottom:1px solid #3d495c}
pre{white-space:pre-wrap;word-break:break-word;max-height:430px;overflow:auto;background:#111925;padding:12px;border-radius:8px}
code{overflow-wrap:anywhere}label{display:block}details{margin:9px 0}summary{cursor:pointer;color:#a9cfff}input[type=checkbox]{width:18px;height:18px;vertical-align:middle;margin:5px}ul{padding-left:24px}
dialog.restart-confirmation{position:fixed;inset:0;margin:auto;width:min(92vw,470px);max-height:85vh;overflow:auto;padding:20px;background:#202a39;color:#f3f6fa;border:1px solid #7aa0d9;border-radius:14px;z-index:100;box-shadow:0 0 0 100vmax rgba(0,0,0,.62)}dialog.restart-confirmation::backdrop{background:#0009}dialog.restart-confirmation form{display:inline-block}dialog.restart-confirmation button{min-height:44px}
@media(max-width:900px){dialog.restart-confirmation form{display:block}
main{padding:10px;max-width:100%}h1{font-size:1.5rem;margin:4px 0}h2{font-size:1.15rem}.layout{display:flex;flex-direction:column;gap:6px}.inventory{width:100%}.side{order:-1;top:0;width:100%;max-height:65vh;overflow:auto;background:#151b25;z-index:2;padding:4px 0}.status-summary{display:list-item;position:sticky;top:0;z-index:1;min-height:44px;padding:12px;background:#202a39;border:1px solid #3d495c;border-radius:10px;overflow-wrap:anywhere}.status-drawer[open] .status-summary{margin-bottom:8px}.side .panel{margin:0 0 8px}.events{max-height:30vh}.card{grid-template-columns:minmax(0,1fr);padding:14px 0;gap:4px}.release-card{grid-template-areas:"heading" "versions" "actions"}.card-versions{padding:8px 10px;background:#182332;border-radius:6px}.panel{padding:12px;max-width:100%}.inline-review{margin:8px 0;padding:10px}button{min-height:44px;width:100%;margin:4px 0;white-space:normal}label{min-height:44px;padding:8px 0;line-height:1.5}summary:not(.status-summary){min-height:38px;padding:8px 0}pre{font-size:.78rem;padding:8px;max-width:100%;max-height:45vh}code, small{overflow-wrap:anywhere}
}
.preview-selection-refused{border-left-color:var(--u-warn);scroll-margin-top:80px}.preview-selection-refused:focus-visible{outline:3px solid var(--u-link)}.requirements-checklist{border:1px solid var(--u-border);border-radius:6px;padding:8px}.requirements-list{list-style:none;padding:0;margin:6px 0}.requirement{padding:5px 0;border-bottom:1px solid var(--u-border);overflow-wrap:anywhere}.requirement:last-child{border-bottom:0}.requirement-detail{padding-left:1em;font-size:.86rem}.requirement-state{font-weight:bold}.requirement-met .requirement-state{color:var(--u-approved)}.requirement-action .requirement-state{color:var(--u-warn)}.requirement-failed .requirement-state{color:var(--u-blocked-line)}.requirement-unknown .requirement-state{color:var(--u-muted)}
.copy-error-control,.copy-file-control{margin:8px 0;min-width:0}.copy-error-button,.copy-file-button{min-height:44px}.copy-feedback{display:block;overflow-wrap:anywhere;font-size:.9rem}.copy-error-text,.copy-file-text{width:100%;max-width:100%;font:inherit;color:var(--u-text);background:var(--u-panel);border:1px solid var(--u-border);border-radius:6px;padding:8px;resize:vertical}.copy-error-text[hidden],.copy-file-text[hidden]{display:none}
 /* Eligible/blocked/review states remain legible without colour. HA theme
   variables are respected if supplied; the ingress iframe otherwise follows
   system light/dark preference with high-contrast fallbacks. */
:root{--u-page:var(--primary-background-color,#151b25);--u-text:var(--primary-text-color,#f3f6fa);--u-panel:var(--card-background-color,#202a39);--u-muted:var(--secondary-text-color,#b7c6d6);--u-border:var(--divider-color,#3d495c);--u-link:#a9cfff;--u-approved:#9ce0c1;--u-warn:#fbd38d;--u-current:#202a39;--u-eligible:#19382c;--u-eligible-line:#7de0a5;--u-blocked:#39282b;--u-blocked-line:#efadad;--u-review:#383120;--u-review-line:#fbd38d;--u-card-detail:#182332;--u-message:#253449;--u-secondary:#273549;--u-secondary-text:#fff;--u-badge:#344256}
@media(prefers-color-scheme:light){:root{--u-page:var(--primary-background-color,#f3f5f8);--u-text:var(--primary-text-color,#162435);--u-panel:var(--card-background-color,#fff);--u-muted:var(--secondary-text-color,#40536a);--u-border:var(--divider-color,#c3cdd8);--u-link:#184e9b;--u-approved:#135b3b;--u-warn:#714600;--u-current:#f7f9fc;--u-eligible:#e5f5ea;--u-eligible-line:#187743;--u-blocked:#fce9e9;--u-blocked-line:#a12e35;--u-review:#fff2d8;--u-review-line:#9a6700;--u-card-detail:#f1f5fa;--u-message:#e5eefc;--u-secondary:#e3eaf4;--u-secondary-text:#162435;--u-badge:#dfe7f1}}
body{background:var(--u-page);color:var(--u-text)}.panel,.status-summary,dialog.restart-confirmation{background:var(--u-panel);color:var(--u-text);border-color:var(--u-border)}.side{background:var(--u-page)}.message{background:var(--u-message)}.event{border-color:var(--u-border)}.muted{color:var(--u-muted)}.good,.update-available{color:var(--u-approved)}.warn,.restart-banner{color:var(--u-warn)}a,summary{color:var(--u-link)}pre{background:var(--u-card-detail);color:var(--u-text)}button.secondary{background:var(--u-secondary);color:var(--u-secondary-text)}.badge{background:var(--u-badge);color:var(--u-text)}
.release-card{border:1px solid var(--u-border);border-inline-start:5px solid var(--u-border);border-radius:10px;margin:9px 0;padding:12px;background:var(--u-current)}.release-card.card-eligible{background:var(--u-eligible);border-inline-start-color:var(--u-eligible-line)}.release-card.card-major,.release-card.card-blocked{background:var(--u-blocked);border-inline-start-color:var(--u-blocked-line)}.release-card.card-review{background:var(--u-review);border-inline-start-color:var(--u-review-line)}
.major{color:var(--u-blocked-line)}.review-versions .review-row-green{background:var(--u-eligible)}.review-versions .review-row-orange{background:var(--u-review)}.review-versions .review-row-red{background:var(--u-blocked)}.review-versions li{padding:8px;border-radius:5px;margin:4px 0}.release-status{display:inline-flex;align-items:baseline;gap:.35em;font-weight:700;line-height:1.45}.status-eligible{color:var(--u-approved)}.status-blocked{color:var(--u-blocked-line)}.status-review{color:var(--u-warn)}.status-current{color:var(--u-muted)}.batch-master{font-weight:700;display:flex;align-items:center;gap:8px;min-height:44px}.batch-master input{flex-shrink:0}.batch-count{margin:4px 0}.batch-note{margin:4px 0}button:focus-visible,input:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid var(--u-link);outline-offset:2px}
@media(max-width:900px){.release-card{padding:12px;gap:6px}.release-card .card-versions{background:var(--u-card-detail);color:var(--u-text)}}

/* One bottom status dock; reserve space beneath content, including iOS safe area. */
main{padding-bottom:calc(116px + env(safe-area-inset-bottom,0px))}
.side{max-height:calc(100vh - 134px)}
.job-dock{position:fixed;inset-inline:0;bottom:0;z-index:35;background:var(--u-panel);color:var(--u-text);border-top:3px solid var(--dock-accent,var(--u-border));padding:0 12px env(safe-area-inset-bottom,0px);box-shadow:0 -5px 18px #0003;min-width:0}
.job-dock details{max-width:1460px;margin:0 auto}
.job-dock summary{display:flex;list-style:none;align-items:center;justify-content:space-between;gap:12px;min-height:68px;padding:8px 0;color:var(--u-text)}
.job-dock summary::-webkit-details-marker{display:none}.dock-text{display:flex;flex-direction:column;gap:3px;min-width:0}
.dock-title{font-size:1rem;font-weight:700;color:var(--dock-accent,var(--u-muted))}.dock-subtitle{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--u-text);font-size:.9rem}
.dock-details-label{flex-shrink:0;color:var(--u-link);font-weight:600;font-size:.9rem}
.dock-details-label:after{content:" ▴"}.job-dock details[open] .dock-details-label{color:var(--u-muted)}.job-dock details[open] .dock-details-label:after{content:" ▾"}
.dock-expanded{display:none;max-height:42vh;overflow:auto;overflow-wrap:anywhere;white-space:pre-wrap;border-top:1px solid var(--u-border);padding:8px 0 12px}
.job-dock details[open] .dock-expanded{display:block}
.dock-expanded p{margin:0 0 8px}.dock-expanded .copy-error-control{white-space:normal}
.dock-running{--dock-accent:var(--u-warn);background:var(--u-review)}.dock-waiting{--dock-accent:var(--u-warn);background:var(--u-review)}
.dock-error{--dock-accent:var(--u-blocked-line);background:var(--u-blocked)}.dock-success{--dock-accent:var(--u-approved);background:var(--u-eligible)}
.dock-idle{--dock-accent:var(--u-muted);background:var(--u-panel)}
.dock-progress{height:4px;position:relative;overflow:hidden;background:var(--u-border);border-radius:4px;margin-bottom:5px}
.dock-progress:after{content:"";position:absolute;width:32%;height:100%;background:var(--dock-accent);animation:dock-slide 1.6s ease-in-out infinite}
@keyframes dock-slide{0%{left:-32%}100%{left:100%}}
@media(prefers-reduced-motion:reduce){.dock-progress:after{left:0;width:100%;animation:none}}
@media(max-width:900px){.side{max-height:60vh}.job-dock{padding-inline:10px}.job-dock summary{min-height:64px}.dock-subtitle{font-size:.84rem}}

"""
# Exact static script permitted by hash. No network/credentials/HTML injection.
SCROLL_JS="""(()=>{const k='tofos-updater-scroll:'+location.pathname;try{const raw=sessionStorage.getItem(k);let saved={y:Number(raw)||0,open:[]};try{const obj=JSON.parse(raw);if(obj&&typeof obj==='object')saved=obj}catch(_){};const details=()=>Array.from(document.querySelectorAll('details[id]'));const open=new Set(Array.isArray(saved.open)?saved.open:[]);details().forEach(d=>{d.open=open.has(d.id)});const locate=el=>el?{id:el.id,top:el.getBoundingClientRect().top}:null;const validAnchor=a=>a&&typeof a.id==='string'&&Number.isFinite(a.top)?a:null;const validOrigin=o=>o&&Number.isFinite(o.y)?{y:o.y,anchor:validAnchor(o.anchor)}:null;let anchor=document.querySelector('meta[http-equiv=refresh]')?validAnchor(saved.anchor):null;let reviewOrigin=(document.getElementById('exact-plan-review')||document.getElementById('restart-confirmation'))?validOrigin(saved.reviewOrigin):null;let cancelOrigin=null;const refused=document.getElementById('preview-selection-refused'),refusedOrigin=refused?validOrigin(saved.reviewOrigin):null;requestAnimationFrame(()=>{const origin=refusedOrigin||saved,a=validAnchor(origin.anchor),el=a&&document.getElementById(a.id);window.scrollTo(0,el?window.scrollY+el.getBoundingClientRect().top-a.top:Number(origin.y)||0);if(refused&&refusedOrigin){try{refused.focus({preventScroll:true});const bounds=refused.getBoundingClientRect();if(Number.isFinite(window.innerHeight)&&(bounds.top<0||bounds.top>window.innerHeight-44))window.scrollTo(0,Math.max(0,window.scrollY+bounds.top-12))}catch(_){}}const recovery=document.getElementById('exact-plan-review');if(['keep','restore_accept'].includes(recovery?.dataset?.reviewKind)&&reviewOrigin){try{recovery.focus({preventScroll:true});window.scrollTo(0,Math.max(0,window.scrollY+recovery.getBoundingClientRect().top-70))}catch(_){}}});const save=()=>{if(cancelOrigin){sessionStorage.setItem(k,JSON.stringify({y:cancelOrigin.y,anchor:cancelOrigin.anchor,open:details().filter(d=>d.open).map(d=>d.id),reviewOrigin:null}));return}if(anchor)anchor=locate(document.getElementById(anchor.id));sessionStorage.setItem(k,JSON.stringify({y:window.scrollY,open:details().filter(d=>d.open).map(d=>d.id),anchor,reviewOrigin}))};document.addEventListener('submit',e=>{const form=e.target,submitter=e.submitter||(form&&typeof form.querySelector==='function'?form.querySelector('button[name=action]'):null),action=submitter?.name==='action'?submitter.value:'';const card=form&&form.closest('.card[id]');anchor=locate(card);if(action==='cancel'&&reviewOrigin){cancelOrigin=reviewOrigin;reviewOrigin=null;save();return}if(action.startsWith('preview_')){const batch=form&&form.closest('#batch-controls');reviewOrigin={y:window.scrollY,anchor:anchor||locate(batch)}}else reviewOrigin=null;save()});window.addEventListener('pagehide',save);}catch(_){}})();"""
RESPONSIVE_JS="""(()=>{const drawer=document.querySelector('.status-drawer');if(!drawer)return;const narrow=window.matchMedia('(max-width:900px)'),key='tofos-updater-status:'+location.pathname;let mobileOpen=false;try{mobileOpen=sessionStorage.getItem(key)==='open'}catch(_){}const setLayout=()=>{drawer.open=!narrow.matches||mobileOpen};setLayout();drawer.addEventListener('toggle',()=>{if(!narrow.matches)return;mobileOpen=drawer.open;try{sessionStorage.setItem(key,mobileOpen?'open':'closed')}catch(_){}});if(narrow.addEventListener)narrow.addEventListener('change',setLayout);else narrow.addListener(setLayout)})();"""
SCRIPT_HASH=base64.b64encode(hashlib.sha256(SCROLL_JS.encode()).digest()).decode()
RESPONSIVE_HASH=base64.b64encode(hashlib.sha256(RESPONSIVE_JS.encode()).digest()).decode()
CONFIRM_JS="""(()=>{const d=document.getElementById('restart-confirmation');if(!d)return;try{if(typeof d.showModal==='function'){d.removeAttribute('open');d.showModal()}}catch(_){d.setAttribute('open','')}d.addEventListener('cancel',e=>{e.preventDefault();const f=d.querySelector('form.restart-cancel');if(f)f.requestSubmit()})})();"""
CONFIRM_HASH=base64.b64encode(hashlib.sha256(CONFIRM_JS.encode()).digest()).decode()
BATCH_JS="""(()=>{const master=document.getElementById('select-all-eligible'),info=document.getElementById('batch-selection-count');if(!info)return;const all=Array.from(document.querySelectorAll('input[type=checkbox][form="batch-selection"][name="selected"]')),eligible=all.filter(x=>x.dataset.batchEligible==='yes');const refresh=()=>{const n=eligible.filter(x=>x.checked).length;if(master){master.checked=eligible.length>0&&n===eligible.length;master.indeterminate=n>0&&n<eligible.length}info.textContent=all.filter(x=>x.checked).length+' selected · '+eligible.length+' latest selectable'};if(master)master.addEventListener('change',()=>{if(master.checked)all.forEach(x=>{x.checked=eligible.includes(x)});else eligible.forEach(x=>{x.checked=false});refresh()});all.forEach(x=>x.addEventListener('change',()=>{if(x.checked)all.filter(y=>y!==x&&x.dataset.domain&&y.dataset.domain===x.dataset.domain).forEach(y=>y.checked=false);refresh()}));refresh()})();"""
BATCH_HASH=base64.b64encode(hashlib.sha256(BATCH_JS.encode()).digest()).decode()
READINESS_JS="""(()=>{const read=()=>{const marker=document.getElementById('readiness-selection'),boxes=Array.from(document.querySelectorAll('input[type=checkbox][form="batch-selection"][name="selected"]'));let selected={};try{selected=JSON.parse(marker?.dataset?.selected||'{}')}catch(_){};if(boxes.length){selected={};for(const box of boxes)if(box.checked&&box.dataset.domain)selected[box.dataset.domain]=box.value}return selected};const widgets=Array.from(document.querySelectorAll('.update-readiness[data-model]'));const refresh=()=>{const selected=read();for(const widget of widgets){let model;try{model=JSON.parse(widget.dataset.model)}catch(_){continue}let issues=0,covered=0,major=0;model.rows.forEach((row,i)=>{const picked=row.kind!=='static'?selected[row.domain]:null;const ok=picked?row.cover.includes(picked):row.ok;if(!ok&&row.kind!=='consumer'){issues++;if(row.severity==='red')major++;}const matches=!!picked&&ok&&!row.ok;if(matches&&row.kind!=='consumer')covered++;const item=widget.querySelector('[data-readiness-row="'+i+'"]');if(item)item.hidden=row.kind==='consumer';const badge=widget.querySelector('[data-readiness-row="'+i+'"] .readiness-projection');if(!badge)return;badge.textContent=matches?'Covered by selection':picked&&ok?'Selected version matches':picked?'Selected version does not match':'';badge.className='readiness-projection '+(ok?'good':row.severity==='red'?'major':'warn')});const title=widget.querySelector('.readiness-title');if(title){title.textContent=major?'Major issue · review':issues?'Issue · review':covered?'Ready · requirement covered by selection':'Good to go';title.className='readiness-title '+(major?'major':issues?'warn':'good')}if(widget.dataset.primary==='yes'){const card=widget.closest('.release-card');if(card&&!card.classList.contains('card-blocked')){card.classList.remove('card-current','card-review','card-eligible','card-major');card.classList.add(major?'card-major':issues?'card-review':'card-eligible');const update=card.querySelector('[data-update-label]');if(update){update.classList.remove('good','warn','major');update.classList.add(major?'major':issues?'warn':'good')}}}}};document.querySelectorAll('input[type=checkbox][form="batch-selection"][name="selected"],#select-all-eligible').forEach(box=>box.addEventListener('change',refresh));refresh()})();"""
READINESS_HASH=base64.b64encode(hashlib.sha256(READINESS_JS.encode()).digest()).decode()
SELECTION_JS="""(()=>{const marker=document.getElementById('selection-context');if(!marker)return;const key='tofos-updater-selection:'+location.pathname,id=marker.dataset.identity,result=marker.dataset.result,feedback=document.getElementById('selection-return-status');const all=()=>Array.from(document.querySelectorAll('input[type=checkbox][form="batch-selection"][name="selected"]')).filter(x=>!x.disabled);const valid=typeof id==='string'&&/^[a-f0-9]{64}$/.test(id);try{let saved=null;try{saved=JSON.parse(sessionStorage.getItem(key))}catch(_){};const matches=valid&&saved&&saved.identity===id&&Array.isArray(saved.ids)&&saved.ids.length<=100&&saved.ids.every(x=>typeof x==='string');if((result==='refused'||result==='cancelled')&&matches){const selected=new Set(saved.ids),boxes=all();boxes.forEach(x=>{x.checked=selected.has(x.value)});const count=boxes.filter(x=>x.checked).length;if(feedback)feedback.textContent=count?'Restored '+count+' explicitly selected release'+(count===1?'':'s')+'. Review again when ready.':'No selected release is currently selectable. Review the component list.';sessionStorage.removeItem(key)}else if(result!=='review'||!matches){if(feedback&&saved&&(result==='refused'||result==='cancelled'))feedback.textContent='Previous selections were not restored because the catalogue, managed components, local files or verification changed. Select again after reviewing.';sessionStorage.removeItem(key)};document.addEventListener('submit',e=>{const form=e.target,button=e.submitter||(form&&typeof form.querySelector==='function'?form.querySelector('button[name=action]'):null),action=button?.name==='action'?button.value:'';if(action==='preview_selected'&&form?.id==='batch-selection'&&valid){const ids=all().filter(x=>x.checked).map(x=>x.value);if(ids.length<=100)sessionStorage.setItem(key,JSON.stringify({identity:id,ids}));else sessionStorage.removeItem(key)}else if(action!=='cancel')sessionStorage.removeItem(key)})}catch(_){}})();"""
SELECTION_HASH=base64.b64encode(hashlib.sha256(SELECTION_JS.encode()).digest()).decode()
COPY_JS="""(()=>{document.querySelectorAll('.copy-error-control').forEach(box=>{const button=box.querySelector('.copy-error-button'),text=box.querySelector('.copy-error-text'),feedback=box.querySelector('.copy-feedback');if(!button||!text||!feedback)return;let busy=false;const fallback=()=>{text.hidden=false;feedback.textContent='Clipboard not available. Use system Copy, or long-press the text to select and copy it.';try{text.focus({preventScroll:true});text.select();text.setSelectionRange(0,text.value.length)}catch(_){}};button.addEventListener('click',async event=>{event.preventDefault();if(busy)return;busy=true;try{if(!navigator.clipboard||typeof navigator.clipboard.writeText!=='function'){fallback();return}await navigator.clipboard.writeText(text.value);text.hidden=true;feedback.textContent='Copied error.'}catch(_){fallback()}finally{busy=false}})})})();"""
COPY_HASH=base64.b64encode(hashlib.sha256(COPY_JS.encode()).digest()).decode()
FILE_COPY_JS=COPY_JS.replace("copy-error","copy-file").replace("Copied error.","Copied file comparison.")
FILE_COPY_HASH=base64.b64encode(hashlib.sha256(FILE_COPY_JS.encode()).digest()).decode()
def dock_status(message,job_label,running,preview,j,scheduled,copy_error,selection_result,job_failed=False):
    """One presentation policy for every routine status. No transaction decisions."""
    j=j or {};phase=j.get("phase")
    if running:
        label=job_label or "Working"
        if label in ("Install selected releases","Restart HA","Rollback","Recover previous transaction","Automatic verification") and phase in ("PREPARING","PREPARED","SWAPPING","CHECKING","RESTART_REQUESTED","RESTART_ACCEPTED","RESTART_AMBIGUOUS","ROLLBACK_REQUIRED","ROLLING_BACK","RESTORED","ROLLBACK_RESTART_REQUESTED","ROLLBACK_RESTART_ACCEPTED"):
            label+=" · "+phase.replace("_"," ").title()
        return "running","Running",label,"The independent App continues if you leave this page."
    if copy_error or job_failed or selection_result in ("refused","recovery_refused") or message.startswith(("Safety block:","Operation failed")):
        return "error","Action needed",message.splitlines()[0] if message else "Check the details",message
    if preview:
        if preview.get("kind")=="apply":
            if preview.get("review_severity")=="red":return "error","Major issue · review warnings","",message
            if preview.get("review_severity")=="orange":return "waiting","Issue · review warnings","",message
            issues=preview.get("dependency_warnings") or preview.get("runtime_warnings") or any(any(row.get(k) for k in ("first_install","unconfigured_install","local_baseline","local_dependencies")) for row in preview.get("versions",[]))
            if preview.get("readiness_covered") and not preview.get("runtime_warnings") and not any(any(row.get(k) for k in ("first_install","unconfigured_install","local_baseline","local_dependencies")) for row in preview.get("versions",[])):
                return "success","Good to go · requirements covered","",message
            if issues:return "waiting","Issue · review warnings","",message
            return "success","Good to go","",message
        return "waiting","Review ready",job_label or "Review the exact plan",message
    if scheduled:return "waiting","Verifying","Waiting for runtime evidence",j.get("detail") or message
    if phase in ("DEGRADED","MANUAL_RECOVERY"):
        return "error","Recovery required",j.get("detail") or "Review installed version",message
    if phase=="RESTART_PENDING":return "waiting","Restart pending","Review or cancel the pending update",j.get("detail") or message
    if phase=="COMPLETED" and j.get("runtime_unverified"):
        return "waiting","Complete with warnings","Files verified; runtime not fully verified",j.get("detail") or message
    if phase=="COMPLETED" and (j.get("dependency_warnings") or j.get("functional_acceptance_pending") or j.get("activation_evidence") in ("TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN","OPERATOR_ACCEPTED_FILES_RESTART_UNCONFIRMED")):
        return "waiting","Complete with warnings","Files and versions verified; review warnings",j.get("detail") or message
    if phase=="ABORTED" and message in ("Completed","ABORTED"):
        return "error","Update stopped",job_label or "See transaction",j.get("detail") or message
    if phase=="ROLLED_BACK" and message in ("Completed","ROLLED_BACK"):
        return "waiting","Rolled back",job_label or "Original files restored",j.get("detail") or message
    if selection_result=="cancelled":return "idle","Cancelled","No files changed",message
    if job_label or message.startswith(("Management selection saved","Release files verified")) or phase=="COMPLETED":
        return "success","Complete",job_label or "Update complete",message
    return "idle","Ready","Sync catalogue",message

def dock_html(status,copy_error,j):
    tone,title,subtitle,message=status
    detail=j.get("detail") if isinstance(j,dict) else None
    copy=copy_error or transaction_copy_text(j)
    return ('<aside id="job-status-dock" class="job-dock dock-'+esc(tone)+'" aria-label="Updater job status">'
            '<details id="job-status-details"><summary><span class="dock-text" role="status" aria-live="polite">'
            '<strong class="dock-title">'+esc(title)+'</strong><span class="dock-subtitle">'+esc(subtitle)+'</span></span>'
            '<span class="dock-details-label">Details</span></summary>'
            +'<div class="dock-expanded"><p>'+esc(message)+'</p>'
            +('<p class="muted">'+esc(detail)+'</p>' if detail and detail!=message else '')
            +copy_error_html(copy)+'<p class="muted">Full transaction history is in Status and output.</p></div></details>'
            +('<div class="dock-progress" aria-label="Job in progress"></div>' if tone=="running" else '')+'</aside>')

class Controller:
    def __init__(self,engine):
        self.engine=engine;self.csrf=secrets.token_urlsafe(32);self.guard=threading.RLock()
        self.running=False;self.job_label=None;self.job_failed=False;self.message="Sync to read your private release catalogue.";self.copy_error=None;self.selection_result="";self.selection_epoch=secrets.token_hex(16)
        self.preview=None;self.preview_token=None;self.preview_at=0;self.verified={};self.readiness_cache=None
        self.view={"catalogue":None,"core_version":None,"core_health":"UNKNOWN","apply_enabled":engine.enable_apply,"releases":[],"journal":None}
    def _refresh(self):
        if self.engine.catalogue is not None:
            self.engine.refresh_inventory()
        self.view=self.engine.view()
    def _invalidate(self):
        self.preview=None;self.preview_token=None;self.copy_error=None;self.selection_result="";self.job_failed=False
    def background(self,fn,label="Working"):
        with self.guard:
            require(not self.running,"JOB_BUSY")
            self.running=True;self._invalidate();self.job_label=label;self.job_failed=False;self.selection_epoch=secrets.token_hex(16)
        def job():
            refreshed=False
            try:
                result=fn()
                if label=="Sync catalogue":
                    with self.guard:self.job_label="Checking dependency and runtime warnings"
                    self._readiness(force=True)
                with self.guard:
                    if isinstance(result,dict) and result.get("status")=="VERIFIED_DOWNLOAD_ONLY":
                        self.verified[result["id"]]=result
                        self.message="Release files verified — not installed ("+str(result["files"])+" files)"
                    else:self.message=str(result.get("status") or result.get("phase") or "Completed") if isinstance(result,dict) else "Completed"
                    if label=="Sync catalogue":self.view=self.engine.view();self.job_label=label
                    else:self._refresh()
                    refreshed=True
            except Rejected as e:
                with self.guard:
                    self.copy_error=review_copy_text(e);self.message=self.copy_error or explain_rejection(e);self.job_failed=True
            except Exception:
                with self.guard:self.message="Operation failed; inspect persistent transaction status. No automatic retry.";self.job_failed=True
            finally:
                with self.guard:
                    self.running=False
                    if not refreshed:
                        try:self._refresh()
                        except Exception:pass
        threading.Thread(target=job,daemon=False).start()
    def automatic_recheck_tick(self):
        # Recheck independently of browser. Never invalidate an operator review.
        with self.guard:
            if self.running or self.preview is not None:return False
            try:
                if not self.engine.automatic_verification_due():return False
                self.background(self.engine.automatic_recheck,"Automatic verification")
                return True
            except (Rejected,OSError):return False
    def automatic_recheck_loop(self):
        while True:
            self.automatic_recheck_tick()
            time.sleep(AUTO_RECHECK_INTERVAL)
    def _readiness(self,force=False):
        if not self.engine.catalogue:return {}
        entries=self.engine.entries;installed=self.engine.installed;core=self.engine.core
        ids=[i for i,e in entries.items() if not operator_eligibility(e,installed.get(e["domain"],{}),core)]
        key=hash_bytes(canonical([self.engine.catalogue,self.selection_epoch,sorted(ids),{d:(r.get("installed_version"),r.get("fingerprint")) for d,r in installed.items()}]))
        now=time.monotonic()
        cached=self.readiness_cache
        if cached and cached[0]==key and now-cached[1]<60:return cached[2]
        if self.running and not force:
            return cached[2] if cached and cached[0]==key else {}
        try:
            sup=self.engine.supervisor
            if callable(getattr(sup,"card_runtime_services",None)) and ids:
                state,cfg=sup.health()
                services=sup.card_runtime_services() if state=="RUNNING" else None
                warnings=self.engine._operator_runtime_warnings(ids,installed,cfg,state,services_snapshot=services)
            else:warnings=self.engine._operator_runtime_warnings(ids,installed)
        except Exception:
            domains={entries[i]["domain"] for i in ids}|{dep["domain"] for i in ids for dep in entries[i]["dependencies"]}
            warnings={d:"Runtime check unavailable" for d in domains}
        model=operator_readiness(entries,installed,core,warnings)
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        for item in model.values():item["checked_at"]=stamp
        self.readiness_cache=(key,now,model)
        return model

    def _selection_context(self,v,inventory_fresh):
        if not inventory_fresh or not v.get("catalogue") or not v.get("apply_enabled"):return ""
        batch_ids=sorted(r["id"] for r in v.get("releases",[]) if not r["reasons"])
        if not batch_ids:return ""
        inv=inventory_return_identity(self.engine.installed)
        try:fresh_core=self.engine.supervisor.core_version()
        except (Rejected,OSError):fresh_core=None
        if inv is None or not fresh_core or fresh_core!=v.get("core_version"):return ""
        return hash_bytes(canonical({"catalogue":v["catalogue"],"managed":v.get("selection_digest"),"core":fresh_core,"epoch":self.selection_epoch,"inventory":inv,"discovered":[(d.get("domain"),d.get("version")) for d in v.get("discovered",[])],"selectable":batch_ids}))

    def post(self,params):
        with self.guard:
            csrf=params.get("csrf",[""])
            require(len(csrf)==1 and hmac.compare_digest(csrf[0],self.csrf),"CSRF_INVALID")
            action=params.get("action",[""])
            require(len(action)==1,"ACTION_INVALID");action=action[0]
            if action in ("preview_pending_restart_status","preview_pending_restart_top"):action="preview_pending_restart"
            require(not self.running,"JOB_BUSY")
            if action=="sync":
                self.verified.clear()
                def sync_pending():
                    v=self.engine.sync()
                    j=v.get("journal")
                    if j and j.get("phase")=="RESTART_PENDING":return self.engine.pending_status()
                    return v
                self.background(sync_pending,"Sync catalogue");return
            if action=="manage":
                digest=params.get("catalogue_digest",[]); selection=params.get("selection_digest",[])
                require(len(digest)==1 and len(selection)==1,"STALE_CATALOGUE_SELECTION")
                self.engine.set_managed_domains(params.get("managed",[]),digest[0],selection[0])
                self._invalidate();self.selection_epoch=secrets.token_hex(16);self.view=self.engine.view()
                self.job_label="Save managed components";self.job_failed=False;self.message="Management selection saved. No components installed, and no Core restart."
                return
            if action=="download":
                ids=params.get("id",[])
                require(len(ids)==1,"ONE_DOWNLOAD_AT_A_TIME")
                self.background(lambda:self.engine.download_only(ids[0]),"Verify release files");return
            if action=="preview_recovery":
                self._invalidate()
                self.job_label="Review recovery";self.preview=self.engine.recovery_preview()
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Exact files verified; review remaining restart/runtime warnings." if self.preview["kind"]=="keep_files_warning" else "Evidence verified. Review and accept the exact installed version without restarting.";return
            if action=="preview_keep_degraded":
                self._invalidate()
                self.job_label="Review installed version";self.preview={"kind":"keep",**self.engine.degraded_preview()}
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Review installed version and functional status before keeping files.";return
            if action=="check_pending":
                self.background(self.engine.pending_status,"Check pending update");return
            if action in ("preview_pending_restart","preview_pending_cancel"):
                self._invalidate()
                pending_action="restart" if action=="preview_pending_restart" else "cancel"
                self.job_label="Review restart" if pending_action=="restart" else "Review cancellation"
                self.preview={"kind":"pending",**self.engine.pending_preview(pending_action)}
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Review the exact pending action before confirming.";return
            if action in ("preview_all","preview_selected","preview_group","preview_rollback"):
                self._invalidate()
                choice=params.get("auto_restart",[])
                require(choice in ([],["yes"]),"RESTART_POLICY_INVALID")
                auto_restart=choice==["yes"]
                self.job_label="Review rollback" if action=="preview_rollback" else "Review selected releases"
                if action=="preview_rollback":
                    preview=self.engine.rollback_preview()
                    self.preview={"kind":"rollback",**preview}
                else:
                    ids=params.get("selected",[])
                    if action=="preview_all":
                        self.engine.refresh_inventory()
                        ids=operator_choices(self.engine.entries,self.engine.installed,self.engine.core)
                        require(bool(ids),"NO_AUTOMATIC_BATCH_AVAILABLE")
                    if action=="preview_group":
                        name=params.get("install_group",[]);token=params.get("group_identity",[])
                        require(not auto_restart and len(name)==1 and len(token)==1,"GROUP_SELECTION_CHANGED")
                        self.engine.refresh_inventory()
                        context=self._selection_context(self.engine.view(),True)
                        groups=compatible_catalogue_groups(self.engine.entries,self.engine.installed,self.engine.core)
                        expected=groups.get(name[0],[])
                        require(bool(context) and token==[context] and bool(expected) and len(ids)==len(set(ids)) and set(ids)==set(expected),"GROUP_SELECTION_CHANGED")
                        ids=expected;original_inv=inventory_return_identity(self.engine.installed)
                    if not ids:
                        self.message="No updates selected.";self.job_label=None;return
                    preview=self.engine.preview(ids,auto_restart=auto_restart,operator_selected=True)
                    if action=="preview_all":require(set(preview["ids"])==set(ids),"BATCH_SELECTION_CHANGED_REVIEW")
                    if action=="preview_group":require(set(preview["ids"])==set(ids) and inventory_return_identity(preview["installed"])==original_inv and preview["core"]==self.engine.core,"GROUP_SELECTION_CHANGED")
                    self.preview={"kind":"apply",**preview}
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Review the exact plan before confirming."
                return
            if action=="confirm":
                values=params.get("confirmation",[])
                require(self.preview is not None and self.preview_token is not None and len(values)==1 and hmac.compare_digest(values[0],self.preview_token) and time.monotonic()-self.preview_at<300,"PLAN_EXPIRED")
                p=self.preview
                # The final submitted checkbox is the operator's restart choice.
                # Bind only that boolean to the original exact reviewed plan. The
                # engine still recomputes the complete hash before touching files.
                if "restart_choice_reviewed" in params:
                    require(p["kind"]=="apply" and params["restart_choice_reviewed"]==["yes"],"RESTART_POLICY_INVALID")
                    choice=params.get("auto_restart",[])
                    require(choice in ([],["yes"]),"RESTART_POLICY_INVALID")
                    auto_restart=choice==["yes"]
                    manual=any(x.get("first_install") or x.get("unconfigured_install") or x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"])
                    require(p.get("operator_selected") or not auto_restart or not manual,"RESTART_POLICY_INVALID")
                    payload={k:v for k,v in p.items() if k not in ("kind","plan_hash","runtime_warnings")}
                    require(hash_bytes(canonical(payload))==p["plan_hash"],"STALE_OR_EMPTY_PLAN")
                    payload["auto_restart"]=auto_restart
                    p={**payload,"kind":"apply","plan_hash":hash_bytes(canonical(payload))}
                else:
                    require("auto_restart" not in params,"RESTART_POLICY_INVALID")
                self._invalidate()
                if p["kind"]=="keep":self.background(lambda:self.engine.keep_degraded(p["plan_hash"]),"Accept verified installation")
                elif p["kind"]=="keep_files_warning":self.background(lambda:self.engine.keep_files_warning(p["plan_hash"]),"Keep files with warnings")
                elif p["kind"]=="restore_accept":self.background(lambda:self.engine.accept_restored_originals(p["plan_hash"]),"Accept restored originals")
                elif p["kind"]=="rollback":self.background(lambda:self.engine.rollback(p["plan_hash"]),"Rollback")
                elif p["kind"]=="pending":self.background(lambda:self.engine.pending_action(p["plan_hash"],p["action"]),"Restart HA" if p["action"]=="restart" else "Cancel pending update")
                else:self.background(lambda:self.engine.apply(p["plan_hash"],p["ids"],auto_restart=p["auto_restart"],operator_selected=p.get("operator_selected",False)),"Install selected releases")
                return
            if action=="cancel":
                self._invalidate();self.job_failed=False;self.selection_result="cancelled";self.job_label=None;self.message="Preview cancelled. No files were changed.";return
            raise Rejected("ACTION_INVALID")
    def render(self):
        with self.guard:
            inventory_fresh=False
            try:
                if not self.running and self.engine.catalogue is not None:
                    self.engine.refresh_inventory()
                    inventory_fresh=True
                self.view=self.engine.view()
            except Exception:inventory_fresh=False
            v=self.view;j=v.get("journal")
            clear_for_update=not j or (j.get("phase") in ("COMPLETED","ABORTED","ROLLED_BACK") and not (j.get("trial")=="CANARY" and j.get("phase")=="COMPLETED"))
            phase=(j or {}).get("phase")
            av=(j or {}).get("automatic_verification") or {}
            if not isinstance(av,dict):av={}
            try:scheduled=bool(j and self.engine.enable_apply and not self.preview and (av.get("status")=="WAITING" or self.engine.automatic_verification_due()))
            except (Rejected,OSError):scheduled=False
            display_message=self.message
            if not clear_for_update and self.message in ("Completed",phase):
                display_message="Job finished. Transaction remains "+str(phase)+"; review the selection lock below."
            csrf='<input type="hidden" name="csrf" value="'+esc(self.csrf)+'">'
            restart_choice='<label><input type="checkbox" name="auto_restart" value="yes"> Restart HA automatically after installing</label><small class="muted">Unchecked: restart manually.</small>'
            def form(action,label,content="",secondary=False):
                return '<form method="post" action="">'+csrf+content+'<button '+('class="secondary" ' if secondary else '')+'name="action" value="'+esc(action)+'">'+esc(label)+'</button></form>'
            s=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>TOFOS Updater</title><style>',CSS,'</style>']
            if self.running:s.append('<meta http-equiv="refresh" content="4">')
            elif scheduled:s.append('<meta http-equiv="refresh" content="15">')
            s.append('</head><body><main><h1>TOFOS Updater · V1.41</h1><p class="muted">Private, version-pinned custom components</p><div class="layout"><section class="inventory">')
            s.append('<div class="panel"><b>Core:</b> '+esc(v.get("core_version") or "Not checked")+' · <span class="'+('good' if v.get("core_health")=="RUNNING" else "warn")+'">'+esc(v.get("core_health"))+'</span><br><b>Mode:</b> '+('Writes enabled; approved releases only' if v.get("apply_enabled") else '<span class="warn">Read-only / file verification</span>'))
            if not self.running:
                s.append(form("sync","Sync catalogue"))
            if not clear_for_update:
                guidance={
                    "DEGRADED":"The previous update has not been fully verified. Review installed versions and health before keeping files or considering rollback. A recheck does not require another restart.",
                    "RESTART_PENDING":"Files are installed; activation and verification are pending. Review the pending restart or cancel the staged update before selecting more components.",
                    "MANUAL_RECOVERY":"Review and unlock only if the original files and running versions have already been restored and can be verified. Otherwise retain backups and inspect the error; no force reset. Do not force another restart or update.",
                }.get(phase,"An unresolved transaction is active. Wait for it to finish or review the recovery details before selecting more components.")
                if scheduled:guidance="Waiting for Core and component verification. Automatic read-only rechecks continue; no additional restart."
                if phase=="RESTART_PENDING" and str((j or {}).get("detail","")).startswith("Dependency review required"):
                    guidance="A dependency review is outstanding. Resolve the reported dependency or cancel the pending update before attempting restart."
                s.append('<div class="selection-lock restart-banner" id="shared-transaction-actions" role="alert"><b>Update selection locked · '+esc(phase)+'</b><p>'+esc(guidance)+'</p><p>Batch and management checkboxes are unavailable until this transaction is resolved.</p>'+copy_error_html(transaction_copy_text(j)))
                if av and av.get("status") in ("WAITING","BLOCKED","EXHAUSTED"):
                    reason=av.get("reason")
                    if not isinstance(reason,str) or len(reason)>180 or not re.fullmatch(r"[A-Z0-9_]+(?::[a-z0-9_]+)?(?::[A-Z0-9_]+)?",reason):reason="NOT_VERIFIED"
                    attempts=av.get("attempts",0)
                    if type(attempts) is not int or not 0<=attempts<=AUTO_RECHECK_LIMIT:attempts=0
                    msg="Verification "+str(av.get("status"))+" · check "+str(attempts)+" / "+str(AUTO_RECHECK_LIMIT)+" · "+reason
                    s.append('<p role="status" class="'+('muted' if scheduled else 'warn')+'">'+esc(msg)+'</p>'+copy_error_html(msg))
                if self.selection_result=="recovery_refused" or (self.copy_error and not self.running and not self.preview):
                    s.append('<div id="preview-selection-refused" class="preview-selection-refused message" role="alert" tabindex="-1"><b>Recovery review not completed</b><p>'+esc(display_message)+'</p><p>No installed files or restart state were changed.</p>'+copy_error_html(self.copy_error)+'</div>')
                if not self.running and not self.preview and j.get("trial")!="CANARY" and v.get("apply_enabled"):
                    if phase in ("DEGRADED","MANUAL_RECOVERY"):
                        s.append(form("preview_recovery","Review & unlock (no restart)"))
                        if phase=="DEGRADED":
                            s.append(form("preview_keep_degraded","Review installed version",secondary=True))
                            s.append(form("preview_rollback","Preview rollback of last update",secondary=True))
                    elif phase=="RESTART_PENDING":
                        s.append(form("preview_pending_restart_top","Restart HA"))
                        s.append(form("check_pending","Check pending status",secondary=True))
                        s.append(form("preview_pending_cancel","Cancel pending update",secondary=True))
                s.append('</div>')
            s.append('</div>')
            grouped={}
            ui_releases=[]
            for r in v.get("releases",[]):
                r=dict(r)
                r["reasons"]=[x for x in r["reasons"] if x not in ("RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED","UPDATER_UPDATE_REQUIRED","HA_VERSION_NOT_VERIFIED")]
                ui_releases.append(r);grouped.setdefault(r["domain"],[]).append(r)
            def sorted_releases(rows):
                return sorted(rows,key=lambda r:version(r["version"]),reverse=True)
            def newest(rows):
                ordered=sorted_releases(rows)
                return next((r for r in ordered if r["status"]!="withdrawn"),ordered[0])
            def release_kind(r):
                if r["relationship"]=="Up to date (files verified)":return "current"
                if r["status"]=="withdrawn":return "current"
                if r["reasons"]:return "current"
                return "eligible"
            def card_kind(rows):
                latest=newest(rows)
                if latest["relationship"]=="Newer release available" and latest["status"]!="withdrawn":
                    kinds={release_kind(r) for r in rows if r["status"]!="withdrawn" and r["relationship"]=="Newer release available"}
                    return "eligible" if "eligible" in kinds else "current"
                if latest.get("local_state")=="ABSENT" and not latest["reasons"]:return "review"
                return "current" if latest["relationship"]=="Up to date (files verified)" else "review" if latest["relationship"]=="Version matches; files not verified" else "current"
            def relationship_label(r):
                kind=release_kind(r)
                newer=r["relationship"]=="Newer release available" and r["status"]!="withdrawn"
                if newer:
                    icon,label={"eligible":("⬆","Eligible to review"),"review":("◐","Explicit review required"),"blocked":("–","Not selectable")}.get(kind,("–","Unavailable"))
                    if not r["reasons"]:
                        model=readiness.get(r["id"])
                        colour={"green":"good","orange":"warn","red":"major"}[project_readiness(model,projected_selection)["severity"]] if model else "muted"
                        return '<b class="release-status update-available '+colour+'" data-update-label="yes"><span aria-hidden="true">⬆</span> Update available · '+esc(r["available_label"])+'</b>'
                    return '<b class="release-status status-current"><span aria-hidden="true">–</span> Newer release available · Unavailable</b>' 
                if r["relationship"]=="Up to date (files verified)":
                    return '<b class="release-status status-current"><span aria-hidden="true">✓</span> '+esc(r["relationship"])+'</b>'
                return '<b>'+esc(r["relationship"])+'</b>'
            discovered={r["domain"]:r for r in v.get("discovered",[])}
            selected=set(v.get("managed_domains",[]));selectable=set(v.get("selectable_domains",[]))
            file_reports={r["domain"]:r for r in v.get("file_reports",[])}
            manage=['<h2>Managed components</h2><div class="panel">']
            if not grouped:manage.append('<p>Sync catalogue to discover manageable components.</p>')
            elif not self.running and clear_for_update:
                choices=[]
                for d,rows in sorted(grouped.items()):
                    if d not in selectable:continue
                    latest=next(r for r in sorted_releases(rows) if r["status"]!="withdrawn")
                    name=discovered.get(d,{}).get("name") or latest["name"]
                    chosen=' checked' if d in selected else ''
                    choices.append('<label><input type="checkbox" name="managed" value="'+esc(d)+'"'+chosen+'> '+esc(name)+' <small class="muted">· '+esc(latest["installed_label"] or "Not installed / unknown")+'</small></label>')
                if choices and v.get("catalogue"):
                    content='<input type="hidden" name="catalogue_digest" value="'+esc(v["catalogue"]["digest"])+'"><input type="hidden" name="selection_digest" value="'+esc(v["selection_digest"])+'">'+''.join(choices)
                    manage.append('<p>Tick the TOFOS components this updater may manage. This is not approval to install updates.</p>')
                    manage.append(form("manage","Save managed components",content))
            elif grouped:manage.append('<p class="warn">Management selection is locked until the active transaction is resolved.</p>')
            manage.append('</div>')
            s.append('<h2>Component releases</h2><div class="panel">')
            if not grouped:s.append('<p>No catalogue loaded yet.</p>')
            auto_ids=set(operator_choices(self.engine.entries,self.engine.installed,self.engine.core)) if self.engine.catalogue is not None else set()
            individual={};excluded={}
            p=self.preview if not self.running else None
            readiness=self._readiness()
            projected_selection={self.engine.entries[i]["domain"]:i for i in (p.get("ids",[]) if p and p.get("kind")=="apply" else []) if i in self.engine.entries}
            review_models={}
            if p and p.get("kind")=="apply":
                review_models=operator_readiness(self.engine.entries,p["installed"],p["core"],p.get("runtime_warnings",{}))
                readiness={**readiness,**{i:review_models[i] for i in p["ids"] if i in review_models}}

            s.append('<span id="readiness-selection" data-selected="'+esc(json.dumps(projected_selection,separators=(",",":")))+'" hidden></span>')
            batch_available=not self.running and v.get("apply_enabled") and clear_for_update and not p
            batch_rows=[r for r in ui_releases if not r["reasons"]]
            # Browser return identity is not approval or a plan hash.
            identity=self._selection_context(v,inventory_fresh) if clear_for_update else ""
            selection_result="review" if p and p.get("kind")=="apply" else self.selection_result
            s.append('<span id="selection-context" data-identity="'+esc(identity)+'" data-result="'+esc(selection_result)+'" hidden></span>')
            refusal_markup=('<div id="preview-selection-refused" class="preview-selection-refused message" role="alert" tabindex="-1"><b>Selection not previewed</b><p>'+esc(display_message)+'</p><p>No update was applied. Review the reason, adjust your selections if needed, and preview again.</p>'+copy_error_html(self.copy_error)+'</div>') if self.selection_result=="refused" else ""
            return_feedback='<p id="selection-return-status" class="muted" role="status" aria-live="polite">If selections were not restored, review the component list and select again.</p>' if self.selection_result in ("refused","cancelled") else ""
            if batch_available and batch_rows:
                s.append('<div class="panel batch-controls" id="batch-controls"><h2>Review selected releases together</h2><p class="muted">Select updates, then review compatibility together.</p>')
                if auto_ids:
                    s.append('<label class="batch-master"><input id="select-all-eligible" type="checkbox" aria-describedby="batch-selection-help"> Select all latest updates</label><p id="batch-selection-help" class="muted batch-note">Selects '+str(len(auto_ids))+' latest selectable releases. Review exactly these selections before confirming; no files are changed.</p><p id="batch-selection-count" class="muted batch-count" aria-live="polite">0 selected · '+str(len(auto_ids))+' latest selectable</p>')
                else:s.append('<p class="muted">Select individual releases to review.</p><p id="batch-selection-count" class="muted batch-count" aria-live="polite">0 selected · 0 latest selectable</p>')
                if refusal_markup:s.append(refusal_markup)
                if return_feedback:s.append(return_feedback)
                s.append(form("preview_selected","Preview selected",secondary=False).replace('<form method="post"','<form id="batch-selection" method="post"',1))
                if auto_ids:
                    s.append(form("preview_all","Preview Update All",secondary=True))
                if identity:
                    for name,ids in sorted(compatible_catalogue_groups(self.engine.entries,self.engine.installed,self.engine.core).items()):
                        s.append('<div class="panel group-preview"><h3>Optional update group</h3><p class="muted">'+esc(name)+'</p><ul>'+''.join('<li>'+esc(self.engine.entries[i]["name"])+' · '+esc(self.engine.entries[i]["release_label"])+'</li>' for i in ids)+'</ul><p>Review these exact releases together. Nothing is installed without confirmation.</p>')
                        hidden='<input type="hidden" name="install_group" value="'+esc(name)+'"><input type="hidden" name="group_identity" value="'+esc(identity)+'">'+''.join('<input type="hidden" name="selected" value="'+esc(i)+'">' for i in ids)
                        s.append(form("preview_group","Review compatible group",hidden,True)+'</div>')
                s.append('</div>')
            elif refusal_markup or return_feedback:s.append(refusal_markup+return_feedback)
            def single_card(versions):
                domains={item.get("domain") for item in (versions or [])}
                return next(iter(domains)) if len(domains)==1 and next(iter(domains)) in grouped else None
            review_card=single_card(p.get("versions")) if p and p["kind"]=="apply" else None
            transaction_card=single_card(j.get("versions")) if j else None
            pending=bool(j and j.get("phase")=="RESTART_PENDING")
            rollback_domains={x["domain"] for x in (j or {}).get("versions",[]) if x.get("domain")}
            rollback_reselect=bool(j and j.get("phase")=="COMPLETED" and j.get("trial")!="CANARY" and not rollback_domains<=selected)
            rollback_available=bool(j and j.get("phase") in ("COMPLETED","DEGRADED") and j.get("trial")!="CANARY" and v.get("apply_enabled") and not rollback_reselect)
            def transaction_actions():
                if self.running or p or not clear_for_update:return ""
                out=""
                if pending:
                    out+=form("check_pending","Check pending status",secondary=True)
                    if j.get("trial")!="CANARY" and v.get("apply_enabled"):
                        out=form("preview_pending_restart","Restart HA")+form("preview_pending_cancel","Cancel pending update",secondary=True)+out
                elif rollback_available:
                    if j.get("phase")=="DEGRADED":out=form("preview_keep_degraded","Review installed version",secondary=True)
                    out+=form("preview_rollback","Preview rollback of last update",secondary=True)
                return '<div class="cc-action">'+out+'</div>' if out else ""
            def render_review():
                if not p:return
                s.append('<div class="panel inline-review" id="exact-plan-review" tabindex="-1" data-review-kind="'+esc(p["kind"])+'"><h2>Review '+esc(p["kind"])+' plan</h2>')
                if p["kind"]=="apply":
                    controlled=any(x.get("first_install") or x.get("unconfigured_install") or x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"])
                    unresolved={};warning_domains=set();major_domains=set();consumer_impacts={}
                    for item in p["versions"]:
                        d=item["domain"];model=review_models.get(d+"@"+str(item["to"]))
                        if model:
                            result=project_readiness(model,projected_selection)
                            for row,st in zip(model["rows"],result["rows"]):
                                if st["state"]!="issue":continue
                                affected=row["domain"] if row["kind"]=="consumer" else d
                                unresolved.setdefault(affected,[]).append(row["text"])
                                warning_domains.add(affected)
                                if row["kind"]=="consumer":consumer_impacts.setdefault(affected,[]).append(row["text"])
                                elif st["severity"]=="red":major_domains.add(d)
                        if any(item.get(k) for k in ("first_install","unconfigured_install","local_dependencies")):
                            warning_domains.add(d);unresolved.setdefault(d,[]).append("Setup or local dependency review required")
                    if controlled:s.append('<p class="warn">Review local differences or setup requirements.</p>')
                if p["kind"]=="apply":
                    if p.get("dependency_warnings") or p.get("runtime_warnings"):s.append('<details class="review-compatibility"><summary>Compatibility details</summary>')
                    for warning in p.get("dependency_warnings",[]):
                        reason=warning.get("reason","selected or installed")
                        covered=False
                        if reason=="Current installed dependency differs":
                            detail="Currently installed provider: "+str(warning["observed"] or "not installed")+"."
                            covered=warning.get("selected_provider") in warning["accepted"]
                        elif reason=="Currently installed consumer declares a different dependency":
                            detail="Selected provider: "+str(warning["observed"] or "unknown")+"."
                            consumer_target=self.engine.entries.get(projected_selection.get(warning["consumer"]),{})
                            edges=[x for x in consumer_target.get("dependencies",[]) if x["domain"]==warning["provider"]]
                            covered=bool(edges) and all(warning.get("selected_provider") in dependency_versions(x) for x in edges)
                        else:detail=reason+": "+str(warning["observed"] or "absent")+"."
                        s.append('<p class="'+('muted' if covered else 'warn')+'"><b>Dependency warning:</b> '+esc(warning["consumer"])+' declares '+esc(warning["provider"])+' '+esc("/".join(warning["accepted"]) or "unverified")+' · '+esc(detail)+(' Selected provider: '+esc(warning["selected_provider"])+'.' if warning.get("selected_provider") and reason!="Currently installed consumer declares a different dependency" else '')+(' Selected consumer: '+esc(warning["selected_consumer"])+'.' if warning.get("selected_consumer") else '')+(' <b class="good">Covered by selection (declared versions).</b>' if covered else '')+'</p>')
                    for domain,warning in p.get("runtime_warnings",{}).items():
                        s.append('<p class="warn"><b>'+esc(domain)+'</b>: runtime health/identity warning '+esc(warning)+'.</p>')
                    if p.get("dependency_warnings") or p.get("runtime_warnings"):s.append('</details>')
                technical='<pre>'+rowtext({k:p[k] for k in p if k in ("versions","core","plan_hash","action","ids","probes","activation_evidence")})+'</pre>'
                if p["kind"]=="apply":
                    removed=sum(sum(not is_cache(path) for path in x.get("removed",[])) for x in p["versions"])
                    if removed:s.append('<p class="warn">'+esc(removed)+' non-cache file'+('s' if removed!=1 else '')+' will be removed; expand exact plan for filenames.</p>')
                    s.append('<details class="review-technical"'+(' open' if controlled else '')+'><summary>Exact plan and technical details</summary>'+technical+'</details>')
                else:s.append(technical)
                if p["kind"]=="apply":
                    choice=restart_choice.replace('value="yes">','value="yes" checked>') if p["auto_restart"] else restart_choice
                    ids=''.join('<input type="hidden" name="selected" value="'+esc(i)+'">' for i in p["ids"])
                    first=[x.get("first_install") or x.get("unconfigured_install") for x in p["versions"] if x.get("first_install") or x.get("unconfigured_install")]
                    if first:
                        s.append('<p class="warn">First installation requires setup after restart.</p>')
                        for x in p["versions"]:
                            spec=x.get("first_install") or x.get("unconfigured_install")
                            if spec:s.append('<p class="warn"><b>'+esc(x["domain"])+'</b>: '+esc(spec["post_install"])+'</p>')
                    elif any(x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"]):
                        s.append('<p class="warn">Local files differ; originals will be backed up.</p>')

                elif p["kind"]=="pending":s.append('<p>'+('Restart HA once after rechecking pending files and configuration.' if p["action"]=="restart" else 'Restore verified original files without a restart if original runtime is still verified.')+'</p>')
                elif p["kind"]=="restore_accept":
                    s.append('<p class="good"><b>Original files and running versions verified.</b> Accepting records the restored baseline and unlocks selection, without moving files or restarting. Backups and journal are retained.</p>')
                elif p["kind"]=="keep_files_warning":
                    s.append('<p class="warn"><b>Exact installed files and backup verified.</b> Runtime or restart identity remains unconfirmed. Accept and unlock without changing anything or restarting. This does not confirm that the new version is running.</p>')
                elif p["kind"]=="keep":
                    s.append('<p class="warn">Keep the verified installed files without another restart. Any NOT_READY status remains a functional issue; this will not claim that the integration is healthy. Exact backups remain intact.</p>')
                    if str(p.get("activation_evidence","")).startswith("DAIKIN_POST_SETUP_VERIFIED_"):s.append('<p class="good">Daikin exact files and disconnected read-only configuration entry verified. Keep this setup without restarting. Physical commissioning remains separate; no successful restart acknowledgement is invented.</p>')
                    if p.get("activation_evidence")=="TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN":s.append('<p class="warn">Restart acknowledgement was uncertain. Every distinct target runtime is now verified; the original versions are ruled out. Keeping files records this evidence, not a successful restart acknowledgement.</p>')
                else:s.append('<p>Restore verified backup and request one normal Core restart.</p>')
                if p["kind"]!="apply":s.append('<p>The bridge, MQTT, SQL data, automations and HA configuration are not changed by this installer.</p>')
                if p["kind"]=="apply":
                    s.append(reviewed_versions_html(p["versions"],self.engine.entries,warning_domains,major_domains))
                    outside={d:rows for d,rows in consumer_impacts.items() if d not in projected_selection}
                    if outside:
                        s.append('<section class="review-versions" id="review-consumer-impact"><h3>Installed consumers affected</h3><ul>')
                        for d in sorted(outside):
                            s.append('<li class="review-row-orange"><span class="review-version-name">'+esc(d)+'</span><span class="warn">⚠ Compatibility issue</span></li>')
                        s.append('</ul></section>')
                trial_rollback=p["kind"]=="rollback" and j and j.get("trial")=="CANARY"
                can_confirm=bool(v.get("apply_enabled") and not trial_rollback and (p["kind"]=="rollback" or p.get("ids")))
                if p["kind"]=="keep":can_confirm=bool(j and j.get("phase")=="DEGRADED" and v.get("apply_enabled"))
                if p["kind"]=="keep_files_warning":can_confirm=bool(j and j.get("phase") in ("DEGRADED","MANUAL_RECOVERY") and v.get("apply_enabled"))
                if p["kind"]=="restore_accept":can_confirm=bool(j and j.get("phase") in ("DEGRADED","MANUAL_RECOVERY") and v.get("apply_enabled"))
                if p["kind"]=="pending":can_confirm=bool(j and j.get("trial")!="CANARY" and v.get("apply_enabled"))
                if can_confirm and p["kind"]=="pending" and p["action"]=="restart":
                    s.append('<dialog open class="restart-confirmation" id="restart-confirmation" aria-labelledby="restart-question"><h2 id="restart-question">Restart Home Assistant now?</h2><p>Home Assistant will briefly go offline. The exact pending files and configuration are checked again before restart.</p>')
                    s.append(form("cancel","Cancel",secondary=True).replace('<form method="post"','<form class="restart-cancel" method="post"',1))
                    s.append(form("confirm","Restart HA now",'<input type="hidden" name="confirmation" value="'+esc(self.preview_token)+'">'))
                    s.append('</dialog>')
                else:
                    if can_confirm:
                        label="Accept restored originals & unlock" if p["kind"]=="restore_accept" else "Keep files with warnings & unlock" if p["kind"]=="keep_files_warning" else "Keep installed files" if p["kind"]=="keep" else "Confirm install" if p["kind"]=="apply" and any(x.get("original_absent") for x in p["versions"]) else "Confirm exact plan"
                        content='<input type="hidden" name="confirmation" value="'+esc(self.preview_token)+'">'
                        if p["kind"]=="apply":
                            manual=any(x.get("first_install") or x.get("unconfigured_install") or x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"])
                            content+='<input type="hidden" name="restart_choice_reviewed" value="yes">'
                            if p.get("operator_selected") or not manual:content+=choice
                            else:
                                content+='<p class="warn"><b>Manual restart required:</b> install files now, then use Restart HA.</p>'
                                label="Confirm install (restart separately)" if any(x.get("original_absent") for x in p["versions"]) else "Confirm exact plan (restart separately)"
                        if p["kind"]=="apply" and unresolved:
                            content+='<p class="'+('major' if major_domains else 'warn')+'" id="confirm-advisory"><b>Warning:</b> '+esc(", ".join(sorted(unresolved)))+' · compatibility or setup issue.</p>'
                            content+=copy_error_html(json.dumps(unresolved,indent=2)).replace("Copy error","Copy warnings")
                        s.append(form("confirm",label,content))
                    s.append(form("cancel","Cancel",secondary=True))
                s.append('</div>')
            reason_help={
                "SOURCE_READ_ONLY":"Trust this release source for approved installs in App Configuration.",
                "DOMAIN_NOT_ALLOWED":"Select this CC in Managed components.",
                "NOT_APPROVED":"This release is not approved for installation (staging/candidate).",
                "MANUAL_GATE":"Required manual activation or acceptance is incomplete.",
                "NOT_ROLLBACK_APPROVED":"Rollback/automatic update qualification is not approved.",
                "UNSUPPORTED_NO_RESTART_RELEASE":"Restart policy is unsupported.",
                "HA_VERSION_NOT_VERIFIED":"This HA Core version has not been verified for this release.",
                "UPDATER_UPDATE_REQUIRED":"Update the TOFOS Updater App in Settings → Apps. This release requires a newer runtime check; other compatible releases remain available.",
                "RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED":"A runtime version and health check is missing.",
                "LOCAL_DRIFT_OR_UNKNOWN":"Safety block: installed release identity is unknown or cannot be uniquely matched. Review the local file comparison; do not force an update.",
                "ALREADY_INSTALLED":"This release is already installed on disk.",
                "LINEAGE_NOT_APPROVED":"The installed release is not an approved upgrade baseline.",
                "DOWNGRADE_OR_SAME":"Not a newer version.",
                "LOCAL_VERSION_INVALID":"Installed version could not be read.",
                "EXPLICIT_REVIEW_REQUIRED":"First installation, files-only or local file differences require explicit review and restart.",
                "MULTIPLE_ELIGIBLE_RELEASES":"More than one eligible version; choose an exact release manually.",
                "OLDER_ELIGIBLE_RELEASE":"An older release remains available for explicit review.",
                "AUTOMATIC_DEPENDENCY_REQUIRES_EXPLICIT_REVIEW":"A required dependency is not latest selectable; select the exact group manually.",
                "DEPENDENCY_UNAVAILABLE":"Required dependency version is unavailable or ambiguous; review the exact dependency group.",
                "DEPENDENCY_CONFLICT":"Selected releases require incompatible dependency versions.",
                "INSTALLED_CONSUMER_DEPENDENCY_CONFLICT":"An installed consumer does not accept this update; review compatible consumer versions together.",
                "INSTALLED_CONSUMER_DEPENDENCY_UNPROVEN":"An installed consumer's dependency compatibility cannot be proven.",
                "FIRST_INSTALL_SINGLE_ONLY":"Select every required first-install release explicitly in one reviewed plan.",
                "LOCAL_BASELINE_SINGLE_ONLY":"Local file differences require an explicitly selected plan.",
                "SELECTION_INVALID":"This selection exceeds the supported batch size or is otherwise invalid.",
                "DEPENDENCY_CYCLE":"Dependency cycle; review catalogue contracts before applying.",
                "TWO_RELEASES_ONE_DOMAIN":"Choose one release per component."
            }
            def release_detail(r,primary=False):
                out='<div><p class="muted">'+esc(r["notes"])+'</p><small class="muted">Source: '+esc(r.get("source_repository",REPO))+'</small>'
                if r["reasons"]:
                    out+='<details id="eligibility-'+esc(r["id"])+'"><summary>Release details</summary><small class="muted">'+esc(" ".join(reason_help.get(x,x) for x in r["reasons"]))+'</small></details>'
                else:
                    if r["id"] in readiness:out+=readiness_html(readiness[r["id"]],projected_selection,primary)
                    if r.get("first_install"):out+='<p class="muted">Approved for individual first installation.</p>'
                    if r.get("unconfigured_install"):out+='<p class="muted">Approved files-only installation.</p>'
                    if r.get("local_baseline"):
                        diff=r["local_differences"]
                        out+='<p class="muted">Local files differ: '+esc(len(diff["extra"]))+' extra, '+esc(len(diff["missing"]))+' missing, '+esc(len(diff["modified"]))+' modified.</p>'
                    if not self.running and v.get("apply_enabled") and clear_for_update and not p:
                        latest=r["id"] in auto_ids
                        out+='<label class="batch-select"><input form="batch-selection" type="checkbox" name="selected" value="'+esc(r["id"])+'" data-batch-eligible="'+('yes' if latest else 'no')+'" data-domain="'+esc(r["domain"])+'"> Select '+esc(r["label"])+'</label><a href="#batch-controls">Review selected ↑</a>'
                        out+=form("preview_selected","Preview install" if r.get("local_state")=="ABSENT" else "Preview update",'<input type="hidden" name="selected" value="'+esc(r["id"])+'">',False)
                if not self.running and clear_for_update and not p and r["status"] in ("staging","candidate","approved") and "DOMAIN_NOT_ALLOWED" not in r["reasons"]:
                    out+=form("download","Verify release files",'<input type="hidden" name="id" value="'+esc(r["id"])+'">',True)
                verified=self.verified.get(r["id"])
                if verified:out+='<p class="good">Release files verified; not installed ('+esc(verified["files"])+' files)<br><code>'+esc(verified["source_commit"])+'</code></p>'
                return out+'</div>'
            def add_card(d,rows):
                rows=sorted_releases(rows)
                latest=newest(rows)
                name=discovered.get(d,{}).get("name") or latest["name"]
                kind=card_kind(rows) if d in selected else "current"
                style_kind="current"
                if latest["id"] in readiness:
                    style_kind={"green":"eligible","orange":"review","red":"major"}[project_readiness(readiness[latest["id"]],projected_selection)["severity"]]
                elif latest.get("local_state")=="UNSAFE_OR_INVALID":style_kind="blocked"
                elif latest["relationship"]=="Up to date (files verified)" and j and j.get("phase")=="COMPLETED" and (j.get("rollback_probes") or {}).get(d)=="LOADED_VERSION_VERIFIED" and any(vv.get("domain")==d and vv.get("to")==latest["version"] for vv in j.get("versions",[])):
                    style_kind="eligible"
                s.append('<div class="card release-card card-'+style_kind+'" id="cc-'+esc(d)+'"><div class="card-heading"><b>'+esc(name)+'</b> <span class="badge">'+esc(latest["status"])+'</span><br><span class="muted">'+('Managed' if d in selected else 'Not managed')+'</span><br><code>'+esc(d)+'</code></div><div class="card-versions">Installed on disk: '+esc(latest["installed_label"] or "Not installed / unknown")+'<br>Latest catalogue: '+esc(latest["available_label"])+'<br>'+(relationship_label(latest) if d in selected else esc(latest["relationship"]))+'<br>')
                if kind=="eligible" and release_kind(latest)!="eligible":
                    s.append('<p class="release-status status-current"><span aria-hidden="true">–</span> Earlier selectable release available below</p>')
                if len(rows)>1:
                    s.append('<details id="older-'+esc(d)+'"><summary>Older catalogue releases ('+str(len(rows)-1)+')</summary>')
                    for r in rows:
                        if r is latest:continue
                        s.append('<p><b>'+esc(r["available_label"])+'</b> · '+esc(r["status"])+'<br>'+esc(r["relationship"])+'</p>'+release_detail(r))
                    s.append('</details>')
                context_error=self.message.startswith(("Safety block:","Review warning:","Explicit review required")) and d in self.message
                s.append('</div><div class="card-actions">'+(('<p class="message" role="status" aria-live="polite">'+esc(display_message)+'</p>'+copy_error_html(self.copy_error)) if context_error else '')+release_detail(latest,primary=True)+(transaction_actions() if transaction_card==d else '')+'</div>')
                if d in file_reports:
                    fr=file_reports[d]
                    s.append('<details class="affected" id="local-files-'+esc(d)+'"><summary>Local file comparison ('+esc(len(fr["mismatches"]))+' differences)</summary>'+file_report_html(fr)+'</details>')
                affected=[x for x in (j or {}).get("versions",[]) if x.get("domain")==d]
                if affected:
                    if rollback_reselect:s.append('<p class="affected muted">Backup retained. To roll back the last update, reselect all its affected components in Managed components.</p>')
                    x=affected[0]
                    if j.get("phase")=="RESTART_PENDING":s.append('<p class="affected warn">Installed target; running version awaiting restart verification.</p>')
                    s.append('<details id="history-'+esc(d)+'" class="affected"><summary>Last update: '+esc(j.get("phase"))+'</summary><p>'+esc(x.get("from"))+' → '+esc(x.get("to"))+' · '+esc(x.get("file_count"))+' target files</p>')
                    for e in (j.get("events") or [])[-100:]:
                        if d in str(e.get("detail","")):s.append('<p><small>'+esc(e.get("phase"))+' · '+esc(e.get("detail"))+'</small></p>')
                    probe=(j.get("rollback_probes") or {}).get(d)
                    if probe:s.append('<p>Runtime check: '+esc(probe)+'</p>')
                    if d in (j.get("functional_acceptance_pending") or {}):s.append('<p class="warn">Files and version verified; functional acceptance pending: '+esc(j["functional_acceptance_pending"][d])+'</p>')
                    s.append('<p class="muted">Shared transaction status and output: see status panel.</p></details>')
                if p and review_card is None and any(x.get("domain")==d for x in p.get("versions",[])):
                    s.append('<p class="affected"><a href="#exact-plan-review">Review shared update plan</a></p>')
                if affected and not clear_for_update and not p:
                    s.append('<p class="affected"><a href="#shared-transaction-actions">Shared transaction actions</a></p>')
                if review_card==d:render_review()
                s.append('</div>')
            categories={"updates":[],"pending":[],"install":[],"managed":[],"unmanaged":[]}
            for d,rows in sorted(grouped.items(),key=lambda x:((discovered.get(x[0],{}).get("name") or newest(x[1])["name"]).casefold(),x[0])):
                latest=newest(rows)
                key="unmanaged" if d not in selected else "pending" if pending and d in rollback_domains else "updates" if latest["relationship"]=="Newer release available" and latest["status"]!="withdrawn" else "install" if latest.get("local_state")=="ABSENT" and latest.get("unconfigured_install") and not latest["reasons"] else "managed"
                categories[key].append((d,rows))
            categories["updates"].sort(key=lambda item:({"eligible":0,"review":1,"blocked":2,"current":3}[card_kind(item[1])],
                (discovered.get(item[0],{}).get("name") or newest(item[1])["name"]).casefold(),item[0]))
            if p and review_card is None:render_review()
            for key,label in (("updates","Managed with updates"),("pending","Restart pending"),("install","Available to install"),("managed","Managed"),("unmanaged","Unmanaged")):
                if key in ("updates","pending","install") and not categories[key]:continue
                s.append('<h2 class="section-label">'+label+'</h2>')
                for d,rows in categories[key]:add_card(d,rows)
                if not categories[key] and key=="managed":s.append('<p class="muted">No other managed components.</p>')
            gaps=[r for r in discovered.values() if r["domain"] not in grouped and r["ownership"]=="TOFOS catalogue gap"]
            other=[r for r in discovered.values() if r["domain"] not in grouped and r["ownership"]!="TOFOS catalogue gap"]
            for r in sorted(gaps,key=lambda r:(r["name"].casefold(),r["domain"])):
                s.append('<div class="card"><div><b>'+esc(r["name"])+'</b> <span class="badge">Catalogue pending</span><br><code>'+esc(r["domain"])+'</code><p class="muted">Register an exact verified release before managing this TOFOS component.</p></div><div>Installed: '+esc(version_label(r["version"]) or "Unknown version")+'<br>Latest catalogue: not registered</div></div>')
            if not batch_rows:s.append('<p class="muted">No selectable updates currently available.</p>')
            if clear_for_update and transaction_card is None and rollback_available and not p:
                s.append('<div class="panel" id="shared-transaction-actions"><h2>Shared transaction actions</h2>'+transaction_actions()+'</div>')
            s.append('</div>')
            s.extend(manage)
            if other:
                s.append('<h2>Others / external</h2><div class="panel"><details><summary>External / unmanaged components ('+str(len(other))+')</summary><p class="muted">HACS or manual ownership not verified. This updater never updates these.</p><ul>')
                for r in other:s.append('<li>'+esc(r["name"])+' · '+esc(r["version"] or "Unknown version")+' <code>'+esc(r["domain"])+'</code></li>')
                s.append('</ul></details></div>')
            s.append('</section><aside class="side" aria-label="Transaction status and output">')
            phase=(j or {}).get("phase")
            s.append('<details class="status-drawer" open><summary class="status-summary">Status and output · Journal</summary>')
            s.append('<div class="panel"><h2>Last transaction / recovery</h2>')
            if j:
                if j.get("trial")=="CANARY" and j.get("phase") not in ("ROLLED_BACK","ABORTED"):s.append('<p class="warn">Legacy trial requires V1.06 recovery before normal updates.</p>')
                s.append('<p><b>'+esc(j.get("phase"))+'</b> · '+esc(j.get("detail"))+'</p>'+copy_error_html(transaction_copy_text(j)))
                if j.get("phase")=="RESTART_PENDING":
                    s.append('<p class="restart-banner">Restart pending. Files are installed; running code may still be old. Other updates are blocked.</p>')

                if j.get("phase")=="DEGRADED":s.append('<p class="'+('muted' if scheduled else 'warn')+'">'+('Automatic verification is pending; no additional restart.' if scheduled else 'Use Review installed version above or under the affected component before continuing. No further restart is required just to recheck.')+'</p>')
                if j.get("functional_acceptance_pending"):s.append('<p class="warn">Functional acceptance remains pending: '+esc(j["functional_acceptance_pending"])+'</p>')
                if j.get("dependency_warnings"):s.append('<p class="warn">Accepted dependency warnings remain: '+esc(j["dependency_warnings"])+'</p>')
                if j.get("runtime_unverified"):s.append('<p class="warn">Installed files verified; component runtime not verified: '+esc(j["runtime_unverified"])+'</p>')
                if j.get("phase")=="MANUAL_RECOVERY":s.append('<p class="warn">Stop. Backups and journal retained. Follow the out-of-band recovery guide; no restart loop.</p>')
            else:s.append('<p>No transaction yet.</p>')
            s.append('</div>')
            s.append('<div class="panel status-output"><h2>Transaction output</h2>')
            if file_reports:
                s.append('<details id="inventory-file-log"><summary>Local file comparison log ('+esc(len(file_reports))+' components)</summary>')
                for fr in file_reports.values():s.append(file_report_html(fr))
                s.append('</details>')
            if j:
                s.append('<div class="events" role="log" aria-label="Transaction output">')
                for event in (j.get("events") or [])[-100:][::-1]:
                    s.append('<div class="event"><b>'+esc(event.get("phase"))+'</b><small>'+esc(event.get("utc"))+'</small>'+esc(event.get("detail"))+'</div>')
                s.append('</div><details id="full-journal"><summary>Full transaction journal</summary><pre>'+rowtext(j)+'</pre></details>')
            else:s.append('<p class="muted">Waiting for a transaction.</p>')
            dock_preview=self.preview
            if p and p.get("kind")=="apply" and p.get("versions"):
                models=[review_models.get(item["domain"]+"@"+str(item["to"])) for item in p["versions"]]
                projections=[project_readiness(model,projected_selection) if model else {"severity":"orange","impact":0} for model in models]
                statuses=[result["severity"] for result in projections]
                if any(result["impact"] for result in projections):statuses.append("orange")
                controlled=any(any(item.get(k) for k in ("first_install","unconfigured_install","local_dependencies","local_baseline")) for item in p["versions"])
                severity="red" if "red" in statuses else "orange" if controlled or "orange" in statuses else "green"
                dock_preview={**p,"review_severity":severity,"readiness_covered":severity=="green" and bool(p.get("dependency_warnings"))}

            s.append('</div></details></aside></div><p class="muted">Staging build. Sync does not modify HA. Runtime checks are not functional acceptance.</p></main>'+dock_html(dock_status(display_message,self.job_label,self.running,dock_preview,j,scheduled,self.copy_error,self.selection_result,self.job_failed),self.copy_error,j)+'<script>'+RESPONSIVE_JS+'</script><script>'+SCROLL_JS+'</script><script>'+CONFIRM_JS+'</script><script>'+SELECTION_JS+'</script><script>'+BATCH_JS+'</script><script>'+READINESS_JS+'</script><script>'+COPY_JS+'</script><script>'+FILE_COPY_JS+'</script></body></html>')
            return "".join(s).encode()

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()
    server_version="TOFOS-Updater"
    def log_message(self,*_):pass # Never record request URLs, headers, tokens or body.
    def _allowed(self):
        # HA Supervisor documented ingress proxy only; no trusting forwarded headers.
        return self.client_address[0] in self.server.allowed_peers
    def _send(self,code,content,typ="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type",typ);self.send_header("Content-Length",str(len(content)))
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; script-src 'sha256-"+SCRIPT_HASH+"' 'sha256-"+RESPONSIVE_HASH+"' 'sha256-"+CONFIRM_HASH+"' 'sha256-"+BATCH_HASH+"' 'sha256-"+COPY_HASH+"' 'sha256-"+FILE_COPY_HASH+"' 'sha256-"+SELECTION_HASH+"' 'sha256-"+READINESS_HASH+"'; base-uri 'none'; frame-ancestors 'self'")
        self.send_header("Referrer-Policy","no-referrer");self.end_headers()
        self.wfile.write(content)
    def do_GET(self):
        if not self._allowed():return self._send(403,b"Forbidden","text/plain")
        if self.path not in ("/",""):return self._send(404,b"Not found","text/plain")
        self._send(200,self.server.controller.render())
    def do_POST(self):
        if not self._allowed():return self._send(403,b"Forbidden","text/plain")
        if self.path not in ("/",""):return self._send(404,b"Not found","text/plain")
        try:
            require(self.headers.get("Content-Type","").split(";")[0]=="application/x-www-form-urlencoded","CONTENT_TYPE_INVALID")
            require(not self.headers.get("Transfer-Encoding"),"TRANSFER_ENCODING_INVALID")
            length=int(self.headers.get("Content-Length","0"));require(0<length<=65536,"POST_SIZE_INVALID")
            params=parse_qs(self.rfile.read(length).decode("utf-8"),strict_parsing=True,max_num_fields=106)
            require(set(params)<= {"csrf","action","id","selected","confirmation","managed","catalogue_digest","selection_digest","auto_restart","restart_choice_reviewed","install_group","group_identity"},"POST_FIELDS_INVALID")
            try:self.server.controller.post(params)
            except Rejected as exc:
                action=params.get("action",[""])[0]
                management_help={
                    "STALE_CATALOGUE_SELECTION":"The catalogue or managed selection changed. Review the current checkboxes and save again.",
                    "PREVIOUS_TRANSACTION_REQUIRES_REVIEW":"Resolve the current transaction before changing managed components.",
                    "LEGACY_TRIAL_REQUIRES_V106_RECOVERY":"Finish legacy trial recovery before changing managed components.",
                    "JOB_BUSY":"An update job is running. Wait for it to finish and review the current selection.",
                }
                if action=="manage" and str(exc) in management_help:
                    message=management_help[str(exc)]
                elif action in ("preview_all","preview_selected","preview_group","preview_rollback","preview_pending_restart","preview_pending_restart_status","preview_pending_restart_top","preview_pending_cancel","preview_keep_degraded","preview_recovery") and str(exc) not in {"CSRF_INVALID","ACTION_INVALID","PLAN_EXPIRED","RESTART_POLICY_INVALID","POST_FIELDS_INVALID"}:
                    message=getattr(exc,"explanation",None) and explain_rejection(exc) or {"ROLLBACK_DOMAINS_MUST_BE_SELECTED":"Reselect all affected components in Managed components before reviewing rollback.","FIRST_INSTALL_CONFIG_ENTRY_EXISTS":"A configuration entry exists. Preserve its settings and remove it only after review before attempting this file update or rollback.","CONFIG_ENTRY_REGISTRY_UNAVAILABLE":"Cannot verify the local configuration-entry registry; no file changes are authorised.","FIRST_INSTALL_SINGLE_ONLY":"Select every required first-install component explicitly in the combined plan, not Update All.","FIRST_INSTALL_EXPLICIT_RESTART_REQUIRED":"Review this first installation with an explicit restart.","LOCAL_BASELINE_SINGLE_ONLY":"Explicitly select every component in this local-folder batch.","LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED":"Review this local-folder update with an explicit restart."}.get(str(exc),str(exc))
                else:raise
                with self.server.controller.guard:
                    self.server.controller._invalidate()
                    self.server.controller.copy_error=review_copy_text(exc)
                    self.server.controller.message=self.server.controller.copy_error or message
                    if action in ("preview_selected","preview_group"):self.server.controller.selection_result="refused"
                    elif action in ("preview_keep_degraded","preview_recovery"):self.server.controller.selection_result="recovery_refused"
        except (Rejected,ValueError,UnicodeError):
            return self._send(400,b"Request refused. Reload and review the current plan.","text/plain")
        self.send_response(303);self.send_header("Location","./");self.send_header("Cache-Control","no-store");self.send_header("Content-Length","0");self.end_headers()

class Server(ThreadingHTTPServer):
    def __init__(self,address,controller,allowed_peers=("172.30.32.2",)):
        super().__init__(address,Handler);self.controller=controller;self.allowed_peers=set(allowed_peers)

def main():
    opts=default_options()
    configured=read_json(Path("/data/options.json").read_bytes())
    if not isinstance(configured,dict):raise SystemExit("Invalid app options")
    opts.update(configured)
    allowed=opts["allowed_domains"]
    require(isinstance(allowed,list) and len(allowed)<=100 and len(set(allowed))==len(allowed),"ALLOWLIST_INVALID")
    require(type(opts["enable_apply"]) is bool and type(opts["startup_timeout_seconds"]) is int and 60<=opts["startup_timeout_seconds"]<=900,"OPTIONS_INVALID")
    token=opts["github_token"]
    require(isinstance(token,str) and "\n" not in token and "\r" not in token,"TOKEN_INVALID")
    engine=Engine("/ha_config","/data",configured_sources(opts),Supervisor(os.environ.get("SUPERVISOR_TOKEN","")),allowed,timeout=max(600,opts["startup_timeout_seconds"]),enable_apply=opts["enable_apply"])
    controller=Controller(engine)
    # Durable pending recovery is independent of the browser and Core itself.
    pending=engine.public_journal()
    if pending and pending.get("phase") not in ("COMPLETED","ABORTED","ROLLED_BACK","DEGRADED","MANUAL_RECOVERY"):
        controller.background(engine.recover,"Recover previous transaction")
    threading.Thread(target=controller.automatic_recheck_loop,daemon=True).start()
    Server(("0.0.0.0",8099),controller).serve_forever()
if __name__=="__main__":main()
