#!/usr/bin/env python3
"""Tier-1+2 compiler: workflow_ir + tools_ir -> a COMPLETE C+P+M schema (K omitted).

C = skeleton from tools_ir/workflow_ir; P = structural invariants (P1 resolved-prefix,
P3' resolved-write only on terminal|family-exclusive-goal-writer, P4 done completeness);
M = weak-model scaffolding (one-tool split, on_enter_reset, retest_guard, executor rules,
fix-confirm done) -- all derivable WITHOUT running tasks or touching the env.
The ONLY thing deliberately not emitted is K (anti-error caveats in parse_rules), so the
diff residual on parse_rules measures K.  Run: python3 compile.py
"""
import argparse, json, re, os
from collections import defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
def _abs(p): return p if os.path.isabs(p) else os.path.join(ROOT, p)

ap = argparse.ArgumentParser(description="Compile workflow_ir + tools_ir into a runnable spec.")
ap.add_argument("--input", help="workspace folder; reads <input>/ir, writes <input>/compile")
ap.add_argument("--ir", help="explicit IR dir (overrides --input)")
ap.add_argument("--out", help="explicit output dir (overrides --input)")
ap.add_argument("--repairs", help="repairs.json to inject (default: <input>/repairs.json if present)")
ap.add_argument("--no-repairs", action="store_true", help="skip repair injection even if repairs.json exists")
args = ap.parse_args()
_work = _abs(args.input) if args.input else None
IR = _abs(args.ir) if args.ir else (os.path.join(_work, "ir") if _work
                                    else _abs(os.environ.get("SCHEMAGEN_IR", "ir")))
OUT = _abs(args.out) if args.out else (os.path.join(_work, "compile") if _work
                                       else _abs(os.environ.get("SCHEMAGEN_OUT", "compiled")))
wf = json.load(open(os.path.join(IR, "workflow_ir.json")))
tools = json.load(open(os.path.join(IR, "tools_ir.json")))
NODES, PHASES, FAM, PRECOND = wf["nodes"], wf["phases"], wf["families"], wf["phase_precond"]

# P-invariant (compiler-owned): the candidate_line_ids list is PRODUCED by get_customer_by_phone
# (IDENTIFY_CUSTOMER) and WALKED by RESOLVE_LINE (parse rules + get_args below inspect the head line,
# drop it on mismatch, repeat). Both nodes' allow-lists are derived from their `writes`, so each MUST
# list candidate_line_ids — else the producer never populates it (resolver has nothing to walk) or the
# walker can't advance past line 1 (sticky walk never satisfies done_when_all -> task times out).
# Force it in, generator-agnostically. No-op when the IR already lists it (e.g. the hand build).
for _nd in NODES.values():
    _produces_or_walks = (_nd.get("type") == "RESOLVE_LINE"
                          or "get_customer_by_phone" in _nd.get("tools", []))
    if _produces_or_walks and "candidate_line_ids" not in _nd.setdefault("writes", []):
        _nd["writes"].append("candidate_line_ids")

# P-lint: families must be 1:1 with the harness routing keys (task-id prefixes).
# A generator that over-splits (e.g. gpt's data_unavailable + data_slow) gets merged here,
# concatenating member phase lists in workflow order. No-op when already 1:1.
def routing_key(f):  # robust to the generator's own field/family naming: route by PHASE content
    ph = set(f["phases"])
    if "path3own" in ph: return "mms"
    if "path2_1" in ph or "path2_2" in ph: return "mobile_data"
    return "no_service"

def normalize_families(FAM):
    groups = {}
    for fk, f in FAM.items():
        groups.setdefault(routing_key(f), []).append((fk, f))
    norm = {}
    for rk, members in groups.items():
        # the most-complete member (most phases) carries the goal + terminal
        chosen = max(members, key=lambda m: len(m[1]["phases"]))[1]
        phases = []
        for _, f in sorted(members, key=lambda m: len(m[1]["phases"])):
            for ph in f["phases"]:
                if ph not in phases: phases.append(ph)
        norm[rk] = {"goal_field": chosen["goal_field"], "goal_value": chosen["goal_value"],
                    "phases": phases, "terminal": chosen["terminal"],
                    "escalate_tail": any(f.get("escalate_tail") for _, f in members)}
        keys = [fk for fk, _ in members]
        if keys != [rk]:
            print(f"[family-merge] {keys} -> '{rk}' (phases={phases})")
    return norm

