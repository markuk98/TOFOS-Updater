"""Strict private TOFOS catalogue, safe file identity and dependency plan."""
from __future__ import annotations
import hashlib, json, os, re, stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

REPO = "example/private-releases"
CATALOG_PATH = "projects/TOFOS_automations/release_catalog/v1/catalog.json"
MAX_FILE = 8*1024*1024
MAX_TREE = 128*1024*1024
MAX_FILES = 2048
DOMAIN = re.compile(r"tofos_[a-z0-9_]{1,70}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}\Z")
PART = re.compile(r"[A-Za-z0-9_.@-]{1,150}\Z")
STATUS = {"candidate", "staging", "approved", "withdrawn"}

class Rejected(ValueError):
    def __init__(self, code, explanation=None):
        super().__init__(code)
        self.explanation=explanation

def explain_rejection(exc):
    return exc.explanation+"\nTechnical reason: "+str(exc) if getattr(exc,"explanation",None) else str(exc)

def require(ok, code, explanation=None):
    if not ok:
        raise Rejected(code,explanation)

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()
def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()
def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
def valid_domain(domain):
    require(isinstance(domain,str) and DOMAIN.fullmatch(domain), "DOMAIN_INVALID")
    return domain
def version(v):
    require(isinstance(v,str) and VERSION.fullmatch(v), "VERSION_INVALID")
    return tuple(int(x) for x in v.split("."))
def path_parts(p):
    require(isinstance(p,str) and 0<len(p)<=512 and "\\" not in p and not p.startswith("/"), "PATH_INVALID")
    parts=p.split("/")
    require(all(PART.fullmatch(x) and x not in (".","..") and not x.startswith(".") for x in parts), "PATH_INVALID")
    return parts
