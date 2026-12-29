"""Admin-only HA ingress UI. All mutations are POST, CSRF checked, plan-bound."""
from __future__ import annotations
import base64, hashlib, hmac, html, json, os, secrets, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from catalog import *
from clients import GitHub, GitHubSources, Supervisor
from transaction import Engine

def esc(value):return html.escape(str(value),quote=True)
def rowtext(obj):return esc(json.dumps(obj,indent=2,ensure_ascii=True))
def file_report_html(report):
    out='<p><b>'+esc(report["domain"])+'</b><br>'
    if not report.get("mismatches"):
        return out+esc(report.get("error") or "No unique registered version to compare; installed files cannot be verified.")+'</p>'
    out+='Local '+esc(report["installed_version"])+' compared with GitHub '+esc(report["comparison_version"])+' (original installed version, not the update target).<br><small class="muted">Pinned source: <code>'+esc(report["comparison_commit"])+'</code></small></p>'
    for item in report["mismatches"]:
        names={"EXTRA_LOCAL_FILE":"Extra local file","MISSING_LOCAL_FILE":"Missing local file","SIZE_MISMATCH":"Size differs","CONTENT_HASH_MISMATCH":"Content differs (same size)"}
        actual="not present" if item["local_size"] is None else str(item["local_size"])+" bytes"
        expected="not present" if item["expected_size"] is None else str(item["expected_size"])+" bytes"
        out+='<div class="event"><b>'+esc(item["path"])+'</b><br><span class="warn">'+esc(names[item["reason"]])+'</span><br>GitHub: '+esc(expected)+' · Local: '+esc(actual)
        out+='<br><small>GitHub SHA-256: <code>'+esc(item["expected_sha256"] or "—")+'</code></small><small>Local SHA-256: <code>'+esc(item["local_sha256"] or "—")+'</code></small></div>'
    return out
def default_options():
    return {"github_token":"","github_repository":REPO,"catalog_ref":"tofos-updater-v1-00","catalogue_path":CATALOG_PATH,"primary_allow_approved_installs":False,"additional_sources":[],"enable_apply":False,
            "allowed_domains":[], # legacy migration seed only; not a visible option
            "startup_timeout_seconds":300}

def configured_sources(opts):
    extra=opts["additional_sources"]
    require(isinstance(extra,list) and len(extra)<=4,"SOURCE_COUNT_INVALID")
    clients=[GitHub(opts["github_token"],opts["catalog_ref"],opts["github_repository"],opts["catalogue_path"],opts["primary_allow_approved_installs"],restrict_tofos_roots=True)]
    for r in extra:
        require(isinstance(r,dict) and set(r)=={"repository","branch","catalogue_path","github_token","allow_approved_installs"},"SOURCE_OPTIONS_INVALID")
        clients.append(GitHub(r["github_token"],r["branch"],r["repository"],r["catalogue_path"],r["allow_approved_installs"]))
    return GitHubSources(clients)


