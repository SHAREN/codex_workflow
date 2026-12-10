"""Role-aware native model selection and synchronous profile preparation."""
from __future__ import annotations
import argparse
import json
import os
import re
import sys
import contextlib
import copy
import subprocess
import tempfile
try:
    import tomllib
except ModuleNotFoundError:  # Symphony currently uses Python 3.10 + tomli.
    import tomli as tomllib
from pathlib import Path

GPT = re.compile(r"gpt-(\d+)(?:\.(\d+))?-(sol|terra|luna|astra|chat-thinking)\Z")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
NATIVE = ("default_executor", "explorer", "investigator", "tester", "archivist",
          "terra_executor", "senior_executor")
HOME = Path(__file__).resolve().parents[2]
MAX_LINE = 16 * 1024 * 1024
MAX_JOURNAL = 128 * 1024 * 1024
TAIL = 16 * 1024 * 1024
VARIANTS = {
    "senior_executor_gpt60": ("senior_executor", "gpt-6-sol"),
    "senior_executor_gpt61": ("senior_executor", "gpt-6.1-sol"),
}


def generation(model):
    m = GPT.fullmatch(model) if isinstance(model, str) else None
    if not m:
        raise ValueError("unsupported or unknown GPT model identity")
    return int(m[1]), int(m[2] or 0)


def canonical_role(agent_type):
    return VARIANTS.get(agent_type, (agent_type, None))[0]


def journal_model(thread, turn=None, sessions=None):
    """Read the exact director's journal; automatic mode requires an active turn."""
    if not UUID.fullmatch(thread or "") or (turn and not UUID.fullmatch(turn)):
        raise ValueError("exact director thread/turn UUID required")
    sessions = Path(sessions or HOME / "sessions")
    matches = list(sessions.glob(f"????/??/??/*{thread}.jsonl"))
    if len(matches) != 1:
        raise ValueError("missing or ambiguous director journal")
    p = matches[0]
    size = p.stat().st_size
    if p.is_symlink() or not p.resolve().is_relative_to(sessions.resolve()):
        raise ValueError("unsafe director journal")
    models = {}
    active = None
    with p.open("rb") as f:
        first = f.readline(MAX_LINE + 1)
        if len(first) > MAX_LINE:
            raise ValueError("oversized director metadata")
        m = json.loads(first)
        q = m.get("payload", {})
        src = q.get("source")
        if (m.get("type") != "session_meta" or q.get("id") != thread
                or q.get("parent_thread_id") or q.get("agent_role")
                or (isinstance(src, dict) and src.get("subagent"))):
            raise ValueError("journal is not the selected director")
        if turn:
            if size > MAX_JOURNAL:
                raise ValueError("director journal exceeds exact evidence limit")
        elif size > TAIL:
            f.seek(size - TAIL)
            f.readline(MAX_LINE + 1)
        while f.tell() < size:
            raw = f.readline(min(MAX_LINE + 1, size - f.tell()))
            if len(raw) > MAX_LINE:
                raise ValueError("oversized journal record")
            if not raw.endswith(b"\n"):
                break
            rec = json.loads(raw)
            q = rec.get("payload", {})
            t = q.get("turn_id")
            if rec.get("type") == "turn_context" and t:
                models.setdefault(t, set()).add(q.get("model"))
            if rec.get("type") == "event_msg":
                if q.get("type") == "task_started":
                    active = t
                elif q.get("type") in ("task_complete", "turn_aborted") and active == t:
                    active = None
    found = models.get(turn or active, set())
    if len(found) != 1:
        raise ValueError("missing or conflicting director turn model evidence")
    model = found.pop()
    generation(model)
    return model


