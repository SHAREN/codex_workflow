"""Compact read-only startup evidence for Codex Workflow.

Native Windows: py -3 -X utf8 -B codex_workflow/runtime/startup.py --repo . --repo "../other-project"
Pass only known, relevant working-copy paths (from project_structure.md or handoff).
Never fetch, switch, stage, write the index, run builds, or scan unrelated directories.
"""
import argparse
import collections
import datetime
import getpass
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

DOCS = ("project_overview.md","project_core_tech.md","project_structure.md",
        "project_progress.md","project_diary.md","latest_session_work.md")
GIT = shutil.which("git.exe") or shutil.which("git")
ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
for key in ("GIT_DIR","GIT_WORK_TREE","GIT_INDEX_FILE","GIT_COMMON_DIR","GIT_PREFIX"):
    ENV.pop(key,None)

class GitFailure(RuntimeError):
    pass

def git(path,*args,allow=(),timeout=20):
    if not GIT:
        raise GitFailure("Native Git executable unavailable")
    try:
        r=subprocess.run([GIT,"-c","core.fsmonitor=false","-c","core.untrackedCache=false",
                          "-C",str(path),*args],env=ENV,stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,timeout=timeout,check=False)
    except subprocess.TimeoutExpired as e:
        raise GitFailure(f"{args[0]} timed out") from e
    except OSError as e:
        raise GitFailure(f"{args[0]} failed to start") from e
    if r.returncode not in (0,*allow):
        # stderr may contain credentials embedded in remote URLs; do not emit it.
        raise GitFailure(f"{args[0]} exited {r.returncode}")
    return r.stdout.decode("utf-8","replace")

def summarize_status(raw,limit=12):
    result={"branch":None,"head":None,"upstream":None,"ahead_behind_local":None,
            "changes":{"tracked":0,"untracked":0,"unmerged":0},"sample":[]}
    it=iter(raw.split("\0"))
    for entry in it:
        if not entry:continue
        if entry.startswith("# branch."):
            key,_,value=entry[2:].partition(" ")
            if key=="branch.head":result["branch"]=value
            elif key=="branch.oid":result["head"]=value
            elif key=="branch.upstream":result["upstream"]=value
            elif key=="branch.ab":result["ahead_behind_local"]=value
            continue
        kind=entry[0]
        if kind in ("1","2","u"):
            fields=entry.split(" ",{"1":8,"2":9,"u":10}[kind])
            if len(fields)!={"1":9,"2":10,"u":11}[kind]:
                raise GitFailure("Unexpected porcelain status record")
            status=fields[1]
            path=fields[-1]
            if kind=="2":next(it,None)
            category="unmerged" if kind=="u" else "tracked"
        elif kind=="?":
            category="untracked";status="?";path=entry[2:]
        elif kind=="!":continue
        else:raise GitFailure("Unknown porcelain status record")
        result["changes"][category]+=1
        if len(result["sample"])<limit:
            result["sample"].append({"status":status,"path":path})
    result["clean"]=not any(result["changes"].values())
    result["sample_truncated"]=sum(result["changes"].values())>len(result["sample"])
    return result

def safe_remote_url(raw):
    # Exclude embedded usernames, passwords, query strings, and arbitrary paths.
    try:
        if "://" in raw:
            u=urlsplit(raw)
            host=u.hostname
            path=u.path
            scheme=u.scheme
        else:
            m=re.fullmatch(r"(?:[^@/:]+@)?([A-Za-z0-9.-]+):([^\r\n]+)",raw)
            if not m or len(m.group(1))==1:return {"kind":"local-or-unknown"}
            host,path=m.groups();scheme="ssh"
        if not host or scheme not in ("http","https","ssh","git"):
            return {"kind":"local-or-unknown"}
        out={"scheme":scheme,"host":host}
        if host.lower() in ("github.com","gitlab.com","bitbucket.org"):
            name=path.strip("/")
            if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",name):
                out["repository"]=name.removesuffix(".git")
        return out
    except ValueError:
        return {"kind":"local-or-unknown"}

