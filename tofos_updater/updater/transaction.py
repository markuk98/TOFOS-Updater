"""Journalled updater. All paths derived from validated owner IDs, never UI input."""
from __future__ import annotations
import contextlib, fcntl, json, os, shutil, time, uuid
from datetime import datetime,timezone
from pathlib import Path
from catalog import *
from canary import *

DAIKIN_POST_SETUP_DOMAIN="tofos_daikin_altherma"
DAIKIN_POST_SETUP_VERSION="4.0.2"
DAIKIN_POST_SETUP_SOURCE_PIN="6d4ddf606e1cb6a1e8c830406a0e0b7648e5c1751542dbb130ca35e746c4a487"
AUTO_RECHECK_LIMIT=20
AUTO_RECHECK_INTERVAL=30
AUTO_RECHECK_TIMEOUT_DETAIL="Core readiness or restart result unknown; stop rather than retry"
TERMINAL={"COMPLETED","ABORTED","ROLLED_BACK","DEGRADED","MANUAL_RECOVERY"}
def utc():return datetime.now(timezone.utc).isoformat()

def fsync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def durable_write(p,b):
    require(regular_dir(p.parent),"JOURNAL_DIRECTORY_UNSAFE")
    temp=p.parent/(p.name+".tmp-"+uuid.uuid4().hex)
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(b);f.flush();os.fsync(f.fileno())
    os.replace(temp,p);fsync_dir(p.parent)
def mkdir_safe(path):
    if path.exists() or path.is_symlink():require(regular_dir(path),"UNSAFE_DIRECTORY")
    else:
        path.mkdir(mode=0o700);fsync_dir(path.parent)
def fsync_tree(path):
    for dirname,dirs,files in os.walk(path,topdown=False,followlinks=False):
        for name in files:
            fd=os.open(Path(dirname)/name,os.O_RDONLY|os.O_NOFOLLOW)
            try:os.fsync(fd)
            finally:os.close(fd)
        fsync_dir(dirname)
def rename(a,b):
    require(not b.exists() and not b.is_symlink(),"RENAME_TARGET_EXISTS")
    os.rename(a,b);fsync_dir(a.parent)
    if a.parent!=b.parent:fsync_dir(b.parent)
def backup_copy(src,dst,expected):
    require(scan_tree(src)==expected,"ORIGINAL_CHANGED")
    require(not dst.exists() and not dst.is_symlink(),"BACKUP_EXISTS")
    shutil.copytree(src,dst,symlinks=True)
    for dirname,dirs,files in os.walk(src,followlinks=False):
        rel=Path(dirname).relative_to(src)
        for name in [""]+files:
            a=Path(dirname)/name;b=dst/rel/name
            st=a.lstat();other=b.lstat()
            require(not a.is_symlink() and not b.is_symlink(),"BACKUP_LINK")
            if (other.st_uid,other.st_gid)!=(st.st_uid,st.st_gid):os.chown(b,st.st_uid,st.st_gid,follow_symlinks=False)
            require(stat.S_IMODE(b.lstat().st_mode)==stat.S_IMODE(st.st_mode),"BACKUP_MODE_MISMATCH")
    require(scan_tree(dst)==expected,"BACKUP_MISMATCH")
    fsync_tree(dst);fsync_dir(dst.parent)

