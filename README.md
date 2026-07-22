# SchemaGen

(Semi-)automatic **schema generation** for the SchemaFlex telecom agent. Produces a runnable
`task_spec.json` + `subtask_spec.json` for the 8B `schema_solo_agent` **from the domain docs + tool
source only** — never from the benchmark's golden traces — so the schema is reproducible and the
pipeline ports to other domains.

Scope: telecom only for now.

---

## Status

Fully auto-generated (no golden), evaluated on local qwen3-8b:

| set | result |
|-----|--------|
| `telecom_strat90` (90 tasks, 1–8 stacked faults) | **89/90 = 98.9%, 0 timeouts** |

The one miss is a depth-6 MMS task (per-step SLM error compounding over a long chain, not a schema
bug). Ceiling = 100% (the sealed hand spec hits 2285/2285 on `telecom_full`).

How the score is built up: **C+P+M** (structure, from docs alone) gives a timeout-free skeleton; a
thin **K** layer (a few domain-perception caveats, learned from real failures via the run-log loop —
no golden) closes the rest.

---

## Layout

```
SchemaGen/
  .env                gen_ir.py credentials (git-ignored): MICU_KEY / MICU_URL / GEN_MODEL
  telecom_data/       the ONLY per-domain inputs:
      prompt.md           generation contract (annotated [PROTOCOL]/[C]/[P]/[M]/[R])
      workflow_solo.md    support-workflow document
      main_policy_solo.md suspension/payment/refuel policy (REQUIRED — payment subtree lives here)
      user_tools.py / tools.py   device + backend tool source
      k_caveats.json      authored K caveats (for the static inject_k path)
  gen_ir.py           docs -> IR        (external GPT-5.5 via micu)
  compile.py          IR  -> spec       (C+P+M; deterministic; NEVER reads golden)
  inject_k.py         spec + K -> spec  (static last-mile K; reads no golden)
  diff.py             spec vs golden    (EVAL-ONLY; the ONLY script that reads golden)
  distill_runlog.py   tau2 results -> cases.json   (local)
  analyze_runlog.py   cases.json -> repairs.json   (external big model)
  <WS>/               per-run workspace: <WS>/{ir, compile, report.txt, cases.json, repairs.json}
  golden/ golden_minus_k/   eval references (diff.py only)
  ir/ compiled/       hand-authored reference build (compile.py with no --input)
  alfworld_data/      ALFWorld domain inputs (prompt.md + workflow_alfworld.md + tools.py)
  compile_alfworld.py IR -> ESSA spec (task_specs.json + subtask_specs.json for LightWM-teamwork)
  extract_golden_alfworld.py  dataset expert plans -> alfworld_golden/golden_traces.md (opt-in attach)
```

---

## ALFWorld domain (ESSA / LightWM-teamwork target)

Same pipeline, third domain. The compiled spec is consumed by `ESSAAgent`
(`LightWM-teamwork/src/LightWM/agent/ESSAAgent.py`), which loads it via the
`ESSA_SPEC_DIR` env var.

```bash
# from SchemaGen/
python3 gen_ir.py          --data alfworld_data --output GPT_ALF    # docs -> GPT_ALF/ir/
python3 compile_alfworld.py --input GPT_ALF                          # IR -> GPT_ALF/compile_alf/

# evaluate (from LightWM-teamwork/, local vLLM):
ESSA_SPEC_DIR=/root/Project/SchemaFlex/SchemaGen/GPT_ALF/compile_alf \
bash scripts/run_essa_with_local_model.sh --port 7000 --max-tasks 10
```

### Golden attachment — OPT-IN switch

For domains/tasks where golden traces exist, `gen_ir.py --golden <file-or-dir>` attaches
them to the generation prompt. **Default off** — the docs-only discipline stays the
default; golden attach is an explicit, stamped deviation:

```bash
python3 extract_golden_alfworld.py --data ../LightWM-teamwork/data/alfworld/valid_seen --per-type 2
python3 gen_ir.py --data alfworld_data --output GPT_ALF_G --golden alfworld_golden
python3 compile_alfworld.py --input GPT_ALF_G
```

- `gen_ir.py` writes `<WS>/ir/provenance.json` (`golden_attached: true/false` + file list)
  on every run; `compile_alfworld.py` copies it into `compile_alf/` so the flag follows
  the spec into eval. **Golden-assisted numbers must be reported as such**, never mixed
  into docs-only results.
- Golden never lives inside a `<domain>_data/` folder and is never picked up implicitly.
- `alfworld_golden/golden_traces.md` lists which dataset trials it used — check overlap
  with the eval split before reporting.

### ALFWorld K loop (run-log repairs)

Same feedback loop as telecom, targeting the ESSA smoke logs:

```bash
python3 distill_alfworld.py --run ../LightWM-teamwork/logs/essa_smoke_<ts> --output GPT_ALF_G  # -> cases.json
python3 analyze_runlog_alf.py --input GPT_ALF_G     # -> repairs.json (external big model)
python3 compile_alfworld.py   --input GPT_ALF_G     # auto-injects GPT_ALF_G/repairs.json
```

Injection is write-scope locked to two text surfaces: `field=executor_rules` REPLACES a subtask's
`executor_sys_rules` (max 3), `field=operation_note` APPENDS one line to its `operation_space`
under `[EXPERIENCE NOTES]`. Structural proposals are reported and skipped. `--no-repairs`
compiles the pre-K spec.