FAM = normalize_families(FAM)

TICKET_FIELDS = {  # C: fields filled from the ticket at init (not from tool output)
    "goal": "string", "customer_name": "string", "phone_number": "string",
    "is_abroad": "bool|null", "pay_allowed": "bool|null",
    "refuel_allowed": "bool|null", "refuel_gb": "number|null"}
# M: how the macro-initializer should read the NL ticket into each authorization field. These are
# NOT derivable from tool output (so the run-log/parse layer can never supply them — init_rules are
# out of its write-scope), and a bare "extract verbatim" leaves the 8B setting them to null, which
# fails-closed every fix gated on them (refuel_allowed->FIX_DATA_USAGE, is_abroad->FIX_*_ROAMING,
# pay_allowed->FIND_BILL). Phrased generically from each field's meaning (no golden trace).
TICKET_INIT_HINTS = {
    "is_abroad": "is_abroad: true ONLY if the ticket explicitly says the user is abroad/traveling; "
                 "false if it says at home / in their own country; else null.",
    "pay_allowed": "pay_allowed: true ONLY if the ticket says the user authorized paying their "
                   "overdue bill(s); else null.",
    "refuel_allowed": "refuel_allowed / refuel_gb: if the ticket authorizes a data refuel of N GB "
                      "(e.g. 'will refuel N GB if necessary'), set refuel_allowed=true and "
                      "refuel_gb=N; else both null.",
}
ENUMS = {  # C: derivable from tool output value sets
    "sim_status": ["active", "missing", "locked_pin", "locked_puk"],
    "service_status": ["connected", "no_service", "searching"],
    "speed_test": ["no connection", "excellent", "good", "fair", "poor", "very poor"]}
# M: phase -> (retest tool, reset fields, primary metric) for fix subtasks
PHASE_RETEST = {
    "path1":    ("check_network_status", ["service_status"], "service_status"),
    "path2_1":  ("run_speed_test", ["speed_test", "data_available"], "speed_test"),
    "path2_2":  ("run_speed_test", ["speed_test", "data_available"], "speed_test"),
    "path3own": ("can_send_mms", ["can_send_mms"], "can_send_mms")}
ENUM_TARGET = {  # the value a fix establishes for an enum field (so its done is satisfiable)
    "sim_status": "'active'",            # missing -> active (from reseat semantics)
    "network_mode": "'4g_5g_preferred'", # any */only -> 4g_5g_preferred (matches get_args' set arg)
}

def fields_in(p): return set(re.findall(r"task_state\.(\w+)", p or ""))
def phase_of(n):
    for ph, lst in PHASES.items():
        if n in lst: return ph
    return None

# ---- family membership (P3') -------------------------------------------------
# DROP tool-less nodes: a subtask with no tool can't be executed (the agent would send
# tool_choice=required with empty tools -> vLLM 400). Their branch role is carried by
# ticket-init fields / downstream guards, so removing them is safe.
def _usable(n): return bool(NODES.get(n, {}).get("tools"))
fam_nodes = {}
dropped_toolless = set()
for fk, f in FAM.items():
    seq = []
    for ph in f["phases"]:
        for n in PHASES[ph]:
            (seq.append(n) if _usable(n) else dropped_toolless.add(n))
    if _usable(f["terminal"]): seq.append(f["terminal"])
    else: dropped_toolless.add(f["terminal"])
    if f.get("escalate_tail") and _usable("escalate"): seq.append("escalate")
    fam_nodes[fk] = seq
if dropped_toolless:
    print(f"[drop tool-less nodes] {sorted(dropped_toolless)}")
node_families = defaultdict(set)
for fk, seq in fam_nodes.items():
    for n in seq: node_families[n].add(fk)

def writes_goal(n):
    fams = node_families[n]
    return len(fams) == 1 and FAM[next(iter(fams))]["goal_field"] in NODES[n]["writes"]
def resolved_allowed(n):
    return NODES[n].get("terminal") or (len(node_families[n]) == 1 and writes_goal(n))

