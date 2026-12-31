"""Bounded HTTP clients. No arbitrary proxy, routes, command or redirect."""
from __future__ import annotations
import base64, json, math, re, urllib.request, urllib.parse, urllib.error, time
from datetime import datetime,timezone
from catalog import *

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*_args,**_kw): return None

class HTTPFailure(Rejected):
    def __init__(self,kind,status=None):
        self.kind=kind;self.status=status
        super().__init__(kind + (":"+str(status) if status is not None else ""))

class BoundedHTTP:
    def __init__(self,base,token,timeout=15):
        self.base=base;self.token=token;self.timeout=timeout
        self.opener=urllib.request.build_opener(NoRedirect(),urllib.request.ProxyHandler({}))
    def call(self,path,method="GET",body=None,size=8*1024*1024,timeout=None):
        require(path.startswith("/") and not path.startswith("//"),"HTTP_PATH_INVALID")
        headers={"Authorization":"Bearer "+self.token,"Accept":"application/json","User-Agent":"TOFOS-Updater/1.0.20"}
        if self.base=="https://api.github.com":
            headers["X-GitHub-Api-Version"]="2026-03-10"
            headers["Accept"]="application/vnd.github+json"
        if body is not None: headers["Content-Type"]="application/json"
        request=urllib.request.Request(self.base+path,data=canonical(body) if body is not None else None,headers=headers,method=method)
        try:
            with self.opener.open(request,timeout=self.timeout if timeout is None else timeout) as res:
                blob=res.read(size+1)
                require(len(blob)<=size,"HTTP_RESPONSE_TOO_LARGE")
                return read_json(blob)
        except urllib.error.HTTPError as e: raise HTTPFailure("HTTP_REFUSED",e.code) from None
        except (urllib.error.URLError,TimeoutError,OSError): raise HTTPFailure("HTTP_UNAVAILABLE") from None

