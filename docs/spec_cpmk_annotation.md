# Spec composition — C / P / M / K annotation

Ground-truth labelling of the two hand-authored telecom specs, so the
auto-generation work has a checkable target. Source files (read in full):

- `tau2-bench/memory/task_spec.json`     — 808 lines, 3 families
- `tau2-bench/memory/subtask_spec.json`  — 1771 lines, 42 subtask types

Line numbers below refer to those two files.

> **Status: eyeball estimate, not measured.** The operational definition of K is
> "what a Tier-1+2 generator would FAIL to emit and a repair loop must add back".
> That can only be pinned by building the Tier-1+2 compiler and diffing its output
> against these specs. This doc is the *a priori* annotation that the diff will
> validate or correct. Borderline items are pushed toward K (conservative / upper
> bound on repair work).

---

## 0. Bucket definitions

| Bucket | Name | Domain? | Model? | Needs benchmark feedback? |
|---|---|---|---|---|
| **C** | Compiled skeleton | domain-specific | agnostic | **No** — mechanical from `workflow.md` + `tools.py` |
| **P** | Structural invariant | agnostic | agnostic | **No** — static lint / compiler check |
| **M** | Model-capability prior | agnostic | **8B-tuned** | **No** — template, keyed to executor tier |
| **K** | Domain-perception residue | domain-specific | 8B-tuned | **Yes (bounded)** — repair confirms + phrases |

C is **not** one of P/M/K — it is the regenerated-per-domain body and it dominates
by volume. Folding C into P would falsely inflate the "free prior" share.

---

## 1. Headline numbers

**By distinct design decision (excluding C):**

| Bucket | # decisions | share |
|---|---|---|
| P | 6 | ~33% |
| M | 7 | ~39% |
| K | **5** | ~28% |

**By volume (lines/bytes of both files):**

| Bucket | share |
|---|---|
| C | ~65–75% |
| M | ~13% |
| P | ~9% |
| K | ~6% |

**The number that matters:** K is **5 distinct concepts**, broadcast to **~17 sites**.
Repair budget = 5, not 17 (broadcasting is a static pass). Of the 5, ≥3 are
statically *nominatable* (string-collision / "Not Set" detection) and may be
LLM-preemptable without any task runs — see §3.

---

## 2. K registry (the repair budget) — all occurrences

| # | Concept | Why it's K (not C) | Occurrence sites (subtask_spec.json) |
|---|---|---|---|
| **K1** | "Status-bar/signal **'Excellent' is SIGNAL strength, NOT data speed**; set speed only from a `run_speed_test` result" | Two tools emit `Excellent` with different meaning; which one bites + the wording is 8B-specific | 198, 262, 319, 420, 506, 599, 690 (**7×**) |
| **K2** | `can_send_mms`: result containing **'cannot'/'not' → false**; only "can send" with no negation → true (+resolved) | 8B misreads the negated sentence as positive | 1185–1187, 1240, 1326, 1424, 1483, 1614, 1752 (**7×**) |
| **K3** | APN name **'broken' or 'Not Set' → `apn_broken=true`** | "Not Set"/"broken" sentinel semantics not in tool signature | 879 (**1×**) |
| **K4** | MMSC URL **'Not Set' → `mmsc_url_present=false`** | sentinel semantics; distinct field/string from K3 | 1522 (**1×**) |
| **K5** | `contract_end_date` **strictly before pinned 2025-02-25 → `contract_ended=true`** (+ worked examples) | date compare is derivable, but the pinned "now", the strict-before boundary, and the anti-error examples are scenario-specific | 973; anchor at task_spec.json:8 (**1–2×**) |

K2 is the only one whose *negation-parsing* genuinely needs the 8B to fail before
you know the wording; K1/K3/K4 are collision/sentinel patterns a static auditor can
nominate from tool-output samples; K5 is half-P (the comparison) half-K (the anchor+examples).

---

## 3. P registry (structural invariants — static lint targets)

