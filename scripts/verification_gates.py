"""Verification-first gates for AI Engineering Workflow v5.1 (stdlib only)."""
import hashlib, json, re, subprocess, uuid
from datetime import datetime, timezone
from pathlib import Path

def cfg(config,*keys,default=None):
    node=config
    for key in keys:
        if not isinstance(node,dict) or key not in node: return default
        node=node[key]
    return node

def render(value,ticket): return str(value).replace("{{ticket_id}}",ticket)
def git(root,*args): return subprocess.run(["git",*args],cwd=str(root),capture_output=True,text=True)
def head(root="."):
    result=git(root,"rev-parse","HEAD")
    return result.stdout.strip() if result.returncode==0 else None
def diff_hash(root,base):
    if not base: return None
    result=git(root,"diff","--binary",f"{base}..HEAD")
    return hashlib.sha256(result.stdout.encode()).hexdigest() if result.returncode==0 else None
def sha256(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def safe_file(root,value):
    if not isinstance(value,str) or not value.strip(): return None
    base=Path(root).resolve(); path=(base/value).resolve()
    try: path.relative_to(base)
    except ValueError: return None
    return path if path.is_file() else None
def read_json(root,value):
    path=safe_file(root,value)
    if path is None: return None,f"Missing or unsafe artifact: {value}"
    try: return json.loads(path.read_text(encoding="utf-8")),None
    except (OSError,json.JSONDecodeError) as exc: return None,f"Cannot read {value}: {exc}"

def registered(state,role,sid):
    if not sid: return None
    if role=="builder":
        item=state.get("builder_session") or {}; return item if item.get("session_id")==sid else None
    if role=="learner":
        item=state.get("learner_session") or {}; return item if item.get("session_id")==sid else None
    return next((x for x in state.get("reviewer_sessions",[]) if isinstance(x,dict) and x.get("session_id")==sid),None)

def register_session(state,role,provider,model,session_id=None,capture_method="manual_attestation",source=None):
    if role not in {"builder","reviewer","learner"}: raise ValueError("Role must be builder, reviewer or learner")
    if not provider or not model: raise ValueError("Provider and model are required")
    if role in {"reviewer","learner"} and "haiku" in model.lower(): raise ValueError("Haiku cannot grade or author correction tests")
    item={"session_id":(session_id or uuid.uuid4().hex).strip(),"provider":provider.strip().lower(),
          "model":model.strip().lower(),"capture_method":capture_method,"source":source,
          "registered_at":datetime.now(timezone.utc).isoformat()}
    if not item["session_id"]: raise ValueError("Session ID cannot be empty")
    if role=="builder": state["builder_session"]=item
    elif role=="learner": state["learner_session"]=item
    else:
        rows=state.setdefault("reviewer_sessions",[])
        rows[:]=[x for x in rows if x.get("session_id")!=item["session_id"]]
        rows.append(item)
    return item

def record_correction(state,summary,base):
    summary=(summary or "").strip()
    if not summary: raise ValueError("Correction summary is required")
    if not base: raise ValueError("Commit the pre-fix state before recording a correction")
    rows=state.setdefault("human_corrections",[])
    item={"id":f"C-{len(rows)+1:03d}","summary":summary,"base_revision":base,
          "recorded_at":datetime.now(timezone.utc).isoformat()}
    rows.append(item); return item

def record_human_correction(state,summary,base_revision):
    return record_correction(state,summary,base_revision)

def validate_verification(ticket,state,config,root="."):
    errors=[]; root=Path(root)
    path=render(cfg(config,"verification","manifest",default="docs/features/{{ticket_id}}/verification.json"),ticket)
    manifest,error=read_json(root,path)
    if error: return [error]
    if manifest.get("schema_version")!=1 or manifest.get("ticket_id")!=ticket: errors.append("Manifest schema_version/ticket_id invalid")
    ssot=root/"docs"/"features"/ticket/"README.md"
    try: doc=ssot.read_text(encoding="utf-8")
    except OSError: doc=""; errors.append(f"Feature SSOT missing: {ssot}")
    tier="normal" if re.search(r"^\*\*Risk Tier:\*\*\s*normal\b",doc,re.I|re.M) else "high"
    mode=cfg(config,"verification","normal_review_mode" if tier=="normal" else "high_review_mode",default="fresh_session" if tier=="normal" else "cross_model")
    if manifest.get("review_mode")!=mode: errors.append(f"Review mode must be {mode} for {tier} tier")
    builder=state.get("builder_session") or {}; bid=builder.get("session_id")
    if not registered(state,"builder",bid): errors.append("Builder session not registered")
    if builder.get("capture_method")!="claude_session_start" or builder.get("source")!="startup": errors.append("Builder must be captured by a new Claude SessionStart")
    if tier=="normal" and "sonnet" not in builder.get("model",""): errors.append("Normal builder must use Sonnet")
    if tier=="high" and "opus" not in builder.get("model",""): errors.append("High-risk builder must use Opus")
    reviewer=manifest.get("reviewer") or {}; rid=reviewer.get("session_id"); rec=registered(state,"reviewer",rid)
    if not rec: errors.append("Reviewer must be independently registered")
    if rid==bid: errors.append("Builder cannot grade its own work")
    if manifest.get("verdict")!="approved" or reviewer.get("verdict")!="approved": errors.append("Reviewer verdict must be approved")
    if rec:
        if reviewer.get("provider","").lower()!=rec.get("provider","") or reviewer.get("model","").lower()!=rec.get("model",""): errors.append("Reviewer identity does not match registered session")
        if "haiku" in rec.get("model",""): errors.append("Haiku cannot be final grader")
        if tier=="normal":
            if rec.get("capture_method")!="claude_session_start" or rec.get("source")!="startup": errors.append("Normal reviewer must be a fresh Claude startup session")
            if "sonnet" not in rec.get("model",""): errors.append("Normal reviewer must use Sonnet")
        elif rec.get("provider")==builder.get("provider"): errors.append("High reviewer must use a different model provider")
    current=head(root)
    if not current or manifest.get("reviewed_revision")!=current: errors.append("Reviewer HEAD must equal current full Git HEAD")
    worktree=git(root,"status","--porcelain","--untracked-files=all")
    if worktree.returncode or worktree.stdout.strip():
        errors.append("Tracked working tree must be clean before grading; commit code and ticket SSOT changes first (verification artifacts/state are gitignored)")
    run=state.get("verification_run") or {}
    if not current or run.get("revision")!=current: errors.append("Run /verify against current HEAD before approving")
    recorded=set(run.get("log_paths") or []); logs=manifest.get("command_logs")
    if not isinstance(logs,list) or not logs: errors.append("command_logs must reference verification and E2E logs"); logs=[]
    seen=set(); stages=set()
    for row in logs:
        if not isinstance(row,dict): errors.append("command_logs entries must be objects"); continue
        value=row.get("path"); seen.add(value); stages.add(row.get("stage")); file=safe_file(root,value)
        if file is None or file.stat().st_size==0: errors.append(f"Command log missing/empty: {value}"); continue
        if row.get("sha256")!=sha256(file): errors.append(f"Command log hash mismatch: {value}")
        if not re.search(r"(?m)^EXIT_CODE:\s*0\s*$",file.read_text(encoding="utf-8",errors="replace")): errors.append(f"Command log not successful: {value}")
    if seen!=recorded: errors.append("Manifest command logs must exactly match latest /verify run")
    if "verify" not in stages: errors.append("Missing normal verification command log")
    if cfg(config,"verification","require_e2e",default=True) and "e2e" not in stages: errors.append("Missing E2E command log")
    actual=diff_hash(root,state.get("ticket_base_revision"))
    if not actual or manifest.get("diff_sha256")!=actual: errors.append("Ticket diff SHA-256 is missing or stale")
    fmap=safe_file(root,cfg(config,"verification","feature_map",default="docs/FEATURE_MAP.md"))
    if fmap is None: errors.append("Feature Map missing"); known=set()
    else:
        known=set(re.findall(r"^##\s+(FM-\d{3,})\b",fmap.read_text(encoding="utf-8"),re.M))
        if not known: errors.append("Feature Map needs FM-NNN headings")
    ids=manifest.get("feature_map_ids")
    if not isinstance(ids,list) or not ids: errors.append("feature_map_ids must identify affected user flows"); ids=[]
    for item in ids:
        if item not in known: errors.append(f"Unknown Feature Map ID: {item}")
    evidence=manifest.get("user_evidence")
    if not isinstance(evidence,list) or not evidence: errors.append("user_evidence must reference real artifacts"); evidence=[]
    valid=set(); allowed=set(cfg(config,"verification","allowed_evidence_kinds",default=["e2e","playwright","screenshot","runtime_log","api_trace"]))
    expected={"e2e":{"passed"},"playwright":{"passed"},"screenshot":{"captured"},"runtime_log":{"passed","observed"},"api_trace":{"passed","observed"}}
    for item in evidence:
        if not isinstance(item,dict): errors.append("Evidence item must be an object"); continue
        kind=item.get("kind"); file=safe_file(root,item.get("path"))
        if kind not in allowed: errors.append(f"Unsupported evidence kind: {kind}"); continue
        if file is None or file.stat().st_size==0: errors.append(f"Evidence missing/empty: {item.get('path')}"); continue
        if item.get("feature_map_id") not in ids: errors.append(f"Evidence not linked to selected flow: {item.get('path')}")
        if item.get("sha256")!=sha256(file): errors.append(f"Evidence SHA-256 mismatch: {item.get('path')}")
        if item.get("result") not in expected.get(kind,set()): errors.append(f"Evidence result is not passing: {item.get('path')}")
        else: valid.add(kind)
    if cfg(config,"verification","require_user_level_evidence",default=True) and not valid: errors.append("At least one valid user-level artifact is required")
    if cfg(config,"verification","require_e2e",default=True) and not valid.intersection({"e2e","playwright"}): errors.append("A passing E2E/Playwright artifact is required")
    review=safe_file(root,manifest.get("review_artifact"))
    if review is None or review.stat().st_size==0: errors.append("Independent review artifact missing/empty")
    else:
        body=review.read_text(encoding="utf-8",errors="replace")
        if not all(x and x in body for x in (current,actual,rid)): errors.append("Review artifact must include current HEAD, diff hash and reviewer session ID")
    return errors

def validate_learning(ticket,state,config,root="."):
    corrections=state.get("human_corrections") or []
    if not corrections: return []
    path=render(cfg(config,"learning","manifest",default="docs/features/{{ticket_id}}/learning.json"),ticket)
    manifest,error=read_json(root,path)
    if error: return [error]
    errors=[]
    if manifest.get("schema_version")!=1 or manifest.get("ticket_id")!=ticket: errors.append("Learning manifest schema_version/ticket_id invalid")
    author=manifest.get("author_session_id"); learner=registered(state,"learner",author)
    if not learner: errors.append("Learner must be separately registered")
    elif learner.get("capture_method")!="claude_session_start" or learner.get("source")!="startup": errors.append("Learner must be a fresh Claude startup session")
    if author==(state.get("builder_session") or {}).get("session_id"): errors.append("Builder cannot author its own correction regression")
    rows=manifest.get("correction_tests")
    if not isinstance(rows,list): return errors+["correction_tests must be a list"]
    wanted=sorted(x.get("id") for x in corrections); got=sorted(x.get("correction_id") for x in rows if isinstance(x,dict))
    if wanted!=got or len(got)!=len(set(got)): errors.append("Exactly one regression test is required for every correction")
    for row in rows:
        if not isinstance(row,dict): continue
        correction=next((x for x in corrections if x.get("id")==row.get("correction_id")),None)
        if not correction: continue
        test=row.get("test_path"); test_file=safe_file(root,test)
        if test_file is None or not test_file.stat().st_size: errors.append(f"{row.get('correction_id')}: regression test missing"); continue
        changed=git(root,"diff","--name-only",f"{correction.get('base_revision')}..HEAD")
        if changed.returncode or test not in changed.stdout.splitlines(): errors.append(f"{row.get('correction_id')}: test must be committed after pre-fix revision")
        if not str(row.get("mutation_note","")).strip(): errors.append(f"{row.get('correction_id')}: mutation note is required")
        for stage,expected_code in (("red","nonzero"),("green","zero")):
            result=row.get(stage) or {}; command=str(result.get("command","")); log=safe_file(root,result.get("log_path"))
            if not command or str(test) not in command: errors.append(f"{row.get('correction_id')}: {stage} command must run regression test")
            if log is None or not log.stat().st_size: errors.append(f"{row.get('correction_id')}: {stage} log missing")
            elif result.get("sha256")!=sha256(log): errors.append(f"{row.get('correction_id')}: {stage} log hash mismatch")
            code=result.get("exit_code")
            if not isinstance(code,int): errors.append(f"{row.get('correction_id')}: {stage} exit_code missing")
            elif expected_code=="nonzero" and code==0: errors.append(f"{row.get('correction_id')}: RED must fail")
            elif expected_code=="zero" and code!=0: errors.append(f"{row.get('correction_id')}: GREEN must pass")
    return errors

def run_configured_commands(key,config,ticket,root="."):
    root=Path(root).resolve()
    if cfg(config,"checks","enabled",default=False) is not True: return ["checks.enabled must be true; fail-closed VERIFY"],[]
    stages=[(key.replace("_commands",""),list(cfg(config,"checks",key,default=[]) or []))]
    if key=="verify_commands":
        e2e=list(cfg(config,"checks","e2e_commands",default=[]) or [])
        if cfg(config,"verification","require_e2e",default=True) and not e2e: return ["checks.e2e_commands is required"],[]
        stages.append(("e2e",e2e))
    empty=[name for name,commands in stages if not commands]
    if empty: return [f"No commands configured for required stage: {name}" for name in empty],[]
    out=root/cfg(config,"verification","artifacts_dir",default="artifacts/verification")/ticket/"checks"
    out.mkdir(parents=True,exist_ok=True); errors=[]; paths=[]
    for stage,commands in stages:
        for index,command in enumerate(commands,1):
            if not isinstance(command,str) or not command.strip(): errors.append(f"Invalid {stage} command"); continue
            result=subprocess.run(command,shell=True,cwd=str(root),capture_output=True,text=True)
            path=out/f"{stage}-{index:02d}.log"
            payload=f"COMMAND: {command}\nEXIT_CODE: {result.returncode}\n\n--- STDOUT ---\n{result.stdout}\n--- STDERR ---\n{result.stderr}\n"
            path.write_text(payload,encoding="utf-8"); relative=path.relative_to(root).as_posix(); paths.append(relative)
            print(f"Evidence log: {relative}")
            if result.returncode: errors.append(f"Command failed ({result.returncode}): {command}\n{payload[-2500:]}")
    return errors,paths

def validate_v51_config(config):
    errors=[]
    if config.get("version")!="5.1.0": errors.append("version must be 5.1.0")
    workflow=config.get("workflow") or {}
    if "learn" not in (workflow.get("phases") or []) or "learn" not in (workflow.get("phases_high") or []): errors.append("Both tiers must include LEARN")
    if set(workflow.get("human_gates_normal") or [])!={"plan"}: errors.append("Normal human gate must be PLAN only")
    if set(workflow.get("human_gates_high") or [])!={"analysis","design","plan","execute","verify"}: errors.append("High human gates must retain ANALYSIS, DESIGN, PLAN, EXECUTE, VERIFY")
    checks=config.get("checks") or {}
    if checks.get("enabled") is not True: errors.append("checks.enabled must be true")
    for key in ("subtask_commands","verify_commands"):
        if not checks.get(key): errors.append(f"checks.{key} must not be empty")
    verification=config.get("verification") or {}
    if verification.get("require_e2e",True) and not checks.get("e2e_commands"): errors.append("checks.e2e_commands is required")
    for key in ("feature_map","manifest","artifacts_dir"):
        if not verification.get(key): errors.append(f"verification.{key} is required")
    if not (config.get("learning") or {}).get("manifest"): errors.append("learning.manifest is required")
    return errors