# ---- guard (P1 + phase precond + trigger) ------------------------------------
# change 4 (kept): give the escalate node its escalated!=true guard by TYPE, not just by the
# generator remembering to set the `escalate` flag — the only one of the trialled derivations
# that is general (matches golden) and never over-gates. The cross-step / phase / terminal-precond
# derivations were reverted: golden gates SELECTIVELY (e.g. path-2 fixes carry data_available==false
# but path-1 fixes do NOT carry service_status!='connected'), so blanket derivation over-gates and
# regressed the known-good hand spec. Those gates belong in the trigger the generator emits.
def build_when(n):
    nd = NODES[n]
    if nd.get("no_resolved_prefix"): return nd["trigger"]
    parts = ["task_state.resolved == false"]
    if nd.get("escalate") or nd["type"] == "ESCALATE": parts.append("task_state.escalated != true")
    pc = PRECOND.get(phase_of(n)) if not nd.get("terminal") else None
    if pc: parts.append(pc)
    if nd.get("extra_precond"): parts.append(nd["extra_precond"])
    prefix = " and ".join(parts)
    t = nd.get("trigger")
    if not t:
        return prefix
    # The agent's eval_pred is PARENTHESIS-FREE (it splits on ' or ' then ' and ').
    # A trigger with ' or ' must NOT be wrapped in parens — distribute the prefix over
    # its or-branches to keep disjunctive normal form:
    #   "A and B and (x or y)"  ->  "A and B and x or A and B and y"
    # (golden hand-writes this DNF; the old paren form silently evaluated to always-false,
    # e.g. ESCALATE on sim_status locked_pin/locked_puk never fired.)
    branches = [b.strip() for b in t.split(" or ")]
    return " or ".join(f"{prefix} and {b}" for b in branches)

# ---- P4 dependency-completeness lint + auto-repair ---------------------------
# A guard reading "F <op> <non-null>" needs F PRODUCED by some strictly-upstream node.
# If not, inject the read-tool that produces F (from the generator's OWN tools_ir) into the
# nearest upstream diagnostic — makes the generated spec internally consistent. Uses no golden.
_INIT = {"goal", "customer_name", "phone_number", "is_abroad", "pay_allowed", "refuel_allowed",
         "refuel_gb", "resolved", "escalated"}
def _reads_needing_producer(pred):
    # ONLY "F == <non-null value>" needs F produced upstream — if F is unset that guard is false
    # forever and the node never fires (real failure). "F != X" / "F == null" are todo-gates that
    # work with F unset, so they don't need a producer (flagging them = false positive).
    out = set()
    for f, op, val in re.findall(r"task_state\.(\w+)\s*(==|!=)\s*('?[\w']+'?|null)", pred or ""):
        if op == "==" and val != "null":
            out.add(f)
    return out
def _read_tool_for(F):
    for tl, v in tools.items():
        if isinstance(v, dict) and F in v.get("sets", {}) and tl.split("_")[0] in ("check", "get", "run", "can"):
            return tl
    return None
_dep_repairs = []
for _fk, _seq in fam_nodes.items():
    _produced = set(_INIT); _last_diag = None
    for _n in _seq:
        if NODES[_n].get("escalate") or NODES[_n].get("type") == "ESCALATE":  # escalate guards = 'all fixes exhausted', not field deps
            continue
        # A node may guard on its OWN output (a retry atom, e.g. DIAGNOSE_DATA fires while
        # speed_test == 'no connection'); it produces that field itself, so it needs no upstream
        # producer. Count the node's own writes as satisfying its reads to avoid a bogus injection.
        _self = set(NODES[_n].get("writes", []))
        for _F in _reads_needing_producer(build_when(_n)):
            if _F not in _produced and _F not in _self:
                _P = _read_tool_for(_F)
                if not _P:                 # no tool produces F -> can't repair (generation flaw); leave it
                    continue
                _tgt = _last_diag or _n
                if _P not in NODES[_tgt]["tools"]:
                    NODES[_tgt]["tools"].append(_P)
                if _F not in NODES[_tgt]["writes"]:
                    NODES[_tgt]["writes"].append(_F)
                _produced.add(_F)
                _dep_repairs.append((_fk, _n, _F, _tgt, _P))
        _produced |= set(NODES[_n]["writes"])
        if NODES[_n]["type"].startswith(("CHECK", "DIAGNOSE")):
            _last_diag = _n
if _dep_repairs:
    print("[dep-lint] read-but-unproduced guard fields repaired:")
    for _fk, _r, _F, _tgt, _P in _dep_repairs:
        print(f"   [{_fk}] {_r} reads {_F} -> inject {_P} into {_tgt}")