| # | Invariant | Proof / representative sites |
|---|---|---|
| **P1** | Gated-sticky walk; every `when` prefixed `resolved == false` → single global short-circuit | task_spec.json:4 (design note); every sequence entry, e.g. 102, 193, 389 |
| **P2** | `patch_ops_policy.allowed` allow-list governs writes (off-list ops dropped) | every subtask, e.g. 794–805, 1242–1256 |
| **P3** | **Shared non-terminal subtask must NOT write `resolved`** — stripped from allow-list even though `sys_output_format` shows it | FIX_AIRPLANE 794–805 vs 810; FIX_SIM 846–857 vs 862; FIX_APN 936–947 vs 951 |
| **P4** | `done_when_all` must cover **every field a downstream guard reads** | CHECK_SUSPENSION 987–990 (both `line_suspended`+`contract_ended`); CHECK_SERVICE 754–757; CHECK_NETWORK_STATUS 157–160 |
| **P5** | `escalated` halts downstream + blocks double-transfer | ESCALATE 1633–1666; escalateSim/escalateContract guards 121–126, 149–154 |
| **P6** | Derived routing booleans (`data_available`) so guards stay `==`/`!=` (DSL has no NOT/IN) | task_spec.json:6 (design note); guard usage 200, 284 |

---

## 4. M registry (8B-tuned scaffolding — executor-conditioned, label as such in paper)

| # | Prior | Representative sites |
|---|---|---|
| **M1** | One tool per subtask (split multi-tool steps) | FIX_APN reset→reboot→check 909–925; MMS APN reset/reboot/retest split as 3 subtasks 1537–1632 |
| **M2** | `retest_guard` collapses flip+retest to the retest tool | 173–178, 295–300, 391–396, 482–487, 666–671, 1214–1219 |
| **M3** | `on_enter_reset` clears stale fields before a retest | 169–172, 228–231, 291–294, 478–481, 765–767, 1211–1213 |
| **M4** | "Read-only; never apply a fix here" on every CHECK_*/DIAGNOSE_* | 102–104, 137–140, 360–362, 453–455, 638–640, 728–731, … |
| **M5** | "Call at most once / it flips state" (toggle caution) | task_spec convention subtask_spec.json:8; FIX_* exec rules 192, 314, 501, 787 |
| **M6** | Guard style "test `!= goal`, not `== exact value`" | design-encoded; e.g. `service_status != 'connected'` 130, 417 |
| **M7** | Verbose `executor_sys_rules` + worked `sys_output_format` examples | every subtask (the example JSON line) |

---

## 5. Per-subtask annotation (subtask_spec.json)

Columns: buckets *present* in that subtask; K/P-notable items called out with line.
Every subtask carries C (tool/args/reads/goal) + M7 (worked example) + P2 (allow-list)
implicitly — only deviations and K/P3/P4 specifics are noted.

| Subtask | lines | buckets | notable |
|---|---|---|---|
| IDENTIFY_CUSTOMER | 11–49 | C | pure compile |
| RESOLVE_LINE | 50–90 | C, M | walk-one-line logic = C; "don't re-call get_customer" = M4 |
| DIAGNOSE_DATA | 91–126 | C, M | speed→enum map = C; truncated parse_rule "If the word is 'excellent',." (108) **← bug, incomplete rule** |
| CHECK_NETWORK_STATUS | 127–162 | C, M, P | P4: done_when_all needs both fields (157–160) |
| FIX_ROAMING_DEVICE | 163–221 | C, M, **K1** | K1@198; M2 retest_guard; M3 reset |
| FIX_LINE_ROAMING | 222–285 | C, M, **K1** | K1@262 |
| FIX_MOBILE_DATA | 286–342 | C, M, **K1** | K1@319 |
| CHECK_DATA_USAGE | 343–378 | C | formula `used>=limit+refuel` = C (364) |
| FIX_DATA_USAGE | 379–442 | C, M, **K1** | K1@420 |
| CHECK_DATA_SAVER | 443–472 | C, M | |
| FIX_DATA_SAVER | 473–533 | C, M, **K1** | K1@506; allow-list includes resolved (terminal-capable in Path2.2) |
| CHECK_NETWORK_MODE | 534–563 | C, M | shared type (mobile_data + mms) |
| FIX_NETWORK_MODE | 564–626 | C, M, **K1** | K1@599 |
| CHECK_VPN | 627–656 | C, M | VPN ON/OFF parse = C (642) |
| FIX_VPN | 657–717 | C, M, **K1** | K1@690 |
| CHECK_SERVICE | 718–759 | C, M, P | P4 done_when_all both fields (754–757); truncated rule "If service_status=='connected'." (736) **← bug** |
| FIX_AIRPLANE | 760–811 | C, M, **P3** | P3: allow-list 794–805 omits resolved vs example 810 |
| FIX_SIM | 812–863 | C, M, **P3** | P3: 846–857 vs 862 |
| CHECK_APN | 864–893 | C, **K3** | K3@879 |
| FIX_APN | 894–952 | C, M, **P3** | M1 3-step split; P3 936–947 vs 951 |
| CHECK_SUSPENSION | 953–992 | C, **K5**, **P4** | K5@973; P4 both fields 987–990 |
| FIND_BILL | 993–1026 | C | |
| REQUEST_PAYMENT | 1027–1061 | C | |
| MAKE_PAYMENT | 1062–1090 | C | |
| RESUME_LINE | 1091–1125 | C | |
| REBOOT_SERVICE | 1126–1169 | C, M | M1/M2/M3 reboot→recheck |
| DIAGNOSE_MMS | 1170–1205 | C, **K2** | K2@1185–1187; **appears unused in any sequence — verify** |
| FIX_NETWORK_MODE_MMS | 1206–1263 | C, M, **K2** | K2@1240 |
| CHECK_WIFI_CALLING | 1264–1293 | C, M | |
| FIX_WIFI_CALLING | 1294–1349 | C, M, **K2** | K2@1326 |
| CHECK_MMS_PERMS | 1350–1388 | C, P | P4 both perms (1383–1386) |
| FIX_STORAGE_PERM | 1389–1447 | C, M, **K2** | K2@1424 |
| FIX_SMS_PERM | 1448–1506 | C, M, **K2** | K2@1483 |
| CHECK_APN_MMS | 1507–1536 | C, **K4** | K4@1522 |
| RESET_APN_MMS | 1537–1567 | C, M | M1 split (reset only) |
| REBOOT_MMS | 1568–1599 | C, M | M1 split (reboot only) |
| RETEST_MMS | 1600–1632 | C, **K2** | K2@1614 |
| ESCALATE | 1633–1667 | C, **P5** | terminal control |
| VERIFY_SERVICE | 1668–1700 | C, P | family-terminal, writes resolved (legit) |
| VERIFY_SPEED | 1701–1737 | C, P, (K1-trace) | family-terminal; speed→resolved only if Excellent (1715) |
| VERIFY_MMS | 1738–1770 | C, **K2** | K2@1752; family-terminal |