class GitHub:
    def __init__(self,token,ref,repository=REPO,catalogue_path=CATALOG_PATH,allow_approved_installs=True,restrict_tofos_roots=None):
        require(isinstance(ref,str) and re.fullmatch(r"[A-Za-z0-9_./-]{1,100}",ref) and ".." not in ref and not ref.startswith(("/",".","-")),"CATALOG_REF_INVALID")
        require(isinstance(token,str),"TOKEN_INVALID")
        token=token.strip()
        require(not any(c.isspace() for c in token),"TOKEN_INVALID")
        require(type(allow_approved_installs) is bool,"SOURCE_TRUST_INVALID")
        self.repo_name=valid_repository(repository);path_parts(catalogue_path)
        require(catalogue_path.endswith(".json"),"CATALOG_PATH_INVALID")
        self.catalogue_path=catalogue_path;self.allow_approved_installs=allow_approved_installs;self.restrict_tofos_roots=restrict_tofos_roots
        self.ref=ref;self.http=BoundedHTTP("https://api.github.com",token)
        self.available=bool(token)
        self.base="/repos/"+self.repo_name
        self.trees={}
    def _get(self,path,**kw):
        require(self.available,"GITHUB_TOKEN_NOT_CONFIGURED")
        return self.http.call(self.base+path,**kw)
    def _commit(self):
        try:raw=self._get("/commits/"+urllib.parse.quote(self.ref,safe=""),size=2*1024*1024)
        except HTTPFailure as exc:raise Rejected("GITHUB_BRANCH_ACCESS:"+str(exc)) from None
        sha=raw.get("sha")
        require(isinstance(sha,str) and SHA.fullmatch(sha),"GITHUB_COMMIT_INVALID")
        return sha
    def read_blob(self,commit,path,limit=MAX_FILE):
        require(isinstance(commit,str) and SHA.fullmatch(commit),"SOURCE_COMMIT_INVALID")
        path_parts(path)
        raw=self._get("/contents/"+urllib.parse.quote(path,safe="/")+"?ref="+commit,size=min(16*1024*1024,limit*2+4096))
        require(isinstance(raw,dict) and raw.get("type")=="file" and raw.get("encoding")=="base64" and raw.get("path")==path,"GITHUB_CONTENT_INVALID")
        try: data=base64.b64decode("".join(raw["content"].split()),validate=True)
        except (KeyError,ValueError,TypeError,AttributeError): raise Rejected("GITHUB_CONTENT_ENCODING") from None
        require(len(data)<=limit and raw.get("size")==len(data) and raw.get("sha")==git_blob(data),"GITHUB_BLOB_MISMATCH")
        return data
    def sync(self):
        try:repo=self._get("",size=512*1024)
        except HTTPFailure as exc:raise Rejected("GITHUB_REPOSITORY_ACCESS:"+str(exc)) from None
        require(isinstance(repo,dict) and isinstance(repo.get("full_name"),str) and repo["full_name"].casefold()==self.repo_name.casefold() and repo.get("private") is True,"GITHUB_REPOSITORY_IDENTITY_INVALID")
        sha=self._commit()
        try:data=self.read_blob(sha,self.catalogue_path,2*1024*1024)
        except HTTPFailure as exc:raise Rejected("GITHUB_CATALOGUE_ACCESS:"+str(exc)) from None
        return sha,hash_bytes(data),read_json(data)
    def validated(self,raw,allowed):
        entries=validate_catalog(raw,allowed,self.repo_name,self.restrict_tofos_roots)
        for e in entries.values():
            # Legacy main source retains byte-identical normalized entries for
            # the pinned canary. Authority is attached by the configured client.
            if self.repo_name.casefold()!=REPO.casefold():e["source_repo"]=self.repo_name
            if not self.allow_approved_installs:e["source_install_trusted"]=False
        return entries
    def verify_release_tree(self,e):
        sha=e["source_commit"]
        if sha not in self.trees:
            commit=self._get("/git/commits/"+sha,size=512*1024)
            tree_sha=commit.get("tree",{}).get("sha")
            require(commit.get("sha")==sha and isinstance(tree_sha,str) and SHA.fullmatch(tree_sha),"GITHUB_TREE_COMMIT_INVALID")
            raw=self._get("/git/trees/"+tree_sha+"?recursive=1",size=12*1024*1024)
            require(raw.get("truncated") is False and isinstance(raw.get("tree"),list),"GITHUB_TREE_TRUNCATED")
            self.trees[sha]=raw["tree"]
            if len(self.trees)>4:self.trees.pop(next(iter(self.trees)))
        root=e["source_root"]+"/"
        actual={}
        for row in self.trees[sha]:
            path=row.get("path","")
            if not path.startswith(root):continue
            if row.get("type")=="tree":continue
            require(row.get("type")=="blob" and row.get("mode") in ("100644","100755"),"GITHUB_SYMLINK_OR_SPECIAL")
            name=path[len(root):];path_parts(name)
            require(name not in actual,"GITHUB_DUPLICATE_FILE")
            actual[name]=(row.get("size"),row.get("sha"))
        require(actual=={p:(v["size"],v["git_blob_sha"]) for p,v in e["files"].items()},"GITHUB_RELEASE_TREE_MISMATCH")
    def fetch(self,e,path):
        blob=self.read_blob(e["source_commit"],e["source_root"]+"/"+path)
        verify_file(blob,e["files"][path]);return blob

class GitHubSources:
    """Explicit private GitHub sources only; no arbitrary hosts or credential reuse."""
    def __init__(self,clients):
        require(1<=len(clients)<=5,"SOURCE_COUNT_INVALID")
        self.clients={c.repo_name.casefold():c for c in clients}
        require(len(self.clients)==len(clients),"DUPLICATE_REPOSITORY")
    def sync(self):
        records=[]
        for key,c in self.clients.items():
            try:sha,digest,raw=c.sync()
            except Rejected as exc:raise Rejected("SOURCE "+c.repo_name+": "+str(exc)) from None
            records.append({"repo":key,"commit":sha,"digest":digest,"ref":c.ref,"path":c.catalogue_path,"approved_installs":c.allow_approved_installs,"catalogue":raw})
        meta=[{k:v for k,v in r.items() if k!="catalogue"} for r in records]
        return (records[0]["commit"] if len(records)==1 else hash_bytes(canonical(meta))),hash_bytes(canonical(meta)),records
    def validated(self,records,allowed):
        require(isinstance(records,list) and len(records)==len(self.clients),"SOURCES_INVALID")
        out={};domains={};seen=set()
        for r in records:
            k=r.get("repo")
            require(k in self.clients and k not in seen,"SOURCE_IDENTITY_INVALID")
            seen.add(k);c=self.clients[k]
            rows=c.validated(r.get("catalogue"),allowed)
            for ident,e in rows.items():
                d=e["domain"];require(domains.get(d,k)==k and ident not in out,"DUPLICATE_DOMAIN_SOURCE:"+d)
                domains[d]=k;out[ident]=e
        require(len(out)<=200,"RELEASE_COUNT_INVALID")
        return out
    def _client(self,e):
        key=e.get("source_repo",REPO).casefold()
        require(key in self.clients,"SOURCE_IDENTITY_INVALID")
        return self.clients[key]
    def verify_release_tree(self,e):return self._client(e).verify_release_tree(e)
    def fetch(self,e,path):return self._client(e).fetch(e,path)