class Engine:
    def __init__(self,config,data,github,supervisor,allowed,timeout=300,enable_apply=False,clock=None,sleep=None,hook=None,enable_canary_test=False):
        self.config=Path(config);self.data=Path(data);self.live=self.config/"custom_components"
        require(regular_dir(self.config) and regular_dir(self.data),"ROOT_UNSAFE")
        self.github=github;self.supervisor=supervisor
        self.selection_path=self.data/"managed_domains.json"
        self.allowed=set(valid_domain(x) for x in allowed)
        if self.selection_path.exists() or self.selection_path.is_symlink():
            require(not self.selection_path.is_symlink() and self.selection_path.is_file() and self.selection_path.stat().st_size<=16384,"MANAGED_DOMAINS_INVALID")
            raw=read_json(self.selection_path.read_bytes())
            require(isinstance(raw,dict) and raw.get("schema")==1,"MANAGED_DOMAINS_INVALID")
            selected=raw.get("domains")
            require(isinstance(selected,list) and len(selected)<=100 and all(isinstance(x,str) for x in selected) and len(selected)==len(set(selected)),"MANAGED_DOMAINS_INVALID")
            self.allowed=set(valid_domain(x) for x in selected)
        self.timeout=timeout;self.enable_apply=enable_apply;self.enable_canary_test=enable_canary_test;self.clock=clock or time.monotonic;self.sleep=sleep or time.sleep;self.hook=hook or (lambda *_:None)
        self.active=self.data/"active.json";self.trans=self.data/"transactions"
        self.work=self.config/".tofos_updater"
        mkdir_safe(self.trans)
        self.entries={};self.catalogue=None;self.core=None;self.health_state="UNKNOWN";self.installed={};self.discovered={}
    @contextlib.contextmanager
    def lock(self):
        fd=os.open(self.data/"transaction.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise Rejected("TRANSACTION_BUSY")
            yield
        finally:os.close(fd)
    def sync(self):
        sha,digest,raw=self.github.sync()
        entries=self.github.validated(raw,self.allowed) if hasattr(self.github,"validated") else validate_catalog(raw,self.allowed)
        self.entries=entries;self.catalogue={"commit":sha,"digest":digest}
        self.core=self.supervisor.core_version(); self.health_state,_=self.supervisor.health()
        self.refresh_inventory()
        self.log_inventory_differences()
        return self.view()
    def log_inventory_differences(self):
        # Operator diagnostics are filenames, lengths and hashes only; no local
        # contents, credential values, config or HTTP request/response logging.
        for domain in sorted(self.allowed):
            row=self.installed.get(domain,{})
            for entry in row.get("file_mismatches",[]):
                print("TOFOS Updater file comparison: "+json.dumps({"domain":domain,"comparison_version":row["comparison_version"],"source_commit":row["comparison_commit"],**entry},ensure_ascii=True),flush=True)
            if row.get("state")=="UNSAFE_OR_INVALID" or row.get("state")=="DRIFT_OR_UNKNOWN" and not row.get("version_match_id"):
                print("TOFOS Updater inventory: "+json.dumps({"domain":domain,"state":row["state"],"installed_version":row.get("installed_version"),"reason":row.get("inventory_error","No unique registered version")},ensure_ascii=True),flush=True)
    def catalogue_domains(self):
        return {e["domain"] for e in self.entries.values()}
    def selectable_domains(self):
        return {e["domain"] for e in self.entries.values() if e["status"]!="withdrawn"}
    def refresh_inventory(self):
        self.discovered=discover_components(self.live)
        # Inspect all known catalogue domains, including unchecked installed consumers,
        # so their dependency constraints cannot disappear when unchecked.
        self.installed=inventory(self.entries,self.live,self.allowed|self.catalogue_domains())
    def set_managed_domains(self,selected,catalogue_digest,selection_digest):
        with self.lock():
            require(self.catalogue is not None and catalogue_digest==self.catalogue["digest"] and selection_digest==hash_bytes(canonical(sorted(self.allowed))),"STALE_CATALOGUE_SELECTION")
            require(isinstance(selected,list) and len(selected)<=100 and all(isinstance(x,str) for x in selected) and len(selected)==len(set(selected)),"MANAGED_DOMAINS_INVALID")
            chosen=set(valid_domain(x) for x in selected)
            require(chosen<=self.selectable_domains(),"DOMAIN_NOT_IN_CATALOGUE")
            self._check_clear()
            # A cleared transaction is history, not an ongoing management grant.
            # Completed rollback remains available after explicitly reselecting its owners.
            entries={ident:dict(e,not_allowed=e["domain"] not in chosen) for ident,e in self.entries.items()}
            discovered=discover_components(self.live)
            installed=inventory(entries,self.live,chosen|self.catalogue_domains())
            durable_write(self.selection_path,canonical({"schema":1,"domains":sorted(chosen)}))
            self.allowed=chosen
            self.entries=entries;self.discovered=discovered;self.installed=installed
            return self.view()
    def view(self):
        rows=[]
        for ident,e in sorted(self.entries.items(),key=lambda x:(x[1]["domain"],x[1]["install_order"])):
            inst=self.installed.get(e["domain"],{})
            disk_version=inst.get("installed_version") or self.discovered.get(e["domain"],{}).get("version")
            rows.append({"id":ident,"domain":e["domain"],"name":e["name"],"version":e["manifest_version"],"label":e["release_label"],
                         "status":e["status"],"source_repository":e.get("source_repo",REPO),"installed":disk_version,"installed_label":version_label(disk_version),"available_label":version_label(e["manifest_version"]),"relationship":version_relation(disk_version,e["manifest_version"],inst.get("match_id")==ident),"local_state":inst.get("state"),"reasons":eligible(e,inst,self.core),"notes":e["notes"],"first_install":e.get("first_install"),"unconfigured_install":e.get("unconfigured_install"),"local_baseline":is_local_baseline(inst),"local_differences":inst.get("local_differences"),"file_mismatches":inst.get("file_mismatches",[]),"comparison_version":inst.get("comparison_version"),"comparison_commit":inst.get("comparison_commit"),"inventory_error":inst.get("inventory_error"),"local_dependencies":[dep["domain"] for dep in e["dependencies"] if is_local_baseline(self.installed.get(dep["domain"],{}))]})
        catalogued=self.catalogue_domains()
        discovered=[{"domain":d,**r,"ownership":"TOFOS catalogue" if d in catalogued else "TOFOS catalogue gap" if DOMAIN.fullmatch(d) else "External / unmanaged"} for d,r in sorted(self.discovered.items())]
        reports=[{"domain":d,"installed_version":r.get("installed_version"),"comparison_version":r.get("comparison_version"),"comparison_commit":r.get("comparison_commit"),"mismatches":r.get("file_mismatches",[]),"state":r["state"],"error":r.get("inventory_error")} for d,r in sorted(self.installed.items()) if d in self.allowed and r["state"] in ("DRIFT_OR_UNKNOWN","UNSAFE_OR_INVALID")]
        return {"file_reports":reports,"catalogue":self.catalogue,"core_version":self.core,"core_health":self.health_state,"apply_enabled":self.enable_apply,
                "releases":rows,"canary_enabled":self.enable_canary_test and not self.enable_apply,"discovered":discovered,"managed_domains":sorted(self.allowed),"selection_digest":hash_bytes(canonical(sorted(self.allowed))),"selectable_domains":sorted(self.selectable_domains()),"journal":self.public_journal()}
    def read(self):
        if not self.active.exists() and not self.active.is_symlink():return None
        require(self.active.is_file() and not self.active.is_symlink(),"JOURNAL_UNSAFE")
        require(self.active.stat().st_size<=16*1024*1024,"JOURNAL_TOO_LARGE")
        j=read_json(self.active.read_bytes())
        require(isinstance(j,dict) and j.get("schema")==1 and isinstance(j.get("id"),str) and re.fullmatch(r"[0-9a-f]{32}",j["id"]), "JOURNAL_INVALID")
        require(isinstance(j.get("owners"),list) and len(j["owners"])<=50,"JOURNAL_INVALID")
        seen=set()
        for o in j["owners"]:
            d=valid_domain(o.get("domain"));require(d not in seen and (d in self.allowed or j.get("phase") in {"COMPLETED","ABORTED","ROLLED_BACK"}),"JOURNAL_DOMAIN_INVALID");seen.add(d)
            require(isinstance(o.get("target_identity"),dict) and (isinstance(o.get("original"),dict) and not o.get("original_absent") or o.get("original") is None and o.get("original_absent") is True and bool(o.get("unconfigured_install"))),"JOURNAL_OWNER_INVALID")
        return j
    def public_journal(self):
        try:j=self.read()
        except Exception:return {"phase":"MANUAL_RECOVERY","detail":"JOURNAL_INVALID"}
        if j is None:return None
        return {k:j.get(k) for k in ("id","phase","detail","updated","events","versions","rollback_probes","trial","auto_restart","pending_since","restarts","functional_acceptance_pending","activation_evidence","automatic_verification","runtime_warnings","dependency_warnings","runtime_unverified")}
    def _write(self,j,phase,detail):
        j["phase"]=phase;j["detail"]=detail;j["updated"]=utc()
        j.setdefault("events",[]).append({"utc":j["updated"],"phase":phase,"detail":detail})
        durable_write(self.active,canonical(j))
        tx=self.trans/j["id"]
        mkdir_safe(tx);durable_write(tx/"journal.json",canonical(j))
        self.hook(phase,j)
    def _check_clear(self):
        j=self.read()
        # An unresolved transaction needs verified recovery evidence or explicit
        # review; never overwrite it with another plan.
        require(j is None or j["phase"] in {"COMPLETED","ABORTED","ROLLED_BACK"},"PREVIOUS_TRANSACTION_REQUIRES_REVIEW")
        require(j is None or j.get("trial")!="CANARY" or self.enable_canary_test or j["phase"] in {"ABORTED","ROLLED_BACK"},"LEGACY_TRIAL_REQUIRES_V106_RECOVERY")
    def _config_entry_rows(self):
        # Read registry safely; callers inspect only relevant domains and bounded
        # identity/boolean fields. Never publish entry data or credentials.
        registry=self.config/".storage"/"core.config_entries"
        try:
            require(regular_dir(registry.parent),"CONFIG_ENTRY_REGISTRY_UNAVAILABLE")
            fd=os.open(registry,os.O_RDONLY|os.O_NOFOLLOW)
            try:
                before=os.fstat(fd)
                require(stat.S_ISREG(before.st_mode) and before.st_size<=16*1024*1024,"CONFIG_ENTRY_REGISTRY_UNAVAILABLE")
                with os.fdopen(fd,"rb",closefd=False) as f:raw=f.read(16*1024*1024+1)
                after=os.fstat(fd)
                require(len(raw)==before.st_size==after.st_size and before.st_mtime_ns==after.st_mtime_ns and registry.stat().st_ino==before.st_ino,"CONFIG_ENTRY_REGISTRY_UNAVAILABLE")
            finally:os.close(fd)
            data=read_json(raw);rows=data["data"]["entries"]
            require(isinstance(rows,list) and all(isinstance(r,dict) and isinstance(r.get("domain"),str) for r in rows),"CONFIG_ENTRY_REGISTRY_UNAVAILABLE")
        except (OSError,ValueError,KeyError,TypeError):raise Rejected("CONFIG_ENTRY_REGISTRY_UNAVAILABLE") from None
        return rows
    def _check_first_install(self,owners):
        domains={o["domain"] for o in owners if o.get("first_install") or o.get("unconfigured_install")}
        if domains:require(not any(r["domain"] in domains for r in self._config_entry_rows()),"FIRST_INSTALL_CONFIG_ENTRY_EXISTS")
    def _check_unconfigured(self,owners,config,*,advisory_dependencies=False):
        inactive=[o for o in owners if o.get("unconfigured_install")]
        if not inactive:return
        self._check_first_install(inactive)
        require(isinstance(config,dict) and isinstance(config.get("components"),list),"CORE_COMPONENT_LIST_UNAVAILABLE")
        loaded=set(config["components"])
        for o in inactive:
            require(o["domain"] not in loaded,"UNCONFIGURED_DOMAIN_ALREADY_LOADED:"+o["domain"])
            if not advisory_dependencies:require(set(o["unconfigured_install"]["required_loaded_domains"])<=loaded,"UNCONFIGURED_REQUIRED_INTEGRATION_NOT_LOADED:"+o["domain"])
    def _check_unconfigured_running(self,owners,*,advisory_dependencies=False):
        if not any(o.get("unconfigured_install") for o in owners):return
        state,config=self.supervisor.health()
        require(state=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
        self._check_unconfigured(owners,config,advisory_dependencies=advisory_dependencies)
    def _probe_owner(self,o,cfg,target,boundary=None):
        if o.get("unconfigured_install"):
            try:
                self._check_unconfigured([o],cfg)
                if target:
                    require(code_identity(scan_tree(self.live/o["domain"]))==o["target_identity"],"INSTALL_READBACK_MISMATCH")
                    return "UNCONFIGURED_FILES_VERIFIED"
                require(scan_tree(self.live/o["domain"])==o["original"],"RESTORE_READBACK_MISMATCH")
                return "UNCONFIGURED_ORIGINAL_VERIFIED"
            except (Rejected,OSError):return "UNCONFIGURED_NOT_VERIFIED"
        return self.supervisor.runtime_probe(o["target_probe"] if target else o["original_probe"],cfg,boundary)
    @staticmethod
    def _dependency_graph(entry):
        return {d["domain"]:{"required_version":d["required_version"],
                              "compatible_versions":sorted(d.get("compatible_versions",[]))}
                for d in entry["dependencies"]}

    def _dependency_identity(self,domain,row):
        ident=baseline_id(row)
        require(ident in self.entries,"PENDING_DEPENDENCY_BASELINE_UNPROVEN:"+domain)
        base=self.entries[ident]
        tree=scan_tree(self.live/domain)
        require(tree is not None and fingerprint(tree)==row.get("fingerprint"),
                "PENDING_DEPENDENCY_CHANGED:"+domain)
        # Cache creation is not a source change; retain actual bytes and modes
        # of every non-cache file, including explicitly reviewed local drift.
        code_tree={p:r for p,r in tree.items() if not is_cache(p)}
        return {"baseline_id":ident,"state":row["state"],
                "fingerprint":fingerprint(code_tree),
                "source_commit":base["source_commit"],"source_root":base["source_root"],
                "source_repository":base.get("source_repo",REPO),
                "release_identity":hash_bytes(canonical(release_identity(base)))}

    def _dependency_review(self,ids,installed,*,advisory=False):
        """Build selected graph and exact direct/reverse evidence, no writes."""
        targets={self.entries[i]["domain"]:self.entries[i] for i in ids}
        selected={d:{"release_id":e["id"],"dependencies":self._dependency_graph(e),
                     "source_root":e["source_root"]} for d,e in targets.items()}
        external={};warnings=[]
        def dep_check(condition,code,consumer,provider,accepted,observed,row=None):
            if condition:return
            if not advisory:raise Rejected(code)
            record={"code":code,"consumer":consumer,"provider":provider,"accepted":sorted(accepted),"observed":observed}
            if row is not None:record["inventory"]={k:row.get(k) for k in ("state","installed_version","fingerprint")}
            if record not in warnings:warnings.append(record)
        for d,e in targets.items():
            for dep in e["dependencies"]:
                dd=dep["domain"];accepted=dependency_versions(dep)
                if dd in targets:
                    dep_check(targets[dd]["manifest_version"] in accepted,"PENDING_DEPENDENCY_SELECTED_CONFLICT:"+dd,d,dd,accepted,targets[dd]["manifest_version"])
                    continue
                row=installed.get(dd,{})
                dep_check(baseline_id(row) in {dd+"@"+v for v in accepted},"PENDING_DEPENDENCY_CHANGED:"+dd,d,dd,accepted,row.get("installed_version"),row)
                if dd not in external and baseline_id(row) in self.entries:external[dd]=self._dependency_identity(dd,row)
        reverse={}
        for domain,row in installed.items():
            if domain in targets or row.get("state")=="ABSENT":continue
            base=self.entries.get(baseline_id(row))
            if base is None:
                # A version-matched but ambiguous/unverified catalogue consumer
                # cannot establish compatibility with a selected provider.
                try:
                    candidates=[e for e in self.entries.values() if e["domain"]==domain and
                                version(e["manifest_version"])==version(row.get("installed_version"))]
                except Rejected:candidates=[e for e in self.entries.values() if e["domain"]==domain]
                for dd in sorted({dep["domain"] for e in candidates for dep in e["dependencies"] if dep["domain"] in targets}):
                    dep_check(False,"PENDING_DEPENDENCY_REVERSE_UNPROVEN:"+domain,domain,dd,[],targets[dd]["manifest_version"],row)
                continue
            related={dd:graph for dd,graph in self._dependency_graph(base).items() if dd in targets}
            if not related:continue
            for dd,dep in related.items():
                dep_check(targets[dd]["manifest_version"] in dependency_versions(dep),"PENDING_DEPENDENCY_REVERSE_CONFLICT:"+domain,domain,dd,dependency_versions(dep),targets[dd]["manifest_version"])
            reverse[domain]={"identity":self._dependency_identity(domain,row),"dependencies":related}
        result={"schema":1,"targets":selected,"external":external,"reverse":reverse}
        if warnings:result["warnings"]=sorted(warnings,key=lambda x:(x["code"],x["consumer"],x["provider"]))
        return result

    @staticmethod
    def _new_reverse_rollback_compatible(domain,record,j):
        original={v["domain"]:v.get("from") for v in j["versions"]}
        for dd,dep in record["dependencies"].items():
            was=original.get(dd)
            # A newly appearing consumer must also tolerate the exact original
            # provider version, otherwise recovery could remove its dependency.
            try:
                compatible=was is not None and version(was) in {version(v) for v in dependency_versions(dep)}
            except Rejected:compatible=False
            require(compatible,"PENDING_DEPENDENCY_REVERSE_ROLLBACK_CONFLICT:"+domain)

    def _validate_pending_dependencies(self,j):
        selected=[o["release_id"] for o in j["owners"]]
        # Verify swapped targets themselves still have their precise registered
        # identity; normal running/activation checks are separate.
        self._pending_files(j)
        for o in j["owners"]:
            row=self.installed.get(o["domain"],{})
            require(row.get("state")=="MATCHED" and row.get("match_id")==o["release_id"],
                    "PENDING_DEPENDENCY_TARGET_UNPROVEN:"+o["domain"])
        current=self._dependency_review(selected,self.installed,advisory=bool(j.get("dependency_review",{}).get("warnings")))
        if "dependency_review" not in j:
            # Legacy V1.20 pending journals lack reviewed fingerprints. Only
            # reconstruct an unchanged catalogue, unambiguous exact baseline
            # dependency graph; old local-drift or alternative versions need
            # cancellation/review, never an inferred approval.
            require(self.catalogue==j.get("catalogue"),
                    "PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED")
            require(not any(v.get("local_dependencies") for v in j["versions"]),
                    "PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED")
            for e in current["targets"].values():
                for dd,dep in e["dependencies"].items():
                    if dd in current["external"]:
                        require(len(dependency_versions(dep))==1,
                                "PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED:"+dd)
            require(all(x["state"]=="MATCHED" for x in current["external"].values()) and
                    all(x["identity"]["state"]=="MATCHED" for x in current["reverse"].values()),
                    "PENDING_DEPENDENCY_LEGACY_REVIEW_REQUIRED")
            for domain,record in current["reverse"].items():self._new_reverse_rollback_compatible(domain,record,j)
            j["dependency_review"]=current
            return
        reviewed=j["dependency_review"]
        require(isinstance(reviewed,dict) and reviewed.get("schema")==1 and
                set(reviewed)==set(current) and isinstance(reviewed.get("reverse"),dict),
                "PENDING_DEPENDENCY_REVIEW_INVALID")
        require(reviewed.get("warnings")==current.get("warnings"),"PENDING_DEPENDENCY_WARNING_CHANGED")
        require(reviewed.get("targets")==current["targets"],"PENDING_DEPENDENCY_GRAPH_CHANGED")
        require(reviewed.get("external")==current["external"],"PENDING_DEPENDENCY_CHANGED")
        for domain,record in reviewed["reverse"].items():
            require(current["reverse"].get(domain)==record,
                    "PENDING_DEPENDENCY_REVERSE_CHANGED:"+domain)
        for domain,record in current["reverse"].items():
            if domain not in reviewed["reverse"]:
                require(record["identity"]["state"]=="MATCHED",
                        "PENDING_DEPENDENCY_REVERSE_UNPROVEN:"+domain)
                self._new_reverse_rollback_compatible(domain,record,j)

    @staticmethod
    def _runtime_identity_verified(result):
        return result == "LOADED_VERSION_VERIFIED" or result.startswith("LOADED_VERSION_NOT_READY:")

    def _installation_probe(self,entry,cfg,boundary=None):
        """Version/registration evidence is separate from functional readiness.
        Never soften missing, stale or mismatched runtime identity."""
        result=self.supervisor.runtime_probe(entry,cfg,boundary)
        if result=="NOT_READY":
            # Older fixture/legacy probe implementations may not support review.
            try:result=self.supervisor.runtime_probe(entry,cfg,boundary,review_not_ready=True)
            except TypeError:pass
        return result

    def _require_runtime(self,base,config,state,code,*,registration_only=False,advisory=False):
        domain=base["domain"]
        detail={}
        if state!="RUNNING":result="CORE_"+state if state in {"STARTING","RECOVERY","UNKNOWN","AUTH_FAILED","UNAVAILABLE"} else "CORE_NOT_READY"
        elif registration_only:result="LOADED_VERSION_VERIFIED" if domain in config.get("components",[]) else "NOT_LOADED"
        elif callable(getattr(self.supervisor,"runtime_probe_observation",None)):
            result,detail=self.supervisor.runtime_probe_observation(base,config)
        else:result=self.supervisor.runtime_probe(base,config)
        if result=="LOADED_VERSION_VERIFIED":return
        if advisory and state=="RUNNING" and not registration_only and result=="NOT_READY":
            try:reviewed=self.supervisor.runtime_probe(base,config,review_not_ready=True)
            except TypeError:reviewed=result
            if reviewed.startswith("LOADED_VERSION_NOT_READY:"):return reviewed
        expected=base.get("runtime_version") or base.get("manifest_version") or "registered component"
        states=base.get("runtime_states") or []
        kind=base.get("runtime_probe_kind")
        expectation=" / ".join(states) if states else {"solar_forecast_v40001":"nonnegative forecast, SQL ready, History registered, no error","settled_check_v40001":"SQL_READY read-only check","shed_beta_diagnostics":"Shed beta production and isolated TEST both OFF; fresh read-only diagnostics"}.get(kind,"registered and healthy")
        safe_results={"NOT_LOADED":"Component is not loaded in HA.","NOT_READY":"Observed health is not ready for the reviewed release.","VERSION_MISMATCH":"Running version differs from the expected rollback baseline.","SERVICE_MISSING":"Required service is not registered.","STALE_RUNTIME":"Runtime observation is stale or its timestamp cannot be verified.","MANUAL":"No approved runtime probe is available.","NOT_VERIFIED":"Runtime response could not be verified."}
        why=safe_results.get(result,"Home Assistant Core is not ready ("+result+")." if result.startswith("CORE_") else "Runtime could not be verified.")
        msg="Safety block: "+domain+" runtime was not verified. "+why
        msg+="\nProbe result: "+(result if result in safe_results or result in {"CORE_STARTING","CORE_UNKNOWN","CORE_RECOVERY","CORE_AUTH_FAILED","CORE_UNAVAILABLE","CORE_NOT_READY"} else "NOT_VERIFIED")+".\nExpected version: "+expected+"; expected health: "+expectation+"."
        msg+="\nObserved version: "+detail.get("version","not verified")+"; observed health: "+detail.get("state","not verified")+"."
        msg+="\nChecked: "+detail.get("checked_at",utc())+" UTC; last source update: "+detail.get("updated_at","not verified")+"."
        if detail.get("http_reason"):msg+="\nProbe HTTP result: "+detail["http_reason"]+"."
        if domain=="tofos_accounting_v4" and detail.get("state")=="SOURCE_MISSING":
            msg+="\nAccounting is waiting for source data. Wait for the next actual ten-minute sample, then refresh and preview again. No additional restart is needed for this condition."
        elif domain=="tofos_load_shedding" and detail.get("canary_test_mode")=="TEST":
            msg+="\nThe isolated Canary TEST session is still active. Stop it using the Canary control or tofos_load_shedding.stop_canary_test, then sync and preview. No restart."
        elif result=="NOT_LOADED":msg+="\nCheck that the integration is configured and loaded. Refresh after it is healthy; do not enable another owner."
        elif result=="VERSION_MISMATCH":msg+="\nCheck the running version against the installed baseline and existing transaction status before retrying; do not force an update."
        else:msg+="\nCheck the integration status and source availability, then refresh and preview again when healthy. No automatic retry or restart."
        raise Rejected(code+":"+domain,msg)

    def _operator_dependency_warnings(self,ids,installed):
        """Warn against the current installed versions, even if selected updates cover them."""
        targets={self.entries[i]["domain"]:self.entries[i] for i in ids}
        warnings=[]
        def warn(consumer,provider,accepted,observed,reason):
            proposed=targets.get(provider,{}).get("manifest_version")
            warnings.append({"consumer":consumer,"provider":provider,"accepted":sorted(accepted),"observed":observed,
                             "selected_provider":proposed,"selected_consumer":targets.get(consumer,{}).get("manifest_version"),"reason":reason})
        for d,e in targets.items():
            for dd in (e.get("unconfigured_install") or {}).get("required_loaded_domains",[]):
                if not installed.get(dd,{}).get("installed_version"):
                    warn(d,dd,[],None,"Required integration not installed")
            for dep in e["dependencies"]:
                dd=dep["domain"];accepted=dependency_versions(dep);row=installed.get(dd,{})
                observed=row.get("installed_version")
                if observed not in accepted:
                    warn(d,dd,accepted,observed,"Current installed dependency differs")
                elif baseline_id(row) is None:
                    warn(d,dd,accepted,observed,"Current installed dependency identity unverified")
                proposed=targets.get(dd,{}).get("manifest_version")
                if proposed is not None and proposed not in accepted:
                    warn(d,dd,accepted,proposed,"Selected dependency differs")
        for d,row in installed.items():
            base=self.entries.get(baseline_id(row))
            if not base:continue
            for dep in base["dependencies"]:
                dd=dep["domain"];accepted=dependency_versions(dep)
                if dd in targets and targets[dd]["manifest_version"] not in accepted:
                    warn(d,dd,accepted,targets[dd]["manifest_version"],"Currently installed consumer declares a different dependency")
        return warnings

    def _operator_runtime_warnings(self,ids,installed,cfg=None,state=None,services_snapshot=None):
        """Read-only status observations; this method never vetoes a plan."""
        warnings={}
        domains=set()
        for ident in ids:
            e=self.entries[ident];domains.add(e["domain"]);domains.update(dep["domain"] for dep in e["dependencies"]);domains.update((e.get("unconfigured_install") or {}).get("required_loaded_domains",[]))
        if state is None:state,cfg=self.supervisor.health()
        for d in sorted(domains):
            entry=self.entries.get(baseline_id(installed.get(d,{})))
            if not entry:continue
            if state!="RUNNING":warnings[d]="CORE_"+str(state);continue
            observed={}
            try:
                if callable(getattr(self.supervisor,"runtime_probe_observation",None)):
                    result,observed=self.supervisor.runtime_probe_observation(entry,cfg,services_snapshot=services_snapshot) if services_snapshot is not None else self.supervisor.runtime_probe_observation(entry,cfg)
                else:result=self._installation_probe(entry,cfg)
            except (Rejected,ValueError,TypeError,OSError):result="NOT_VERIFIED"
            if result!="LOADED_VERSION_VERIFIED":
                wanted=entry.get("runtime_version") or entry.get("manifest_version")
                if observed:result+=" (expected "+str(wanted)+"; observed "+str(observed.get("version","unverified"))+"; health "+str(observed.get("state","unverified"))+")"
                warnings[d]=result
        return warnings

    def preview(self,selected=None,canary=False,auto_restart=True,*,collect_warnings=True,operator_selected=False):
        require(type(auto_restart) is bool,"RESTART_POLICY_INVALID")
        require(self.catalogue is not None,"SYNC_REQUIRED")
        self._check_clear()
        inst=inventory(self.entries,self.live,self.allowed|self.catalogue_domains())
        core=self.supervisor.core_version()
        if canary:
            require(self.enable_canary_test and not self.enable_apply,"CANARY_MODE_DISABLED")
            require(core==CANARY_CORE,"CANARY_CORE_VERSION_NOT_TARGET")
            require(selected is None or selected==[CANARY_TARGET],"CANARY_SCOPE_INVALID")
            base=check_canary_entry(self.entries.get(CANARY_BASE),CANARY_BASE)
            check_canary_entry(self.entries.get(CANARY_TARGET),CANARY_TARGET)
            require(inst.get(CANARY_DOMAIN,{}).get("match_id")==CANARY_BASE,"CANARY_BASELINE_NOT_EXACT")
            state,config=self.supervisor.health()
            require(state=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
            require(self.supervisor.runtime_probe(base,config)=="LOADED_VERSION_VERIFIED","CANARY_BASELINE_RUNTIME_NOT_VERIFIED")
            ids=[CANARY_TARGET]
        elif operator_selected:
            ids=operator_plan(self.entries,inst,core,selected or [])
        else:
            advisory_warnings=[] if selected is not None else None
            ids=build_plan(self.entries,inst,core,selected,resolve_consumers=True,dependency_warnings=advisory_warnings)
        controlled=[self.entries[i] for i in ids if self.entries[i].get("first_install") or self.entries[i].get("unconfigured_install")]
        if controlled:
            require(operator_selected or not auto_restart,"FIRST_INSTALL_EXPLICIT_RESTART_REQUIRED","Explicit review required for "+", ".join(x["domain"] for x in controlled)+". Turn off automatic HA restart and preview selected together; restart separately after review.")
            self._check_first_install(controlled)
            self._check_unconfigured_running(controlled,advisory_dependencies=operator_selected)
        for ident in ids:
            e=self.entries[ident];d=e["domain"];row=inst[d]
            if is_local_baseline(row):
                require(operator_selected or not auto_restart,"LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED","Review warning: "+d+" has local file differences (see Local file comparison). Turn off automatic HA restart and preview selected together. Exact local files will be backed up.")
                state,config=self.supervisor.health()
                if not operator_selected and (not e.get("unconfigured_install") or state!="RUNNING"):
                    self._require_runtime(self.entries[baseline_id(row)],config,state,"ORIGINAL_RUNTIME_NOT_VERIFIED",advisory=not canary)
            for dep in e["dependencies"]:
                if any(self.entries[i]["domain"]==dep["domain"] for i in ids):continue
                rd=inst.get(dep["domain"],{})
                if is_local_baseline(rd):
                    require(operator_selected or not auto_restart,"LOCAL_BASELINE_EXPLICIT_RESTART_REQUIRED","Review warning: "+d+" depends on "+dep["domain"]+" with local file differences. Review its Local file comparison; turn off automatic HA restart and preview selected together.")
                    state,config=self.supervisor.health()
                    base=self.entries[baseline_id(rd)]
                    if not operator_selected:
                        self._require_runtime(base,config,state,"DEPENDENCY_RUNTIME_NOT_VERIFIED",registration_only=True)
                        if base.get("runtime_entity") or base.get("runtime_probe_kind"):self._require_runtime(base,config,state,"DEPENDENCY_RUNTIME_NOT_VERIFIED",advisory=not canary)
        warnings={}
        if operator_selected and collect_warnings and ids:
            warnings=self._operator_runtime_warnings(ids,inst)
        elif not canary and collect_warnings:
            state,cfg=self.supervisor.health()
            if state=="RUNNING":
                for ident in ids:
                    e=self.entries[ident];base=self.entries.get(baseline_id(inst[e["domain"]]),{})
                    if not e.get("unconfigured_install") and base:
                        outcome=self._installation_probe(base,cfg)
                        if outcome.startswith("LOADED_VERSION_NOT_READY:"):warnings[e["domain"]]=outcome
        versions=[{"domain":self.entries[i]["domain"],"from":inst[self.entries[i]["domain"]]["installed_version"],"to":self.entries[i]["manifest_version"],
                   "source_commit":self.entries[i]["source_commit"],"source_repository":self.entries[i].get("source_repo",REPO),"source_root":self.entries[i]["source_root"],
                   "file_count":len(self.entries[i]["files"]),
                   **({"first_install":self.entries[i]["first_install"]} if self.entries[i].get("first_install") else {}),
                   **({"unconfigured_install":self.entries[i]["unconfigured_install"],"original_absent":inst[self.entries[i]["domain"]]["state"]=="ABSENT"} if self.entries[i].get("unconfigured_install") else {}),
                   **({"local_baseline":"Known installed version; exact local files backed up","local_differences":inst[self.entries[i]["domain"]]["local_differences"],"file_mismatches":inst[self.entries[i]["domain"]]["file_mismatches"],"comparison_version":inst[self.entries[i]["domain"]]["comparison_version"],"comparison_commit":inst[self.entries[i]["domain"]]["comparison_commit"]} if is_local_baseline(inst[self.entries[i]["domain"]]) else {}),
                   **({"local_dependencies":[{"domain":dep["domain"],"version":self.entries[baseline_id(inst[dep["domain"]])]["manifest_version"]} for dep in self.entries[i]["dependencies"] if is_local_baseline(inst.get(dep["domain"],{})) and not any(self.entries[k]["domain"]==dep["domain"] for k in ids)]} if any(is_local_baseline(inst.get(dep["domain"],{})) and not any(self.entries[k]["domain"]==dep["domain"] for k in ids) for dep in self.entries[i]["dependencies"]) else {}),
                   "removed":sorted(set(scan_tree(self.live/self.entries[i]["domain"]) or {})-set(self.entries[i]["files"]))} for i in ids]
        # Fingerprint every known catalogue domain, not merely selected dependants.
        plan={"catalogue":dict(self.catalogue),"core":core,"ids":ids,"installed":inst,"managed_domains":sorted(self.allowed),"versions":versions,"auto_restart":auto_restart}
        if canary:plan["trial"]="CANARY"
        elif operator_selected:
            plan["operator_selected"]=True
            plan["dependency_warnings"]=self._operator_dependency_warnings(ids,inst)
            for ident in ids:
                e=self.entries[ident]
                expected=e.get("ha_compatibility",{}).get("verified_versions",[])
                if not (e.get("first_install") or e.get("unconfigured_install")) and core not in expected:
                    plan["dependency_warnings"].append({"consumer":e["domain"],"provider":"Home Assistant Core","accepted":expected,"observed":core,"reason":"Core version not yet verified for this release"})
        else:
            plan["dependency_review"]=self._dependency_review(ids,inst,advisory=selected is not None)
            if plan["dependency_review"].get("warnings"):
                plan["dependency_warnings"]=plan["dependency_review"]["warnings"]
        return dict(plan,plan_hash=hash_bytes(canonical(plan)),runtime_warnings=warnings)
    def download_only(self,ident):
        require(self.catalogue is not None,"SYNC_REQUIRED")
        require(ident in self.entries,"UNKNOWN_RELEASE")
        e=self.entries[ident];require(not e.get("not_allowed") and e["status"]!="withdrawn","RELEASE_NOT_ELIGIBLE")
        with self.lock():
            self._check_clear()
            root=self.data/"downloads";mkdir_safe(root)
            # Unique directory, never overwrites previous verified file set.
            require(shutil.disk_usage(self.data).free>sum(r["size"] for r in e["files"].values())+32*1024*1024,"INSUFFICIENT_DISK")
            folder=root/(uuid.uuid4().hex);mkdir_safe(folder)
            self._download(e,folder)
            return {"id":ident,"status":"VERIFIED_DOWNLOAD_ONLY","files":len(e["files"]),"source_commit":e["source_commit"]}
    def _download(self,e,folder):
        self.github.verify_release_tree(e)
        for p,r in sorted(e["files"].items()):
            data=self.github.fetch(e,p);verify_file(data,r)
            target=folder.joinpath(*path_parts(p))
            parent=folder
            for part in path_parts(p)[:-1]:
                parent=parent/part;mkdir_safe(parent)
            require(not target.exists() and not target.is_symlink(),"STAGE_FILE_EXISTS")
            fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
            with os.fdopen(fd,"wb") as f:
                f.write(data);f.flush();os.fsync(f.fileno())
            fsync_dir(target.parent)
        require(match_release(scan_tree(folder),e),"STAGED_TREE_MISMATCH")
        verify_manifest(folder,e);fsync_tree(folder)
    def apply(self,plan_hash,selected,canary=False,auto_restart=True,*,operator_selected=False):
        require(type(auto_restart) is bool,"RESTART_POLICY_INVALID")
        with self.lock():
            if canary:require(self.enable_canary_test and not self.enable_apply,"CANARY_MODE_DISABLED")
            else:require(self.enable_apply,"APPLY_DISABLED")
            self._check_clear()
            # Re-fetch current catalogue and exact local tree after approval, not stale data.
            self.sync()
            plan=self.preview(selected,canary=canary,auto_restart=auto_restart,collect_warnings=False,operator_selected=operator_selected)
            require(plan_hash==plan["plan_hash"] and bool(plan["ids"]),"STALE_OR_EMPTY_PLAN")
            state,config=self.supervisor.health()
            require(state=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
            owners=[];runtime_warnings=self._operator_runtime_warnings(plan["ids"],plan["installed"],config,state) if operator_selected else {}
            # A known running version with functional warnings is installable.
            for ident in plan["ids"]:
                e=self.entries[ident];d=e["domain"]
                base=self.entries.get(baseline_id(plan["installed"][d]),{})
                if e.get("unconfigured_install"):self._check_unconfigured([e],config,advisory_dependencies=operator_selected)
                elif not operator_selected:
                    warning=self._require_runtime(base,config,state,"ORIGINAL_RUNTIME_NOT_VERIFIED",advisory=not canary)
                    if warning:runtime_warnings[d]=warning
                tree=scan_tree(self.live/d)
                require(fingerprint(tree)==plan["installed"][d]["fingerprint"],"ORIGINAL_CHANGED")
                require(tree is not None or e.get("unconfigured_install") and e["unconfigured_install"]["allow_absent"],"ORIGINAL_CHANGED")
                owners.append({"domain":d,"original":tree,"target_identity":release_identity(e),"release_id":ident,**({"first_install":e["first_install"]} if e.get("first_install") else {}),**({"unconfigured_install":e["unconfigured_install"],"original_absent":tree is None} if e.get("unconfigured_install") else {}),"target_probe":{k:e.get(k) for k in ("domain","runtime_entity","runtime_version","runtime_states","read_only_probe","runtime_probe_kind")},"original_probe":{k:base.get(k) for k in ("domain","runtime_entity","runtime_version","runtime_states","read_only_probe","runtime_probe_kind")}})
            j={"schema":1,"id":uuid.uuid4().hex,"plan_hash":plan_hash,"catalogue":plan["catalogue"],"core":plan["core"],
               "owners":owners,"versions":plan["versions"],"restarts":0,"events":[],"created":utc(),"auto_restart":auto_restart,"runtime_warnings":runtime_warnings}
            if canary:j["trial"]="CANARY";require(canary_journal(j),"CANARY_JOURNAL_SCOPE_INVALID")
            elif operator_selected:
                j["operator_selected"]=True
                j["dependency_warnings"]=plan.get("dependency_warnings",[])
            else:
                j["dependency_review"]=plan["dependency_review"]
                if plan.get("dependency_warnings"):j["dependency_warnings"]=plan["dependency_warnings"]
            work=self.work/j["id"];private=self.trans/j["id"]
            self._write(j,"PREPARING","Downloading and backing up all selected components")
            try:
                mkdir_safe(self.work);mkdir_safe(work)
                for name in ("new","old","quarantine","restore"):mkdir_safe(work/name)
                mkdir_safe(private/"backup")
                needed=sum(sum(x["size"] for x in (o["original"] or {}).values())+sum(x["size"] for x in o["target_identity"].values()) for o in owners)
                # Explicit reserve for journal/rollback; worst case same mount counted conservatively.
                require(shutil.disk_usage(self.config).free>needed*2+32*1024*1024 and shutil.disk_usage(self.data).free>needed+32*1024*1024,"INSUFFICIENT_DISK")
                require(work.stat().st_dev==self.live.stat().st_dev,"STAGING_FILESYSTEM_MISMATCH")
                for o in owners:
                    d=o["domain"];stage=work/"new"/d;mkdir_safe(stage)
                    self._download(self.entries[o["release_id"]],stage)
                    rootstat=(self.live if o.get("original_absent") else self.live/d).lstat()
                    for dirname,dirs,files in os.walk(stage):
                        for name in [""]+files:
                            path=Path(dirname)/name; st=path.lstat()
                            if (st.st_uid,st.st_gid)!=(rootstat.st_uid,rootstat.st_gid):
                                os.chown(path,rootstat.st_uid,rootstat.st_gid,follow_symlinks=False)
                            if name=="":os.chmod(path,stat.S_IMODE(rootstat.st_mode))
                    fsync_tree(stage)
                    if not o.get("original_absent"):backup_copy(self.live/d,private/"backup"/d,o["original"])
                    else:require(scan_tree(self.live/d) is None,"ORIGINAL_CHANGED")
                self._write(j,"PREPARED","All downloads and exact backups verified")
                # Recheck whole state beforehand; no other catalogue path or config touched.
                for o in owners:require(scan_tree(self.live/o["domain"])==o["original"],"ORIGINAL_CHANGED")
                require(self.supervisor.health()[0]=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
                self._check_first_install(owners)
                self._check_unconfigured_running(owners,advisory_dependencies=operator_selected)
                if j.get("trial")!="CANARY":j["activation_boundary"]=utc()
                self._write(j,"SWAPPING","Starting component-directory replacement")
                for o in owners:
                    d=o["domain"];target=self.live/d
                    require(scan_tree(target)==o["original"],"ORIGINAL_CHANGED")
                    require(code_identity(scan_tree(work/"new"/d))==o["target_identity"],"STAGE_CHANGED")
                    if not o.get("original_absent"):
                        self._write(j,"SWAPPING","Intent: move original "+d)
                        rename(target,work/"old"/d)
                        self.hook("AFTER_OLD_RENAME",j)
                    self._write(j,"SWAPPING","Intent: install "+d)
                    rename(work/"new"/d,target)
                    self.hook("AFTER_NEW_RENAME",j)
                    require(code_identity(scan_tree(target))==o["target_identity"],"INSTALL_READBACK_MISMATCH")
                self._write(j,"CHECKING","Checking entire HA configuration")
                checked=self.supervisor.check()
                if checked!="PASS":
                    if j.get("trial")=="CANARY" or self._checking_original(j,allow_external_completion=False):
                        self._restore(j);self._finish_without_restart(j,"Configuration check "+checked)
                    return self.public_journal()
                if j.get("trial")!="CANARY":
                    j["config_verified_at"]=utc()
                    self._write(j,"CHECKING","Configuration passed; checking activation and current dependency review")
                require(self.supervisor.health()[0]=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
                if auto_restart:
                    if j.get("trial")!="CANARY":
                        self._pending_release_gate(j)
                        if not self._checking_original(j,allow_external_completion=True):
                            return self.public_journal()
                    self._request_restart(j)
                else:
                    j["pending_since"]=utc()
                    self._write(j,"RESTART_PENDING","Files installed and configuration passed; awaiting explicit restart")
                    self._inspect_pending(j)
            except (Rejected,OSError) as exc:
                code=str(exc) if isinstance(exc,Rejected) else type(exc).__name__
                detail=explain_rejection(exc) if isinstance(exc,Rejected) else code
                if j["phase"] in {"PREPARING","PREPARED"}:
                    self._write(j,"ABORTED","No installed files changed: "+detail)
                elif j["phase"] in {"SWAPPING","CHECKING"}:
                    try:
                        # Once every folder is swapped, an external HA restart
                        # may already have loaded target code. Restore only if
                        # the original runtime is independently still present.
                        if j["phase"]=="CHECKING" and j.get("activation_boundary"):
                            if self._checking_original(j,allow_external_completion=bool(j.get("config_verified_at")) and code in (
                                    "RESTART_ORIGINAL_RUNTIME_CHANGED","RESTART_RUNTIME_NOT_READY")):
                                self._restore(j);self._finish_without_restart(j,detail)
                        else:
                            self._restore(j);self._finish_without_restart(j,detail)
                    except (Rejected,OSError):self._write(j,"MANUAL_RECOVERY","Restore not safely verifiable: "+detail)
                else:self._write(j,"MANUAL_RECOVERY","After restart/rollback: "+detail)
            return self.public_journal()
    def _request_restart(self,j):
        self._check_first_install(j["owners"])
        self._check_unconfigured_running(j["owners"],advisory_dependencies=bool(j.get("operator_selected")))
        if j.get("trial")!="CANARY":
            state,cfg=self.supervisor.health()
            require(state=="RUNNING" and cfg.get("version")==j["core"] and self.supervisor.migration() is False,
                    "RESTART_RUNTIME_NOT_READY")
            if not j.get("operator_selected"):
                require(all(self._runtime_identity_verified(self._installation_probe(o["original_probe"],cfg))
                            for o in j["owners"] if not o.get("unconfigured_install")),
                        "RESTART_ORIGINAL_RUNTIME_CHANGED")
        # Record the one authorized attempt before the network call.
        j["restarts"]=1;j["restart_requested_at"]=utc()
        self._write(j,"RESTART_REQUESTED","One normal Core restart; no force")
        outcome=self.supervisor.restart()
        if outcome=="REFUSED":
            self._restore(j);self._finish_without_restart(j,"Supervisor refused restart")
        elif outcome=="ACCEPTED":
            self._write(j,"RESTART_ACCEPTED","Supervisor accepted restart")
            self._after_restart(j,allow_auto_rollback=True)
        else:
            self._write(j,"RESTART_AMBIGUOUS","Restart outcome uncertain; no duplicate request")
            self._after_restart(j,allow_auto_rollback=False)

    def _pending_gate(self,j):
        require(j and j["phase"]=="RESTART_PENDING" and j.get("auto_restart") is False and j.get("restarts")==0 and isinstance(j.get("pending_since"),str),"NO_PENDING_RESTART")
        if j.get("trial")=="CANARY":
            require(self.enable_canary_test and not self.enable_apply and canary_journal(j),"CANARY_MODE_DISABLED")
        else:
            require(self.enable_apply,"APPLY_DISABLED")

    def _pending_files(self,j):
        for o in j["owners"]:
            d=o["domain"]
            require(code_identity(scan_tree(self.live/d))==o["target_identity"],"PENDING_TARGET_CHANGED:"+d)
            require(scan_tree(self.trans/j["id"]/"backup"/d)==o["original"],"BACKUP_CORRUPT:"+d)

    def _checking_original(self,j,*,allow_external_completion):
        """After full swap, never restore or restart unless original runtime is verified."""
        outcome=self._inspect_pending(j,activation_boundary=j["activation_boundary"],
                                      allow_external_completion=allow_external_completion)
        if outcome=="WAIT":
            self._write(j,"MANUAL_RECOVERY","Core activation or migration uncertain after configuration review; no restart or restore")
        return outcome=="ORIGINAL"

    def _inspect_pending(self,j,*,activation_boundary=None,allow_external_completion=True):
        """Reconcile a possible external Core restart. Never issue a restart."""
        try:
            self._pending_files(j)
        except (Rejected,OSError) as exc:
            self._write(j,"MANUAL_RECOVERY","Pending files or backups changed; "+str(exc));return "REVIEW"
        state,cfg=self.supervisor.health()
        if state!="RUNNING" or self.supervisor.migration() is not False:
            return "WAIT"
        if cfg.get("version")!=j["core"]:
            self._write(j,"MANUAL_RECOVERY","Core version changed while restart pending");return "REVIEW"
        active=[o for o in j["owners"] if not o.get("unconfigured_install")]
        inactive=[o for o in j["owners"] if o.get("unconfigured_install")]
        if inactive:
            try:self._check_unconfigured(inactive,cfg,advisory_dependencies=bool(j.get("operator_selected")))
            except Rejected as exc:
                self._write(j,"MANUAL_RECOVERY","Unconfigured install no longer inactive; "+str(exc));return "REVIEW"
            if not active:return "ORIGINAL"
        probe=self.supervisor.runtime_probe if j.get("trial")=="CANARY" else self._installation_probe
        target={o["domain"]:probe(o["target_probe"],cfg,activation_boundary or j.get("activation_boundary") or j["pending_since"]) for o in active}
        original={o["domain"]:probe(o["original_probe"],cfg) for o in active}
        if all(self._runtime_identity_verified(x) for x in target.values()):
            if not allow_external_completion:
                j["rollback_probes"]=target
                self._write(j,"MANUAL_RECOVERY","External activation detected during failed/unverified configuration or dependency review; no restart or restore")
                return "REVIEW"
            if j.get("trial")!="CANARY":
                try:self._pending_release_gate(j)
                except (Rejected,OSError) as exc:
                    self._write(j,"MANUAL_RECOVERY","External activation dependency/release review required; "+str(exc));return "REVIEW"
            j["rollback_probes"]={**target,**{o["domain"]:"UNCONFIGURED_FILES_VERIFIED" for o in inactive}}
            j["functional_acceptance_pending"]={d:v for d,v in target.items() if v.startswith("LOADED_VERSION_NOT_READY:")}
            self._write(j,"COMPLETED","Fresh active runtime and inactive files verified after external activation; no updater restart issued" if inactive else "Fresh target runtime verified after external activation; no updater restart issued")
            return "COMPLETE"
        if all(self._runtime_identity_verified(x) for x in original.values()):
            return "ORIGINAL"
        if j.get("operator_selected") and allow_external_completion:
            # Operator has chosen a restart policy. Unverified CC status
            # alone is not evidence of file corruption or a running restart.
            j["runtime_warnings"].update({d:v for d,v in original.items() if not self._runtime_identity_verified(v)})
            return "ORIGINAL"
        # Unknown/partial activation is not safe to restore after a failed config check.
        j["rollback_probes"]=target
        self._write(j,"MANUAL_RECOVERY","Pending runtime could not be established; inspect before any restart")
        return "REVIEW"

    def pending_status(self):
        with self.lock():
            j=self.read()
            require(j and j["phase"]=="RESTART_PENDING","NO_PENDING_RESTART")
            self._inspect_pending(j)
            return self.public_journal()

    def pending_preview(self,action):
        require(action in ("restart","cancel"),"PENDING_ACTION_INVALID")
        j=self.read();self._pending_gate(j);self._pending_files(j)
        payload={"id":j["id"],"action":action,"versions":j["versions"],"plan_hash_original":j["plan_hash"],"pending_since":j["pending_since"],"files":{o["domain"]:fingerprint(scan_tree(self.live/o["domain"])) for o in j["owners"]}}
        return dict(payload,plan_hash=hash_bytes(canonical(payload)))

    def _pending_release_gate(self,j):
        try:self.sync()
        except (Rejected,OSError):
            if j.get("trial")=="CANARY":raise
            # No trusted current graph; stop activation, but allow cancel
            # while original runtime and original file backups remain verified.
            raise Rejected("PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE") from None
        for o,v in zip(j["owners"],j["versions"]):
            e=self.entries.get(o["release_id"])
            for dep in ([] if j.get("operator_selected") else v.get("local_dependencies",[])):
                rd=self.installed.get(dep["domain"],{})
                require(baseline_id(rd)==dep["domain"]+"@"+dep["version"],"PENDING_DEPENDENCY_CHANGED:"+dep["domain"])
                state,config=self.supervisor.health();base=self.entries[baseline_id(rd)]
                self._require_runtime(base,config,state,"PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED",registration_only=True)
                if base.get("runtime_entity") or base.get("runtime_probe_kind"):self._require_runtime(base,config,state,"PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED",advisory=True)
            require(isinstance(e,dict) and not e.get("not_allowed") and (j.get("operator_selected") or not e.get("runtime_probe_unsupported")) and release_identity(e)==o["target_identity"] and e["source_commit"]==v["source_commit"] and e.get("source_repo",REPO)==v.get("source_repository",REPO),"PENDING_RELEASE_CHANGED")
            if j.get("trial")=="CANARY":
                check_canary_entry(e,CANARY_TARGET)
                check_canary_entry(self.entries.get(CANARY_BASE),CANARY_BASE)
            elif o.get("unconfigured_install"):
                require(e.get("unconfigured_install")==o["unconfigured_install"] and e["status"]=="staging" and e.get("source_install_trusted",True) and e.get("rollback_approved") and e["unconfigured_install"]["core"]==j["core"],"PENDING_RELEASE_NOT_APPROVED")
                self._check_unconfigured_running(j["owners"],advisory_dependencies=bool(j.get("operator_selected")))
            elif o.get("first_install"):
                require(e.get("first_install")==o["first_install"] and e["status"]=="staging" and e.get("source_install_trusted",True) and e.get("rollback_approved") and e["first_install"]["core"]==j["core"],"PENDING_RELEASE_NOT_APPROVED")
                self._check_first_install(j["owners"])
            else:
                require(e["status"]=="approved" and e.get("source_install_trusted",True) and e.get("rollback_approved") and e.get("automatic_update_all_eligible") and e.get("restart_required") and not e.get("manual_activation_required") and not e.get("manual_acceptance_required") and not e.get("manual_prerequisites") and (j.get("operator_selected") or j["core"] in e["ha_compatibility"]["verified_versions"]),"PENDING_RELEASE_NOT_APPROVED")
        if j.get("operator_selected"):
            self._pending_files(j)
            # A user's approved file selection is not invalidated by mutable
            # dependency metadata. Recheck each selected source above.
        elif j.get("trial")!="CANARY":self._validate_pending_dependencies(j)

    def pending_action(self,plan_hash,action):
        with self.lock():
            j=self.read();self._pending_gate(j)
            # First reconcile external activation/drift. No restart if already activated.
            if self._inspect_pending(j)!="ORIGINAL":
                return self.public_journal()
            p=self.pending_preview(action)
            require(p["plan_hash"]==plan_hash,"STALE_PENDING_PLAN")
            try:
                if action=="cancel":
                    self._restore(j);self._finish_without_restart(j,"Operator cancelled pending update")
                else:
                    self._pending_release_gate(j)
                    if self.supervisor.check()!="PASS":
                        self._write(j,"MANUAL_RECOVERY","Pending configuration check failed or unknown; no restart");return self.public_journal()
                    if j.get("trial")!="CANARY":self._pending_release_gate(j)
                    if self._inspect_pending(j)!="ORIGINAL":
                        return self.public_journal()
                    j["restart_authorized_at"]=utc()
                    self._request_restart(j)
            except (Rejected,OSError) as exc:
                if isinstance(exc,Rejected) and str(exc).startswith("PENDING_DEPENDENCY_") and j.get("restarts")==0:
                    # Original runtime was verified before the gate. Leave the
                    # exact staged backup cancellable; no restart is attempted.
                    self._write(j,"RESTART_PENDING","Dependency review required; cancel or resolve before restarting; "+explain_rejection(exc))
                else:self._write(j,"MANUAL_RECOVERY","Pending action halted; "+str(exc))
            return self.public_journal()

    def _restore(self,j):
        self._check_first_install(j["owners"])
        work=self.work/j["id"];private=self.trans/j["id"]
        require(regular_dir(work) and regular_dir(private/"backup"),"RESTORE_STORAGE_UNSAFE")
        # Validate every backup before restoring any owner.
        for o in j["owners"]:
            d=o["domain"];require(scan_tree(private/"backup"/d)==o["original"],"BACKUP_CORRUPT")
            current=scan_tree(self.live/d)
            if current is None:
                require(scan_tree(work/"old"/d)==o["original"],"MISSING_TARGET_NOT_ACCOUNTED")
            elif code_identity(current) not in (code_identity(o["original"]),o["target_identity"]):
                raise Rejected("EXTERNAL_LOCAL_CHANGE:"+d)
        self._write(j,"ROLLING_BACK","Restoring verified originals")
        for o in reversed(j["owners"]):
            d=o["domain"];target=self.live/d
            if scan_tree(target)==o["original"]:continue
            if target.exists():
                # Do not overwrite removed copies or delete any file; quarantine changed trees.
                rename(target,work/"quarantine"/(d+"-"+uuid.uuid4().hex))
                self.hook("AFTER_ROLLBACK_QUARANTINE",j)
            if o.get("original_absent"):
                require(scan_tree(target) is None,"RESTORE_READBACK_MISMATCH")
                continue
            old=work/"old"/d
            if scan_tree(old)==o["original"]:
                rename(old,target)
            else:
                dest=work/"restore"/(d+"-"+uuid.uuid4().hex)
                backup_copy(private/"backup"/d,dest,o["original"]);rename(dest,target)
            require(scan_tree(target)==o["original"],"RESTORE_READBACK_MISMATCH")
        self._write(j,"RESTORED","Original absence or exact original bytes and modes restored")
    def _finish_without_restart(self,j,reason):
        if self.supervisor.check()=="PASS" and self.supervisor.health()[0]=="RUNNING":
            self._write(j,"ROLLED_BACK",reason+"; original configuration check passed; no restart issued")
        else:self._write(j,"MANUAL_RECOVERY",reason+"; original files restored but Core/config not verified")
    def _wait_core(self):
        deadline=self.clock()+self.timeout;good=0;failure=0;last="UNKNOWN";lastcfg=None
        while self.clock()<deadline:
            state,cfg=self.supervisor.health();last=state;lastcfg=cfg
            if state=="RUNNING" and self.supervisor.migration() is False:
                good+=1;failure=0
                if good>=3:return "RUNNING",cfg
            elif state=="AUTH_FAILED":return "AUTH_FAILED",None
            elif state=="RECOVERY" and self.supervisor.migration() is False:return "RECOVERY",cfg
            elif state=="UNAVAILABLE":good=0;failure+=1
            else:good=0;failure=0
            self.sleep(min(5,max(0,deadline-self.clock())))
        if last=="UNAVAILABLE" and failure>=3:return "UNAVAILABLE",None
        return "UNKNOWN",lastcfg
    def _after_restart(self,j,allow_auto_rollback):
        state,cfg=self._wait_core()
        if state=="RUNNING":
            probes={o["domain"]:(self._probe_owner(o,cfg,True,j.get("restart_requested_at")) if o.get("unconfigured_install") or j.get("trial")=="CANARY" else self._installation_probe(o["target_probe"],cfg,j.get("restart_requested_at"))) for o in j["owners"]}
            j["rollback_probes"]=probes
            disk_ok=all(code_identity(scan_tree(self.live/o["domain"]))==o["target_identity"] for o in j["owners"])
            if j.get("operator_selected"):
                try:self._pending_files(j)
                except (Rejected,OSError):disk_ok=False
            exact=cfg.get("version")==j["core"] and disk_ok and all(self._runtime_identity_verified(x) or x=="UNCONFIGURED_FILES_VERIFIED" for x in probes.values())
            # A lost restart reply isn't itself a failure: every distinct target
            # must be fresh, and the original version must be ruled out. Never
            # infer a reboot merely from Core being reachable.
            ack_uncertain=False
            if exact and not allow_auto_rollback and j.get("trial")!="CANARY" and all(not o.get("unconfigured_install") and not o.get("first_install") and version(o["original_probe"].get("runtime_version"))!=version(o["target_probe"].get("runtime_version")) for o in j["owners"]):
                ack_uncertain=all(self._installation_probe(o["original_probe"],cfg)=="VERSION_MISMATCH" for o in j["owners"])
            if exact and (allow_auto_rollback or ack_uncertain):
                detail="Core ready; unconfigured CC files verified. Setup remains separate; no runtime/actuation acceptance." if all(o.get("unconfigured_install") for o in j["owners"]) else "Core ready; active CC versions and unconfigured CC files verified. Setup remains separate." if any(o.get("unconfigured_install") for o in j["owners"]) else "Core ready; selected runtime versions verified"
                j["functional_acceptance_pending"]={d:v for d,v in probes.items() if v.startswith("LOADED_VERSION_NOT_READY:")}
                if j["functional_acceptance_pending"]:detail="Core ready; exact files and runtime versions verified; functional warnings remain"
                if ack_uncertain:
                    j["activation_evidence"]="TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN"
                    detail+="; restart response uncertain (fresh target versions verified)"
                self._write(j,"COMPLETED",detail)
            elif (allow_auto_rollback or j.get("operator_selected")) and cfg.get("version")==j["core"] and disk_ok and j.get("config_verified_at") and j.get("trial")!="CANARY" and (j.get("operator_selected") or all(not o.get("unconfigured_install") and not o.get("first_install") for o in j["owners"])):
                # The restart was accepted and Core is normally running. Exact
                # file installs are complete even if a CC failed to report a
                # matching runtime. Preserve that as a warning, not proof.
                try:self._pending_files(j)
                except (Rejected,OSError):self._write(j,"DEGRADED","Installed files or backup no longer verified; review")
                else:
                    j["activation_evidence"]="RESTART_ACCEPTED_FILES_VERIFIED_RUNTIME_UNCONFIRMED" if allow_auto_rollback else "OPERATOR_ACCEPTED_FILES_RESTART_UNCONFIRMED"
                    j["functional_acceptance_pending"]={d:v for d,v in probes.items() if v.startswith("LOADED_VERSION_NOT_READY:")}
                    j["runtime_unverified"]={d:v for d,v in probes.items() if not self._runtime_identity_verified(v)}
                    self._write(j,"COMPLETED","Core running after restart request; exact installed files verified; component runtime or restart acknowledgement warnings remain")
            else:self._write(j,"DEGRADED","Core running; one or more versions, restart outcome or files not verified; review")
            return
        if allow_auto_rollback and state in ("UNAVAILABLE","RECOVERY"):
            # Only for an accepted, verified rollback-safe update. If API is available
            # and reports migration, never force restart/rollback.
            if self.supervisor.migration() is True:
                self._write(j,"MANUAL_RECOVERY","Migration reported; no automatic restore/restart");return
            self._write(j,"ROLLBACK_REQUIRED","Core failed to reach normal ready state")
            self._restore(j)
            if self.supervisor.check()!="PASS":
                self._write(j,"MANUAL_RECOVERY","Original files restored; configuration check not verified");return
            j["restarts"]=2;j["rollback_restart_at"]=utc();self._write(j,"ROLLBACK_RESTART_REQUESTED","One recovery restart")
            result=self.supervisor.restart()
            if result!="ACCEPTED":
                self._write(j,"MANUAL_RECOVERY","Recovery restart not confirmed; no more restart attempts");return
            self._write(j,"ROLLBACK_RESTART_ACCEPTED","Recovery restart accepted")
            self._after_rollback_restart(j)
            return
        self._write(j,"MANUAL_RECOVERY","Core readiness or restart result unknown; stop rather than retry")
    def _after_rollback_restart(self,j):
        state,cfg=self._wait_core()
        if state=="RUNNING":
            probes={o["domain"]:self._probe_owner(o,cfg,False,j.get("rollback_restart_at")) for o in j["owners"]}
            j["rollback_probes"]=probes
            if cfg.get("version")==j["core"] and all(x in ("LOADED_VERSION_VERIFIED","UNCONFIGURED_ORIGINAL_VERIFIED") for x in probes.values()):
                self._write(j,"ROLLED_BACK","Original presence/absence and Core ready verified")
                return
        self._write(j,"MANUAL_RECOVERY","Recovery not verified; no further restarts")
    def recover(self):
        """Resume only approved durable work; never blindly repeat a restart."""
        with self.lock():
            j=self.read()
            if j is None or j["phase"] in TERMINAL:return self.public_journal()
            phase=j["phase"]
            try:
                if phase in {"PREPARING","PREPARED"}:
                    self._write(j,"ABORTED","Interrupted before any live swaps; safe stop")
                elif phase in {"SWAPPING","CHECKING"}:
                    if phase!="CHECKING" or not j.get("activation_boundary") or self._checking_original(
                            j,allow_external_completion=bool(j.get("config_verified_at"))):
                        self._restore(j);self._finish_without_restart(j,"Interrupted before restart")
                elif phase=="RESTART_PENDING":
                    self._inspect_pending(j)
                elif phase=="RESTART_ACCEPTED":
                    self._after_restart(j,allow_auto_rollback=True)
                elif phase in {"RESTART_REQUESTED","RESTART_AMBIGUOUS"}:
                    self._after_restart(j,allow_auto_rollback=False)
                elif phase in {"ROLLBACK_REQUIRED","ROLLING_BACK","RESTORED"}:
                    self._restore(j)
                    self._write(j,"MANUAL_RECOVERY","Original files restored after interruption; inspect Core before manual restart")
                elif phase=="ROLLBACK_RESTART_ACCEPTED":
                    self._after_rollback_restart(j)
                else:self._write(j,"MANUAL_RECOVERY","Ambiguous restart/rollback state; no repeat")
            except (Rejected,OSError):self._write(j,"MANUAL_RECOVERY","Interrupted transaction requires manual inspection")
            return self.public_journal()
    @staticmethod
    def _daikin_source_pinned(repo,commit,root):
        return isinstance(repo,str) and isinstance(commit,str) and isinstance(root,str) and hash_bytes(canonical([repo.casefold(),commit,root]))==DAIKIN_POST_SETUP_SOURCE_PIN

    def _daikin_post_setup_candidate(self,j):
        owners=j.get("owners",[]);versions=j.get("versions",[])
        if len(owners)!=1 or len(versions)!=1:return False
        o=owners[0];v=versions[0]
        return (o.get("domain")==DAIKIN_POST_SETUP_DOMAIN and o.get("release_id")==DAIKIN_POST_SETUP_DOMAIN+"@"+DAIKIN_POST_SETUP_VERSION
                and o.get("unconfigured_install") and not o.get("first_install") and o.get("original_absent") is True and o.get("original") is None
                and v.get("domain")==DAIKIN_POST_SETUP_DOMAIN and v.get("from") is None and v.get("to")==DAIKIN_POST_SETUP_VERSION
                and v.get("original_absent") is True and self._daikin_source_pinned(v.get("source_repository"),v.get("source_commit"),v.get("source_root"))
                and j.get("auto_restart") is False and not v.get("local_dependencies"))

    def _daikin_post_setup_preview(self,j,phases,accepted):
        """Exact one-release recovery after operator has already added disconnected entry."""
        domain=DAIKIN_POST_SETUP_DOMAIN;o=j["owners"][0];v=j["versions"][0]
        require(self._daikin_post_setup_candidate(j) and phases.count("RESTART_REQUESTED")==1 and phases.count("RESTART_ACCEPTED")<=1
                and phases.count("RESTART_AMBIGUOUS")<=1 and not ("RESTART_ACCEPTED" in phases and "RESTART_AMBIGUOUS" in phases),
                "RESTART_NOT_VERIFIED")
        try:
            config_at=datetime.fromisoformat(j["config_verified_at"]);requested=datetime.fromisoformat(j["restart_requested_at"])
            require(config_at.tzinfo is not None and requested.tzinfo is not None and config_at<=requested<=datetime.now(timezone.utc),"RESTART_NOT_VERIFIED")
        except (KeyError,TypeError,ValueError):raise Rejected("RESTART_NOT_VERIFIED") from None
        self._pending_files(j)
        try:self.sync()
        except (Rejected,OSError):raise Rejected("PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE") from None
        e=self.entries.get(o["release_id"])
        require(isinstance(e,dict) and not e.get("not_allowed") and not e.get("runtime_probe_unsupported") and e.get("status")=="staging"
                and e.get("source_install_trusted",True) and e.get("rollback_approved") and e.get("restart_required")
                and e.get("manual_activation_required") and e.get("manual_acceptance_required") and not e.get("automatic_update_all_eligible")
                and self._daikin_source_pinned(e.get("source_repo",REPO),e.get("source_commit"),e.get("source_root"))
                and release_identity(e)==o["target_identity"] and e.get("unconfigured_install")==o["unconfigured_install"]
                and e["unconfigured_install"].get("allow_absent") is True and e["unconfigured_install"].get("core")==j["core"]
                and not e.get("dependencies"),"PENDING_RELEASE_NOT_APPROVED")
        self.github.verify_release_tree(e)
        self._validate_pending_dependencies(j)
        matching=[r for r in self._config_entry_rows() if r["domain"]==domain]
        require(len(matching)==1,"DAIKIN_SINGLE_ENTRY_NOT_VERIFIED")
        row=matching[0];entry_id=row.get("entry_id");data=row.get("data");options=row.get("options",{})
        require(isinstance(entry_id,str) and re.fullmatch(r"[0-9A-Za-z]{26,32}",entry_id)
                and row.get("disabled_by") is None and isinstance(data,dict) and isinstance(options,dict)
                and options.get("poll_enabled",data.get("poll_enabled")) is False,"DAIKIN_DISCONNECTED_SETUP_NOT_VERIFIED")
        state,cfg=self.supervisor.health()
        require(state=="RUNNING" and self.supervisor.migration() is False and cfg.get("version")==j["core"],"CORE_NOT_READY_OR_MIGRATION")
        probe=self.supervisor.daikin_post_setup_probe(cfg,j["restart_requested_at"],entry_id)
        require(probe=="LOADED_VERSION_VERIFIED","INSTALLED_RUNTIME_NOT_VERIFIED:"+domain+":"+probe)
        self._pending_files(j)
        plan={"id":j["id"],"core":j["core"],"versions":j["versions"],"probes":{domain:probe},
              "activation_evidence":"DAIKIN_POST_SETUP_VERIFIED_RESTART_ACCEPTED" if accepted else "DAIKIN_POST_SETUP_VERIFIED_RESTART_ACK_UNCERTAIN",
              "action":"Keep exact configured read-only Daikin entry; physical commissioning remains separate; no restart",
              "files":{domain:o["target_identity"]},"entry_identity":hash_bytes(entry_id.encode())}
        return dict(plan,plan_hash=hash_bytes(canonical(plan)))

    def degraded_preview(self,automatic=False):
        """Verify installed files and post-restart identity, separately from functional health."""
        j=self.read()
        require(self.enable_apply,"APPLY_DISABLED")
        require(j and (j["phase"]=="DEGRADED" or automatic and j["phase"]=="MANUAL_RECOVERY" and j.get("detail")==AUTO_RECHECK_TIMEOUT_DETAIL) and j.get("trial")!="CANARY","NO_DEGRADED_REVIEW")
        phases=[e.get("phase") for e in j.get("events",[])]
        require(j.get("restarts")==1 and isinstance(j.get("restart_requested_at"),str)
                and not any(p in ("ROLLBACK_REQUIRED","ROLLING_BACK","RESTORED","ROLLBACK_RESTART_REQUESTED","ROLLBACK_RESTART_ACCEPTED","ROLLED_BACK") for p in phases),"RESTART_NOT_VERIFIED")
        accepted="RESTART_ACCEPTED" in phases and "RESTART_AMBIGUOUS" not in phases
        if not automatic and self._daikin_post_setup_candidate(j):
            return self._daikin_post_setup_preview(j,phases,accepted)
        if automatic:
            require(phases.count("RESTART_REQUESTED")==1 and phases.count("RESTART_ACCEPTED")<=1 and bool(j["owners"]),"RESTART_NOT_VERIFIED")
            try:
                config_at=datetime.fromisoformat(j["config_verified_at"])
                requested=datetime.fromisoformat(j["restart_requested_at"])
                require(config_at.tzinfo is not None and requested.tzinfo is not None and config_at<=requested<=datetime.now(timezone.utc),"RESTART_NOT_VERIFIED")
            except (KeyError,TypeError,ValueError):raise Rejected("RESTART_NOT_VERIFIED") from None
        if not accepted:
            # A lost acknowledgement does not prove that Core failed to load the
            # target. Resolve only through positive and distinct runtime evidence,
            # without ever fabricating a successful Supervisor acknowledgement.
            require(phases.count("RESTART_REQUESTED")==1 and "RESTART_ACCEPTED" not in phases
                    and phases.count("RESTART_AMBIGUOUS")<=1 and bool(j["owners"])
                    and all(not o.get("unconfigured_install") and not o.get("first_install") and not o.get("original_absent")
                            and isinstance(o.get("original_probe"),dict) and isinstance(o.get("target_probe"),dict)
                            and version(o["original_probe"].get("runtime_version"))!=version(o["target_probe"].get("runtime_version"))
                            for o in j["owners"]),"RESTART_NOT_VERIFIED")
            try:
                config_at=datetime.fromisoformat(j["config_verified_at"])
                requested=datetime.fromisoformat(j["restart_requested_at"])
                require(config_at.tzinfo is not None and requested.tzinfo is not None
                        and config_at<=requested<=datetime.now(timezone.utc),"RESTART_NOT_VERIFIED")
            except (KeyError,TypeError,ValueError):
                raise Rejected("RESTART_NOT_VERIFIED") from None
            if not automatic:self._pending_release_gate(j)
        self._pending_files(j)
        state,cfg=self.supervisor.health()
        require(state=="RUNNING" and self.supervisor.migration() is False and cfg.get("version")==j["core"],"CORE_NOT_READY_OR_MIGRATION")
        probes={}
        for o in j["owners"]:
            d=o["domain"]
            if o.get("unconfigured_install"):
                result=self._probe_owner(o,cfg,True,j["restart_requested_at"])
            else:
                result=self._installation_probe(o["target_probe"],cfg,j["restart_requested_at"])
            if automatic:require(self._runtime_identity_verified(result) or result=="UNCONFIGURED_FILES_VERIFIED","INSTALLED_RUNTIME_NOT_VERIFIED:"+d+":"+result)
            if not accepted:
                require(self._runtime_identity_verified(result),"INSTALLED_RUNTIME_NOT_VERIFIED:"+d+":"+result)
                original=self._installation_probe(o["original_probe"],cfg)
                require(original=="VERSION_MISMATCH","ORIGINAL_RUNTIME_NOT_RULED_OUT:"+d+":"+original)
            else:
                require(result in ("LOADED_VERSION_VERIFIED","UNCONFIGURED_FILES_VERIFIED") or result.startswith("LOADED_VERSION_NOT_READY:"),"INSTALLED_RUNTIME_NOT_VERIFIED:"+d+":"+result)
            probes[d]=result
        if automatic:
            self._pending_release_gate(j)
            # The catalogue refresh must not obscure file or runtime drift.
            self._pending_files(j)
        plan={"id":j["id"],"core":j["core"],"versions":j["versions"],"probes":probes,
              "activation_evidence":"RESTART_ACCEPTED" if accepted else "TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN",
              "action":"Keep installed files; no restart; functional issues remain separate",
              "files":{o["domain"]:o["target_identity"] for o in j["owners"]}}
        return dict(plan,plan_hash=hash_bytes(canonical(plan)))

    def automatic_verification_due(self,j=None):
        """Only bounded, ordinary post-activation verification; never another restart."""
        j=self.read() if j is None else j
        if not (self.enable_apply and j and j.get("trial")!="CANARY" and j.get("restarts")==1 and (j.get("phase")=="DEGRADED" or j.get("phase")=="MANUAL_RECOVERY" and j.get("detail")==AUTO_RECHECK_TIMEOUT_DETAIL)):
            return False
        rec=j.get("automatic_verification") or {}
        if not isinstance(rec,dict) or rec.get("status") in ("BLOCKED","EXHAUSTED","VERIFIED") or type(rec.get("attempts",0)) is not int or not 0<=rec.get("attempts",0)<AUTO_RECHECK_LIMIT:return False
        if rec.get("last_checked"):
            try:
                last=datetime.fromisoformat(rec["last_checked"])
                if last.tzinfo is None or (datetime.now(timezone.utc)-last).total_seconds()<AUTO_RECHECK_INTERVAL:return False
            except (ValueError,TypeError):return False
        return True

    def automatic_recheck(self):
        """Reconcile existing approved installation evidence, never modify CCs or restart."""
        with self.lock():
            j=self.read()
            if not self.automatic_verification_due(j):return self.public_journal()
            rec=j.get("automatic_verification") or {};attempt=rec.get("attempts",0)+1
            try:
                p=self.degraded_preview(automatic=True)
                checked=self.supervisor.check()
                require(checked!="FAIL","CONFIGURATION_CHECK_FAILED")
                require(checked=="PASS","CONFIGURATION_NOT_VERIFIED")
                final=self.degraded_preview(automatic=True)
                require(p["plan_hash"]==final["plan_hash"],"STALE_DEGRADED_REVIEW")
            except (Rejected,OSError) as exc:
                code=str(exc) if isinstance(exc,Rejected) else "IO_ERROR"
                # Only fixed technical reason codes are surfaced, never raw exception content.
                if not re.fullmatch(r"[A-Z0-9_]+(?::[a-z0-9_]+)?(?::[A-Z0-9_]+)?",code) or len(code)>180:code="VERIFICATION_NOT_ESTABLISHED"
                transient=code.split(":",1)[0] in {"CORE_NOT_READY_OR_MIGRATION","PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE","PENDING_DEPENDENCY_RUNTIME_NOT_VERIFIED","INSTALLED_RUNTIME_NOT_VERIFIED","ORIGINAL_RUNTIME_NOT_RULED_OUT","CONFIGURATION_NOT_VERIFIED","STALE_DEGRADED_REVIEW"}
                status="WAITING" if transient and attempt<AUTO_RECHECK_LIMIT else "EXHAUSTED" if transient else "BLOCKED"
                j["automatic_verification"]={"status":status,"attempts":attempt,"last_checked":utc(),"reason":code}
                # Preserve the original diagnostic and exact recovery phase; journal outcome is durable.
                self._write(j,j["phase"],j["detail"])
            else:
                j["rollback_probes"]=final["probes"]
                j["activation_evidence"]=final["activation_evidence"]
                j["functional_acceptance_pending"]={d:v for d,v in final["probes"].items() if v.startswith("LOADED_VERSION_NOT_READY:")}
                j["automatic_verification"]={"status":"VERIFIED","attempts":attempt,"last_checked":utc(),"reason":None}
                detail="Core and exact target runtime verified automatically; no additional restart"
                if j["functional_acceptance_pending"]:detail+="; functional warnings remain"
                if j["activation_evidence"]=="TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN":detail+="; restart acknowledgement remains uncertain"
                self._write(j,"COMPLETED",detail)
            return self.public_journal()

    def keep_degraded(self,plan_hash):
        with self.lock():
            p=self.degraded_preview()
            require(p["plan_hash"]==plan_hash,"STALE_DEGRADED_REVIEW")
            require(self.supervisor.check()=="PASS","CONFIGURATION_NOT_VERIFIED")
            # Config check may take time; repeat all identity and runtime gates before recording.
            p=self.degraded_preview()
            require(p["plan_hash"]==plan_hash,"STALE_DEGRADED_REVIEW")
            j=self.read()
            j["rollback_probes"]=p["probes"]
            j["activation_evidence"]=p["activation_evidence"]
            j["functional_acceptance_pending"]={d:r for d,r in p["probes"].items() if r.startswith("LOADED_VERSION_NOT_READY:")}
            detail="Installed files and runtime versions verified; operator kept release; functional acceptance pending" if j["functional_acceptance_pending"] else "Installed files and fresh runtime verified on recheck; no additional restart"
            if p["activation_evidence"]=="TARGET_RUNTIME_VERIFIED_RESTART_ACK_UNCERTAIN":
                detail="Exact installed files and distinct fresh target runtimes verified; original restart acknowledgement remains uncertain; operator kept files; no additional restart"
            if p["activation_evidence"].startswith("DAIKIN_POST_SETUP_VERIFIED_"):
                detail="Exact Daikin files and disconnected read-only config entry verified; operator kept setup; physical commissioning separate; no additional restart"
                if p["activation_evidence"].endswith("ACK_UNCERTAIN"):detail+="; restart acknowledgement remains uncertain"
                j["automatic_verification"]={"status":"VERIFIED","attempts":(j.get("automatic_verification") or {}).get("attempts",0),"last_checked":utc(),"reason":None}
            self._write(j,"COMPLETED",detail)
            return self.public_journal()

    def restored_original_preview(self):
        """Journal-only resolution after independent proof originals are restored."""
        j=self.read()
        require(self.enable_apply,"APPLY_DISABLED")
        require(j and j.get("phase") in ("DEGRADED","MANUAL_RECOVERY") and j.get("trial")!="CANARY" and bool(j["owners"]),"NO_RESTORED_ORIGINAL_REVIEW")
        require(all(not o.get("first_install") and not o.get("unconfigured_install") and not o.get("original_absent") and isinstance(o.get("original_probe"),dict) and isinstance(o.get("target_probe"),dict) and o["original_probe"].get("runtime_version") and o["target_probe"].get("runtime_version") and version(o["original_probe"]["runtime_version"])!=version(o["target_probe"]["runtime_version"]) for o in j["owners"]),"ORIGINAL_REVIEW_UNSUPPORTED")
        try:self.sync()
        except (Rejected,OSError):raise Rejected("PENDING_DEPENDENCY_CATALOGUE_UNAVAILABLE") from None
        state,cfg=self.supervisor.health()
        require(state=="RUNNING" and self.supervisor.migration() is False and cfg.get("version")==j["core"],"CORE_NOT_READY_OR_MIGRATION")
        ids=[];probes={};files={}
        for o in j["owners"]:
            d=o["domain"];original=o["original"]
            require(scan_tree(self.trans/j["id"]/"backup"/d)==original,"BACKUP_CORRUPT:"+d)
            tree=scan_tree(self.live/d)
            require(tree is not None and {k:v for k,v in tree.items() if not is_cache(k)}=={k:v for k,v in original.items() if not is_cache(k)},"ORIGINAL_FILES_NOT_RESTORED:"+d)
            row=self.installed.get(d,{})
            ident=row.get("match_id")
            require(row.get("state")=="MATCHED" and ident in self.entries and release_identity(self.entries[ident])==code_identity(original),"ORIGINAL_BASELINE_UNPROVEN:"+d)
            require(runtime_probe_available(self.entries[ident]),"UPDATER_UPDATE_REQUIRED:"+d)
            result=self.supervisor.runtime_probe(o["original_probe"],cfg)
            require(result=="LOADED_VERSION_VERIFIED","INSTALLED_RUNTIME_NOT_VERIFIED:"+d+":"+result)
            target=self.supervisor.runtime_probe(o["target_probe"],cfg)
            require(target=="VERSION_MISMATCH","TARGET_RUNTIME_NOT_RULED_OUT:"+d+":"+target)
            ids.append(ident);probes[d]=result;files[d]=fingerprint({k:v for k,v in tree.items() if not is_cache(k)})
        graph=self._dependency_review(ids,self.installed)
        # Every registered dependency must remain loaded and have a supported
        # qualified runtime when its catalogue requires one.
        for domain in graph["external"]:
            base=self.entries[baseline_id(self.installed[domain])]
            self._require_runtime(base,cfg,state,"DEPENDENCY_RUNTIME_NOT_VERIFIED",registration_only=True)
            if base.get("runtime_entity") or base.get("runtime_probe_kind"):self._require_runtime(base,cfg,state,"DEPENDENCY_RUNTIME_NOT_VERIFIED")
        plan={"id":j["id"],"core":j["core"],"versions":j["versions"],"probes":probes,
              "activation_evidence":"ORIGINAL_FILES_AND_RUNTIME_VERIFIED","action":"Accept verified restored originals; no restart or file changes",
              "files":files,"catalogue":self.catalogue,"dependency_review":graph}
        return dict(plan,plan_hash=hash_bytes(canonical(plan)))

    def accept_restored_originals(self,plan_hash):
        with self.lock():
            p=self.restored_original_preview()
            require(p["plan_hash"]==plan_hash,"STALE_ORIGINAL_REVIEW")
            require(self.supervisor.check()=="PASS","CONFIGURATION_NOT_VERIFIED")
            p=self.restored_original_preview()
            require(p["plan_hash"]==plan_hash,"STALE_ORIGINAL_REVIEW")
            j=self.read()
            j["rollback_probes"]=p["probes"]
            j["activation_evidence"]=p["activation_evidence"]
            j["functional_acceptance_pending"]={}
            self._write(j,"ROLLED_BACK","Exact original files and running versions verified; operator accepted restored originals; no additional restart")
            return self.public_journal()

    def keep_files_warning_preview(self):
        """A journal-only escape from a verified files-only install.
        No restart, no runtime-health claim, no restoration.
        """
        j=self.read()
        require(self.enable_apply and j and j.get("phase") in ("DEGRADED","MANUAL_RECOVERY") and j.get("trial")!="CANARY","NO_FILES_WARNING_REVIEW")
        require(j.get("restarts")==1 and bool(j.get("owners")) and all(not o.get("unconfigured_install") and not o.get("first_install") and not o.get("original_absent") for o in j["owners"]),"FILES_WARNING_REVIEW_UNSUPPORTED")
        phases=[e.get("phase") for e in j.get("events",[])]
        require(phases.count("RESTART_REQUESTED")==1 and not any(p in ("ROLLBACK_REQUIRED","ROLLING_BACK","RESTORED","ROLLBACK_RESTART_REQUESTED","ROLLBACK_RESTART_ACCEPTED","ROLLED_BACK") for p in phases),"FILES_WARNING_REVIEW_UNSUPPORTED")
        try:
            check=datetime.fromisoformat(j["config_verified_at"]);request=datetime.fromisoformat(j["restart_requested_at"])
            require(check.tzinfo is not None and request.tzinfo is not None and check<=request<=datetime.now(timezone.utc),"FILES_WARNING_REVIEW_UNSUPPORTED")
        except (KeyError,ValueError,TypeError):raise Rejected("FILES_WARNING_REVIEW_UNSUPPORTED") from None
        self._pending_files(j)
        state,cfg=self.supervisor.health()
        require(state=="RUNNING" and self.supervisor.migration() is False and cfg.get("version")==j["core"],"CORE_NOT_READY_OR_MIGRATION")
        probes={o["domain"]:self._installation_probe(o["target_probe"],cfg,j["restart_requested_at"]) for o in j["owners"]}
        plan={"id":j["id"],"core":j["core"],"versions":j["versions"],"activation_evidence":"OPERATOR_ACCEPTED_FILES_RESTART_UNCONFIRMED",
              "action":"Keep exact installed files and unlock with runtime warnings; no restart or file changes",
              "files":{o["domain"]:o["target_identity"] for o in j["owners"]}}
        return dict(plan,plan_hash=hash_bytes(canonical(plan)),probes=probes)

    def keep_files_warning(self,plan_hash):
        with self.lock():
            p=self.keep_files_warning_preview()
            require(p["plan_hash"]==plan_hash,"STALE_DEGRADED_REVIEW")
            require(self.supervisor.check()=="PASS","CONFIGURATION_NOT_VERIFIED")
            p=self.keep_files_warning_preview()
            require(p["plan_hash"]==plan_hash,"STALE_DEGRADED_REVIEW")
            j=self.read();j["rollback_probes"]=p["probes"]
            j["activation_evidence"]=p["activation_evidence"]
            j["runtime_unverified"]={d:r for d,r in p["probes"].items() if not self._runtime_identity_verified(r)}
            j["functional_acceptance_pending"]={d:r for d,r in p["probes"].items() if r.startswith("LOADED_VERSION_NOT_READY:")}
            self._write(j,"COMPLETED","Operator accepted exact files and backup with restart/runtime verification warning; Core running and configuration passed; no additional restart")
            return self.public_journal()

    def recovery_preview(self):
        """Find the safe evidence-supported resolution; never clear blindly."""
        j=self.read()
        require(j and j.get("phase") in ("DEGRADED","MANUAL_RECOVERY"),"NO_RECOVERY_REVIEW")
        if j["phase"]=="DEGRADED":
            try:return {"kind":"keep",**self.degraded_preview()}
            except Rejected as target:
                try:return {"kind":"restore_accept",**self.restored_original_preview()}
                except Rejected as original:
                    try:return {"kind":"keep_files_warning",**self.keep_files_warning_preview()}
                    except Rejected as warning:
                        raise Rejected("RECOVERY_NOT_VERIFIED", "Safety block: recovery cannot be accepted yet. Target check: "+str(target)+". Original check: "+str(original)+". File warning review: "+str(warning)+". No file changes or restart; copy this error and review the journal.") from None
        try:return {"kind":"restore_accept",**self.restored_original_preview()}
        except Rejected:
            return {"kind":"keep_files_warning",**self.keep_files_warning_preview()}

    def rollback_preview(self):
        j=self.read()
        require(j is not None and j["phase"] in {"COMPLETED","DEGRADED"},"NO_ROLLBACK_AVAILABLE")
        require({o["domain"] for o in j["owners"]}<=self.allowed,"ROLLBACK_DOMAINS_MUST_BE_SELECTED")
        self._check_first_install(j["owners"])
        self._check_unconfigured_running(j["owners"])
        current={o["domain"]:fingerprint(scan_tree(self.live/o["domain"])) for o in j["owners"]}
        plan={"id":j["id"],"current":current,"versions":j["versions"],"action":"restore exact previous component set and restart Core once"}
        return dict(plan,plan_hash=hash_bytes(canonical(plan)))
    def rollback(self,plan_hash):
        with self.lock():
            saved=self.read()
            if saved and saved.get("trial")=="CANARY":
                require(self.enable_canary_test and not self.enable_apply and canary_journal(saved),"CANARY_ROLLBACK_MODE_DISABLED")
            else:require(self.enable_apply,"APPLY_DISABLED")
            p=self.rollback_preview()
            require(p["plan_hash"]==plan_hash,"STALE_ROLLBACK_PLAN")
            j=self.read()
            require(self.supervisor.health()[0]=="RUNNING" and self.supervisor.migration() is False,"CORE_NOT_READY_OR_MIGRATION")
            self._write(j,"ROLLBACK_REQUIRED","Operator approved rollback of last component set")
            try:
                self._restore(j)
                if self.supervisor.check()!="PASS":
                    self._write(j,"MANUAL_RECOVERY","Restored files; configuration check failed or unknown")
                else:
                    j["rollback_restart_at"]=utc();j["restarts"]+=1;self._write(j,"ROLLBACK_RESTART_REQUESTED","Operator-approved recovery restart")
                    if self.supervisor.restart()=="ACCEPTED":
                        self._write(j,"ROLLBACK_RESTART_ACCEPTED","Recovery restart accepted");self._after_rollback_restart(j)
                    else:self._write(j,"MANUAL_RECOVERY","Recovery restart not confirmed; no repeat")
            except (Rejected,OSError):self._write(j,"MANUAL_RECOVERY","Rollback stopped; inspect verified backups")
            return self.public_journal()