def director_model(explicit=None, thread=None, turn=None, *, env=None, sessions=None):
    """Prefer exact journal evidence; explicit actual model is a fallback, not config default."""
    env = os.environ if env is None else env
    if thread or turn:
        observed = journal_model(thread, turn, sessions)
        if explicit and explicit != observed:
            raise ValueError("director model contradicts exact turn journal")
        return observed
    thread = env.get("CODEX_THREAD_ID")
    if thread:
        try:
            observed = journal_model(thread, env.get("CODEX_TURN_ID"), sessions)
        except (ValueError, OSError, TypeError, KeyError):
            if not explicit:
                raise
        else:
            if explicit and explicit != observed:
                raise ValueError("director model contradicts current thread journal")
            return observed
    if explicit:
        generation(explicit)
        return explicit
    raise ValueError("actual director model required; do not infer from global config")



POLICIES = ("pinned", "latest_family")
ALL_ROLES = (*NATIVE, *VARIANTS)


def model_family(model):
    match = GPT.fullmatch(model) if isinstance(model, str) else None
    return match[3] if match else None


def is_luna_model(model):
    return model_family(model) == "luna"


def role_family(role):
    role = canonical_role(role)
    return "terra" if role == "terra_executor" else "sol" if role == "senior_executor" else "luna"


def settings(home):
    path = Path(home) / "codex_workflow" / "settings.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        value = {}
    if not isinstance(value, dict) or value.get("model_update_policy", "pinned") not in POLICIES:
        raise ValueError("invalid model_update_policy; use pinned or latest_family")
    return value


def set_policy(home, policy):
    path = Path(home) / "codex_workflow" / "settings.json"
    before = path.read_bytes() if path.exists() else None
    value = settings(home)
    value["model_update_policy"] = policy
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_replace(path, before, (json.dumps(value, indent=2) + "\n").encode())
    return value


def profile(home, name, *, template=False):
    if name not in ALL_ROLES:
        raise ValueError("unknown Workflow profile")
    path = Path(home) / ("codex_workflow/templates/agents" if template else "agents") / (name + ".toml")
    if not path.is_file() or path.is_symlink():
        raise ValueError("selected named role profile is missing or unsafe: " + name)
    data = path.read_bytes()
    parsed = tomllib.loads(data.decode("utf-8-sig"))
    if (parsed.get("name") != name or not isinstance(parsed.get("model"), str)
            or not isinstance(parsed.get("model_reasoning_effort"), str)):
        raise ValueError("invalid named role model/effort: " + name)
    return path, data, parsed


def latest(catalog, family, effort):
    if (catalog.get("source") != "native_model_list" or catalog.get("provider") != "openai"
            or not catalog.get("runtime_version")):
        raise ValueError("a verified native runtime catalog is required")
    choices = []
    for row in catalog["models"]:
        model = row.get("model") or row.get("id")
        levels = {x.get("reasoningEffort") for x in row.get("supportedReasoningEfforts", [])}
        if model_family(model) == family and effort in levels:
            choices.append(model)
    if not choices:
        raise ValueError("no advertised " + family + " model supports effort " + effort)
    return max(choices, key=generation)


def load_catalog(home, value, executable=None, expected_runtime=None, codex_home=None):
    try:
        from .native_catalog import read_catalog
    except ImportError:
        from native_catalog import read_catalog
    return read_catalog(executable or value.get("catalog_executable", "auto"),
                        codex_home=Path(codex_home or os.environ.get("CODEX_HOME") or home),
                        expected_runtime=expected_runtime)


def director_runtime(thread, *, home):
    """Historical creation metadata only; never bind a resumed turn to this version."""
    if not thread:
        return None
    if not UUID.fullmatch(thread):
        raise ValueError("invalid director thread for runtime evidence")
    matches = list((Path(home) / "sessions").glob(f"????/??/??/*{thread}.jsonl"))
    if len(matches) != 1:
        raise ValueError("missing or ambiguous director runtime evidence")
    path = matches[0]
    if path.is_symlink():
        raise ValueError("unsafe director runtime evidence")
    with path.open("rb") as stream:
        row = json.loads(stream.readline(MAX_LINE + 1))
    data = row.get("payload", {})
    if row.get("type") != "session_meta" or data.get("id") != thread or data.get("parent_thread_id"):
        raise ValueError("invalid director runtime evidence")
    value = data.get("cli_version")
    if not isinstance(value, str) or not value:
        raise ValueError("director runtime version is missing")
    return value