class Supervisor:
    """Explicit permitted calls only; fixed legacy read-only check, no arbitrary service execution."""
    def __init__(self,token):
        self.http=BoundedHTTP("http://supervisor",token,timeout=10)
        self.available=bool(token)
    def _call(self,path,method="GET",body=None,**kw):
        require(self.available,"SUPERVISOR_TOKEN_MISSING")
        return self.http.call(path,method,body,**kw)
    def core_version(self):
        raw=self._call("/core/info",size=128*1024)
        require(raw.get("result")=="ok" and isinstance(raw.get("data"),dict),"SUPERVISOR_INFO_FAILED")
        v=raw["data"].get("version");version(v);return v
    def health(self):
        # Core /api/config includes state and recovery flags; missing flags fail closed.
        try:
            cfg=self._call("/core/api/config",size=4*1024*1024)
            if not isinstance(cfg,dict): return "UNKNOWN",None
            if cfg.get("safe_mode") is True or cfg.get("recovery_mode") is True: return "RECOVERY",cfg
            if cfg.get("safe_mode") is not False or cfg.get("recovery_mode") is not False: return "UNKNOWN",None
            if str(cfg.get("state","")).lower()=="running":return "RUNNING",cfg
            if str(cfg.get("state","")).lower() in ("starting","not_running","stopping","stopped"):return "STARTING",cfg
            return "UNKNOWN",None
        except HTTPFailure as e:
            if e.status in (401,403):return "AUTH_FAILED",None
            if e.status in (502,503,504):return "UNAVAILABLE",None
            if e.kind=="HTTP_UNAVAILABLE":return "UNKNOWN",None
            return "UNKNOWN",None
        except Rejected:return "UNKNOWN",None
    def check(self):
        try:
            raw=self._call("/core/check","POST",{},size=1024*1024,timeout=180)
            return "PASS" if raw.get("result")=="ok" else "FAIL"
        except HTTPFailure as e:
            if e.status in (400,422):return "FAIL"
            return "UNKNOWN"
    def restart(self):
        # HA checks and refuses force=false during a DB migration. Never bypass.
        try:
            raw=self._call("/core/restart","POST",{"force":False,"safe_mode":False},size=128*1024,timeout=180)
            return "ACCEPTED" if raw.get("result")=="ok" else "REFUSED"
        except HTTPFailure as e:
            if e.status in (400,401,403,409,422):return "REFUSED"
            return "AMBIGUOUS"
    def daikin_post_setup_probe(self,config,not_before,entry_id):
        """Fixed read-only state proof for the exact commissioned-off Daikin recovery."""
        domain="tofos_daikin_altherma";ver="4.0.2"
        if domain not in config.get("components",[]):return "NOT_LOADED"
        def fresh(state,boundary):
            try:
                at=datetime.fromisoformat(state["last_updated"].replace("Z","+00:00"))
                return at.tzinfo is not None and at>=boundary and -5<=(datetime.now(timezone.utc)-at).total_seconds()<=90
            except (ValueError,TypeError,KeyError,AttributeError):return False
        try:
            boundary=datetime.fromisoformat(not_before.replace("Z","+00:00"))
            if boundary.tzinfo is None or boundary>datetime.now(timezone.utc):return "STALE_RUNTIME"
            rows=self._call("/core/api/services",size=10*1024*1024)
            names={"check","diagnostics","sources","snapshot","monitor"}
            if not isinstance(rows,list) or not any(isinstance(x,dict) and x.get("domain")==domain and isinstance(x.get("services"),dict) and set(x["services"])==names for x in rows):return "SERVICE_MISSING"
            for _ in range(2):
                st=self._call("/core/api/states/sensor.tofos_daikin_altherma_status",size=128*1024)
                sn=self._call("/core/api/states/sensor.tofos_daikin_altherma_poll_snapshot",size=512*1024)
                if not isinstance(st,dict) or not isinstance(sn,dict) or not isinstance(st.get("attributes"),dict) or not isinstance(sn.get("attributes"),dict):return "NOT_VERIFIED"
                a=st["attributes"];b=sn["attributes"]
                if a.get("version")!=ver or b.get("version")!=ver:return "VERSION_MISMATCH"
                if not fresh(st,boundary) or not fresh(sn,boundary):return "STALE_RUNTIME"
                if (st.get("state")!="OBSERVE" or a.get("owner_mode")!="READ_ONLY" or a.get("commissioning") is not True
                    or a.get("history")!="COMMISSIONING_PENDING" or a.get("last_success_utc") is not None or "last_success_utc" not in a
                    or b.get("schema")!="tofos_daikin_device_snapshot_v1" or b.get("domain")!=domain or b.get("entry_id")!=entry_id
                    or b.get("owner_mode")!="READ_ONLY" or b.get("status")!="OBSERVE" or b.get("quality")!="OBSERVE" or b.get("ok") is not False
                    or b.get("last_success_utc") is not None or "last_success_utc" not in b):return "NOT_READY"
                pid=b.get("poll_id")
                if not isinstance(pid,str) or not re.fullmatch(r"[0-9a-f]{32}:[1-9][0-9]*",pid):return "NOT_VERIFIED"
                if a.get("poll_id")!=pid or sn.get("state")!=pid:continue
                fields=b.get("fields");mon=b.get("monitor")
                if not isinstance(fields,dict) or len(fields)!=29 or not all(isinstance(f,dict) and f.get("quality")=="WAITING" and all(k in f and f[k] is None for k in ("raw_value","value","observed_at_utc")) for f in fields.values()):return "NOT_READY"
                if not isinstance(mon,dict) or mon.get("schema")!="tofos_heat_pump_monitor_sources_v1" or mon.get("entry_id")!=entry_id or mon.get("version")!=ver or mon.get("status")!="OBSERVE" or mon.get("owner_mode")!="READ_ONLY" or mon.get("quality")!="WAITING" or mon.get("daikin_poll_id")!=pid or any(k not in mon or mon[k] is not None for k in ("thermal_power_kw","electrical_power_kw","cop_live")):return "NOT_READY"
                return "LOADED_VERSION_VERIFIED"
            return "NOT_VERIFIED"
        except (Rejected,ValueError,TypeError,AttributeError):return "NOT_VERIFIED"

    def card_runtime_services(self):
        """One read-only registration snapshot for the visible readiness cards."""
        return self._call("/core/api/services",size=10*1024*1024,timeout=8)

    def runtime_probe_observation(self,e,config,services_snapshot=None):
        observed={}
        result=self.runtime_probe(e,config,observation=observed,services_snapshot=services_snapshot)
        return result,observed

    def runtime_probe(self,e,config,not_before=None,review_not_ready=False,observation=None,services_snapshot=None):
        # Read an exact catalogue sensor's version, and component/service registration.
        # Apart from fixed reviewed response-only checks, read state and registration only.
        # Only fixed allowlisted health states and bounded version/time fields.
        # Never expose arbitrary HA state strings or response attributes.
        if observation is not None:
            observation["checked_at"]=datetime.now(timezone.utc).isoformat()
        def record(state,v,when):
            if observation is None:return
            known={"SOURCE_MISSING","READY","RUNNING","STARTING","SQL_READY","SQL_NOT_READY","WAITING_FOR_FIRST_COMMIT","COLLECTING_PROVISIONAL","CAPACITY_UNQUALIFIED","WAIT_CAPACITY_PROVIDER","DEGRADED","FAULT","ERROR","OBSERVE","unknown","unavailable","NOT_READY","IDLE","OFF"}
            expected=e.get("runtime_states") or []
            observation["state"]=state if isinstance(state,str) and (state in known or state in expected) and len(state)<=100 else "unrecognized (redacted)"
            observation["version"]=v if isinstance(v,str) and len(v)<=32 and VERSION.fullmatch(v) else "unverified"
            if isinstance(when,str) and len(when)<=40:
                try:
                    parsed=datetime.fromisoformat(when.replace("Z","+00:00"))
                    if parsed.tzinfo is not None:observation["updated_at"]=parsed.astimezone(timezone.utc).isoformat()
                except ValueError:pass
        if e["domain"] not in config.get("components",[]):return "NOT_LOADED"
        try:
            kind=runtime_probe_kind(e)
            if kind=="shed_beta_diagnostics":
                # Exact reviewed .02/.03 service pair, no catalogue-selected
                # operation or parameters. Both production and synthetic mode
                # must be OFF, including review_not_ready/rollback.
                boundary=None
                if not_before:
                    try:
                        boundary=datetime.fromisoformat(not_before.replace("Z","+00:00"))
                        if boundary.tzinfo is None or datetime.now(timezone.utc)<boundary:return "STALE_RUNTIME"
                    except (ValueError,TypeError,AttributeError):return "STALE_RUNTIME"
                rows=services_snapshot if services_snapshot is not None else self._call("/core/api/services",size=10*1024*1024)
                if not isinstance(rows,list) or not any(isinstance(x,dict) and x.get("domain")=="tofos_load_shedding" and isinstance(x.get("services"),dict) and {"diagnostics","canary_test_status"}<=x["services"].keys() for x in rows):return "SERVICE_MISSING"
                response=self._call("/core/api/services/tofos_load_shedding/diagnostics?return_response","POST",{},size=256*1024,timeout=10)
                if not isinstance(response,dict) or response.get("changed_states")!=[] or not isinstance(response.get("service_response"),dict):return "NOT_VERIFIED"
                answer=response["service_response"];v=answer.get("version");stamp=answer.get("checked_at_utc")
                record(answer.get("status"),v,stamp)
                if not isinstance(v,str) or v!=e["runtime_version"]:return "VERSION_MISMATCH"
                if answer.get("domain")!="tofos_load_shedding" or answer.get("ok") is not True or answer.get("status")!="OFF" or answer.get("owner_mode")!="OFF" or answer.get("production_writes_approved") is not False or answer.get("operating_authority")!="CORE_MAPPING_OBSERVER" or answer.get("core_mapping_mode")!="OBSERVE":return "NOT_READY"
                try:
                    if not isinstance(stamp,str) or len(stamp)>40:return "NOT_READY"
                    observed=datetime.fromisoformat(stamp.replace("Z","+00:00"))
                    if observed.tzinfo is None:return "NOT_READY"
                    age=(datetime.now(timezone.utc)-observed).total_seconds()
                    if not -5<=age<=60 or (boundary is not None and observed<boundary):return "STALE_RUNTIME"
                except (ValueError,TypeError,AttributeError):return "NOT_READY"
                response=self._call("/core/api/services/tofos_load_shedding/canary_test_status?return_response","POST",{},size=256*1024,timeout=10)
                if not isinstance(response,dict) or response.get("changed_states")!=[] or not isinstance(response.get("service_response"),dict):return "NOT_VERIFIED"
                test=response["service_response"]
                if test.get("version")!=e["runtime_version"]:return "VERSION_MISMATCH"
                if test.get("ok") is not True or test.get("scope")!="CANARY_ONLY" or test.get("mode")!="OFF" or test.get("physical_writes") is not False or test.get("production_writes_approved") is not False:
                    if observation is not None and test.get("mode")=="TEST" and test.get("scope")=="CANARY_ONLY":
                        observation["canary_test_mode"]="TEST";observation["state"]="TEST"
                    return "NOT_READY"
                return "LOADED_VERSION_VERIFIED"
            if kind=="settled_check_v40001":
                # Fixed response-only endpoint; no catalogue-supplied service names or body.
                rows=services_snapshot if services_snapshot is not None else self._call("/core/api/services",size=10*1024*1024)
                if not isinstance(rows,list) or not any(isinstance(x,dict) and x.get("domain")=="tofos_settled_actuals_v4" and "check" in x.get("services",{}) for x in rows):return "SERVICE_MISSING"
                if not_before:
                    try:
                        boundary=datetime.fromisoformat(not_before.replace("Z","+00:00"))
                        if boundary.tzinfo is None or datetime.now(timezone.utc)<boundary:return "STALE_RUNTIME"
                    except (ValueError,TypeError,AttributeError):return "STALE_RUNTIME"
                response=self._call("/core/api/services/tofos_settled_actuals_v4/check?return_response","POST",{},size=256*1024,timeout=10)
                if not isinstance(response,dict) or response.get("changed_states")!=[] or not isinstance(response.get("service_response"),dict):return "NOT_VERIFIED"
                answer=response["service_response"];v=answer.get("version")
                record(answer.get("status"),v,answer.get("as_of_utc"))
                if not isinstance(v,str) or version(v)!=version(e["runtime_version"]):return "VERSION_MISMATCH"
                if answer.get("ok") is not True or answer.get("status")!="SQL_READY" or answer.get("schema")!="settled_actuals_v4_01" or answer.get("source_table")!="tofos_capture.tofos_v4_accounting_result" or answer.get("writes") is not False or answer.get("mqtt") is not False or answer.get("ownership")!="DERIVED_READ_ONLY" or not isinstance(answer.get("as_of_utc"),str):return "NOT_READY"
                try:
                    if datetime.fromisoformat(answer["as_of_utc"].replace("Z","+00:00")).tzinfo is None:return "NOT_READY"
                except (ValueError,AttributeError,TypeError):return "NOT_READY"
                return "LOADED_VERSION_VERIFIED"
            ent=e.get("runtime_entity")
            if not ent or not e.get("runtime_version"):return "MANUAL"
            s=self._call("/core/api/states/"+urllib.parse.quote(ent,safe=""),size=512*1024)
            if not isinstance(s,dict) or not isinstance(s.get("attributes"),dict):return "NOT_VERIFIED"
            state=s.get("state")
            record(state,s["attributes"].get("version"),s.get("last_updated"))
            ready=state in (e.get("runtime_states") or [])
            if kind=="solar_forecast_v40001":
                # Operational forecast, not an unconstrained numeric wildcard.
                a=s["attributes"]
                try:number=float(state) if isinstance(state,str) else float("nan")
                except ValueError:number=float("nan")
                ready=math.isfinite(number) and number>=0 and a.get("sql_ready") is True and a.get("history_registered") is True and "last_error" in a and a["last_error"] in (None,"")
            if not ready and not review_not_ready:return "NOT_READY"
            if not ready and (not isinstance(state,str) or not state or len(state)>100 or state.lower() in ("unknown","unavailable")):return "NOT_READY"
            v=s.get("attributes",{}).get("version")
            if not isinstance(v,str) or version(v)!=version(e["runtime_version"]):return "VERSION_MISMATCH"
            if not_before:
                try:
                    observed=datetime.fromisoformat(s["last_updated"].replace("Z","+00:00"))
                    boundary=datetime.fromisoformat(not_before)
                    if observed.tzinfo is None or observed < boundary:return "STALE_RUNTIME"
                except (KeyError,TypeError,ValueError):return "STALE_RUNTIME"
            probe=e.get("read_only_probe")
            if probe:
                domain,service=probe.split(".")
                rows=services_snapshot if services_snapshot is not None else self._call("/core/api/services",size=10*1024*1024)
                if not isinstance(rows,list) or not any(isinstance(x,dict) and x.get("domain")==domain and service in x.get("services",{}) for x in rows):return "SERVICE_MISSING"
            return "LOADED_VERSION_VERIFIED" if ready else "LOADED_VERSION_NOT_READY:"+state
        except HTTPFailure as exc:
            if observation is not None:observation["http_reason"]=exc.kind+(" ("+str(exc.status)+")" if type(exc.status) is int and 100<=exc.status<=599 else "")
            return "NOT_VERIFIED"
        except Rejected:return "NOT_VERIFIED"
    def migration(self):
        try:
            state=self._call("/core/api/core/state",size=128*1024)
            value=state.get("recorder_state",{}).get("migration_in_progress")
            if type(value) is bool: return value
        except (HTTPFailure,Rejected,AttributeError):pass
        return None