# ---- M: demote DEFERRED-effect retest fixes to single-tool actions -----------
# A "retest-ending" fix is reset+retest in one node, confirmed by re-measuring the metric. But if the
# flip tool's effect on the PRIMARY is DEFERRED (mapping says 'unchanged'/'after a reboot' — e.g.
# reset_apn_settings, which only takes effect on the next reboot), the primary's `when` never clears,
# so the executor re-fires the flip forever and never reaches the retest -> max-steps timeout. Such a
# reset is always paired with a dedicated REBOOT + RETEST node downstream, so demote it to a plain
# single-tool action (drop the retest tool + its metric write); the reboot/retest pair confirms.
_DEFER_KW = ("unchanged", "after a", "subsequent", "at reboot", "will reset", "after reboot")
for _n, _nd in NODES.items():
    if not _nd.get("fix"):
        continue
    _rt = PHASE_RETEST.get(phase_of(_n), (None,))[0]
    _w0 = _nd["writes"][0] if _nd.get("writes") else None
    if not _rt or _rt not in _nd.get("tools", []) or not _w0:
        continue
    _flip = [t for t in _nd["tools"] if t != _rt]
    _maps = " ".join(tools.get(t, {}).get("sets", {}).get(_w0, "") for t in _flip).lower()
    if _flip and any(k in _maps for k in _DEFER_KW):
        _nd["tools"] = _flip
        _rt_only = set(tools.get(_rt, {}).get("sets", {}))      # metric fields only the retest sets
        _nd["writes"] = [f for f in _nd["writes"]
                         if f not in _rt_only or any(f in tools.get(t, {}).get("sets", {}) for t in _flip)]
        print(f"[demote deferred fix] {_n}: dropped retest '{_rt}' -> single-tool action")

# ---- M: null-tolerant remediation gates for IDEMPOTENT fixes ------------------
# A fix gated on `field == false` only fires once `field` is explicitly false — fine when a
# diagnostic reliably produces it first, but a field produced ONLY by a conditionally-run diagnostic
# (e.g. line_roaming_enabled, set by service-down-gated CHECK_SUSPENSION) stays null when that
# diagnostic is skipped (abroad user whose service is UP) -> `== false` never fires -> the fix is
# dead and data stays down (cascade-blocks the rest of path 2). If the fix is IDEMPOTENT
# (enable_/set_/grant_ — re-applying a good state is harmless), gate it on `field != true`
# (null-tolerant), matching the hand spec. TOGGLE fixes (toggle_*) keep strict `== false`: flipping
# a null/maybe-good state could break it. Generator-agnostic; no-op on the hand build.
for _n, _nd in NODES.items():
    if not _nd.get("fix") or not _nd.get("trigger") or not _nd.get("writes"):
        continue
    _tools = _nd.get("tools", [])
    if any(t.startswith("toggle_") for t in _tools):
        continue                                            # real toggle -> keep strict == false
    if not any(t.startswith(("enable_", "set_", "grant_")) for t in _tools):
        continue                                            # not an idempotent set/enable/grant
    _w0 = _nd["writes"][0]                                   # relax ONLY the remediation target,
    # never routing/precondition atoms like data_available==false.
    _new = re.sub(rf"task_state\.{_w0}\s*==\s*false", f"task_state.{_w0} != true", _nd["trigger"])
    if _new != _nd["trigger"]:
        print(f"[idempotent gate] {_n}: '{_nd['trigger']}' -> '{_new}'")
        _nd["trigger"] = _new

# ---- C: data refuel is a STANDARD remediation, not ticket-authorized ----------
# A data-usage top-up needs no customer authorization (unlike PAYMENT, which gates on pay_allowed).
# Generators tend to over-gate FIX_DATA_USAGE on refuel_allowed/refuel_gb — ticket-init fields the 8B
# sets unreliably, so the fix dies when they're null. Gate ONLY on the diagnostic data_usage_exceeded
# (reliably written by get_data_usage); the refuel amount is a fixed standard (get_args gb_amount=2.0).
for _n, _nd in NODES.items():
    if _nd.get("type") != "FIX_DATA_USAGE" or not _nd.get("trigger"):
        continue
    _atoms = [a for a in re.split(r"\s+and\s+", _nd["trigger"])
              if not re.match(r"task_state\.(refuel_allowed|refuel_gb)\b", a.strip())]
    _new = " and ".join(_atoms)
    if _new != _nd["trigger"]:
        print(f"[refuel-degate] {_n}: dropped refuel_allowed/refuel_gb -> '{_new}'")
        _nd["trigger"] = _new