def worktrees(raw):
    rows=[]; row={}
    for entry in raw.split("\0"):
        if not entry:
            if row:rows.append(row);row={}
            continue
        key,_,value=entry.partition(" ")
        if key in ("worktree","HEAD","branch"):row[key]=value
        elif key in ("detached","bare","locked","prunable"):row[key]=True
    if row:rows.append(row)
    return rows

def documentation(root):
    folder=root/"agent_docs"
    present=[n for n in DOCS if (folder/n).is_file()]
    # Presence alone cannot establish successful Archivist initialization.
    modules=sorted(p.name for p in folder.glob("*.md") if p.is_file() and p.name not in DOCS) if folder.is_dir() else []
    return {"directory_exists":folder.is_dir(),"present":present,
            "missing":[n for n in DOCS if n not in present],
            "additional_markdown":modules[:20],"additional_count":len(modules),
            "initialization":"not evaluated; inspect required documents and Archivist evidence"}

def inspect(requested,known,limit,state_only=False):
    p=Path(requested).expanduser().resolve()
    entry={"requested":str(p)}
    if not p.is_dir():
        return {**entry,"status":"missing_directory"}
    try:
        root=Path(git(p,"rev-parse","--show-toplevel").strip()).resolve()
    except GitFailure as e:
        return {**entry,"status":"not_verified_as_git_worktree","error":str(e)}
    entry["root"]=str(root)
    if root in known:
        return {**entry,"status":"duplicate_root","see":str(root)}
    known.add(root)
    try:
        st=summarize_status(git(root,"status","--porcelain=v2","--branch","-z","--untracked-files=normal"),limit)
        gd=Path(git(root,"rev-parse","--absolute-git-dir").strip())
        pending=[name for name in ("MERGE_HEAD","CHERRY_PICK_HEAD","REVERT_HEAD","rebase-merge","rebase-apply","sequencer","BISECT_LOG")
                 if (gd/name).exists()]
        if state_only:
            return {**entry,"status":"ok","git":st,"operations_in_progress":pending,
                    "ownership":"not inferred; verify ownership and full worktree topology when needed"}
        w=worktrees(git(root,"worktree","list","--porcelain","-z"))
        remote_entries=[]
        # Config keys and URLs are parsed locally; raw URLs never leave the process.
        for line in git(root,"config","--get-regexp",r"^remote\..*\.url$",allow=(1,)).splitlines():
            key,_,value=line.partition(" ")
            if value:remote_entries.append({"name":key[7:-4],**safe_remote_url(value)})
        return {**entry,"status":"ok","git":st,"operations_in_progress":pending,
                "worktree_count":len(w),"worktrees":w[:20],
                "worktrees_truncated":len(w)>20,"remotes":remote_entries[:20],
                "remotes_truncated":len(remote_entries)>20,"agent_docs":documentation(root),
                "ownership":"not inferred; confirm task ownership before mutation"}
    except (GitFailure,OSError) as e:
        return {**entry,"status":"incomplete","error":str(e) if isinstance(e,GitFailure) else type(e).__name__}

def snapshot(repos,limit,state_only=False):
    known=set()
    rows=[inspect(p,known,limit,state_only) for p in repos]
    return {"captured_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "scope":"state" if state_only else "startup",
            **({} if state_only else {"environment":{"host":platform.node(),"user":getpass.getuser(),
                           "os":platform.system(),"python":platform.python_version(),"git_available":bool(GIT)}}),
            "repositories":rows,"limitations":[
                "Read-only point-in-time evidence. No network fetch; upstream counts are local tracking refs.",
                "Do not infer ownership or readiness from a clean tree or presence of documents.",
                "Refresh affected state before mutation, integration or final acceptance; mandatory gates still apply.",
                "Use explicit known roots; this tool does not discover unrelated repositories.",
                "State-only omits remotes, worktree topology, environment and document presence; use full or targeted checks if these are relevant."]}

