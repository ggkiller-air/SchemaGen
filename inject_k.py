#!/usr/bin/env python3
"""Inject the telecom K layer into a compiled C+P+M spec.

compile.py emits C (skeleton) + P (structural invariants) + M (8B scaffolding) from the domain
docs, but DELIBERATELY omits K: the handful of domain-perception caveats the 8B reliably misreads
(signal-vs-speed, MMS prose negation, APN/MMSC "Not Set" sentinels, contract-date). K cannot be
derived from the docs alone — it is distilled experience about where THIS executor trips. This
script is that last mile: it places each caveat (from telecom_data/k_caveats.json) onto the
subtasks it applies to and appends it to parse_rules / executor_sys_rules.

Placement is either an explicit telecom subtask-type list (for the variant-sensitive speed caveat,
which differs between data-unavailable and data-slow faults) or a derivable tool+field rule that
matches against the compiled spec itself. It reads NO golden spec — the caveat TEXT is authored
domain knowledge (see each entry's `why`), not copied from the target.

WRITE-SCOPE LOCKED: only appends to parse_rules / executor_sys_rules, idempotent. It never edits
structure (triggers, allow-list, done_when_all, sequence) — same discipline as the run-log repair
injection in compile.py.

Usage:
    python3 inject_k.py --input <WS>              # edits <WS>/compile/subtask_spec.json in place
    python3 inject_k.py --spec <dir-or-file>      # explicit subtask_spec.json (overrides --input)
    python3 inject_k.py --input <WS> --k other_caveats.json
"""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
def _abs(p): return p if os.path.isabs(p) else os.path.join(HERE, p)

ap = argparse.ArgumentParser(description="Inject the K caveat layer into a compiled subtask_spec.")
ap.add_argument("--input", help="workspace folder; edits <input>/compile/subtask_spec.json")
ap.add_argument("--spec", help="explicit subtask_spec.json path or its dir (overrides --input)")
ap.add_argument("--k", default=os.path.join("telecom_data", "k_caveats.json"),
                help="caveat knowledge base (default: telecom_data/k_caveats.json)")
args = ap.parse_args()

if args.spec:
    SPEC = _abs(args.spec)
    if os.path.isdir(SPEC):
        SPEC = os.path.join(SPEC, "subtask_spec.json")
elif args.input:
    SPEC = os.path.join(_abs(args.input), "compile", "subtask_spec.json")
else:
    sys.exit("need --input <WS> or --spec <dir-or-file>")
K = _abs(args.k)
for p in (SPEC, K):
    if not os.path.exists(p):
        sys.exit(f"missing {p}")

spec = json.load(open(SPEC))
caveats = json.load(open(K))

ALLOWED_FIELDS = ("parse_rules", "executor_sys_rules")

def tools_of(d):
    return {ba.get("tool") for ba in (d.get("base_actions") or []) if ba.get("tool")}
def writes_of(d):
    return {a["path"].split(".")[-1] for a in (d.get("patch_ops_policy", {}).get("allowed", []) or [])}

def targets(c):
    """Resolve which subtask_types a caveat applies to: explicit list, or a tool+field match
    against the compiled spec (so placement is derivable, not hand-listed per subtask)."""
    ap_ = c.get("applies_to", {})
    if "subtask_types" in ap_:
        return [t for t in ap_["subtask_types"] if t in spec and isinstance(spec[t], dict)]
    m = ap_.get("match", {})
    out = []
    for t, d in spec.items():
        if not isinstance(d, dict):
            continue
        if m.get("tool") and m["tool"] not in tools_of(d):
            continue
        if m.get("field") and m["field"] not in writes_of(d):
            continue
        out.append(t)
    return out

applied, report = 0, []
for c in caveats:
    fld = c.get("field", "parse_rules")
    if fld not in ALLOWED_FIELDS:
        report.append((c.get("id"), f"SKIP (non-text field {fld})"))
        continue
    txt = (c.get("text") or "").strip()
    if not txt:
        report.append((c.get("id"), "SKIP (empty text)"))
        continue
    tgts = targets(c)
    hit = []
    for t in tgts:
        lst = spec[t].setdefault(fld, [])
        if txt not in lst:                       # idempotent
            lst.append(txt); applied += 1; hit.append(t)
    report.append((c.get("id"), fld, f"matched {len(tgts)} {tgts}", f"newly-injected {len(hit)}"))

json.dump(spec, open(SPEC, "w"), indent=2, ensure_ascii=False)
print(f"[inject_k] {applied} caveat lines injected into {os.path.relpath(SPEC, HERE)} "
      f"(from {os.path.relpath(K, HERE)})")
for r in report:
    print("   ", r)
