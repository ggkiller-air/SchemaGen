# Clean-room generation result

Goal: remove the "the generator (assistant) already knew golden + the K traps" caveat by
having an INDEPENDENT generator, with no access to `golden/`, my `ir/`, or this
conversation, emit the IRs from raw sources only. Then run the same `compile.py` + diff.

Two legs were planned:
- **Leg 1 — isolated Claude subagent (local): DONE.**
- **Leg 2 — gpt-5.5 via micu (cross-model): BLOCKED** by the harness data-exfiltration
  classifier (sends repo source to an external endpoint). Needs a user-run command or a
  settings permission rule. Pending.

## Leg 1 protocol

A fresh-context Claude subagent was given ONLY:
`tech_support_workflow_solo.md` + `tools.py` + `user_tools.py`, the IR output-contract, the
C/P/M rubric, and a synthetic non-telecom (thermostat) format example. It was explicitly
forbidden to read anything under `SchemaGen/` (golden, ir, docs). Output → `ir_cleanroom_claude/`.

## Leg 1 results

| Check | Result |
|---|---|
| Produced valid, **compilable** IR (ran through `compile.py` with no crash) | ✅ |
| Families | **same 3**: no_service / mobile_data / mms |
| Phase decomposition | **same 5**: prefix / path1 / path2_1 / path2_2 / path3own |
| Family composition (includes) | **same** (mms = path1+path2_1+path3own, etc.) |
| Node count | **40** (golden 40) |
| **Tool-set agreement** (rename-robust: tool names are shared ground truth) | **84%** (27/32 union; 30 golden / 29 cleanroom) |
| **Independent K rediscovery** | ✅ 3 `vocab_collision` + 9 `sentinel` notes |

### The 84% gap is fully explained (both directions)

- **golden-only tools: `get_bills_for_customer`, `send_payment_request`, `make_payment`**
  — the whole payment/suspension subtree. The clean-room model **correctly could not derive
  it**: workflow Step 1.4 defers to "the **main policy** for line suspension," and
  `main_policy_solo.md` was NOT in its inputs. It flagged exactly this in its own ambiguity
  report. **Provenance finding: ~3 golden subtasks come from a SECOND document, not the
  workflow.** My hand-authored golden silently included that knowledge. Fix: feed
  `main_policy_solo.md` to the generator too.
- **cleanroom-only tools: `check_status_bar`, `check_sim_status`** — the doc literally lists
  these as Step 1.0 and a separate SIM check; golden consolidated them into
  `check_network_status` (which returns everything at once). Both valid; the clean-room is
  *more literal* to the doc, golden is optimized. Stylistic, not an error.

### The headline

**An independent model, with no sight of the answer, reconstructed the same family/phase
structure, the same node count, 84% of the exact tool calls, AND independently surfaced the
same K hazards** (Excellent signal-vs-speed collision; can/cannot MMS discriminator; "Not
Set"/None sentinels; locked-SIM→escalate). Two independent derivations converging on the
same small K set is the strongest available evidence that **K is real, small, and
statically nominatable from source — not an artifact of the original author knowing the
traps.**

### Why the name-keyed guard diff (6/79) is NOT a correctness number

The clean-room chose its own node names (`checkAirplane`, `checkSim`, `resetApn`, …) and a
slightly finer granularity (separate status-bar / SIM / reset / reboot nodes vs golden's
consolidated ones). `compile.py`'s PART-A diff matches nodes by NAME, so it reports near-zero
— that is pure naming/granularity divergence, not disagreement about behaviour. The
meaningful cross-generator metric is the tool-signature agreement (84%) above.

## Leg 1b — re-run WITH main_policy_solo.md (provenance hypothesis test)

Same isolated protocol, four raw inputs (added `main_policy_solo.md`). Output →
`ir_cleanroom_claude_mp/`.

| run | nodes | golden tools covered | missing |
|---|---|---|---|
| v1 (workflow only) | 40 | **27/30** | get_bills_for_customer, send_payment_request, make_payment |
| v2 (+ main_policy) | 44 | **30/30** | none |

Adding the policy doc took golden-tool coverage 27/30 → **30/30**. The independent model
recovered the full suspension→overdue-bill→pay→resume chain (`checkOverdueBill`,
`sendPaymentRequest`, `makePayment`, `resumeLine`, `rebootAfterResume`) + `refuelData`, and
derived golden's gating fields on its own: `pay_allowed` (only if ticket authorizes),
`refuel_allowed`, `bill_paid`, and the subtle **"contract ended ⇒ cannot resume ⇒ escalate"**
rule. **Confirmed: the payment subtree was an input gap, not a generator limitation.**
Remaining Jaccard <100% is now cleanroom *over-coverage* (it modeled extra tools — by-name/
by-id lookups, set_apn, lock_sim — that golden doesn't use); harmless.

## Implications for the pipeline

1. **Generator inputs must include `main_policy_solo.md`** alongside the workflow — verified:
   it is the source of the payment subtree (workflow Step 1.4 only cross-references it).
2. Cross-generator comparison needs **semantic alignment** (by tool/role), not text diff —
   different generators name things differently but agree on the actions.
3. K independently confirmed: the repair budget is small and source-nominatable.

## Leg 2 — gpt-5.5 (cross-model), DONE

Run by the user (external send needs user-level execution; the harness classifier blocks the
assistant from doing it). Inputs: same 4 raw files (workflow + main_policy + both tool files).
gpt-5.5, high effort. Prompt 101.5k chars / 27.5k tokens; output 46 nodes, 35 tools, **4
families** (`no_service`, `data_unavailable`, `data_slow`, `mms` — it split Path 2.1/2.2 into
two families rather than golden's combined `mobile_data`; a valid alternative decomposition).

### Three-way agreement (all from raw sources; tool-name = shared ground truth)

| generator | knew golden? | model | nodes | **golden-tool coverage** | core K hazards flagged |
|---|---|---|---|---|---|
| my hand IR | yes | Claude (this session) | 43 | **30/30** | yes |
| isolated subagent (+policy) | no | Claude (fresh ctx) | 44 | **30/30** | yes (4 vocab / 14 sentinel) |
| **gpt-5.5 (+policy)** | no | **GPT (cross-model)** | 46 | **30/30** | yes (Excellent collision, No-Connection / Not-Set sentinels) |

**All three independent generators converge on 30/30 golden tool coverage and independently
surface the same core K hazards.** A different model family, with no sight of golden, reaches
the same action set and the same perception traps — the strongest available refutation of
"the result is an artifact of the author knowing the answer."

### compile.py on gpt's IR crashed — benign, explained

`IndexError` from a single degenerate node `checkTraveling`: gpt modeled the doc's "is the
user traveling?" branch (Step 2.1.2) as a node with **no backing tool / no field write**
(correct: no device tool reads travel status — the subagent made the same observation and
collapsed it into `check_network_status`). All phase keys matched. This is `compile.py`
coupling (it assumes every node writes ≥1 field and a fixed family shape), not a disagreement.

### Takeaway

- **Robust cross-generator signal = tool/role coverage + K-hazard set** (rename- and
  decomposition-invariant). On that, the three agree.
- **Exact compile-compatibility needs a tighter shared contract** (family shape, no
  tool-less nodes) — which trades against generator independence. For the thesis, the
  convergence on actions + K is the result; byte-level schema identity is not required.