class Tests(unittest.TestCase):
    def test_porcelain(self):
        raw="# branch.oid abc\0# branch.head main\0# branch.upstream origin/main\0# branch.ab +1 -2\0"+"1 M. N... 100644 100644 100644 a b x y\0"+"2 R. N... 100644 100644 100644 a b R100 new\0old\0"+"u UU N... 100644 100644 100644 100644 a b c clash\0? extra\0"
        s=summarize_status(raw,2)
        self.assertEqual(s["changes"],{"tracked":2,"untracked":1,"unmerged":1})
        self.assertEqual(s["sample"][0]["path"],"x y")
        self.assertTrue(s["sample_truncated"]);self.assertFalse(s["clean"])
    def test_remote_redaction(self):
        self.assertEqual(safe_remote_url("https://user:secret@github.com/org/repo.git?token=hidden"),
                         {"scheme":"https","host":"github.com","repository":"org/repo"})
        self.assertEqual(safe_remote_url("git@github.com:org/repo.git")["repository"],"org/repo")
        self.assertNotIn("secret",json.dumps(safe_remote_url("https://host/secret")))
    def test_worktree(self):
        w=worktrees("worktree E:/one\0HEAD abc\0branch refs/heads/main\0\0worktree E:/two\0HEAD def\0detached\0locked reason\0\0")
        self.assertEqual(len(w),2);self.assertTrue(w[1]["locked"])
    def test_actual_git_fixture(self):
        if not GIT:self.skipTest("Git unavailable")
        # Only mutate the temporary test repository created here.
        with tempfile.TemporaryDirectory(prefix="workflow-startup-test-") as tmp:
            p=Path(tmp)
            subprocess.run([GIT,"init","-q",str(p)],check=True,capture_output=True,timeout=20)
            (p/"sample.txt").write_text("sample",encoding="utf-8")
            (p/"agent_docs").mkdir()
            (p/"agent_docs"/DOCS[0]).write_text("test",encoding="utf-8")
            r=snapshot([p,p,p/"missing"],5)["repositories"]
            self.assertEqual(r[0]["status"],"ok")
            self.assertEqual(r[0]["git"]["changes"]["untracked"],2)
            self.assertEqual(r[0]["agent_docs"]["present"],[DOCS[0]])
            self.assertEqual(r[1]["status"],"duplicate_root")
            self.assertEqual(r[2]["status"],"missing_directory")
            self.assertFalse((p/".git/index").exists())
    def test_state_only_refresh(self):
        if not GIT:self.skipTest("Git unavailable")
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix="workflow-state-refresh-") as tmp:
            p=Path(tmp)
            subprocess.run([GIT,"init","-q",str(p)],check=True,capture_output=True,timeout=20)
            initial=snapshot([p],5)
            self.assertEqual(initial["scope"],"startup")
            self.assertTrue(initial["repositories"][0]["git"]["clean"])
            (p/"new.txt").write_text("new",encoding="utf-8")
            with patch(__name__+".git",wraps=git) as calls:
                result=snapshot([p],5,True)
                commands=[call.args[1] for call in calls.call_args_list]
                self.assertEqual(commands,["rev-parse","status","rev-parse"])
            self.assertEqual(result["scope"],"state")
            self.assertNotIn("environment",result)
            row=result["repositories"][0]
            self.assertEqual(row["status"],"ok")
            self.assertEqual(row["git"]["changes"]["untracked"],1)
            for key in ("remotes","worktrees","agent_docs"):
                self.assertNotIn(key,row)
            self.assertFalse((p/".git/index").exists())
    def test_nonrepo(self):
        with tempfile.TemporaryDirectory(prefix="workflow-startup-nonrepo-") as tmp:
            self.assertEqual(snapshot([tmp],5)["repositories"][0]["status"],"not_verified_as_git_worktree")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",action="append",help="Exact known working-copy path; repeat for each relevant repo; default current directory")
    p.add_argument("--sample",type=int,default=12,choices=range(0,51),metavar="0..50")
    p.add_argument("--state-only",action="store_true",help="Refresh only current Git identity/status and pending operation markers; no environment/remotes/topology/docs scan")
    p.add_argument("--self-test",action="store_true")
    args=p.parse_args()
    if args.self_test:
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
        sys.exit(0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1)
    if len(args.repo or [])>12:p.error("At most 12 explicit paths per call")
    result=snapshot(args.repo or [Path.cwd()],args.sample,args.state_only)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    sys.exit(0 if all(r["status"] in ("ok","duplicate_root") for r in result["repositories"]) else 1)