CSS="""
:root{color-scheme:light dark;font:15px system-ui,sans-serif}*{box-sizing:border-box}
body{margin:0;background:#151b25;color:#f3f6fa}main{max-width:1500px;margin:auto;padding:20px}.layout{display:grid;grid-template-columns:minmax(0,2fr) minmax(330px,1fr);gap:18px;align-items:start}.inventory{min-width:0}.side{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;min-width:0}.side .panel{margin:0 0 12px}.events{max-height:35vh;overflow:auto;margin:8px 0}.event{border-bottom:1px solid #3d495c;padding:7px 0}.event small{display:block}.restart-banner{border-left:4px solid #fbd38d;padding:8px 12px;color:#fbd38d}.section-label{margin-top:24px} .affected{grid-column:1/-1}.status-output{overflow-wrap:anywhere}.status-drawer{margin:0;min-width:0}.status-summary{display:none}.card>*{min-width:0;overflow-wrap:anywhere}.release-card{grid-template-areas:"heading versions" "actions versions"}.card-heading{grid-area:heading}.card-versions{grid-area:versions}.card-actions{grid-area:actions}
h1{font-size:1.8rem;margin:8px 0}h2{font-size:1.25rem;margin:18px 0 9px}p{line-height:1.5}
.panel{background:#202a39;border:1px solid #3d495c;border-radius:10px;padding:16px;margin:12px 0}
.message{border-left:4px solid #8ab4f8;padding:8px 12px;white-space:pre-wrap;overflow-wrap:anywhere;background:#253449}
.warn{color:#fbd38d}.muted{color:#b7c6d6}.good{color:#9ce0c1}.update-available{display:inline-flex;align-items:center;gap:5px;color:#7de0a5}
button{font:inherit;padding:10px 15px;border:1px solid #7aa0d9;border-radius:8px;color:white;background:#34588c;cursor:pointer;margin:4px}
a{color:#a9cfff}button.secondary{background:#273549}.badge{border-radius:5px;font-size:0.82rem;padding:3px 6px;background:#344256}
.inline-review{min-width:0;grid-column:1/-1;border-left:4px solid #8ab4f8}.cc-action{margin-top:8px}.card{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:8px;padding:12px 0;border-bottom:1px solid #3d495c}
pre{white-space:pre-wrap;word-break:break-word;max-height:430px;overflow:auto;background:#111925;padding:12px;border-radius:8px}
code{overflow-wrap:anywhere}label{display:block}details{margin:9px 0}summary{cursor:pointer;color:#a9cfff}input[type=checkbox]{width:18px;height:18px;vertical-align:middle;margin:5px}ul{padding-left:24px}
dialog.restart-confirmation{position:fixed;inset:0;margin:auto;width:min(92vw,470px);max-height:85vh;overflow:auto;padding:20px;background:#202a39;color:#f3f6fa;border:1px solid #7aa0d9;border-radius:14px;z-index:100;box-shadow:0 0 0 100vmax rgba(0,0,0,.62)}dialog.restart-confirmation::backdrop{background:#0009}dialog.restart-confirmation form{display:inline-block}dialog.restart-confirmation button{min-height:44px}
@media(max-width:900px){dialog.restart-confirmation form{display:block}
main{padding:10px;max-width:100%}h1{font-size:1.5rem;margin:4px 0}h2{font-size:1.15rem}.layout{display:flex;flex-direction:column;gap:6px}.inventory{width:100%}.side{order:-1;top:0;width:100%;max-height:65vh;overflow:auto;background:#151b25;z-index:2;padding:4px 0}.status-summary{display:list-item;position:sticky;top:0;z-index:1;min-height:44px;padding:12px;background:#202a39;border:1px solid #3d495c;border-radius:10px;overflow-wrap:anywhere}.status-drawer[open] .status-summary{margin-bottom:8px}.side .panel{margin:0 0 8px}.events{max-height:30vh}.card{grid-template-columns:minmax(0,1fr);padding:14px 0;gap:4px}.release-card{grid-template-areas:"heading" "versions" "actions"}.card-versions{padding:8px 10px;background:#182332;border-radius:6px}.panel{padding:12px;max-width:100%}.inline-review{margin:8px 0;padding:10px}button{min-height:44px;width:100%;margin:4px 0;white-space:normal}label{min-height:44px;padding:8px 0;line-height:1.5}summary:not(.status-summary){min-height:38px;padding:8px 0}pre{font-size:.78rem;padding:8px;max-width:100%;max-height:45vh}code, small{overflow-wrap:anywhere}
}
/* Eligible/blocked/review states remain legible without colour. HA theme
   variables are respected if supplied; the ingress iframe otherwise follows
   system light/dark preference with high-contrast fallbacks. */
:root{--u-page:var(--primary-background-color,#151b25);--u-text:var(--primary-text-color,#f3f6fa);--u-panel:var(--card-background-color,#202a39);--u-muted:var(--secondary-text-color,#b7c6d6);--u-border:var(--divider-color,#3d495c);--u-link:#a9cfff;--u-approved:#9ce0c1;--u-warn:#fbd38d;--u-current:#202a39;--u-eligible:#19382c;--u-eligible-line:#7de0a5;--u-blocked:#39282b;--u-blocked-line:#efadad;--u-review:#383120;--u-review-line:#fbd38d;--u-card-detail:#182332;--u-message:#253449;--u-secondary:#273549;--u-secondary-text:#fff;--u-badge:#344256}
@media(prefers-color-scheme:light){:root{--u-page:var(--primary-background-color,#f3f5f8);--u-text:var(--primary-text-color,#162435);--u-panel:var(--card-background-color,#fff);--u-muted:var(--secondary-text-color,#40536a);--u-border:var(--divider-color,#c3cdd8);--u-link:#184e9b;--u-approved:#135b3b;--u-warn:#714600;--u-current:#f7f9fc;--u-eligible:#e5f5ea;--u-eligible-line:#187743;--u-blocked:#fce9e9;--u-blocked-line:#a12e35;--u-review:#fff2d8;--u-review-line:#9a6700;--u-card-detail:#f1f5fa;--u-message:#e5eefc;--u-secondary:#e3eaf4;--u-secondary-text:#162435;--u-badge:#dfe7f1}}
body{background:var(--u-page);color:var(--u-text)}.panel,.status-summary,dialog.restart-confirmation{background:var(--u-panel);color:var(--u-text);border-color:var(--u-border)}.side{background:var(--u-page)}.message{background:var(--u-message)}.event{border-color:var(--u-border)}.muted{color:var(--u-muted)}.good,.update-available{color:var(--u-approved)}.warn,.restart-banner{color:var(--u-warn)}a,summary{color:var(--u-link)}pre{background:var(--u-card-detail);color:var(--u-text)}button.secondary{background:var(--u-secondary);color:var(--u-secondary-text)}.badge{background:var(--u-badge);color:var(--u-text)}
.release-card{border:1px solid var(--u-border);border-inline-start:5px solid var(--u-border);border-radius:10px;margin:9px 0;padding:12px;background:var(--u-current)}.release-card.card-eligible{background:var(--u-eligible);border-inline-start-color:var(--u-eligible-line)}.release-card.card-blocked{background:var(--u-blocked);border-inline-start-color:var(--u-blocked-line)}.release-card.card-review{background:var(--u-review);border-inline-start-color:var(--u-review-line)}
.release-status{display:inline-flex;align-items:baseline;gap:.35em;font-weight:700;line-height:1.45}.status-eligible{color:var(--u-approved)}.status-blocked{color:var(--u-blocked-line)}.status-review{color:var(--u-warn)}.status-current{color:var(--u-muted)}.batch-master{font-weight:700;display:flex;align-items:center;gap:8px;min-height:44px}.batch-master input{flex-shrink:0}.batch-count{margin:4px 0}.batch-note{margin:4px 0}button:focus-visible,input:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid var(--u-link);outline-offset:2px}
@media(max-width:900px){.release-card{padding:12px;gap:6px}.release-card .card-versions{background:var(--u-card-detail);color:var(--u-text)}}

"""
# Exact static script permitted by hash. No network/credentials/HTML injection.
SCROLL_JS="""(()=>{const k='tofos-updater-scroll:'+location.pathname;try{const raw=sessionStorage.getItem(k);let saved={y:Number(raw)||0,open:[]};try{const obj=JSON.parse(raw);if(obj&&typeof obj==='object')saved=obj}catch(_){};const details=()=>Array.from(document.querySelectorAll('details[id]'));const open=new Set(Array.isArray(saved.open)?saved.open:[]);details().forEach(d=>{d.open=open.has(d.id)});let anchor=document.querySelector('meta[http-equiv=refresh]')?saved.anchor||null:null;requestAnimationFrame(()=>{const el=saved.anchor&&document.getElementById(saved.anchor.id);window.scrollTo(0,el?window.scrollY+el.getBoundingClientRect().top-saved.anchor.top:Number(saved.y)||0)});const save=()=>{if(anchor){const el=document.getElementById(anchor.id);anchor=el?{id:anchor.id,top:el.getBoundingClientRect().top}:null}sessionStorage.setItem(k,JSON.stringify({y:window.scrollY,open:details().filter(d=>d.open).map(d=>d.id),anchor}))};document.addEventListener('submit',e=>{const card=e.target&&e.target.closest('.card[id]');anchor=card?{id:card.id,top:card.getBoundingClientRect().top}:null;save()});window.addEventListener('pagehide',save);}catch(_){}})();"""
RESPONSIVE_JS="""(()=>{const drawer=document.querySelector('.status-drawer');if(!drawer)return;const narrow=window.matchMedia('(max-width:900px)'),key='tofos-updater-status:'+location.pathname;let mobileOpen=false;try{mobileOpen=sessionStorage.getItem(key)==='open'}catch(_){}const setLayout=()=>{drawer.open=!narrow.matches||mobileOpen};setLayout();drawer.addEventListener('toggle',()=>{if(!narrow.matches)return;mobileOpen=drawer.open;try{sessionStorage.setItem(key,mobileOpen?'open':'closed')}catch(_){}});if(narrow.addEventListener)narrow.addEventListener('change',setLayout);else narrow.addListener(setLayout)})();"""
SCRIPT_HASH=base64.b64encode(hashlib.sha256(SCROLL_JS.encode()).digest()).decode()
RESPONSIVE_HASH=base64.b64encode(hashlib.sha256(RESPONSIVE_JS.encode()).digest()).decode()
CONFIRM_JS="""(()=>{const d=document.getElementById('restart-confirmation');if(!d)return;try{if(typeof d.showModal==='function'){d.removeAttribute('open');d.showModal()}}catch(_){d.setAttribute('open','')}d.addEventListener('cancel',e=>{e.preventDefault();const f=d.querySelector('form.restart-cancel');if(f)f.requestSubmit()})})();"""
CONFIRM_HASH=base64.b64encode(hashlib.sha256(CONFIRM_JS.encode()).digest()).decode()
BATCH_JS="""(()=>{const master=document.getElementById('select-all-eligible'),info=document.getElementById('batch-selection-count');if(!master||!info)return;const all=Array.from(document.querySelectorAll('input[type=checkbox][form="batch-selection"][name="selected"]')),eligible=all.filter(x=>x.dataset.batchEligible==='yes');const refresh=()=>{const n=eligible.filter(x=>x.checked).length;master.checked=eligible.length>0&&n===eligible.length;master.indeterminate=n>0&&n<eligible.length;info.textContent=all.filter(x=>x.checked).length+' selected · '+eligible.length+' eligible for automatic selection'};master.addEventListener('change',()=>{if(master.checked)all.forEach(x=>{x.checked=eligible.includes(x)});else eligible.forEach(x=>{x.checked=false});refresh()});all.forEach(x=>x.addEventListener('change',refresh));refresh()})();"""
BATCH_HASH=base64.b64encode(hashlib.sha256(BATCH_JS.encode()).digest()).decode()
class Controller:
    def __init__(self,engine):
        self.engine=engine;self.csrf=secrets.token_urlsafe(32);self.guard=threading.RLock()
        self.running=False;self.message="Sync to read your private release catalogue."
        self.preview=None;self.preview_token=None;self.preview_at=0;self.verified={}
        self.view={"catalogue":None,"core_version":None,"core_health":"UNKNOWN","apply_enabled":engine.enable_apply,"releases":[],"journal":None}
    def _refresh(self):
        if self.engine.catalogue is not None:
            self.engine.refresh_inventory()
        self.view=self.engine.view()
    def _invalidate(self):
        self.preview=None;self.preview_token=None
    def background(self,fn):
        with self.guard:
            require(not self.running,"JOB_BUSY")
            self.running=True;self._invalidate()
        def job():
            try:
                result=fn()
                with self.guard:
                    if isinstance(result,dict) and result.get("status")=="VERIFIED_DOWNLOAD_ONLY":
                        self.verified[result["id"]]=result
                        self.message="Release files verified — not installed ("+str(result["files"])+" files)"
                    else:self.message=str(result.get("status") or result.get("phase") or "Completed") if isinstance(result,dict) else "Completed"
                    self._refresh()
            except Rejected as e:
                with self.guard:self.message=explain_rejection(e)
            except Exception:
                with self.guard:self.message="Operation failed; inspect persistent transaction status. No automatic retry."
            finally:
                with self.guard:
                    self.running=False
                    try:self._refresh()
                    except Exception:pass
        threading.Thread(target=job,daemon=False).start()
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
                self.background(sync_pending);return
            if action=="manage":
                digest=params.get("catalogue_digest",[]); selection=params.get("selection_digest",[])
                require(len(digest)==1 and len(selection)==1,"STALE_CATALOGUE_SELECTION")
                self.engine.set_managed_domains(params.get("managed",[]),digest[0],selection[0])
                self._invalidate();self.view=self.engine.view()
                self.message="Management selection saved. No components installed, and no Core restart."
                return
            if action=="download":
                ids=params.get("id",[])
                require(len(ids)==1,"ONE_DOWNLOAD_AT_A_TIME")
                self.background(lambda:self.engine.download_only(ids[0]));return
            if action=="preview_keep_degraded":
                self._invalidate()
                self.preview={"kind":"keep",**self.engine.degraded_preview()}
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Review installed version and functional status before keeping files.";return
            if action=="check_pending":
                self.background(self.engine.pending_status);return
            if action in ("preview_pending_restart","preview_pending_cancel"):
                self._invalidate()
                pending_action="restart" if action=="preview_pending_restart" else "cancel"
                self.preview={"kind":"pending",**self.engine.pending_preview(pending_action)}
                self.preview_token=secrets.token_urlsafe(32);self.preview_at=time.monotonic();self.message="Review the exact pending action before confirming.";return
            if action in ("preview_all","preview_selected","preview_rollback"):
                self._invalidate()
                choice=params.get("auto_restart",[])
                require(choice in ([],["yes"]),"RESTART_POLICY_INVALID")
                auto_restart=choice==["yes"]
                if action=="preview_rollback":
                    preview=self.engine.rollback_preview()
                    self.preview={"kind":"rollback",**preview}
                else:
                    ids=params.get("selected",[])
                    if action=="preview_all":
                        self.engine.refresh_inventory()
                        ids=review_batch_choices(self.engine.entries,self.engine.installed,self.engine.core)["ids"]
                        require(bool(ids),"NO_AUTOMATIC_BATCH_AVAILABLE")
                    preview=self.engine.preview(ids,auto_restart=auto_restart)
                    if action=="preview_all":require(set(preview["ids"])==set(ids),"BATCH_SELECTION_CHANGED_REVIEW")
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
                    require(not auto_restart or not manual,"RESTART_POLICY_INVALID")
                    payload={k:v for k,v in p.items() if k not in ("kind","plan_hash")}
                    require(hash_bytes(canonical(payload))==p["plan_hash"],"STALE_OR_EMPTY_PLAN")
                    payload["auto_restart"]=auto_restart
                    p={**payload,"kind":"apply","plan_hash":hash_bytes(canonical(payload))}
                else:
                    require("auto_restart" not in params,"RESTART_POLICY_INVALID")
                self._invalidate()
                if p["kind"]=="keep":self.background(lambda:self.engine.keep_degraded(p["plan_hash"]))
                elif p["kind"]=="rollback":self.background(lambda:self.engine.rollback(p["plan_hash"]))
                elif p["kind"]=="pending":self.background(lambda:self.engine.pending_action(p["plan_hash"],p["action"]))
                else:self.background(lambda:self.engine.apply(p["plan_hash"],p["ids"],auto_restart=p["auto_restart"]))
                return
            if action=="cancel":
                self._invalidate();self.message="Preview cancelled. No files were changed.";return
            raise Rejected("ACTION_INVALID")
    def render(self):
        with self.guard:
            try:self.view=self.engine.view()
            except Exception:pass
            v=self.view;j=v.get("journal")
            clear_for_update=not j or (j.get("phase") in ("COMPLETED","ABORTED","ROLLED_BACK") and not (j.get("trial")=="CANARY" and j.get("phase")=="COMPLETED"))
            csrf='<input type="hidden" name="csrf" value="'+esc(self.csrf)+'">'
            restart_choice='<label><input type="checkbox" name="auto_restart" value="yes"> Restart HA automatically after installing</label>'
            def form(action,label,content="",secondary=False):
                return '<form method="post" action="">'+csrf+content+'<button '+('class="secondary" ' if secondary else '')+'name="action" value="'+esc(action)+'">'+esc(label)+'</button></form>'
            s=['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>TOFOS Updater</title><style>',CSS,'</style>']
            if self.running:s.append('<meta http-equiv="refresh" content="4">')
            s.append('</head><body><main><h1>TOFOS Updater · V1.23</h1><p class="muted">Private, version-pinned custom components</p><div class="layout"><section class="inventory">')
            s.append('<div class="panel"><b>Core:</b> '+esc(v.get("core_version") or "Not checked")+' · '+esc(v.get("core_health"))+'<br><b>Mode:</b> '+('Writes enabled; approved releases only' if v.get("apply_enabled") else '<span class="warn">Read-only / file verification</span>')+'<p class="message" role="status" aria-live="polite">'+esc(self.message)+'</p>')
            if self.running:s.append('<p class="warn">A job is running. You can leave this page. The independent App continues.</p>')
            else:
                s.append(form("sync","Sync catalogue"))
                if j and j.get("phase")=="RESTART_PENDING" and j.get("trial")!="CANARY" and v.get("apply_enabled") and not self.preview:
                    s.append('<p class="restart-banner"><b>Restart pending:</b> files installed and configuration checked; restart HA once to load them.</p>')
                    s.append(form("preview_pending_restart_top","Restart HA"))
            s.append('</div>')
            grouped={}
            for r in v.get("releases",[]):grouped.setdefault(r["domain"],[]).append(r)
            def sorted_releases(rows):
                return sorted(rows,key=lambda r:version(r["version"]),reverse=True)
            def newest(rows):
                ordered=sorted_releases(rows)
                return next((r for r in ordered if r["status"]!="withdrawn"),ordered[0])
            def release_kind(r):
                if r["relationship"]=="Up to date (files verified)":return "current"
                if r["status"]=="withdrawn":return "current"
                if r["reasons"]:return "blocked"
                if r.get("first_install") or r.get("unconfigured_install") or r.get("local_baseline") or r.get("local_dependencies"):
                    return "review"
                if r["id"] in auto_ids or individual.get(r["id"],{}).get("ids"):return "eligible"
                return "blocked"
            def card_kind(rows):
                latest=newest(rows)
                if latest["relationship"]=="Newer release available" and latest["status"]!="withdrawn":
                    kinds={release_kind(r) for r in rows if r["status"]!="withdrawn" and r["relationship"]=="Newer release available"}
                    return next((k for k in ("eligible","review","blocked") if k in kinds),"blocked")
                if latest.get("local_state")=="ABSENT" and not latest["reasons"]:return "review"
                return "current" if latest["relationship"]=="Up to date (files verified)" else "review" if latest["relationship"]=="Version matches; files not verified" else "current"
            def relationship_label(r):
                kind=release_kind(r)
                newer=r["relationship"]=="Newer release available" and r["status"]!="withdrawn"
                if newer:
                    icon,label={"eligible":("⬆","Eligible to review"),"review":("◐","Explicit review required"),"blocked":("!","Blocked")}.get(kind,("–","Unavailable"))
                    return '<b class="release-status status-'+kind+'"><span aria-hidden="true">'+icon+'</span> Newer release available · '+label+'</b>'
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
            assessment=review_batch_choices(self.engine.entries,self.engine.installed,self.engine.core) if self.engine.catalogue is not None else {"ids":[],"individual":{},"excluded":{}}
            auto_ids=set(assessment["ids"]);individual=assessment["individual"];excluded=assessment["excluded"]
            p=self.preview if not self.running else None
            batch_available=not self.running and v.get("apply_enabled") and clear_for_update and not p
            batch_rows=[r for r in v.get("releases",[]) if not r["reasons"]]
            if batch_available and batch_rows:
                s.append('<div class="panel batch-controls" id="batch-controls"><h2>Review selected releases together</h2><p class="muted">Tick the releases on their cards, then preview all selected. Choose restart policy on the final reviewed plan, not here.</p>')
                if auto_ids:
                    s.append('<label class="batch-master"><input id="select-all-eligible" type="checkbox" aria-describedby="batch-selection-help"> Select all eligible</label><p id="batch-selection-help" class="muted batch-note">Selects only the '+str(len(auto_ids))+' jointly compatible ordinary releases. Replaces any manual selection; no files are changed. Other releases need explicit review.</p><p id="batch-selection-count" class="muted batch-count" aria-live="polite">0 selected · '+str(len(auto_ids))+' eligible for automatic selection</p>')
                else:s.append('<p class="muted">No automatic selection is safe. Review individual releases and any required dependency group explicitly.</p>')
                s.append(form("preview_selected","Preview selected",secondary=False).replace('<form method="post"','<form id="batch-selection" method="post"',1))
                if auto_ids:
                    s.append(form("preview_all","Preview Update All",secondary=True))
                s.append('</div>')
            def single_card(versions):
                domains={item.get("domain") for item in (versions or [])}
                return next(iter(domains)) if len(domains)==1 and next(iter(domains)) in grouped else None
            review_card=single_card(p.get("versions")) if p else None
            transaction_card=single_card(j.get("versions")) if j else None
            pending=bool(j and j.get("phase")=="RESTART_PENDING")
            rollback_domains={x["domain"] for x in (j or {}).get("versions",[]) if x.get("domain")}
            rollback_reselect=bool(j and j.get("phase")=="COMPLETED" and j.get("trial")!="CANARY" and not rollback_domains<=selected)
            rollback_available=bool(j and j.get("phase") in ("COMPLETED","DEGRADED") and j.get("trial")!="CANARY" and v.get("apply_enabled") and not rollback_reselect)
            def transaction_actions():
                if self.running or p:return ""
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
                s.append('<div class="panel inline-review" id="exact-plan-review"><h2>Review '+esc(p["kind"])+' plan</h2>')
                if p["kind"]=="apply":
                    controlled=any(x.get("first_install") or x.get("unconfigured_install") or x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"])
                    if controlled:s.append('<p class="restart-banner"><b>Manual restart required.</b> This plan includes a first/files-only installation or local file differences. Confirm the files below, then press Restart HA when installation finishes. No automatic restart will occur.</p>')
                    else:s.append('<p class="muted"><b>Restart choice:</b> use the checkbox beside the final confirmation. Checked = automatic restart after configuration passes; unchecked = manual restart.</p>')
                s.append('<pre>'+rowtext({k:p[k] for k in p if k in ("versions","core","plan_hash","action","ids","probes")})+'</pre>')
                if p["kind"]=="apply":
                    choice=restart_choice.replace('value="yes">','value="yes" checked>') if p["auto_restart"] else restart_choice
                    ids=''.join('<input type="hidden" name="selected" value="'+esc(i)+'">' for i in p["ids"])
                    first=[x.get("first_install") or x.get("unconfigured_install") for x in p["versions"] if x.get("first_install") or x.get("unconfigured_install")]
                    if first:
                        s.append('<p class="warn">Explicit restart is required after individually approved first installations or file-only installs in this reviewed plan.</p>')
                        for x in p["versions"]:
                            spec=x.get("first_install") or x.get("unconfigured_install")
                            if spec:s.append('<p class="warn"><b>'+esc(x["domain"])+'</b>: '+esc(spec["post_install"])+'</p>')
                    elif any(x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"]):
                        s.append('<p class="warn">Local files differ from the catalogue. The exact current folder will be backed up and restored on rollback. Review the differences above; explicit restart required.</p>')
                    else:s.append('<p class="muted">Choose whether to restart in the confirmation below.</p>')
                    s.append('<p>Install files and check configuration, then '+('use explicit Restart HA. Setup and runtime acceptance remain separate.' if first or any(x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"]) else 'restart once automatically if checked; otherwise wait for explicit Restart HA.')+'</p>')
                elif p["kind"]=="pending":s.append('<p>'+('Restart HA once after rechecking pending files and configuration.' if p["action"]=="restart" else 'Restore verified original files without a restart if original runtime is still verified.')+'</p>')
                elif p["kind"]=="keep":s.append('<p class="warn">Keep the verified installed files without another restart. Any NOT_READY status remains a functional issue; this will not claim that the integration is healthy. Exact backups remain intact.</p>')
                else:s.append('<p>Restore verified backup and request one normal Core restart.</p>')
                s.append('<p>The bridge, MQTT, SQL data, automations and HA configuration are not changed by this installer.</p>')
                trial_rollback=p["kind"]=="rollback" and j and j.get("trial")=="CANARY"
                can_confirm=bool(v.get("apply_enabled") and not trial_rollback and (p["kind"]=="rollback" or p.get("ids")))
                if p["kind"]=="keep":can_confirm=bool(j and j.get("phase")=="DEGRADED" and v.get("apply_enabled"))
                if p["kind"]=="pending":can_confirm=bool(j and j.get("trial")!="CANARY" and v.get("apply_enabled"))
                if can_confirm and p["kind"]=="pending" and p["action"]=="restart":
                    s.append('<dialog open class="restart-confirmation" id="restart-confirmation" aria-labelledby="restart-question"><h2 id="restart-question">Restart Home Assistant now?</h2><p>Home Assistant will briefly go offline. The exact pending files and configuration are checked again before restart.</p>')
                    s.append(form("cancel","Cancel",secondary=True).replace('<form method="post"','<form class="restart-cancel" method="post"',1))
                    s.append(form("confirm","Restart HA now",'<input type="hidden" name="confirmation" value="'+esc(self.preview_token)+'">'))
                    s.append('</dialog>')
                else:
                    if can_confirm:
                        label="Keep installed files" if p["kind"]=="keep" else "Confirm install" if p["kind"]=="apply" and any(x.get("original_absent") for x in p["versions"]) else "Confirm exact plan"
                        content='<input type="hidden" name="confirmation" value="'+esc(self.preview_token)+'">'
                        if p["kind"]=="apply":
                            manual=any(x.get("first_install") or x.get("unconfigured_install") or x.get("local_baseline") or x.get("local_dependencies") for x in p["versions"])
                            content+='<input type="hidden" name="restart_choice_reviewed" value="yes">'
                            if not manual:content+=choice
                            else:
                                content+='<p class="warn"><b>Manual restart required:</b> install files now, then use Restart HA.</p>'
                                label="Confirm install (restart separately)" if any(x.get("original_absent") for x in p["versions"]) else "Confirm exact plan (restart separately)"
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
                "RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED":"A runtime version and health check is missing.",
                "LOCAL_DRIFT_OR_UNKNOWN":"Safety block: installed release identity is unknown or cannot be uniquely matched. Review the local file comparison; do not force an update.",
                "ALREADY_INSTALLED":"This release is already installed on disk.",
                "LINEAGE_NOT_APPROVED":"The installed release is not an approved upgrade baseline.",
                "DOWNGRADE_OR_SAME":"Not a newer version.",
                "LOCAL_VERSION_INVALID":"Installed version could not be read.",
                "EXPLICIT_REVIEW_REQUIRED":"First installation, files-only or local file differences require explicit review and restart.",
                "MULTIPLE_ELIGIBLE_RELEASES":"More than one eligible version; choose an exact release manually.",
                "AUTOMATIC_DEPENDENCY_REQUIRES_EXPLICIT_REVIEW":"A required dependency is not eligible for automatic selection; select the exact group manually.",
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
            def release_detail(r):
                out='<div><p class="muted">'+esc(r["notes"])+'</p><small class="muted">Source: '+esc(r.get("source_repository",REPO))+'</small>'
                if r["reasons"]:
                    if r["relationship"]=="Newer release available" or r.get("local_state")=="ABSENT":
                        out+='<p class="warn">'+('Install unavailable: ' if r.get("local_state")=="ABSENT" else 'Update unavailable: ')+esc(" ".join(reason_help.get(x,x) for x in r["reasons"]))+'</p>'
                    out+='<details id="eligibility-'+esc(r["id"])+'"><summary>Technical eligibility details</summary><small class="warn">'+esc(", ".join(r["reasons"]))+'</small></details>' 
                else:
                    local=r.get("local_baseline") or r.get("local_dependencies")
                    single=individual.get(r["id"],{});single_reason=single.get("reason")
                    kind=release_kind(r)
                    out+='<span class="'+('good' if kind=="eligible" else "warn")+'">'+('Approved for files-only install' if r.get("unconfigured_install") else 'Approved for individual first installation' if r.get("first_install") else 'Approved compatible update' if kind=="eligible" else 'Catalogue approval; explicit dependency review required')+'</span>'
                    if r["id"] in auto_ids and single_reason:
                        out+='<p class="muted">Compatible only within the eligible group; select it with its required companions.</p>'
                    elif r["id"] not in auto_ids:
                        why=excluded.get(r["id"]) or single_reason
                        if why:out+='<p class="warn">Not automatically selected: '+esc(single.get("explanation") if why==single_reason and single.get("explanation") else reason_help.get(why,why))+'</p>'
                    if single_reason and r["id"] not in auto_ids and single_reason!=excluded.get(r["id"]):
                        out+='<p class="warn">Individual preview unavailable: '+esc(single.get("explanation") or reason_help.get(single_reason,single_reason))+'</p>'
                    if r.get("first_install"):out+='<p class="warn">'+esc(r["first_install"]["post_install"])+'</p>'
                    if r.get("unconfigured_install"):out+='<p class="warn">'+esc(r["unconfigured_install"]["post_install"])+'</p>'
                    if r.get("first_install") or r.get("unconfigured_install") or local:out+='<p class="warn"><b>Manual restart required</b> after installing this release.</p>' 
                    if r.get("local_baseline"):
                        diff=r["local_differences"]
                        out+='<p class="warn">Local files differ from the registered version. Exact backup and individual review required ('+esc(len(diff["extra"]))+' extra, '+esc(len(diff["missing"]))+' missing, '+esc(len(diff["modified"]))+' modified).</p>'
                    if r.get("local_dependencies"):out+='<p class="warn">Local dependency files differ: '+esc(", ".join(r["local_dependencies"]))+'. Review file comparisons and running health first.</p>'
                    if not self.running and v.get("apply_enabled") and clear_for_update and not p:
                        automatic=r["id"] in auto_ids
                        out+='<label class="batch-select"><input form="batch-selection" type="checkbox" name="selected" value="'+esc(r["id"])+'" data-batch-eligible="'+('yes' if automatic else 'no')+'"> Select '+esc(r["label"])+(' for batch' if automatic else ' for explicit review')+'</label><a href="#batch-controls">Review selected ↑</a>'
                        if not single_reason:
                            out+=form("preview_selected","Preview install" if r.get("local_state")=="ABSENT" else "Preview update",'<input type="hidden" name="selected" value="'+esc(r["id"])+'">',False)
                    elif not v.get("apply_enabled"):out+='<p class="warn">Enable production updates in App Configuration to preview this release.</p>'
                if not self.running and clear_for_update and not p and r["status"] in ("staging","candidate","approved") and "DOMAIN_NOT_ALLOWED" not in r["reasons"]:
                    out+=form("download","Verify release files",'<input type="hidden" name="id" value="'+esc(r["id"])+'">',True)
                verified=self.verified.get(r["id"])
                if verified:out+='<p class="good">Release files verified — not installed ('+esc(verified["files"])+' files)<br><code>'+esc(verified["source_commit"])+'</code></p>'
                return out+'</div>'
            def add_card(d,rows):
                rows=sorted_releases(rows)
                latest=newest(rows)
                name=discovered.get(d,{}).get("name") or latest["name"]
                kind=card_kind(rows) if d in selected else "current"
                s.append('<div class="card release-card card-'+kind+'" id="cc-'+esc(d)+'"><div class="card-heading"><b>'+esc(name)+'</b> <span class="badge">'+esc(latest["status"])+'</span><br><span class="muted">'+('Managed' if d in selected else 'Not managed')+'</span><br><code>'+esc(d)+'</code></div><div class="card-versions">Installed on disk: '+esc(latest["installed_label"] or "Not installed / unknown")+'<br>Latest catalogue: '+esc(latest["available_label"])+'<br>'+(relationship_label(latest) if d in selected else esc(latest["relationship"]))+'<br>')
                if kind=="eligible" and release_kind(latest)!="eligible":
                    s.append('<p class="release-status status-eligible"><span aria-hidden="true">⬆</span> Earlier compatible release available below</p>')
                if len(rows)>1:
                    s.append('<details id="older-'+esc(d)+'"><summary>Older catalogue releases ('+str(len(rows)-1)+')</summary>')
                    for r in rows:
                        if r is latest:continue
                        s.append('<p><b>'+esc(r["available_label"])+'</b> · '+esc(r["status"])+'<br>'+esc(r["relationship"])+'</p>'+release_detail(r))
                    s.append('</details>')
                context_error=self.message.startswith(("Safety block:","Review warning:","Explicit review required")) and d in self.message
                s.append('</div><div class="card-actions">'+(('<p class="message" role="status" aria-live="polite">'+esc(self.message)+'</p>') if context_error else '')+release_detail(latest)+(transaction_actions() if transaction_card==d else '')+'</div>')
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
                if affected and transaction_card is None and (pending or rollback_available) and not p:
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
            if p and review_card is None and p["kind"]=="apply":render_review()
            for key,label in (("updates","Managed with updates"),("pending","Restart pending"),("install","Available to install"),("managed","Managed"),("unmanaged","Unmanaged")):
                if key in ("updates","pending","install") and not categories[key]:continue
                s.append('<h2 class="section-label">'+label+'</h2>')
                for d,rows in categories[key]:add_card(d,rows)
                if not categories[key] and key=="managed":s.append('<p class="muted">No other managed components.</p>')
            gaps=[r for r in discovered.values() if r["domain"] not in grouped and r["ownership"]=="TOFOS catalogue gap"]
            other=[r for r in discovered.values() if r["domain"] not in grouped and r["ownership"]!="TOFOS catalogue gap"]
            for r in sorted(gaps,key=lambda r:(r["name"].casefold(),r["domain"])):
                s.append('<div class="card"><div><b>'+esc(r["name"])+'</b> <span class="badge">Catalogue pending</span><br><code>'+esc(r["domain"])+'</code><p class="muted">Register an exact verified release before managing this TOFOS component.</p></div><div>Installed: '+esc(version_label(r["version"]) or "Unknown version")+'<br>Latest catalogue: not registered</div></div>')
            if not batch_rows:s.append('<p class="muted">No compatible updates currently available.</p>')
            if transaction_card is None and (pending or rollback_available) and not p:
                s.append('<div class="panel" id="shared-transaction-actions"><h2>Shared transaction actions</h2>'+transaction_actions()+'</div>')
            if p and review_card is None and p["kind"]!="apply":render_review()
            s.append('</div>')
            s.extend(manage)
            if other:
                s.append('<h2>Others / external</h2><div class="panel"><details><summary>External / unmanaged components ('+str(len(other))+')</summary><p class="muted">HACS or manual ownership not verified. This updater never updates these.</p><ul>')
                for r in other:s.append('<li>'+esc(r["name"])+' · '+esc(r["version"] or "Unknown version")+' <code>'+esc(r["domain"])+'</code></li>')
                s.append('</ul></details></div>')
            s.append('</section><aside class="side" aria-label="Transaction status and output">')
            phase=(j or {}).get("phase")
            short_status="Job running" if self.running else {"RESTART_PENDING":"Restart pending","MANUAL_RECOVERY":"Recovery required","DEGRADED":"Recovery required","COMPLETED":"Update complete","ROLLED_BACK":"Rolled back","ABORTED":"Update stopped"}.get(phase,"No transaction" if not phase else phase.replace("_"," ").title())
            if phase=="COMPLETED" and any(x.get("unconfigured_install") for x in (j or {}).get("versions",[])):short_status="Files installed · setup separate"
            if phase=="COMPLETED" and j.get("functional_acceptance_pending"):short_status="Files kept · functional issue remains"
            status_class="warn" if (j or {}).get("functional_acceptance_pending") or phase in ("RESTART_PENDING","MANUAL_RECOVERY","DEGRADED") else "good" if phase=="COMPLETED" else "muted"
            s.append('<details class="status-drawer" open><summary class="status-summary">Status and output · <span class="'+status_class+'">'+esc(short_status)+'</span></summary>')
            s.append('<div class="panel"><h2>Last transaction / recovery</h2>')
            if j:
                if j.get("trial")=="CANARY" and j.get("phase") not in ("ROLLED_BACK","ABORTED"):s.append('<p class="warn">Legacy trial requires V1.06 recovery before normal updates.</p>')
                s.append('<p><b>'+esc(j.get("phase"))+'</b> · '+esc(j.get("detail"))+'</p>')
                if j.get("phase")=="RESTART_PENDING":
                    s.append('<p class="restart-banner">Restart pending. Files are installed; running code may still be old. Other updates are blocked.</p>')
                    if not self.running and not p and v.get("apply_enabled") and j.get("trial")!="CANARY":
                        s.append(form("preview_pending_restart_status","Restart HA"))
                if j.get("phase")=="DEGRADED":s.append('<p class="warn">Review installed version under the affected component before continuing. No further restart is required just to recheck.</p>')
                if j.get("functional_acceptance_pending"):s.append('<p class="warn">Functional acceptance remains pending: '+esc(j["functional_acceptance_pending"])+'</p>')
                if j.get("phase")=="MANUAL_RECOVERY":s.append('<p class="warn">Stop. Backups and journal retained. Follow the out-of-band recovery guide; no restart loop.</p>')
            else:s.append('<p>No transaction yet.</p>')
            s.append('</div>')
            s.append('<div class="panel status-output"><h2>Live output</h2><p class="message" role="status" aria-live="polite">'+esc(self.message)+'</p>')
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
            s.append('</div></details></aside></div><p class="muted">Staging build. Sync does not modify HA. Runtime checks are not functional acceptance.</p></main><script>'+RESPONSIVE_JS+'</script><script>'+SCROLL_JS+'</script><script>'+CONFIRM_JS+'</script><script>'+BATCH_JS+'</script></body></html>')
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
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; script-src 'sha256-"+SCRIPT_HASH+"' 'sha256-"+RESPONSIVE_HASH+"' 'sha256-"+CONFIRM_HASH+"' 'sha256-"+BATCH_HASH+"'; base-uri 'none'; frame-ancestors 'self'")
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
            require(set(params)<= {"csrf","action","id","selected","confirmation","managed","catalogue_digest","selection_digest","auto_restart","restart_choice_reviewed"},"POST_FIELDS_INVALID")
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
                elif action in ("preview_all","preview_selected","preview_rollback","preview_pending_restart","preview_pending_restart_status","preview_pending_restart_top","preview_pending_cancel","preview_keep_degraded") and str(exc) not in {"CSRF_INVALID","ACTION_INVALID","PLAN_EXPIRED","RESTART_POLICY_INVALID","POST_FIELDS_INVALID"}:
                    message=getattr(exc,"explanation",None) and explain_rejection(exc) or {"ROLLBACK_DOMAINS_MUST_BE_SELECTED":"Reselect all affected components in Managed components before reviewing rollback.","FIRST_INSTALL_CONFIG_ENTRY_EXISTS":"A configuration entry exists. Preserve its settings and remove it only after review before attempting this file update or rollback.","CONFIG_ENTRY_REGISTRY_UNAVAILABLE":"Cannot verify the local configuration-entry registry; no file changes are authorised.","FIRST_INSTALL_SINGLE_ONLY":"Select every required first-install component explicitly in the combined plan, not Update All.","FIRST_INSTALL_EXPLICIT_RESTART_REQUIRED":"Review this first installation with an explicit restart.","LOCAL_BASELINE_SINGLE_ONLY":"Explicitly select every component in this local-folder batch.","LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED":"Review this local-folder update with an explicit restart."}.get(str(exc),str(exc))
                else:raise
                with self.server.controller.guard:
                    self.server.controller._invalidate()
                    self.server.controller.message=message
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
    engine=Engine("/ha_config","/data",configured_sources(opts),Supervisor(os.environ.get("SUPERVISOR_TOKEN","")),allowed,timeout=opts["startup_timeout_seconds"],enable_apply=opts["enable_apply"])
    controller=Controller(engine)
    # Durable pending recovery is independent of the browser and Core itself.
    pending=engine.public_journal()
    if pending and pending.get("phase") not in ("COMPLETED","ABORTED","ROLLED_BACK","DEGRADED","MANUAL_RECOVERY"):
        controller.background(engine.recover)
    Server(("0.0.0.0",8099),controller).serve_forever()
if __name__=="__main__":main()
