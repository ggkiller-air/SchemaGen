#!/usr/bin/env python3
"""Structural diff of a COMPILED spec against golden — analysis only, writes a report.

Kept separate from compile.py on purpose: the compiler never reads golden (no leakage), so a
compiled spec is produced purely from its IR. This tool reads an already-written spec dir from
disk and reports how close it is to golden, plus the K residue. It is the ONLY script that reads
golden.

Usage:
    python3 diff.py --input GPT          # reads GPT/compile, writes GPT/report.txt
    python3 diff.py --spec compiled      # explicit spec dir; prints to stdout only
Reads:  <spec>/{task_spec,subtask_spec}.json, plus golden/ and golden_minus_k/ (under this dir)

Note: PART A/B compare by node-name / subtask-TYPE, so they're only meaningful when the spec
uses golden's naming (i.e. compiled from the hand ir/). For clean-room specs (gpt) that pick
their own names, those parts are naming-noise — read tool/role-level agreement instead.
"""
import argparse, json, os, re, sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
def _abs(p): return p if os.path.isabs(p) else os.path.join(ROOT, p)

ap = argparse.ArgumentParser(description="Diff a compiled spec against golden; write a report.")
ap.add_argument("--input", help="workspace folder; reads <input>/compile, writes <input>/report.txt")
ap.add_argument("--spec", help="explicit spec dir (overrides --input); report goes to stdout only")
args = ap.parse_args()
if args.spec:
    SPEC, REPORT = _abs(args.spec), None
elif args.input:
    SPEC, REPORT = os.path.join(_abs(args.input), "compile"), os.path.join(_abs(args.input), "report.txt")
else:
    SPEC, REPORT = _abs(os.environ.get("DIFF_SPEC", "compiled")), None

_buf = []
def emit(s=""):
    _buf.append(s)

def load(d, f): return json.load(open(os.path.join(d, f)))
def atoms(p): return set(a.strip(" ()") for a in re.split(r"\s+(?:and|or)\s+", p) if a.strip(" ()"))
def fields_in(p): return set(re.findall(r"task_state\.(\w+)", p or ""))

c_task, c_sub = load(SPEC, "task_spec.json"), load(SPEC, "subtask_spec.json")
GOLD = os.path.join(ROOT, "golden")
g_task, g_sub = load(GOLD, "task_spec.json"), load(GOLD, "subtask_spec.json")
FAMS = [k for k in c_task if k in g_task and not k.startswith("__")]
emit(f"SPEC = {os.path.relpath(SPEC, ROOT)}   vs   golden\n")

emit("=" * 66 + "\nPART A — task_spec: sequence + guard\n" + "=" * 66)
ge = gs = gg = tot = 0; gaps = []
for fk in FAMS:
    g_seq, c_seq = g_task[fk]["base_subtask_sequence"], c_task[fk]["base_subtask_sequence"]
    emit(f"[{fk}] order match: {[e['name'] for e in g_seq] == [e['name'] for e in c_seq]} ({len(c_seq)} nodes)")
    gw = {e["name"]: e["when"] for e in g_seq}
    for e in c_seq:
        tot += 1; gn, cn = gw.get(e["name"], ""), e["when"]
        if gn == cn: ge += 1
        elif atoms(gn) == atoms(cn): gs += 1
        else: gg += 1; gaps.append((fk, e["name"], sorted(atoms(gn) - atoms(cn))))
emit(f"guards: exact={ge} semantic={gs} differ={gg} / {tot}")
for fk, n, miss in gaps: emit(f"  gap {fk}/{n}: golden-extra {miss}")

