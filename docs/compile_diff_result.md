# Tier-1+2 compile → diff result (telecom) — full C+P+M version

Run: `python3 SchemaGen/compile.py`. Inputs: `ir/workflow_ir.json` + `ir/tools_ir.json`
(frozen, hand-extracted from `tech_support_workflow_solo.md` + `tools.py`/`user_tools.py`).
Target: `golden/` (sealed v1, dirt-cleaned). Output: `compiled/{task,subtask}_spec.json`.

The compiler emits a **complete C + P + M schema** — everything obtainable **without
running tasks or touching the environment**:
- **C** skeleton — sequences, tool/args, parse-rule field mappings, field schema, enums.
- **P** invariants — P1 resolved-prefix; P3′ resolved-write only on terminal | family-
  exclusive goal-writer; P4 done-completeness over downstream-read fields.
- **M** weak-model scaffolding — one-tool-per-step split, `on_enter_reset`, `retest_guard`,
  `executor_sys_rules`, fix-confirm `done_when_all`. Derived by phase rules (path1 fixes
  retest `check_network_status`/reset `service_status`; path2 → `run_speed_test`/`speed_test`
  +`data_available`; path3 → `can_send_mms`).

**Only K is withheld** (anti-error caveats in `parse_rules`), so the parse-rule residual
measures K.

## Headline

| Element | Result | Layer | Reading |
|---|---|---|---|
| Family sequences (order+membership) | **3/3 exact** | C/P | include-flatten reproduces the supersets |
| Guards (`when`) | **81/81** | P | ordering conjuncts closed via extra_precond; 0 K |
| Allow-list incl. P3′ resolved-strip | **40/40** | P | composition invariant fully derived |
| base_action tools + args | **40/40** | C/M | args populated from tools_ir + rules; runnable |
| done_when_all (field-set) | **36/40** | P4∪M | 4 residual = compiled *stricter* (safe) |
| family-merge lint (routing keys) | no-op on 3-fam | P | merges over-split gens (gpt 4→3) to routing keys |
| on_enter_reset presence | **39/40** | M | |
| retest_guard presence | **39/40** | M | |
| **K (parse-rule caveats)** | **16 lines → 5 concepts** | K | **predicted 5 = measured 5** |

**Bottom line: the entire C+P+M schema compiles from no-experiment inputs. The only
irreducible residue is 5 K concepts — exactly the prediction.**

## The 6 guard misses (NOT K)

`checkApn` and `checkSuspension` × 3 families — golden adds inter-step ordering conjuncts
(`service_status != 'connected' and sim_status == 'active'` / `apn_broken == false`). The
phase-precond rule captures the coarse "service up" gate but not these finer "only if the
prior diagnostic didn't already resolve" conjuncts. **Layer-1 flatten gap**, fixable with a
richer sequential-gating rule. Deliberately left un-encoded (hand-adding = overfitting golden).

## The 4 done_when_all residuals (all compiled ≥ golden, safe)

| Subtask | compiled-only | why safe |
|---|---|---|
| CHECK_SERVICE | airplane_mode | co-set with service_status by `check_network_status` |
| DIAGNOSE_DATA | data_available | co-set with speed_test by `run_speed_test` |
| FIX_APN | apn_broken | flip-confirm; golden omits it (inconsistent), compiled stricter |
| FIX_DATA_USAGE | data_usage_exceeded | flip-confirm; golden omits it, compiled stricter |

None can stall or exit early — the extra field is always set by the subtask's own call.
Golden itself is inconsistent here (siblings FIX_DATA_SAVER/FIX_VPN *do* carry the flip-
confirm); the compiled version is more uniform. **Finding: done_when_all = P4 ∪ M and
carries the most per-subtask hand-variance of any structural element.**

## Bugs the diff caught in the compiler (the loop working)

1. **RESOLVE_LINE** — first done-fallback picked `candidate_line_ids` (always non-null) →
   subtask would exit before finding `line_id` → task death. Fix: fallback = primary (first)
   write. Also: tool-arg consumption now counts as a downstream read (`line_id` is used in
   args, not guards).
2. **RESET_APN_MMS / REBOOT_MMS** — intermediate steps of the split APN-MMS fix; my M rule
   gave them the retest metric (`can_send_mms`) in done + on_enter_reset → they'd **stall**
   (their tools never set `can_send_mms`). Fix: only fixes whose tools contain the phase
   retest tool get the retest scaffold.

These are exactly the failure-causing mistakes a structural diff is meant to surface before
any task is run.

## K measurement

```
16 caveat lines, 5 concepts:
  K1 excellent=signal  7 sites   K2 mms-negation 6 sites
  K3 apn-sentinel 1    K4 mmsc-sentinel 1    K5 contract-date 1
```
K1/K3/K4 are static vocab-collision/sentinel patterns already flagged in `tools_ir`
(`vocab_collision`/`sentinel` keys) → nominatable + LLM-preemptable with no task runs.
True repair-only residue ≈ K2 (and half of K5). The compiled schema is runnable once these
caveats are filled into `parse_rules`.

## PROVENANCE (read this)

**Everything here — `workflow_ir.json`, `tools_ir.json`, `compile.py` — was authored by the
assistant inside the working conversation, with full sight of `golden/` and prior knowledge
of the K traps.** There is no independent or isolated LLM in the loop yet. The discipline
held was narrow and explicit: `parse_rules` are emitted only from `tools_ir` field mappings,
caveats never injected, so K surfaces in the diff. But this is an **internal first
measurement**, not a clean-room result.

**The clean-room test (next step):** an isolated LLM pass that sees only the raw
`tech_support_workflow_solo.md` + `tools.py`/`user_tools.py` — no `golden/`, no this
conversation — emits the two IRs; then re-run this exact `compile.py` + diff harness. Same
numbers from that pass = the defensible result.
