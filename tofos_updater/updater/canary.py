"""Exact, reviewed observer-only pilot. No catalogue status promotion."""
from catalog import *
CANARY_DOMAIN="tofos_updater_canary"
CANARY_BASE=CANARY_DOMAIN+"@1.0.1"
CANARY_TARGET=CANARY_DOMAIN+"@1.0.2"
CANARY_CORE="2026.12.2"
CANARY_PINS={'tofos_updater_canary@1.0.1': '1248aad0142f0ceaf3b61ada2ccae00376e49a40b5f99667fe1d75655ce59204', 'tofos_updater_canary@1.0.2': '94275d5bec07dca6077fcd48a6883ca4b5d71b300aee93bfa6e44eb2c2bd44c0'}
CANARY_IDENTITIES={'tofos_updater_canary@1.0.1': {'manifest.json': {'size': 258, 'sha256': '6f6af22c649a1a017330ee03946782f439fc7f8d03754925927da06ed3102ac3', 'git_blob_sha': '81e2423095a69962eaf4324e823ad0d66bff81f4'}, '__init__.py': {'size': 366, 'sha256': 'a3d78660a0be1db7f5b090fb66e8866258ccd759aa2d55b2b68b661797d0f915', 'git_blob_sha': 'c364c4f9de60243af99d4fc3d024f3beb0ad671d'}}, 'tofos_updater_canary@1.0.2': {'manifest.json': {'size': 258, 'sha256': '2c093f1ea7e33f11cb3e98966cd66e4d8b4d6f3732c1d947b9058b878594fb9c', 'git_blob_sha': 'a0a8605e5d66b34b4fa1e7b77ffefed0a3103390'}, '__init__.py': {'size': 366, 'sha256': 'da741a08739de046cd510da1f0406e40f15928da89cb2328c8b4617085781470', 'git_blob_sha': '658bd2b4ac92a1a092b2d444c9fce7cbe049b4ac'}}}
def check_canary_entry(entry,ident):
    require(isinstance(entry,dict) and entry.get("id")==ident and not entry.get("not_allowed"),"CANARY_NOT_SELECTED")
    require(entry.get("source_repo",REPO).casefold()==REPO.casefold(),"CANARY_SOURCE_MISMATCH")
    raw={k:v for k,v in entry.items() if k not in ("not_allowed","source_repo","source_install_trusted")}
    require(hash_bytes(canonical(raw))==CANARY_PINS[ident],"CANARY_PIN_MISMATCH")
    return entry

def canary_journal(j):
    if not isinstance(j,dict) or j.get("trial")!="CANARY" or len(j.get("owners",[]))!=1:return False
    o=j["owners"][0]
    return o.get("domain")==CANARY_DOMAIN and o.get("release_id")==CANARY_TARGET and code_identity(o.get("original"))==CANARY_IDENTITIES[CANARY_BASE] and o.get("target_identity")==CANARY_IDENTITIES[CANARY_TARGET]