def scalar_change(data, key, value, table=None):
    """Change one scalar and prove that every other parsed value is identical."""
    parsed = tomllib.loads(data.decode("utf-8-sig"))
    expected = copy.deepcopy(parsed)
    target = expected if table is None else expected[table]
    if key not in target:
        raise ValueError("missing configured scalar: " + key)
    target[key] = value
    bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    lines = data.decode("utf-8-sig").splitlines(keepends=True)
    section, changed = None, 0
    pattern = re.compile(r'^(\s*' + re.escape(key) + r'\s*=\s*)(["\'])(.*?)\2(\s*(?:#.*)?)(\r?\n)?$')
    for index, line in enumerate(lines):
        if line.lstrip().startswith("["):
            section = line.strip().strip("[]")
        match = pattern.fullmatch(line)
        if section == table and match:
            lines[index] = match[1] + json.dumps(value) + match[4] + (match[5] or "")
            changed += 1
    result = bom + "".join(lines).encode("utf-8")
    if changed != 1 or tomllib.loads(result.decode("utf-8-sig")) != expected:
        raise ValueError("cannot safely update only " + key)
    return result


def atomic_replace(path, before, after):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("refusing a symlink profile target")
    current = path.read_bytes() if path.exists() else None
    if current != before:
        raise ValueError("profile/settings changed concurrently")
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    handle, name = tempfile.mkstemp(prefix=".model-sync-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        if (path.read_bytes() if path.exists() else None) != before:
            raise ValueError("profile/settings changed concurrently")
        os.replace(temporary, path)
        if path.read_bytes() != after:
            raise OSError("profile readback failed")
    finally:
        if temporary.exists():
            temporary.unlink()


@contextlib.contextmanager
def profile_lock(home):
    """An OS lock, never an age-based lockfile deletion or background service."""
    path = Path(home) / ".workflow-model-sync.lock"
    with path.open("a+b") as stream:
        if path.stat().st_size == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("another native model profile sync is active") from None
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def no_downgrade(current, selected, family):
    if model_family(current) != family:
        raise ValueError("existing profile belongs to another model family")
    if generation(current) > generation(selected):
        raise ValueError("catalog would downgrade an installed profile; review the runtime first")


def sync_profiles(home, catalog, role):
    """Prepare the requested stable name and its template, never unrelated roles."""
    plans, skipped = [], []
    family = role_family(role)
    with profile_lock(home):
        for template in (False, True):
            root = Path(home) / ("codex_workflow/templates/agents" if template else "agents")
            if template and not (root / (role + ".toml")).exists():
                continue
            path, before, parsed = profile(home, role, template=template)
            selected = latest(catalog, family, parsed["model_reasoning_effort"])
            no_downgrade(parsed["model"], selected, family)
            if parsed["model"] != selected:
                plans.append((path, before, scalar_change(before, "model", selected)))
        path = Path(home) / "config.toml"
        if family == "luna" and path.exists():
            before = path.read_bytes()
            agents = tomllib.loads(before.decode("utf-8-sig")).get("agents", {})
            if "default_subagent_model" in agents:
                try:
                    selected = latest(catalog, "luna", agents.get("default_subagent_reasoning_effort", "medium"))
                    no_downgrade(agents["default_subagent_model"], selected, "luna")
                except ValueError as error:
                    skipped.append({"path": str(path), "field": "agents.default_subagent_model", "reason": str(error)})
                else:
                    if agents["default_subagent_model"] != selected:
                        plans.append((path, before, scalar_change(before, "default_subagent_model", selected, "agents")))
        applied = []
        try:
            for path, before, after in plans:
                atomic_replace(path, before, after)
                applied.append((path, before, after))
        except Exception:
            for path, before, after in reversed(applied):
                if path.read_bytes() == after:
                    atomic_replace(path, after, before)
            raise
    return [str(path) for path, _, _ in plans], skipped


def resolve(role, main_model=None, *, home=None, catalog=None, expected_runtime=None,
            executable=None, codex_home=None, policy=None):
    if role not in ALL_ROLES:
        raise ValueError("unknown native Workflow role")
    home = Path(home or HOME)
    value = settings(home)
    policy = policy or value.get("model_update_policy", "pinned")
    if policy not in POLICIES:
        raise ValueError("invalid model update policy")
    _, _, parsed = profile(home, role)
    changes, skipped = [], []
    if policy == "latest_family":
        catalog = catalog or load_catalog(home, value, executable, expected_runtime, codex_home)
        if expected_runtime:
            try:
                from .native_catalog import matches_runtime
            except ImportError:
                from native_catalog import matches_runtime
            if not matches_runtime(catalog.get("runtime_version", ""), expected_runtime):
                raise ValueError("catalog does not match the director runtime")
        if main_model and main_model not in {x.get("model") or x.get("id") for x in catalog["models"]}:
            raise ValueError("director model is not advertised by its runtime")
        changes, skipped = sync_profiles(home, catalog, role)
        _, _, parsed = profile(home, role)
    model, effort = parsed["model"], parsed["model_reasoning_effort"]
    return {"main_model": main_model, "canonical_role": canonical_role(role),
            "agent_type": role, "model_id": model, "model_effort": effort,
            "model_family_fallback": None, "model_update_policy": policy,
            "profile_changes": changes, "profile_sync_skipped": skipped, "spawn_args": {"agent_type": role},
            **({"catalog_runtime_version": catalog["runtime_version"],
                "catalog_executable": catalog["executable"],
                "catalog_runtime_scope": catalog.get("runtime_scope", "injected_catalog")} if policy == "latest_family" else {})}


def apply_cap(decision, main_model=None, *, thread=None, turn=None, home=None, env=None,
              catalog=None, executable=None, runtime_version=None, codex_home=None):
    if decision.get("provider") == "antigravity_vps":
        return decision
    role = decision.get("role") or decision.get("canonical_role")
    if not role or (decision.get("action") != "dispatch" and not decision.get("allowed")):
        return decision
    home = Path(home or HOME)
    env = os.environ if env is None else env
    try:
        value = settings(home)
        if value.get("model_update_policy", "pinned") == "latest_family":
            main_model = director_model(main_model, thread, turn, env=env,
                                        sessions=Path(codex_home or env.get("CODEX_HOME") or home) / "sessions")
            # session_meta.cli_version is the creation version, not a resumed turn's runtime.
            # Bind current runtime only through ancestry or explicit executable/version evidence.
        return {**decision, **resolve(role, main_model, home=home, catalog=catalog,
                                     expected_runtime=runtime_version, executable=executable, codex_home=codex_home)}
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        return {**decision, "action": "review", "allowed": False,
                "reason": "model_family_evidence_required", "detail": str(error)[:200]}


def select_family(family, effort, *, home=None, executable=None, codex_home=None,
                  catalog=None, pinned_model=None, runtime_version=None):
    home = Path(home or HOME)
    value = settings(home)
    policy = value.get("model_update_policy", "pinned")
    binary = executable or value.get("catalog_executable", "auto")
    if policy == "latest_family":
        catalog = catalog or load_catalog(home, value, binary, runtime_version, codex_home)
        selected = latest(catalog, family, effort)
        binary = catalog["executable"]
    else:
        selected = pinned_model or value.get("pinned_models", {}).get(family)
        if not selected:
            name = {"luna": "default_executor", "terra": "terra_executor", "sol": "senior_executor"}[family]
            selected = profile(home, name)[2]["model"]
        if model_family(selected) != family:
            raise ValueError("manual pin belongs to another model family")
    return {"model_id": selected, "model_effort": effort, "model_update_policy": policy,
            "catalog_executable": binary}


def exec_arguments(binary, model, effort, args):
    args = list(args)
    if args[:1] == ["--"]:
        args.pop(0)
    if not args or args[0] != "app-server":
        raise ValueError("--exec-codex only accepts an app-server command")
    for index, arg in enumerate(args[1:], 1):
        if arg in ("-m", "--model", "--model-provider") or arg.startswith(("--model=", "--model-provider=")):
            raise ValueError("conflicting model/provider override")
        override = None
        if arg in ("-c", "--config") and index + 1 < len(args):
            override = args[index + 1]
        elif arg.startswith("--config="):
            override = arg[len("--config="):]
        elif arg.startswith("-c") and arg != "-c":
            override = arg[2:]
        if override and override.split("=", 1)[0].strip() in ("model", "model_provider", "model_reasoning_effort"):
            raise ValueError("conflicting model/provider/effort override")
    return [str(binary), args[0], "-c", "model=" + json.dumps(model),
            "-c", "model_reasoning_effort=" + json.dumps(effort), *args[1:]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=ALL_ROLES)
    parser.add_argument("--family", choices=("luna", "terra", "sol"))
    parser.add_argument("--effort")
    parser.add_argument("--main-model")
    parser.add_argument("--main-thread")
    parser.add_argument("--main-turn")
    parser.add_argument("--runtime-version")
    parser.add_argument("--home", type=Path, default=HOME)
    parser.add_argument("--codex-home", type=Path)
    parser.add_argument("--codex-executable")
    parser.add_argument("--pinned-model")
    parser.add_argument("--model-only", action="store_true")
    parser.add_argument("--exec-codex", action="store_true")
    parser.add_argument("--model-update-policy", choices=("status", *POLICIES))
    parser.add_argument("codex_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.model_update_policy:
            if args.role or args.family or args.exec_codex:
                parser.error("policy management cannot be combined with selection")
            value = settings(args.home) if args.model_update_policy == "status" else set_policy(args.home, args.model_update_policy)
            print(json.dumps({"model_update_policy": value.get("model_update_policy", "pinned")}))
            return 0
        if bool(args.role) == bool(args.family):
            parser.error("choose exactly one of --role or --family")
        if args.family:
            if not args.effort:
                parser.error("--family requires --effort")
            result = select_family(args.family, args.effort, home=args.home, executable=args.codex_executable,
                                   codex_home=args.codex_home, pinned_model=args.pinned_model,
                                   runtime_version=args.runtime_version)
        else:
            result = apply_cap({"action": "dispatch", "role": args.role}, args.main_model,
                               thread=args.main_thread, turn=args.main_turn, home=args.home,
                               executable=args.codex_executable, runtime_version=args.runtime_version,
                               codex_home=args.codex_home)
            if result.get("allowed") is False:
                raise ValueError(result["detail"])
        if args.exec_codex:
            if not args.family:
                parser.error("--exec-codex requires --family")
            binary = result["catalog_executable"]
            if binary == "auto":
                try:
                    from .native_catalog import executable_path
                except ImportError:
                    from native_catalog import executable_path
                binary = executable_path(codex_home=args.codex_home or os.environ.get("CODEX_HOME") or args.home)[0]
            command = exec_arguments(binary, result["model_id"], result["model_effort"], args.codex_args)
            env = os.environ.copy()
            if args.codex_home:
                env["CODEX_HOME"] = str(args.codex_home)
            os.execvpe(binary, command, env)
        if args.codex_args:
            parser.error("extra arguments require --exec-codex")
        print(result["model_id"] if args.model_only else json.dumps(result))
        return 0
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        stream = sys.stderr if args.exec_codex or args.model_only else sys.stdout
        print(json.dumps({"action": "review", "allowed": False,
                          "reason": "model_family_evidence_required", "detail": str(error)[:200]}), file=stream)
        return 2


if __name__ == "__main__":
    sys.exit(main())