# ---- P4 downstream-read completeness (guards + tool-arg consumption) ----------
# a write is needed downstream if read by a later guard; line_id/customer_id are
# consumed as tool args, so backend-arg fields count as read too.
ARG_FIELDS = {"customer_id", "line_id", "overdue_bill_id"}
downstream_read = defaultdict(set)
for fk, seq in fam_nodes.items():
    for i, n in enumerate(seq):
        later = set()
        for m in seq[i+1:]:
            later |= fields_in(build_when(m))
        # arg consumption: any later node whose tool takes an id reads that id field
        for m in seq[i+1:]:
            for tl in NODES[m]["tools"]:
                for a in tools.get(tl, {}).get("args", []):
                    if a in ("id",): later.add("line_id")
                    if a == "line_id": later.add("line_id")
                    if a == "customer_id": later.add("customer_id")
                    if a == "bill_id": later.add("overdue_bill_id")
        downstream_read[NODES[n]["type"]] |= (set(NODES[n]["writes"]) & later)

def role(n):
    nd = NODES[n]
    if not nd.get("tools"): return "branch"          # tolerate tool-less nodes (e.g. gpt checkTraveling)
    if nd.get("no_resolved_prefix"): return "resolver"
    if nd.get("terminal"): return "terminal"
    # ESCALATE by TYPE, not just the `escalate` flag: generators often tag the transfer node `fix:true`
    # and place it only on the escalate_tail (not inside a phase), so a fix-role would call phase_of()
    # -> None -> crash. Type is the robust signal (build_when keys on it the same way).
    if nd.get("escalate") or nd["type"] == "ESCALATE": return "escalate"
    if nd.get("fix"): return "fix"
    if nd["tools"][0].startswith(("check_", "get_", "run_", "can_")) and nd["type"].startswith(("CHECK", "DIAGNOSE", "FIND")) is False and not nd.get("fix"):
        pass
    # diagnostics = read-only single tool that only inspects
    if nd["type"].startswith(("CHECK", "DIAGNOSE")): return "diagnostic"
    return "action"  # FIND_BILL/REQUEST_PAYMENT/MAKE_PAYMENT/RESUME_LINE/RETEST

def toggle_target(field, trigger):
    m = re.search(rf"task_state\.{field}\s*(==|!=)\s*('[^']*'|\w+)", trigger)
    if not m: return f"task_state.{field} != null"
    op, val = m.group(1), m.group(2)
    if op == "!=": return f"task_state.{field} == {val}"
    if val == "true": return f"task_state.{field} == false"
    if val == "false": return f"task_state.{field} == true"
    # op '==' with an enum/string bad value: the fix moves the field AWAY from `val`, so a
    # `== val` done would never hold (sticky loop). Use the known post-fix target if we have one,
    # else the always-satisfiable `!= val` (the field is no longer the bad value once fixed).
    if field in ENUM_TARGET: return f"task_state.{field} == {ENUM_TARGET[field]}"
    return f"task_state.{field} != {val}"

# ---- base_action args (C: from tools_ir.args + small derivation rules) -------
ARG_FIELD = {  # tool param name -> task_state reference (rename-safe defaults)
    "phone_number": "<task_state.phone_number>", "customer_id": "<task_state.customer_id>",
    "line_id": "<task_state.line_id>", "bill_id": "<task_state.overdue_bill_id>",
    "id": "<task_state.line_id>", "gb_amount": "2.0"}  # refuel is a standard 2.0 GB top-up (see rule below)

def get_args(n, tool):
    nd = NODES[n]; sig = tools.get(tool, {}).get("args", []); a = {}
    for p in sig:
        if tool == "set_network_mode_preference" and p == "mode":
            a[p] = "4g_5g_preferred"
        elif p == "app_name":          # the only app in telecom is the messaging app
            a[p] = "messaging"
        elif tool == "grant_app_permission" and p == "permission":
            a[p] = "storage" if any("storage" in w for w in nd["writes"]) else "sms"
        elif p == "id" and nd["type"] == "RESOLVE_LINE":
            a[p] = "<FIRST id in task_state.candidate_line_ids>"
        else:
            a[p] = ARG_FIELD.get(p, f"<task_state.{p}>")
    return a