---

## 6. task_spec.json annotation

| Region | lines | bucket | note |
|---|---|---|---|
| `__design_notes__` | 3–9 | doc | explains P1/P6; K5 anchor (current_date) at 8 |
| `task_state_schema.fields` (×3) | 15–53, 302–340, 491–529 | **C** | ~38 fields, **triplicated** — should be one field-pool in a generator |
| `enums` (×3) | 54–74, 341–361, 530–550 | **C** | triplicated |
| `init_rules` (×3) | 76–83, … | C + M | extraction = C; "Never fabricate from ticket" (81) = M anti-hallucination |
| `goal_template` / `success_when_all` | per family | C | derived from goal |
| `base_subtask_sequence` | 84–294 / 371–484 / 560–806 | **C content, P form** | which subtasks + order = C (flatten of workflow includes); `when`-gating mechanism = P1/P5/P6 |

**Volume note:** the triplicated field schema + enums (~C) is the single largest
block. The three sequences are nested supersets (no_service ⊂ mobile_data ⊂ mms at
the service/data prefix) — the duplication is a hand-authoring artifact, not a
required structure.

---

## 7. Findings to action (beyond the count)

1. **Two truncated/broken parse_rules** in the hand spec — incomplete sentences that
   end mid-clause: DIAGNOSE_DATA:108 (`"If the word is 'excellent',."`) and
   CHECK_SERVICE:736 (`"If service_status=='connected'."`). Both intend to set
   `resolved`/`data_available` but the rule was cut off. These are exactly the kind of
   silent fragility a generator+lint would *avoid* (and a reason the hand artifact is
   hard to reproduce). Worth fixing in the reference copy.
2. **DIAGNOSE_MMS (1170–1205) appears in no family's `base_subtask_sequence`** — dead
   subtask, or the MMS entry-check is intended but missing. Verify before treating the
   spec as the golden target.
3. **K1 and K2 are each pasted 7×.** A generator should hold them once and broadcast by
   rule: "any subtask whose retest tool is `run_speed_test` ← attach K1; whose retest
   tool is `can_send_mms` ← attach K2." That broadcast rule is M-layer, not repair.

---

## 8. How this doc gets used

This is the labelled reference set for the Tier-1+2 diff experiment:

- Build the compiler (workflow.md + tools.py → draft schema). Diff its output here.
- Anything the compiler produces that matches a **C** cell → confirms Layer-1 coverage.
- Anything it misses that is **P** → should have been caught by the static lint, not
  the compiler; add the lint.
- Anything it misses that is **M** → add to the executor-tier template (8B profile).
- Anything left = the true **K** residue → that, and only that, is the repair budget.
  Compare the residual count against the 5 predicted here.