---

## Quickstart

Put credentials in `SchemaGen/.env` (git-ignored): `MICU_KEY`, `MICU_URL`, `GEN_MODEL=gpt-5.5`.

```bash
# from SchemaGen/
python3 gen_ir.py  --data telecom_data --output GPT   # 1. docs -> GPT/ir/
python3 compile.py --input GPT                         # 2. IR -> GPT/compile/  (C+P+M, runnable)
python3 diff.py    --input GPT                          # 3. (optional) eval-only diff vs golden
```

Evaluate on tau2 (from `tau2-bench/`, 8B vLLM on :9000):

```bash
OPENAI_API_BASE=http://127.0.0.1:9000/v1 \
SCHEMAFLEX_SPEC_DIR=/root/Project/SchemaFlex/SchemaGen/GPT/compile \
scripts/run.sh <run-name> --task-set-name telecom_strat90 --max-concurrency 8
```

`gen_ir` calls an external model so the IR varies run-to-run, but `compile.py` is hardened (below)
so any reasonable IR compiles to a structurally sound, timeout-free spec — this is self-serve.

---

## How it works — C / P / M / K

- **C** — compiled skeleton from docs + tools (nodes, tools, writes, triggers, mappings).
- **P** — structural invariants enforced by `compile.py` lints.
- **M** — 8B-executor scaffolding (one-tool-per-subtask, `on_enter_reset`, `retest_guard`, explicit args).
- **K** — domain-perception caveats the 8B misreads; NOT in the docs, supplied last (see "Adding K").

C+P+M come purely from the docs. K is the only piece that needs experience.

### compile.py guarantees (generator-agnostic; no-ops on the hand build)

The agent's guarded walk has **no per-subtask step cap**, so an unsatisfiable `done` or a dead guard
= a hung task. `compile.py` repairs a noisy IR into a spec that can't hang and where every fix can
fire. Two buckets:

*Termination — no subtask can loop forever:*
- **satisfiable enum done** — a fix can't require its *pre-fix* value (`network_mode == '2g_only'`); use the post-fix target.
- **deferred-fix demotion** — a fix whose effect only lands after a reboot (`reset_apn_settings`) becomes a single-tool action; the dedicated REBOOT+RETEST nodes confirm.
- **parenthesis-free guards** — the runtime DSL is flat DNF; an `or` trigger is distributed (`A and (x or y)` → `A and x or A and y`), never parenthesized (which it mis-parses → guard always false).
- **drop tool-less nodes** — a tool-less subtask would send `tool_choice=required` with no tools → vLLM 400.

*Reachability — every fix's guard can actually become true:*
- **null-tolerant remediation gates** — an idempotent fix (`enable_`/`set_`/`grant_`) gates on `field != good`, not `== bad`, so it fires even when its diagnostic hasn't run (a null field). Real toggles keep strict `== bad`.
- **refuel is standard, not authorized** — `FIX_DATA_USAGE` gates only on the diagnostic `data_usage_exceeded`, never the ticket field `refuel_allowed` (unlike payment, which *does* gate on `pay_allowed`).
- **candidate_line_ids** — forced into the producer (`IDENTIFY_CUSTOMER`) + walker (`RESOLVE_LINE`) so line resolution can advance.
- **init authorization fields** — explicit ticket-extraction for `is_abroad` / `pay_allowed` / `refuel_allowed`; a bare "extract verbatim" leaves them null and fails-closed every fix gated on them.
- **dep-lint** — a guard reading `F == <value>` with no upstream producer gets the producing read-tool injected (from the IR's own tools_ir).
- **ESCALATE by type / family-merge** — recognize the transfer node by `type` (not a flag); merge over-split families to the 3 routing keys.

> Several of these encode hard rules distilled in the `telecom-schema` skill (gate on what every
> tool reliably writes, never on a field the 8B omits; field types end in `|null`). They generalize.

---

## Adding K — two paths

**Feedback loop (used here; learns K from real failures, no golden):**

```bash
# after a tau2 run -> data/simulations/<run>
python3 distill_runlog.py --run data/simulations/<run> --output GPT   # -> GPT/cases.json
python3 analyze_runlog.py --input GPT                                 # -> GPT/repairs.json (external; GEN_EFFORT=medium to dodge gateway timeouts)
python3 compile.py --input GPT                                        # auto-injects GPT/repairs.json
```

Injection is **write-scope locked** to `parse_rules` / `executor_sys_rules` text — structural
proposals are reported and skipped, so the loop self-evolves but never drifts the structure.

**Static (authored):** `inject_k.py --input GPT` places the caveats from `telecom_data/k_caveats.json`
directly onto the relevant subtasks. Fast, no run needed.

---

## Rules (don't break these)

- **Edit only `telecom_data/prompt.md`, `compile.py`, `gen_ir.py`** to change generated quality —
  never hand-edit the generated `<WS>/ir` or `<WS>/compile` JSON.
- **`compile.py` never reads golden.** `diff.py` is the only golden reader, and it is **eval-only** —
  diff numbers must never feed generation or selection (that's leakage).
- Keep `main_policy_solo.md` in the inputs — the payment/suspension subtree is defined there, not in `workflow_solo.md`.
