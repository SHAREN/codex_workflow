# Native model updates

The user-owned setting in `~/.codex/codex_workflow/settings.json` selects
`model_update_policy`: `latest_family` enables automatic native selection;
`pinned` disables it and is the default when the setting is absent.
The Hydrogen switch and other settings are independent and survive policy changes.

## Selection and trigger

Before each admitted native dispatch, `runtime/orchestration.py` calls
`model_family.apply_cap`. In automatic mode it chooses the highest numeric
version actually advertised for the requested family and configured effort:
6.10 sorts after 6.3. It never invents an alias or substitutes another family.

| Stable role | Family | Effort |
| --- | --- | --- |
| default_executor, explorer, investigator, tester, archivist | Luna | Existing role setting |
| terra_executor | Terra | Existing role setting |
| senior_executor, senior_executor_gpt60, senior_executor_gpt61 | Sol | Existing role setting |

The requested existing role file and its existing template are synchronized
before returning `spawn_args.agent_type`. Only their model scalar changes;
effort, instructions, sandbox and ownership stay intact. Historical versions in
alias names do not constrain automatic selection. Names remain stable so a
parent's existing role registration can continue to use them. Other roles update
on their own preflight, not as a side effect of an unrelated dispatch.

A Luna preflight also updates an existing `[agents].default_subagent_model`
if the catalog supports its own configured effort. Otherwise it leaves that
field intact and returns a skip reason. It never rewrites the root director
model. An unset root model follows the native Codex catalog's current default;
that default is independent of this role-family selector.

Writes use an OS lock, before-content checks, atomic replacement and readback.
All requested profile/template changes are validated first. A newer installed
model is never silently downgraded by an older or reduced catalog: the requested
role requires review, while an optional default-subagent update is skipped.
Missing requested effort, unsafe/missing role files and invalid settings require
review without inventing a fallback.

## Current runtime evidence

Auto mode reads metadata from one bounded, isolated official app-server:
initialize, config/read and model/list only. It requires the built-in OpenAI
provider, checks the exact binary and initialize versions, captures probe stdout
and terminates only its own probe process. It does not start or resume a thread,
send a turn, perform inference or update the Codex binary.

Windows `catalog_executable: "auto"` first uses the current Python process's
Codex ancestor. An old parent cannot borrow a newer Desktop catalog. In a
detached invocation it discovers official running/installed Desktop or managed
Codex binaries and reports `official_runtime_without_parent` scope. Ambiguous
versions require an explicit executable. No PATH guess or shared
`models_cache.json` fallback is used.

`--codex-executable` and `--runtime-version` are explicit current-runtime
evidence. The creation-time `session_meta.cli_version` is historical after
resume/migration and never binds the current runtime. Exact current turn journal
evidence still verifies the director model when available. `--codex-home`
selects the native account/config/journal home independently of the role/settings
`--home`.

## Commands

Run these from the installed `codex_workflow` directory:

```text
python runtime/model_family.py --model-update-policy status
python runtime/model_family.py --model-update-policy latest_family
python runtime/model_family.py --model-update-policy pinned
```

`pinned` reads the existing manual role or explicit family pin, performs no
catalog RPC and makes no profile writes. It does not impose the auto mode's
OpenAI-only provider requirement. Select pinned before an intentional manual
provider/LB rollback; provider URLs remain environment-specific. Changing this
policy does not itself change the provider or restore an older model.

For a portable native family selector, use an explicit official executable and
the actual runtime's CODEX_HOME. Python 3.10 needs tomli; newer Python uses tomllib.

```text
python3 runtime/model_family.py --family luna --effort low --codex-executable /home/renat/.local/bin/codex --model-only
python3 runtime/model_family.py --family luna --effort low --codex-executable /home/renat/.local/bin/codex --exec-codex -- app-server --disable apps --disable plugins
```

The exec form passes the selected model and effort to the official app-server
with clean protocol stdout; diagnostics go to stderr. A portable installation
needs model_family.py, native_catalog.py and its user-owned settings. For pinned
family operation without role files, set `pinned_models.luna` to an actual
manual model. The selector is synchronous; no watcher or scheduler is installed.

## Operational boundary

Run the routing preflight before every Workflow named spawn, use its stable
agent_type, and verify the resulting worker's actual model. Existing running
turns are unchanged. Named-role file rereads and generic subagent configuration
snapshots have different lifetimes: a parent may need a new turn/session to
observe a changed generic default. The helper does not intercept arbitrary
native spawn calls that bypass the Workflow entry point.

Luna response-count guards accept an exact single verified Luna-family model
at any numeric version; mixed model identities remain invalid. Checkpoint,
ownership, admission and premium-capacity rules are unchanged.