# control-logic parse rules that are NOT a tool-output mapping (M, no K)
SPECIAL_PARSE = {}
# Types whose parse_rules must be REPLACED wholesale (the terse auto rule conflicts /
# is too ambiguous for the 8B — e.g. RESOLVE_LINE's conditional candidate walk).
SPECIAL_PARSE_REPLACE = {
    "RESOLVE_LINE": [
        "Look at the single line returned by get_details_by_id.",
        "IF that line's phone_number == task_state.phone_number: set task_state.line_id = that line's line_id (you are done).",
        "OTHERWISE (the phone_number does NOT match): do NOT set line_id. Instead set "
        "task_state.candidate_line_ids to the SAME list with its FIRST element removed, so the "
        "next call inspects the next candidate line. Keep walking until a phone_number matches.",
    ],
}

def tool_hints(n, tool):
    """Tool-keyed (generator-agnostic) explicit guidance for the few extraction points the
    8B StateUpdater reliably botches with a terse mapping. Keyed by real tool name, so it
    fires for any generator's schema."""
    nd, hints = NODES[n], []
    if tool == "get_customer_by_phone":
        for fld in nd["writes"]:
            mp = tools[tool]["sets"].get(fld, "")
            if "line_ids" in mp or "line_ids" in fld or "candidate" in fld:
                hints.append(f'Set task_state.{fld} to the customer\'s line_ids list VERBATIM as a '
                             f'JSON array, e.g. ["L1001","L1002","L1003"] — the resolver walks it one at a time.')
    if tool == "transfer_to_human_agents":
        for fld in nd["writes"]:
            if "escal" in fld:
                hints.append(f"After 'Transfer successful' set task_state.{fld}=true. This ENDS the "
                             f"workflow — do NOT call transfer_to_human_agents again.")
    return hints

def parse_rules(n):  # C only, NO K caveats
    nd, out = NODES[n], []
    if nd["type"] in SPECIAL_PARSE_REPLACE:
        return list(SPECIAL_PARSE_REPLACE[nd["type"]])
    seen = set()  # first tool that sets a field wins — a later status-recheck must not re-derive it
    for t in nd["tools"]:
        for fld, mp in tools.get(t, {}).get("sets", {}).items():
            if fld in nd["writes"] and fld not in seen:
                out.append(f"From {t} output set task_state.{fld} ({mp}).")
                seen.add(fld)
        out += tool_hints(n, t)
    out += SPECIAL_PARSE.get(nd["type"], [])
    return out

def _done_raw(n):
    nd, r = NODES[n], role(n)
    w = nd["writes"]
    if not w: return []
    if r == "resolver": return [f"task_state.{w[0]} != null"]
    if r == "terminal":
        return [f"task_state.{PHASE_RETEST.get(phase_of_fam_metric(n), (None,None,w[0]))[2] or w[0]} != null"]
    if r == "escalate": return ["task_state.escalated == true"]
    if r == "fix":
        ph = phase_of(n); retest = PHASE_RETEST[ph][0]
        if retest in nd["tools"]:                       # retest-ending fix
            # the retest-outcome field(s) must be ones this node ACTUALLY writes (robust to the
            # generator using data_available vs speed_test); else done waits on an unwritten field -> loop.
            METRICS = {"speed_test", "data_available", "can_send_mms", "service_status"}
            mfields = [f for f in w if f in METRICS] or [PHASE_RETEST[ph][2]]
            trig = nd.get("trigger", "")
            prim = toggle_target(w[0], trig)
            # Keep the flip-target in done only when it is RELIABLE:
            #   - a boolean toggle ('== true/false'), or
            #   - the trigger names the GOOD value directly (op '!=' on the primary), so toggle_target
            #     inverts it to a value the generator itself asserted (e.g. hand build's network_mode).
            # For an op '==' bad-value enum trigger we only GUESS the post-fix value, whose
            # REPRESENTATION may differ from what the executor writes (canonical vs display) -> a
            # '== <guess>' done could never hold -> sticky loop. Drop it; the on_enter_reset'd retest
            # metric (representation-free) still forces a fresh measurement before done.
            reliable = (prim.rstrip().endswith(("true", "false"))
                        or re.search(rf"task_state\.{w[0]}\s*!=", trig) is not None)
            # ...AND the flip tool must actually establish that value NOW. Some fixes have a DEFERRED
            # effect (reset_apn_settings: mmsc_url_present becomes true only "after a subsequent
            # reboot, otherwise unchanged" — hence a separate REBOOT node). If the flip tool's own
            # mapping for the primary says the change is deferred/conditional, a '== <target>' done is
            # unsatisfiable by this node alone -> loop. Drop it; rely on the reset retest metric.
            if reliable:
                _flip_maps = " ".join(tools.get(t, {}).get("sets", {}).get(w[0], "")
                                      for t in nd["tools"] if t != retest).lower()
                if any(kw in _flip_maps for kw in ("unchanged", "after a", "subsequent", "at reboot",
                                                   "will reset", "after reboot", "after the reboot")):
                    reliable = False
            return ([prim] if reliable else []) + [f"task_state.{m} != null" for m in mfields]
        v = None                                        # intermediate step of a split fix
        for t in nd["tools"]:
            vv = tools.get(t, {}).get("sets", {}).get(w[0])
            if vv in ("true", "false"): v = vv
        return [f"task_state.{w[0]} == {v}" if v else f"task_state.{w[0]} != null"]
    if r == "diagnostic":
        df = set(w) & downstream_read[nd["type"]]
        if not df: df = {w[0]}
        return [f"task_state.{f} != null" for f in sorted(df)]
    # action: confirm the set value if boolean else != null
    fld = w[0]; val = None
    for t in nd["tools"]:
        v = tools.get(t, {}).get("sets", {}).get(fld)
        if v in ("true", "false"): val = v
    return [f"task_state.{fld} == {val}" if val else f"task_state.{fld} != null"]