def valid_repository(repo):
    require(isinstance(repo,str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}",repo) and not repo.split("/")[1].startswith(".") and ".." not in repo.split("/")[1],"REPOSITORY_INVALID")
    return repo
def source_root(root,domain,repository=REPO,restrict_tofos_roots=None):
    parts=path_parts(root)
    require(parts[-2:]==["custom_components",domain],"SOURCE_ROOT_INVALID")
    if restrict_tofos_roots is True or (restrict_tofos_roots is None and repository.casefold()==REPO.casefold()):
        require(parts[:2]==["projects","TOFOS_automations"] or parts[:3]==["projects","Home_Assistant_Cards","IHD_Electricity"],"SOURCE_ROOT_INVALID")
    return root
def read_json(data):
    def pairs(xs):
        out={}
        for k,v in xs:
            if k in out: raise Rejected("DUPLICATE_JSON_KEY")
            out[k]=v
        return out
    try: return json.loads(data,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(Rejected("NONFINITE_JSON")))
    except (ValueError,UnicodeError,RecursionError) as e:
        if isinstance(e,Rejected): raise
        raise Rejected("JSON_INVALID") from None

def assert_files(records):
    require(isinstance(records,list) and 0<len(records)<=MAX_FILES,"FILES_INVALID")
    result={}
    folded=set()
    directories={}
    total=0
    for r in records:
        require(isinstance(r,dict),"FILE_INVALID")
        p=r.get("path")
        parts=path_parts(p)
        require(not any(x=="__pycache__" for x in parts) and not p.endswith((".pyc",".pyo")),"GENERATED_CACHE_NOT_RELEASE")
        require(p.casefold() not in folded,"DUPLICATE_PATH")
        folded.add(p.casefold())
        for i in range(1,len(parts)):
            d="/".join(parts[:i])
            require(directories.get(d.casefold(),d)==d,"CASE_COLLISION")
            directories[d.casefold()]=d
        require(type(r.get("size")) is int and 0<=r["size"]<=MAX_FILE,"FILE_SIZE_INVALID")
        require(isinstance(r.get("sha256"),str) and DIGEST.fullmatch(r["sha256"]),"FILE_DIGEST_INVALID")
        require(isinstance(r.get("git_blob_sha"),str) and SHA.fullmatch(r["git_blob_sha"]),"GIT_BLOB_INVALID")
        result[p]=dict(path=p,size=r["size"],sha256=r["sha256"],git_blob_sha=r["git_blob_sha"])
        total+=r["size"]
    require(total<=MAX_TREE and not set(directories).intersection(folded),"TREE_SIZE_OR_COLLISION")
    require("manifest.json" in result and "__init__.py" in result,"COMPONENT_FILES_MISSING")
    return result

def runtime_probe_kind(e):
    """Strictly bounded legacy exceptions; never catalogue-selected service execution."""
    kind=e.get("runtime_probe_kind")
    if kind is None:return None
    require(isinstance(kind,str),"RUNTIME_PROBE_KIND_INVALID")
    # The only newly admitted versions are the exact isolated Shed beta
    # builds. All existing legacy exceptions retain their original version gate.
    if kind=="shed_beta_diagnostics":
        require(isinstance(e.get("runtime_version"),str) and e["runtime_version"] in ("4.0.2","4.0.3","4.0.4","4.0.5"),"RUNTIME_PROBE_KIND_INVALID")
        require(e.get("manifest_version",e["runtime_version"])==e["runtime_version"] and e.get("domain")=="tofos_load_shedding" and e.get("runtime_entity") is None and e.get("runtime_states",[])==[] and e.get("read_only_probe")=="tofos_load_shedding.diagnostics","RUNTIME_PROBE_KIND_INVALID")
        return kind
    require(isinstance(e.get("runtime_version"),str) and version(e["runtime_version"])==(4,0,1),"RUNTIME_PROBE_KIND_INVALID")
    require(not e.get("runtime_states"),"RUNTIME_PROBE_KIND_INVALID")
    if kind=="solar_forecast_v40001":
        require(e.get("domain")=="tofos_solar_v4" and e.get("runtime_entity")=="sensor.tofos_v4_solar_forecast" and e.get("read_only_probe")=="tofos_solar_v4.check","RUNTIME_PROBE_KIND_INVALID")
    elif kind=="settled_check_v40001":
        require(e.get("domain")=="tofos_settled_actuals_v4" and not e.get("runtime_entity") and e.get("read_only_probe")=="tofos_settled_actuals_v4.check","RUNTIME_PROBE_KIND_INVALID")
    else:raise Rejected("RUNTIME_PROBE_KIND_INVALID")
    return kind

def unsupported_runtime_probe(e):
    # Only well-formed unknown/future contracts may be displayed without
    # support. Malformed known contracts still fail closed at catalogue scope.
    kind=e.get("runtime_probe_kind")
    if not isinstance(kind,str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,69}",kind):return False
    v=e.get("runtime_version")
    if not isinstance(v,str) or not isinstance(e.get("read_only_probe"),str):return False
    if kind=="shed_beta_diagnostics":
        return (version(v)>(4,0,5) and e.get("manifest_version")==v
                and e.get("domain")=="tofos_load_shedding" and e.get("runtime_entity") is None
                and e.get("runtime_states",[])==[] and e["read_only_probe"]=="tofos_load_shedding.diagnostics")
    if kind in ("solar_forecast_v40001","settled_check_v40001"):return False
    return True

def runtime_probe_available(e):
    if e.get("runtime_probe_unsupported") is True:return False
    return bool(runtime_probe_kind(e) or (e.get("runtime_entity") and e.get("runtime_version") and e.get("runtime_states")))

def validate_catalog(raw, allowed, repository=REPO,restrict_tofos_roots=None):
    require(isinstance(raw,dict) and type(raw.get("schema_version")) is int and raw["schema_version"]==1 and isinstance(raw.get("source_repository"),str) and raw["source_repository"].casefold()==repository.casefold(),"CATALOG_INVALID")
    entries=raw.get("releases")
    require(isinstance(entries,list) and len(entries)<=200,"RELEASE_COUNT_INVALID")
    by_id={}
    for e in entries:
        require(isinstance(e,dict) and not any(k in e for k in ("source_repo","source_install_trusted","not_allowed","runtime_probe_unsupported")),"RELEASE_INVALID")
        d=valid_domain(e.get("domain")); v=e.get("manifest_version"); version(v)
        ident=e.get("id"); require(ident==d+"@"+v and ident not in by_id,"RELEASE_ID_INVALID")
        require(e.get("status") in STATUS,"RELEASE_STATUS_INVALID")
        require(isinstance(e.get("source_commit"),str) and SHA.fullmatch(e["source_commit"]),"SOURCE_COMMIT_INVALID")
        source_root(e.get("source_root"),d,repository,restrict_tofos_roots)
        files=assert_files(e.get("files"))
        require(files["manifest.json"]["sha256"]==e.get("manifest_sha256"),"MANIFEST_HASH_INVALID")
        require(isinstance(e.get("ha_compatibility"),dict),"COMPATIBILITY_INVALID")
        compat=e["ha_compatibility"].get("verified_versions",[])
        require(isinstance(compat,list) and len(compat)<=100,"COMPATIBILITY_INVALID")
        for x in compat: version(x)
        deps=e.get("dependencies")
        require(isinstance(deps,list) and len(deps)<=30,"DEPENDENCIES_INVALID")
        seen=set()
        for dep in deps:
            require(isinstance(dep,dict),"DEPENDENCY_INVALID")
            dd=valid_domain(dep.get("domain"))
            require(dd!=d and dd not in seen,"DEPENDENCY_DUPLICATE")
            seen.add(dd); version(dep.get("required_version"))
            compatible=dep.get("compatible_versions",[])
            require(isinstance(compatible,list) and len(compatible)<=20 and all(isinstance(x,str) for x in compatible) and len(set(compatible))==len(compatible),"DEPENDENCY_COMPATIBILITY_INVALID")
            for cv in compatible:version(cv)
        for key in ("manual_activation_required","manual_acceptance_required","automatic_update_all_eligible","rollback_approved","restart_required"):
            require(type(e.get(key)) is bool,"FLAG_INVALID:"+key)
        manual=e.get("manual_prerequisites",[])
        require(isinstance(manual,list) and len(manual)<=30 and all(isinstance(x,str) and len(x)<=500 for x in manual),"MANUAL_PREREQUISITE_INVALID")
        supersedes=e.get("supersedes",[])
        require(isinstance(supersedes,list) and len(supersedes)<=100 and all(isinstance(x,str) and x.startswith(d+"@") for x in supersedes),"SUPERSEDES_INVALID")
        # No service execution; this is an availability probe only.
        probe=e.get("read_only_probe")
        require(probe is None or (isinstance(probe,str) and re.fullmatch(re.escape(d)+r"\.[a-z0-9_]{1,70}",probe)),"PROBE_INVALID")
        entity=e.get("runtime_entity")
        require(entity is None or (isinstance(entity,str) and len(entity)<=170 and re.fullmatch(r"sensor\.(?:[a-z0-9_]{1,60}_)?tofos_[a-z0-9_]{1,100}",entity)),"RUNTIME_ENTITY_INVALID")
        if e.get("runtime_version") is not None: version(e["runtime_version"])
        states=e.get("runtime_states",[])
        require(isinstance(states,list) and len(states)<=20 and all(isinstance(x,str) and 0<len(x)<=100 and x not in ("unknown","unavailable") for x in states),"RUNTIME_STATES_INVALID")
        unsupported=False
        try:runtime_probe_kind(e)
        except Rejected as exc:
            if str(exc)!="RUNTIME_PROBE_KIND_INVALID" or not unsupported_runtime_probe(e):raise
            unsupported=True
        qualification=e.get("first_install")
        if qualification is not None:
            require(isinstance(qualification,dict) and set(qualification)=={"core","post_install","require_no_config_entry"},"FIRST_INSTALL_INVALID")
            version(qualification["core"])
            require(isinstance(qualification["post_install"],str) and 0<len(qualification["post_install"])<=1000 and qualification["require_no_config_entry"] is True,"FIRST_INSTALL_INVALID")
            require(e["status"]=="staging" and not e["automatic_update_all_eligible"] and e["rollback_approved"] and e["manual_acceptance_required"] and e["manual_activation_required"] and not e.get("manual_prerequisites") and e["restart_required"] and bool(supersedes) and entity and e.get("runtime_version") and states,"FIRST_INSTALL_INVALID")
        inactive=e.get("unconfigured_install")
        if inactive is not None:
            require(qualification is None and isinstance(inactive,dict) and set(inactive)=={"core","post_install","allow_absent","required_loaded_domains"},"UNCONFIGURED_INSTALL_INVALID")
            version(inactive["core"])
            required=inactive["required_loaded_domains"]
            require(isinstance(required,list) and len(required)<=30 and all(isinstance(x,str) and re.fullmatch(r"[a-z][a-z0-9_]{0,99}",x) and x!=d for x in required) and len(set(required))==len(required),"UNCONFIGURED_INSTALL_INVALID")
            require(type(inactive["allow_absent"]) is bool and (inactive["allow_absent"] or bool(supersedes)) and isinstance(inactive["post_install"],str) and 0<len(inactive["post_install"])<=1000,"UNCONFIGURED_INSTALL_INVALID")
            require(e["status"]=="staging" and not e["automatic_update_all_eligible"] and e["rollback_approved"] and e["manual_activation_required"] and e["manual_acceptance_required"] and e["restart_required"],"UNCONFIGURED_INSTALL_INVALID")
        if e.get("status")=="approved":
            # Approval of immutable release files is distinct from HA compatibility attestation.
            # Empty verified_versions is an advisory warning for operator selections;
            # automatic eligibility still requires an exact verified Core version.
            require(qualification is None and inactive is None,"APPROVED_QUALIFICATION_CONFLICT")
        # Display strings bounded; we never execute text in source catalogue.
        for k in ("name","release_label","notes","install_doc","install_group"):
            require(isinstance(e.get(k,""),str) and len(e.get(k,""))<=4000,"TEXT_INVALID")
        require(type(e.get("install_order",0)) is int and 0<=e.get("install_order",0)<=1000,"INSTALL_ORDER_INVALID")
        record=dict(e,files=files,supersedes=supersedes)
        if unsupported:record["runtime_probe_unsupported"]=True
        if d not in allowed:record["not_allowed"]=True
        by_id[ident]=record
    return by_id

def regular_dir(path):
    return stat.S_ISDIR(path.lstat().st_mode) and not path.is_symlink()

def scan_tree(root):
    """Read only regular file bytes. Paths are case-insensitive-unique; no links."""
    if not root.exists() and not root.is_symlink(): return None
    require(regular_dir(root),"UNSAFE_COMPONENT_DIRECTORY")
    result={}; names=set(); count=0; total=0
    for dirname,dirs,files in os.walk(root,followlinks=False):
        here=Path(dirname)
        for name in dirs+files:
            p=here/name
            rel=p.relative_to(root).as_posix()
            path_parts(rel)
            require(rel.casefold() not in names,"LOCAL_CASE_COLLISION")
            names.add(rel.casefold())
            st=p.lstat()
            if name in dirs:
                require(stat.S_ISDIR(st.st_mode) and not p.is_symlink(),"LOCAL_LINK_OR_SPECIAL")
            else:
                require(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"LOCAL_LINK_OR_SPECIAL")
                require(st.st_size<=MAX_FILE,"LOCAL_FILE_TOO_LARGE")
                count+=1; total+=st.st_size
                require(count<=MAX_FILES and total<=MAX_TREE,"LOCAL_TREE_TOO_LARGE")
                # Open with O_NOFOLLOW, verify file type/size after open.
                fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
                try:
                    opened=os.fstat(fd)
                    require(stat.S_ISREG(opened.st_mode) and opened.st_ino==st.st_ino and opened.st_dev==st.st_dev,"LOCAL_CHANGED")
                    with os.fdopen(fd,"rb",closefd=False) as handle: data=handle.read(MAX_FILE+1)
                    require(len(data)==st.st_size and len(data)<=MAX_FILE,"LOCAL_CHANGED")
                finally: os.close(fd)
                result[rel]={"size":len(data),"sha256":hash_bytes(data),"git_blob_sha":git_blob(data),"mode":stat.S_IMODE(st.st_mode),"uid":st.st_uid,"gid":st.st_gid}
    return result

def is_cache(p):
    return "__pycache__" in PurePosixPath(p).parts and p.endswith(".pyc")
def code_identity(tree):
    if tree is None: return None
    return {p:{k:r[k] for k in ("size","sha256","git_blob_sha")} for p,r in tree.items() if not is_cache(p)}
def release_identity(e):
    return {p:{k:r[k] for k in ("size","sha256","git_blob_sha")} for p,r in e["files"].items()}
def fingerprint(tree):
    return hash_bytes(canonical(tree))
def match_release(tree,e):
    return code_identity(tree)==release_identity(e)
def verify_file(data,entry):
    require(len(data)==entry["size"] and hash_bytes(data)==entry["sha256"] and git_blob(data)==entry["git_blob_sha"],"DOWNLOAD_DIGEST_MISMATCH")
def verify_manifest(treepath,e):
    raw=(treepath/"manifest.json").read_bytes()
    require(hash_bytes(raw)==e["manifest_sha256"],"MANIFEST_HASH_MISMATCH")
    m=read_json(raw)
    require(isinstance(m,dict) and m.get("domain")==e["domain"] and m.get("version")==e["manifest_version"],"MANIFEST_ID_MISMATCH")
    if e.get("unconfigured_install"):
        require(m.get("config_flow") is True,"UNCONFIGURED_INSTALL_REQUIRES_CONFIG_FLOW")
        deps=m.get("dependencies",[])
        require(isinstance(deps,list) and all(isinstance(x,str) for x in deps) and set(deps)<=set(e["unconfigured_install"]["required_loaded_domains"]),"UNCONFIGURED_DEPENDENCIES_UNDECLARED")
    for p in e["files"]:
        if p.endswith(".py"):
            try: compile((treepath/p).read_bytes(),p,"exec",dont_inherit=True)
            except (SyntaxError,ValueError,UnicodeError) as err: raise Rejected("PYTHON_SYNTAX_FAILED:"+p) from None

def discover_components(root):
    """Manifest-only discovery, no imported code and no symlink traversal."""
    require(regular_dir(root),"CUSTOM_COMPONENTS_ROOT_UNSAFE")
    rows={}
    rootfd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        names=os.listdir(rootfd)
        require(len(names)<=1000,"LOCAL_INVENTORY_TOO_LARGE")
        for domain in sorted(names):
            if not re.fullmatch(r"[a-zA-Z0-9_]{1,100}",domain) or domain=="__pycache__":
                continue
            fd=None
            try:
                st=os.stat(domain,dir_fd=rootfd,follow_symlinks=False)
                if not stat.S_ISDIR(st.st_mode):
                    if stat.S_ISLNK(st.st_mode):
                        rows[domain]={"name":domain,"version":None,"state":"UNSAFE_OR_INVALID"}
                    continue
                fd=os.open(domain,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=rootfd)
                mfd=os.open("manifest.json",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                try:
                    mst=os.fstat(mfd)
                    require(stat.S_ISREG(mst.st_mode) and mst.st_size<=128*1024,"LOCAL_MANIFEST_INVALID")
                    with os.fdopen(mfd,"rb",closefd=False) as handle: raw=handle.read(128*1024+1)
                    require(len(raw)==mst.st_size,"LOCAL_MANIFEST_INVALID")
                finally:os.close(mfd)
                m=read_json(raw)
                require(isinstance(m,dict) and m.get("domain")==domain,"LOCAL_MANIFEST_INVALID")
                name=m.get("name",domain); ver=m.get("version")
                require(isinstance(name,str) and 0<len(name)<=200,"LOCAL_MANIFEST_INVALID")
                require(ver is None or isinstance(ver,str) and 0<len(ver)<=100,"LOCAL_MANIFEST_INVALID")
                rows[domain]={"name":name,"version":ver,"state":"PRESENT"}
            except (OSError,Rejected,TypeError,UnicodeError):
                rows[domain]={"name":domain,"version":None,"state":"UNSAFE_OR_INVALID"}
            finally:
                if fd is not None:os.close(fd)
    finally:os.close(rootfd)
    return rows

def version_label(v):
    if v is None:return None
    try:
        parts=version(v)
        return "V"+str(parts[0])+"."+".".join(f"{n:02d}" for n in parts[1:])
    except Rejected:return str(v)

def version_relation(installed, target, exact):
    if installed is None:return "Not installed / version unknown"
    try:
        iv,tv=version(installed),version(target)
    except Rejected:return "Version unverified"
    if iv==tv:return "Up to date (files verified)" if exact else "Version matches; files not verified"
    if iv<tv:return "Newer release available"
    return "Older release"

def inventory(entries,root,allowed):
    out={}
    require(regular_dir(root),"CUSTOM_COMPONENTS_ROOT_UNSAFE")
    for domain in sorted(allowed):
        valid_domain(domain)
        try:
            tree=scan_tree(root/domain)
            if tree is None:
                out[domain]={"state":"ABSENT","installed_version":None,"match_id":None,"fingerprint":fingerprint(tree)}
                continue
            manifest=read_json((root/domain/"manifest.json").read_bytes())
            require(manifest.get("domain")==domain and isinstance(manifest.get("version"),str),"LOCAL_MANIFEST_INVALID")
            matches=[id_ for id_,e in entries.items() if e["domain"]==domain and match_release(tree,e)]
            # A manual install may retain old files or local changes. Identify a
            # unique known version, but never represent that as exact source identity.
            version_matches=[id_ for id_,e in entries.items() if e["domain"]==domain and version(e["manifest_version"])==version(manifest["version"])]
            row={"state":"MATCHED" if len(matches)==1 else "DRIFT_OR_UNKNOWN","installed_version":manifest["version"],"match_id":matches[0] if len(matches)==1 else None,"fingerprint":fingerprint(tree)}
            if len(matches)!=1 and len(version_matches)==1:
                ident=version_matches[0];expected=release_identity(entries[ident]);actual=code_identity(tree)
                differences={"extra":sorted(actual.keys()-expected.keys()),"missing":sorted(expected.keys()-actual.keys()),"modified":sorted(k for k in actual.keys()&expected.keys() if actual[k]!=expected[k])}
                reports=[]
                for kind,paths in differences.items():
                    for path in paths:
                        found=actual.get(path);wanted=expected.get(path)
                        reason=("EXTRA_LOCAL_FILE" if kind=="extra" else "MISSING_LOCAL_FILE" if kind=="missing" else "SIZE_MISMATCH" if found["size"]!=wanted["size"] else "CONTENT_HASH_MISMATCH")
                        reports.append({"path":path,"reason":reason,"local_size":found["size"] if found else None,"expected_size":wanted["size"] if wanted else None,"local_sha256":found["sha256"] if found else None,"expected_sha256":wanted["sha256"] if wanted else None})
                row.update(version_match_id=ident,local_differences=differences,file_mismatches=reports,comparison_version=entries[ident]["manifest_version"],comparison_commit=entries[ident]["source_commit"])
            out[domain]=row
        except (OSError,Rejected,AttributeError,TypeError) as exc:
            out[domain]={"state":"UNSAFE_OR_INVALID","installed_version":None,"match_id":None,"fingerprint":None,"inventory_error":str(exc) if isinstance(exc,Rejected) else type(exc).__name__}
    return out

def baseline_id(row):
    return row.get("match_id") if row.get("state")=="MATCHED" else row.get("version_match_id") if row.get("state")=="DRIFT_OR_UNKNOWN" else None

def is_local_baseline(row):
    return row.get("state")=="DRIFT_OR_UNKNOWN" and bool(row.get("version_match_id"))

def eligible(e,installed,core):
    reasons=[]
    if e.get("source_install_trusted") is False:reasons.append("SOURCE_READ_ONLY")
    if e.get("not_allowed"): reasons.append("DOMAIN_NOT_ALLOWED")
    first=e.get("first_install") or e.get("unconfigured_install")
    inactive=e.get("unconfigured_install")
    if e["status"]!="approved" and not first: reasons.append("NOT_APPROVED")
    if not first and (e.get("manual_acceptance_required") or e.get("manual_activation_required") or e.get("manual_prerequisites")): reasons.append("MANUAL_GATE")
    if (not first and not e.get("automatic_update_all_eligible")) or not e.get("rollback_approved"): reasons.append("NOT_ROLLBACK_APPROVED")
    if not e.get("restart_required"): reasons.append("UNSUPPORTED_NO_RESTART_RELEASE")
    if (core!=first["core"] if first else core not in e["ha_compatibility"]["verified_versions"]): reasons.append("HA_VERSION_NOT_VERIFIED")
    if e.get("runtime_probe_unsupported") is True:reasons.append("UPDATER_UPDATE_REQUIRED")
    elif not inactive and not runtime_probe_available(e): reasons.append("RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED")
    previous=baseline_id(installed)
    if installed.get("state")=="ABSENT" and inactive and inactive["allow_absent"]:pass
    elif previous is None: reasons.append("LOCAL_DRIFT_OR_UNKNOWN")
    elif previous==e["id"]: reasons.append("ALREADY_INSTALLED")
    elif previous not in e["supersedes"]: reasons.append("LINEAGE_NOT_APPROVED")
    else:
        try:
            if version(e["manifest_version"])<=version(installed["installed_version"]): reasons.append("DOWNGRADE_OR_SAME")
        except Rejected: reasons.append("LOCAL_VERSION_INVALID")
    return reasons

def dependency_versions(dep):
    """Explicitly reviewed exact version alternatives; never infer semver compatibility."""
    return {dep["required_version"],*dep.get("compatible_versions",[])}

def build_plan(entries,installed,core,selected=None,*,resolve_consumers=False,dependency_warnings=None):
    """Approved stable updates of existing exact release only; explicit dependency closure."""
    targets={}
    choices={}
    for ident,e in entries.items():
        reasons=eligible(e,installed.get(e["domain"],{}),core)
        if not reasons: choices.setdefault(e["domain"],[]).append(ident)
    explicitly_selected=selected is not None
    advisory=explicitly_selected and dependency_warnings is not None
    def dependency(condition,code,message):
        if condition:return True
        if not advisory:raise Rejected(code,message)
        warning=message.replace("Safety block: ","Warning: ",1).replace("Review the catalogue; do not bypass this gate.","Review the dependency before restarting.")
        if warning not in dependency_warnings:dependency_warnings.append(warning)
        return False
    def ordinary_candidate(ident):
        e=entries[ident]
        return not (e.get("first_install") or e.get("unconfigured_install") or is_local_baseline(installed.get(e["domain"],{})) or any(is_local_baseline(installed.get(dep["domain"],{})) for dep in e["dependencies"]))
    if selected is None:
        # Never include drift or first-install releases in bulk updates.
        selected=[ids[0] for ids in choices.values() if len(ids)==1 and not entries[ids[0]].get("first_install") and not entries[ids[0]].get("unconfigured_install") and not is_local_baseline(installed.get(entries[ids[0]]["domain"],{})) and not any(is_local_baseline(installed.get(dep["domain"],{})) for dep in entries[ids[0]]["dependencies"])]
    require(isinstance(selected,list) and len(selected)==len(set(selected)) and len(selected)<=50,"SELECTION_INVALID")
    for ident in selected:
        e=entries.get(ident)
        require(e is not None and ident in choices.get(e["domain"],[]),"SELECTION_NOT_ELIGIBLE",
                ("Safety block: "+e["domain"]+" cannot be selected: "+", ".join(eligible(e,installed.get(e["domain"],{}),core))+
                 ". Review its current version, file comparison and catalogue approval.") if e is not None else "Safety block: selected release is no longer in the catalogue. Sync and review.")
        require(e["domain"] not in targets,"TWO_RELEASES_ONE_DOMAIN")
        targets[e["domain"]]=ident
    # Require exact dependency version or exact single eligible upgrade. No hidden fill-in of unknown external dependencies.
    local_dependencies=set()
    def close(domain,path):
        require(domain not in path,"DEPENDENCY_CYCLE")
        e=entries[targets[domain]]
        for dep in e["dependencies"]:
            dd=dep["domain"]; dv=dep["required_version"]; accepted=dependency_versions(dep)
            if dd in targets:
                dependency(entries[targets[dd]]["manifest_version"] in accepted,"DEPENDENCY_CONFLICT",
                        "Safety block: "+domain+" requires "+dd+" "+"/".join(sorted(accepted))+
                        "; selected "+entries[targets[dd]]["manifest_version"]+". Choose compatible versions together.")
                close(dd,path+[domain])
            elif baseline_id(installed.get(dd,{})) in {dd+"@"+v for v in accepted}:
                if is_local_baseline(installed[dd]):local_dependencies.add(dd)
                continue
            else:
                candidates=[ident for ident in choices.get(dd,[]) if entries[ident]["manifest_version"] in accepted]
                if resolve_consumers and len(candidates)>1:
                    candidates=[max(candidates,key=lambda i:version(entries[i]["manifest_version"]))]
                if not dependency(len(candidates)==1,"DEPENDENCY_UNAVAILABLE",
                        "Safety block: "+domain+" requires "+dd+" "+"/".join(sorted(accepted))+
                        "; installed "+(str(installed.get(dd,{}).get("installed_version") or "absent or unknown") if re.fullmatch(r"[0-9.]{1,32}",str(installed.get(dd,{}).get("installed_version"))) else "absent or unknown")+
                        ". No unique eligible companion release. Review the catalogue; do not bypass this gate."):continue
                targets[dd]=candidates[0];close(dd,path+[domain])
    for d in list(targets): close(d,[])
    if resolve_consumers:
        # Updating a provider can need its existing consumers upgraded too.
        # Find a unique newest compatible ordinary release and expose it in
        # the exact plan. Never replace an explicitly selected target.
        for _ in range(50):
            added=False
            for domain,row in installed.items():
                if domain in targets or baseline_id(row) is None:continue
                base=entries.get(baseline_id(row))
                if not base:continue
                related=[dep for dep in base["dependencies"] if dep["domain"] in targets and entries[targets[dep["domain"]]]["manifest_version"] not in dependency_versions(dep)]
                if not related:continue
                candidates=[i for i in choices.get(domain,[]) if ordinary_candidate(i) and all(entries[targets[dep["domain"]]]["manifest_version"] in dependency_versions(dep) for dep in entries[i]["dependencies"] if dep["domain"] in targets)]
                if not candidates:continue
                # Highest reviewed version that accepts all selected providers.
                candidate=max(candidates,key=lambda i:version(entries[i]["manifest_version"]))
                targets[domain]=candidate;close(domain,[]);added=True
            if not added:break
        require(len(targets)<=50,"SELECTION_INVALID")
    if resolve_consumers:
        if advisory:dependency_warnings.clear()
        for d in list(targets):close(d,[])
    controlled=[ident for ident in targets.values() if entries[ident].get("first_install") or entries[ident].get("unconfigured_install")]
    if controlled:
        require(explicitly_selected and set(targets.values())==set(selected),"FIRST_INSTALL_SINGLE_ONLY",
                "Explicit review required for files-only/first installs. Tick every required component in the batch: "+
                ", ".join(sorted(targets.values()))+". Preview selected together, with automatic restart off.")
    drift_targets=[ident for ident in targets.values() if is_local_baseline(installed.get(entries[ident]["domain"],{}))]
    if drift_targets or local_dependencies:
        require(explicitly_selected and set(targets.values())==set(selected),"LOCAL_BASELINE_SINGLE_ONLY",
                "Review warning: local files differ for "+", ".join(sorted({entries[x]["domain"] for x in drift_targets}|local_dependencies))+
                ". Tick every required component in the batch: "+", ".join(sorted(targets.values()))+
                ". Preview selected together with automatic restart off. Exact installed folders will be backed up.")
    # Retain dependency constraints of installed consumers not being changed.
    for domain,row in installed.items():
        if domain in targets or baseline_id(row) is None: continue
        e=entries.get(baseline_id(row))
        if not e: continue
        for dep in e["dependencies"]:
            if dep["domain"] in targets:
                dependency(entries[targets[dep["domain"]]]["manifest_version"] in dependency_versions(dep),"INSTALLED_CONSUMER_DEPENDENCY_CONFLICT",
                        "Safety block: An installed consumer does not accept this update. "+domain+" "+e["manifest_version"]+" requires "+dep["domain"]+" "+
                        "/".join(sorted(dependency_versions(dep)))+"; selected "+entries[targets[dep["domain"]]]["manifest_version"]+
                        ". Select a compatible consumer release alongside it if available, then preview together.")
    ordered=[]; done=set()
    def visit(domain):
        if domain in done:return
        for dep in entries[targets[domain]]["dependencies"]:
            if dep["domain"] in targets: visit(dep["domain"])
        done.add(domain);ordered.append(targets[domain])
    for d in sorted(targets,key=lambda d:(entries[targets[d]].get("install_order",0),d)):visit(d)
    return ordered


def review_batch_choices(entries,installed,core):
    """UI-only eligibility from current cached inventory, no service/file writes.

    The engine's exact preview and apply still revalidate disk, runtime, source
    and plan hash. Return an explicitly tickable safe group, and per-release
    explanations. Multiple eligible versions of one domain are never selected
    automatically. Do not turn a manual/controlled prerequisite into a hidden
    automatic target.
    """
    choices={}
    eligible_ids=[]
    for ident,e in entries.items():
        if not eligible(e,installed.get(e["domain"],{}),core):
            choices.setdefault(e["domain"],[]).append(ident)
            eligible_ids.append(ident)
    eligible_ids.sort(key=lambda i:(entries[i].get("install_order",0),entries[i]["domain"],i))
    individual={};excluded={};ordinary=[]
    def controlled(ident):
        e=entries[ident]
        return bool(e.get("first_install") or e.get("unconfigured_install") or
                    is_local_baseline(installed.get(e["domain"],{})) or
                    any(is_local_baseline(installed.get(dep["domain"],{})) for dep in e["dependencies"]))
    def review(ids,advisory=False):
        try:
            warnings=[] if advisory else None
            plan=build_plan(entries,installed,core,ids,resolve_consumers=True,dependency_warnings=warnings)
            # Mirror the conservative unknown reverse-consumer gate in the
            # activation review using only cached inventory metadata.
            domains={entries[i]["domain"] for i in plan}
            for d,row in installed.items():
                if d in domains or row.get("state")=="ABSENT" or baseline_id(row) is not None:continue
                try:
                    candidates=[e for e in entries.values() if e["domain"]==d and
                                version(e["manifest_version"])==version(row.get("installed_version"))]
                except Rejected:candidates=[e for e in entries.values() if e["domain"]==d]
                if any(dep["domain"] in domains for e in candidates for dep in e["dependencies"]):
                    if advisory:warnings.append("Warning: installed consumer "+d+" has unverified dependency metadata.")
                    else:raise Rejected("INSTALLED_CONSUMER_DEPENDENCY_UNPROVEN")
            return plan,None,None,warnings or []
        except Rejected as exc:return [],str(exc),getattr(exc,"explanation",None),[]
    for ident in eligible_ids:
        plan,reason,explanation,warnings=review([ident],advisory=True)
        individual[ident]={"ids":plan,"reason":reason,"explanation":explanation,"warnings":warnings}
        if controlled(ident):
            excluded[ident]="EXPLICIT_REVIEW_REQUIRED"
        elif ident!=max(choices[entries[ident]["domain"]],key=lambda i:version(entries[i]["manifest_version"])):
            excluded[ident]="OLDER_ELIGIBLE_RELEASE"
        else:ordinary.append(ident)
    ordinary_set=set(ordinary)
    def automatic_review(ids):
        plan,reason,_,_=review(ids)
        if reason:return [],reason
        if not set(plan)<=ordinary_set:return [],"AUTOMATIC_DEPENDENCY_REQUIRES_EXPLICIT_REVIEW"
        return plan,None
    selected=[]
    if ordinary:
        selected,reason=automatic_review(ordinary)
        if reason:
            # All-or-nothing first, then a deterministic safe subset. Revisit
            # previously rejected providers after a compatible consumer group
            # was included; bounded passes, not exponential search.
            selected=[]
            for _ in range(2):
                before=set(selected)
                for ident in ordinary:
                    if ident in selected:continue
                    result,why=automatic_review([*selected,ident])
                    if why:excluded[ident]=why
                    else:selected=result
                if set(selected)==before:break
        for ident in selected:excluded.pop(ident,None)
    return {"ids":selected,"individual":individual,"excluded":excluded}

def operator_eligibility(entry,installed,core):
    """Only actual release/file eligibility; no dependency or runtime policy."""
    return [r for r in eligible(entry,installed,core) if r not in ("RUNTIME_VERSION_AND_HEALTH_PROBE_REQUIRED","UPDATER_UPDATE_REQUIRED","HA_VERSION_NOT_VERIFIED")]

def operator_choices(entries,installed,core):
    """No dependency planning or warning generation before selection."""
    newest={}
    for ident,e in entries.items():
        if operator_eligibility(e,installed.get(e["domain"],{}),core) or e.get("first_install") or e.get("unconfigured_install"):continue
        d=e["domain"]
        if d not in newest or version(e["manifest_version"])>version(entries[newest[d]]["manifest_version"]):newest[d]=ident
    return sorted(newest.values(),key=lambda i:(entries[i].get("install_order",0),entries[i]["domain"]))

def operator_plan(entries,installed,core,selected):
    """The operator's exact selections. Never add, remove or replace a release."""
    require(isinstance(selected,list) and len(selected)==len(set(selected)) and len(selected)<=50,"SELECTION_INVALID")
    domains=set()
    for ident in selected:
        e=entries.get(ident)
        require(e is not None,"SELECTION_NOT_ELIGIBLE")
        require(not operator_eligibility(e,installed.get(e["domain"],{}),core),"SELECTION_NOT_ELIGIBLE","Selected release cannot be installed: "+", ".join(operator_eligibility(e,installed.get(e["domain"],{}),core)))
        require(e["domain"] not in domains,"TWO_RELEASES_ONE_DOMAIN")
        domains.add(e["domain"])
    return sorted(selected,key=lambda i:(entries[i].get("install_order",0),entries[i]["domain"]))

def runtime_major(value):
    return bool(re.search(r"(?:^|[: ;])(?:FAILED|ERROR|FAULT)(?:$|[ ;:)])",str(value).upper()))

def operator_readiness(entries,installed,core,runtime_warnings):
    """Independent, advisory current requirements, with exact selection coverage IDs.
    Does not select, gate or modify releases. Health warnings are never covered by a version choice.
    """
    selectable={i:e for i,e in entries.items() if not operator_eligibility(e,installed.get(e["domain"],{}),core)}
    by_domain={}
    for ident,e in selectable.items():by_domain.setdefault(e["domain"],[]).append(ident)
    out={}
    for ident,e in selectable.items():
        d=e["domain"];rows=[]
        def fixed(text,major=False):rows.append({"kind":"static","domain":d,"ok":False,"text":text,"cover":[],"severity":"red" if major else "orange"})
        if d in runtime_warnings:fixed("Current "+d+" runtime: "+str(runtime_warnings[d]),runtime_major(runtime_warnings[d]))
        local=installed.get(d,{})
        if is_local_baseline(local):fixed("Local files differ from the registered release. Exact current files will be backed up.")
        expected=e.get("ha_compatibility",{}).get("verified_versions",[])
        if not (e.get("first_install") or e.get("unconfigured_install")) and core not in expected:
            fixed("HA Core version "+str(core)+" has not been verified for this release.")
        deps={dep["domain"]:dependency_versions(dep) for dep in e["dependencies"]}
        for dd in (e.get("unconfigured_install") or {}).get("required_loaded_domains",[]):
            deps.setdefault(dd,set())
        for dd,accepted in deps.items():
            row=installed.get(dd,{});actual=row.get("installed_version")
            known=baseline_id(row) is not None
            ok=bool(actual and known and (not accepted or actual in accepted))
            text="Requires "+dd+(" "+"/".join(sorted(accepted)) if accepted else "")+" · installed "+str(actual or "not installed")
            if actual and not known:text+=" (version not verified)"
            cover=[i for i in by_domain.get(dd,[]) if not accepted or entries[i]["manifest_version"] in accepted]
            rows.append({"kind":"require","domain":dd,"ok":ok,"text":text,"cover":cover,"severity":"red" if not actual else "orange"})
            if dd in runtime_warnings:fixed(dd+" runtime: "+str(runtime_warnings[dd]),runtime_major(runtime_warnings[dd]))
            elif actual and not known:fixed(dd+" running identity not verified")
        # Show effects on currently installed consumers whether or not they are managed.
        for cd,row in installed.items():
            base=entries.get(baseline_id(row))
            if not base or cd==d:continue
            for dep in base["dependencies"]:
                if dep["domain"]!=d:continue
                accepted=dependency_versions(dep)
                ok=e["manifest_version"] in accepted
                # A current compatible reverse relation is still evaluated if
                # the operator chooses a different consumer release.
                cover=[]
                for candidate in by_domain.get(cd,[]):
                    edges=[x for x in entries[candidate]["dependencies"] if x["domain"]==d]
                    if edges and all(e["manifest_version"] in dependency_versions(x) for x in edges):cover.append(candidate)
                rows.append({"kind":"consumer","domain":cd,"ok":ok,
                             "text":cd+" "+base["manifest_version"]+" expects "+d+" "+"/".join(sorted(accepted)),
                             "cover":cover})
        # Current unverified reverse consumers cannot be assumed compatible.
        for cd,row in installed.items():
            if cd==d or not row.get("installed_version") or baseline_id(row):continue
            candidates=[x for x in entries.values() if x["domain"]==cd and x["manifest_version"]==row.get("installed_version")]
            if any(dep["domain"]==d for x in candidates for dep in x["dependencies"]):
                cover=[candidate for candidate in by_domain.get(cd,[]) if (edges:=[x for x in entries[candidate]["dependencies"] if x["domain"]==d]) and all(e["manifest_version"] in dependency_versions(x) for x in edges)]
                rows.append({"kind":"consumer","domain":cd,"ok":False,"text":cd+" installed dependency identity is unverified","cover":cover})
        out[ident]={"domain":d,"id":ident,"rows":rows}
    return out

def project_readiness(model,selected):
    """Selection affects only declared version requirements; never runtime health."""
    projected=[];covered=0;issues=0;major=0;impact=0
    for row in model["rows"]:
        picked=selected.get(row["domain"]) if row["kind"]!="static" else None
        ok=picked in row["cover"] if picked else row["ok"]
        state="covered" if picked and ok and not row["ok"] else "match" if ok else "issue"
        if state=="covered" and row["kind"]!="consumer":covered+=1
        severity="green" if ok else row.get("severity","orange")
        if not ok:
            if row["kind"]=="consumer":impact+=1
            else:
                issues+=1
                if severity=="red":major+=1
        projected.append({"state":state,"picked":picked,"severity":severity})
    return {"ready":issues==0,"covered":covered,"issues":issues,"impact":impact,"severity":"red" if major else "orange" if issues else "green","rows":projected}