emit("\n" + "=" * 66 + "\nPART B — subtask_spec field-level (allow-list / done / M-scaffold presence)\n" + "=" * 66)
a_ok = d_ok = oe_ok = rg_ok = ns = 0; a_bad = []; d_bad = []
for t, c in c_sub.items():
    if t not in g_sub or not isinstance(c, dict): continue
    ns += 1
    ga = set(p["path"].split(".")[-1] for p in g_sub[t]["patch_ops_policy"]["allowed"])
    ca = set(p["path"].split(".")[-1] for p in c["patch_ops_policy"]["allowed"])
    a_ok += ga == ca
    if ga != ca: a_bad.append((t, sorted(ga - ca), sorted(ca - ga)))
    gd = set().union(*[fields_in(x) for x in g_sub[t]["done_when_all"]]) if g_sub[t]["done_when_all"] else set()
    cd = set().union(*[fields_in(x) for x in c["done_when_all"]]) if c["done_when_all"] else set()
    d_ok += gd == cd
    if gd != cd: d_bad.append((t, sorted(gd - cd), sorted(cd - gd)))
    oe_ok += ("on_enter_reset" in g_sub[t]) == ("on_enter_reset" in c)
    rg_ok += ("retest_guard" in g_sub[t]) == ("retest_guard" in c)
emit(f"allow-list match: {a_ok}/{ns}")
for t, m, e in a_bad: emit(f"  {t}: golden-only{m} compiled-only{e}")
emit(f"done_when_all field match: {d_ok}/{ns}")
for t, m, e in d_bad: emit(f"  {t}: golden-only{m} compiled-only{e}")
emit(f"on_enter_reset presence match: {oe_ok}/{ns}    retest_guard presence match: {rg_ok}/{ns}")

emit("\n" + "=" * 66 + "\nPART C — K scan (caveat residue in golden parse_rules)\n" + "=" * 66)
def classify(l):
    l = l.lower()
    if "signal" in l or "status bar" in l or "means nothing" in l: return "K1 excellent=signal"
    if "carefully" in l or "no 'cannot'" in l or "do not set resolved" in l: return "K2 mms-negation"
    if ("'not set'" in l and "apn name" in l) or "is 'broken'" in l: return "K3 apn-sentinel"
    if "mmsc" in l and "not set" in l: return "K4 mmsc-sentinel"
    if "2025-02-25" in l or "strictly before" in l or "contract_end" in l: return "K5 contract-date"
    return None
sites = defaultdict(list)
for t, s in g_sub.items():
    if isinstance(s, dict) and "parse_rules" in s:
        for ln in s["parse_rules"]:
            k = classify(ln)
            if k: sites[k].append(t)
emit(f"caveat lines: {sum(len(v) for v in sites.values())} across {len(sites)} concepts")
for k in sorted(sites): emit(f"  {k:22s} {len(sites[k])} sites: {sites[k]}")

emit("\n" + "=" * 66 + "\nPART D — completeness vs golden_minus_k (target = complete spec, K aside)\n" + "=" * 66)
gmk_p = os.path.join(ROOT, "golden_minus_k", "subtask_spec.json")
if os.path.exists(gmk_p):
    g2 = json.load(open(gmk_p))
    shared = [t for t in c_sub if t in g2 and isinstance(c_sub[t], dict)]
    if shared:
        tool_ok = arg_ok = pr_ok = 0
        for t in shared:
            c, g = c_sub[t], g2[t]
            tool_ok += [a["tool"] for a in c["base_actions"]] == [a["tool"] for a in g["base_actions"]]
            arg_ok += any(a.get("args") for a in c["base_actions"]) == any(a.get("args") for a in g["base_actions"])
            pr_ok += abs(len(c["parse_rules"]) - len(g["parse_rules"])) <= 1
        emit(f"shared subtask types: {len(shared)}")
        emit(f"  base_action tool lists match : {tool_ok}/{len(shared)}")
        emit(f"  args-populated matches golden : {arg_ok}/{len(shared)}")
        emit(f"  parse_rule count within ±1    : {pr_ok}/{len(shared)}")
else:
    emit("(no golden_minus_k/ — skip)")

text = "\n".join(_buf)
print(text)
if REPORT:
    open(REPORT, "w", encoding="utf-8").write(text + "\n")
    print(f"\n-> report written to {os.path.relpath(REPORT, ROOT)}")