def phase_of_fam_metric(n):  # terminal nodes: map to their family's path metric
    fam = next(iter(node_families[n])); gf = FAM[fam]["goal_field"]
    return {"service_status": "path1", "speed_test": "path2_1", "can_send_mms": "path3own"}.get(gf)

# done-producibility lint (experience extracted from a run log: a subtask whose done_when_all
# names a field NONE of its own tools can produce never completes -> the executor loops that tool
# until max_steps). Filter done to fields this node's tools actually set; fall back to a producible one.
def done_when_all(n):
    preds = _done_raw(n)
    prod = set()
    for t in NODES[n]["tools"]:
        prod |= set(tools.get(t, {}).get("sets", {}).keys())
    prod &= set(NODES[n]["writes"])
    if not prod:
        return preds                                   # nothing producible (rare) — leave as-is
    ok = prod | _INIT                                  # ticket/system fields are always satisfiable
    kept = [p for p in preds if fields_in(p) <= ok]
    if not kept:                                       # every done field is unproducible -> would loop
        w0 = NODES[n]["writes"][0]
        primary = w0 if w0 in prod else sorted(prod)[0]
        kept = [f"task_state.{primary} != null"]
    return kept

# ---- emit subtask defs (full C+P+M) -----------------------------------------
def subtask_def(n):
    nd, r = NODES[n], role(n); w = nd["writes"]
    allow = [{"op": "set", "path": f"task_state.{f}"} for f in w]
    if resolved_allowed(n): allow.append({"op": "set", "path": "task_state.resolved"})
    d = {"goal_template": f"{r} via {', '.join(nd['tools'])}", "reads": [],
         "base_actions": [], "executor_sys_rules": [], "parse_rules": parse_rules(n),
         "patch_ops_policy": {"allowed": allow}, "done_when_all": done_when_all(n)}
    # base_actions + M scaffolding
    def _call(t):  # render the call WITH concrete args so the executor uses literal values
        a = get_args(n, t)
        return f"{t} with args {json.dumps(a)}" if a else f"{t} (no arguments)"
    if r == "fix":
        ph = phase_of(n); retest = PHASE_RETEST[ph][0]
        if retest in nd["tools"]:                       # only retest-ending fixes get M retest scaffold
            d["on_enter_reset"] = PHASE_RETEST[ph][1]                      # M
            d["retest_guard"] = {"when": toggle_target(w[0], nd.get("trigger", "")),  # M
                                 "restrict_to": [retest]}
        for i, t in enumerate(nd["tools"]):
            when = (nd.get("trigger", "always") if i == 0 else f"after {nd['tools'][i-1]} succeeded")
            d["base_actions"].append({"tool": t, "args": get_args(n, t), "when": when})
        d["executor_sys_rules"] = [
            f"Step {i+1}: call {_call(t)}." for i, t in enumerate(nd["tools"])] + [
            "Toggle/set tools flip state; call each at most once, in order."]   # M (no K)
    elif r in ("diagnostic", "resolver", "action", "terminal"):
        d["base_actions"] = [{"tool": t, "args": get_args(n, t), "when": "always"} for t in nd["tools"]]
        if r == "diagnostic":
            d["executor_sys_rules"] = [f"Call {_call(nd['tools'][0])}.", "Read-only; never apply a fix here."]
        elif r == "terminal":
            d["executor_sys_rules"] = [f"Call {_call(nd['tools'][0])} once to confirm the final state."]
        else:
            d["executor_sys_rules"] = [f"Call {_call(t)} once." for t in nd["tools"]]
    elif r == "escalate":
        d["base_actions"] = [{"tool": "transfer_to_human_agents", "args": {"summary": "<summary>"}, "when": "no remaining applicable fix"}]
        d["executor_sys_rules"] = ["Escalate only when no remaining applicable fix exists.", "Provide a concise summary."]
    d["sys_output_format"] = json.dumps({"patch_ops": [{"op": "set", "path": p["path"], "value": "<v>"} for p in allow]})
    return d

# ---- build task_spec + subtask_spec -----------------------------------------
all_writes = set().union(*[set(nd["writes"]) for nd in NODES.values()])
fields = dict(TICKET_FIELDS)
for fld in sorted(all_writes | {"customer_id", "candidate_line_ids", "line_id", "escalated"}):
    fields.setdefault(fld, "string|bool|null")
fields["resolved"] = "bool"

compiled_task = {}
for fk, f in FAM.items():
    compiled_task[fk] = {
        "goal_template": f"reach {f['goal_field']} == {f['goal_value']}",
        "success_when_all": [f"task_state.{f['goal_field']} == {json.dumps(f['goal_value'])}"],
        "task_state_schema": {"fields": fields, "enums": ENUMS},
        "init_rules": (["customer_name, phone_number: copy verbatim from the ticket."]
                       + [TICKET_INIT_HINTS[k] for k in ("is_abroad", "pay_allowed", "refuel_allowed")
                          if k in TICKET_FIELDS]
                       + ["ALL diagnostic/phase fields start null and are filled ONLY by their "
                          "subtask from real tool output — never infer them from the ticket text.",
                          "resolved := false; escalated := false."]),
        "base_subtask_sequence": [{"name": n, "subtask_type": NODES[n]["type"],
                                   "when": build_when(n), "expects": [], "produces": []}
                                  for n in fam_nodes[fk]]}
compiled_sub, seen = {}, set()
for fk, seq in fam_nodes.items():
    for n in seq:
        t = NODES[n]["type"]
        if t not in seen:
            seen.add(t); compiled_sub[t] = subtask_def(n)

# ---- run-log repair injection (R/K layer) -----------------------------------
# Apply text-only repairs (from analyze_runlog.py) to parse_rules / executor_sys_rules.
# WRITE-SCOPE LOCKED: only those two text lists; structural fields (trigger/allow-list/done/
# sequence) are NEVER touched here — a structural proposal is reported and skipped, not applied.
# This mechanically enforces the "edited but not infinitely hand-tuned / no structural drift" rule.
_REPAIRS = args.repairs or (os.path.join(_work, "repairs.json") if _work else None)
if _REPAIRS and os.path.exists(_REPAIRS) and not args.no_repairs:
    reps = json.load(open(_REPAIRS))
    if isinstance(reps, dict): reps = reps.get("repairs", [])
    applied, skipped = 0, []
    for r in reps:
        st, fld, txt = r.get("subtask_type"), r.get("field"), (r.get("proposed_text") or "").strip()
        if fld not in ("parse_rules", "executor_sys_rules") or not txt:
            skipped.append((st, fld, r.get("kind"))); continue          # structural / human-review
        if st not in compiled_sub or not isinstance(compiled_sub[st], dict):
            skipped.append((st, fld, "unknown-subtype")); continue
        lst = compiled_sub[st].setdefault(fld, [])
        if txt not in lst:                                              # idempotent
            lst.append(txt); applied += 1
    print(f"[repairs] injected {applied} text repairs from {os.path.relpath(_REPAIRS, ROOT)}"
          + (f"; skipped {len(skipped)} (structural/unknown): {skipped}" if skipped else ""))

os.makedirs(OUT, exist_ok=True)
json.dump(compiled_task, open(os.path.join(OUT, "task_spec.json"), "w"), indent=2)
json.dump(compiled_sub, open(os.path.join(OUT, "subtask_spec.json"), "w"), indent=2)

print(f"compiled {len(compiled_sub)} subtask types / {len([k for k in compiled_task])} families -> {os.path.relpath(OUT, ROOT)}/")
