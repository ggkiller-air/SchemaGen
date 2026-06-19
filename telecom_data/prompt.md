<!--
============================ TAG LEGEND (for maintainers) ============================
Each rule below is tagged by the ROLE it plays. The tags are also sent to the model (they
clarify intent and cost only a few tokens). They map onto the same C/P/M/R taxonomy the
compiler uses, plus one prompt-only layer:

  [PROTOCOL] pure prompt rules — wire/output format, the IR field SHAPES, the example.
             Not C/P/M/R; this is "how to talk to me", not schema semantics.
  [C]        elicit the domain CONTENT (what to derive from the doc + tool source).
  [P]        pre-satisfy the compiler's STRUCTURAL invariants (families≡routing keys,
             fixed phase keys, >=1 tool/node, canonical type & field names). Also enforced
             as compiler lints — the prompt just front-runs them.
  [M]        shape the IR for the weak (8B) executor (one tool/node, explicit two-branch
             mappings, fix = action+retest). Compiler turns these into M scaffolding.
  [R]        hazard handling: only FLAG perception traps (vocab_collision/sentinel); do NOT
             bake anti-error caveats into the IR. R is withheld here and injected later by
             run-log repair — never in this prompt.
======================================================================================
-->

You are compiling a tool-using diagnostic agent's SCHEMA from a support workflow document
and the tool source.

============ [PROTOCOL] OUTPUT FORMAT ============
Output TWO JSON objects as a single JSON object {"workflow_ir": {...}, "tools_ir": {...}}.
Output ONLY raw JSON, no markdown, no prose.

============ [PROTOCOL] tools_ir SHAPE ============
Map every tool the workflow uses to:
  "<tool_name>": {
     "kind": "device" | "backend",
     "args": [ ...param names... ],
     "returns": "<the literal return-string FORMAT as seen in the source>",
     "sets": { "<state_field>": "<how to map the tool output to that field>" }
     // OPTIONAL diagnostics you may add when you SEE them in the source:
     // "vocab_collision": [ "...note if a word like 'Excellent' appears with a DIFFERENT
     //     meaning in another tool's output..." ]
     // "sentinel": [ "...note magic 'broken'/'Not Set'/None values that mean failure..." ]
  }
[M] "sets" mappings MUST be EXPLICIT (a small model reads them literally): boolean fields give
BOTH branches + the literal output label, e.g. "from 'Airplane Mode: ON/OFF' line: ON->true,
OFF->false"; enum fields give the full domain, e.g. "from 'Cellular Connection: <v>': one of
connected|no_service|searching". NEVER write a terse one-branch mapping.
[C] CANONICAL ENUM VALUES — when a return string is built from an Enum's `.value` in the source
(e.g. `f"...: {pref.value}"`), the value the executor sees is the enum's RAW value token, NOT a
prettified label. Map to that exact token and use it verbatim in every trigger/guard. Resolve the
Enum in the source — do NOT guess a display form. The two that bite:
  - network_mode: the tool emits/accepts '2g_only' | '3g_only' | '4g_only' | '4g_5g_preferred'
    (lowercase, underscores). NEVER '2G only' / '4G/5G preferred'. The fix target is '4g_5g_preferred'.
  - speed_test: map the run_speed_test '(<Desc>)' word to the LOWERCASE enum word
    ('excellent' | 'good' | 'fair' | 'poor' | 'very poor'); 'No Connection' -> 'no connection'.
  Other enum domains: sim_status active|missing|locked_pin|locked_puk; service_status
  connected|no_service|searching. Compare against these exact tokens (e.g. speed_test == 'excellent',
  NOT 'Excellent'); a casing/format mismatch makes the guard silently always-true/never-true.

============ [PROTOCOL] workflow_ir SHAPE ============
{
 "phases": { "<phase_key>": [ "<node_name>", ... ] },   // ordered node lists
 "phase_precond": { "<phase_key>": <null | "task_state.<f> == <v>"> },
 "families": {
    "<family_key>": { "goal_field": "<success-metric field>", "goal_value": <target>,  // [P] the
                      //   diagnostic field + value that means SOLVED (like the example's heating/on),
                      //   NOT the routing label. See constraint #1 for the exact per-family pair.
                      "phases": [ "<phase_key>", ... ],   // include-composition, in order
                      "terminal": "<node_name>",
                      "escalate_tail": true }             // optional
 },
 "nodes": {
   "<node_name>": {
      "type": "<UPPER_SNAKE subtask type>",   // SHARED across families if same behaviour
      "tools": [ "<tool>", ... ],             // [M] ONE tool per node where possible; a fix may
                                              //     list its action tool then its retest tool
      "writes": [ "<state_field>", ... ],     // first = PRIMARY field; list ONLY fields this node's
                                              //   ROLE owns, NOT every field its tool can emit (see #6)
      "trigger": "task_state.<...>",          // [C] the LOCAL 'If <cond>' branch condition; "" if none
      "fix": true,            // [M] optional: node applies a remediation then (maybe) retests
      "terminal": true,       // optional: final verify node of a family
      "no_resolved_prefix": true,  // optional: for the identify/resolve setup nodes only
      "extra_precond": "task_state.<...>"      // optional extra guard atom
   }
 }
}

============ [P] STRUCTURAL CONSTRAINTS (pre-satisfy the compiler's invariants — do not deviate) ============
1. EXACTLY 3 families, keys VERBATIM: "no_service", "mobile_data", "mms".
   goal_field/goal_value is the SUCCESS METRIC (the diagnostic field whose target value means the
   issue is fixed) — NOT the routing label "no_service"/"mobile_data"/"mms", and NOT a "goal" field:
   - no_service  : goal_field="service_status", goal_value="connected"; phases [prefix, path1]
   - mobile_data : goal_field="speed_test",     goal_value="excellent"; phases [prefix, path1, path2_1, path2_2]
     (MUST cover BOTH Path 2.1 "unavailable" AND Path 2.2 "slow" — the harness routes ALL data issues
     to ONE family by prefix; do NOT split)
   - mms         : goal_field="can_send_mms",   goal_value=true;        phases [prefix, path1, path2_1, path3own]
2. Phase keys EXACTLY: prefix, path1, path2_1, path2_2, path3own. phase_precond: prefix/path1=null,
   path2_1="task_state.service_status == 'connected'", path2_2 & path3own =
   "task_state.service_status == 'connected' and task_state.speed_test != null".
3. Every node MUST have >=1 tool. NO tool-less "branch" nodes (e.g. "is the user traveling?" is NOT
   a node — use the ticket field is_abroad inside the relevant fix's trigger).
4. Use ONLY these CANONICAL subtask TYPE names (each maps to one workflow step):
   IDENTIFY_CUSTOMER, RESOLVE_LINE, CHECK_SERVICE, FIX_AIRPLANE, FIX_SIM, CHECK_APN, FIX_APN,
   CHECK_SUSPENSION, FIND_BILL, REQUEST_PAYMENT, MAKE_PAYMENT, RESUME_LINE, REBOOT_SERVICE,
   DIAGNOSE_DATA, CHECK_NETWORK_STATUS, FIX_ROAMING_DEVICE, FIX_LINE_ROAMING, FIX_MOBILE_DATA,
   CHECK_DATA_USAGE, FIX_DATA_USAGE, CHECK_DATA_SAVER, FIX_DATA_SAVER, CHECK_NETWORK_MODE,
   FIX_NETWORK_MODE, CHECK_VPN, FIX_VPN, CHECK_WIFI_CALLING, FIX_WIFI_CALLING, CHECK_MMS_PERMS,
   FIX_STORAGE_PERM, FIX_SMS_PERM, CHECK_APN_MMS, RESET_APN_MMS, REBOOT_MMS, RETEST_MMS,
   FIX_NETWORK_MODE_MMS, VERIFY_SERVICE, VERIFY_SPEED, VERIFY_MMS, ESCALATE.
   There MUST be a node literally named "escalate" of type ESCALATE for the escalate tail. Its
   `trigger` lists ONLY genuinely UNRECOVERABLE conditions that REQUIRE a human — i.e. sim_status ==
   'locked_pin', sim_status == 'locked_puk', contract_ended == true. Do NOT put "not yet at goal"
   conditions in it (service_status != 'connected', speed_test != 'excellent', can_send_mms == false,
   data_available == false): those mean "keep applying fixes", and including them makes escalate fire
   on every still-in-progress task (a wrongful transfer). Escalation is a last resort for the
   un-fixable, not a catch-all.
5. Use ONLY these CANONICAL state-field names. Diagnostic/phase (from tool output): service_status,
   sim_status, airplane_mode, apn_broken, line_suspended, contract_ended, overdue_bill_id,
   payment_requested, bill_paid, speed_test, data_available, roaming_enabled_device,
   line_roaming_enabled, mobile_data_enabled, data_usage_exceeded, data_saver_on, network_mode,
   vpn_active, wifi_calling_on, mms_storage_perm, mms_sms_perm, mmsc_url_present, apn_rebooted,
   can_send_mms, customer_id, candidate_line_ids, line_id, escalated. Ticket-init (from ticket, not
   tools): goal, customer_name, phone_number, is_abroad, pay_allowed, refuel_allowed, refuel_gb.
6. WRITES DISCIPLINE — each node's `writes` is ONLY the field(s) its ROLE owns, even when its tool
   emits many. The compiler derives the allow-list AND done_when_all from `writes`; an over-broad
   `writes` makes done require fields that may be absent in that node's reachable states -> the
   subtask never completes (loops/timeouts). check_network_status reports service AND data fields,
   but each is owned by exactly ONE node:
   - CHECK_SERVICE (path1) writes: service_status, airplane_mode, sim_status. (NOT mobile_data_enabled,
     roaming_enabled_device, network_mode — those are read later, by the path-2 diagnostics below.)
   - CHECK_NETWORK_STATUS (path2_1) writes: mobile_data_enabled, roaming_enabled_device.
   - CHECK_NETWORK_MODE (path2_2) writes: network_mode (the '*_only'/'4g_5g_preferred' preference).
   - IDENTIFY_CUSTOMER writes: customer_id, candidate_line_ids (get_customer_by_phone PRODUCES the
     line_ids list; the resolver consumes it — so it must be written here, not dropped).
   - RESOLVE_LINE writes: line_id, candidate_line_ids (it WALKS that list one id/step, so it MUST
     rewrite candidate_line_ids). line_suspended / contract_ended / line_roaming_enabled are owned by
     CHECK_SUSPENSION, not RESOLVE_LINE.
   - A fix's `writes`: its toggled field FIRST, then the retest metric it re-measures
     (service_status / speed_test / can_send_mms). Don't list fields the fix doesn't itself produce.

============ [C] DOMAIN CONTENT TO DERIVE ============
- Derive every node, its tools, writes, and `trigger`, and every tools_ir `returns`/`sets`
  mapping, straight from the workflow document + the tool source. Do not invent fields/tools.
- Every diagnostic 'If X' in the doc becomes a node with a matching `trigger`.
- Compose families by the doc's "Follow Path N first" / "Use Path N steps" cross-references.
- path1 INCLUDES the line-suspension -> overdue-bill -> payment -> resume subtree (the workflow's
  Step 1.4 defers this to the MAIN POLICY document): read it from the main policy. Payment only
  when the ticket authorizes it (gate on pay_allowed in the trigger); a line whose contract has
  ended cannot be resumed even after payment (escalate). Reuse the SAME node for steps shared
  between families (camelCase node names).

============ [M] WEAK-MODEL SHAPING ============
- Split any multi-tool step into one tool per node (the executor is a small model and loops on
  multi-tool subtasks). A remediation node is marked `fix: true` and lists its action tool then
  its retest tool.
- DEFERRED-effect fixes are SINGLE-tool actions — do NOT bundle a retest. If a fix's effect lands
  only after a reboot (e.g. reset_apn_settings: "APN settings will reset at reboot" -> its field is
  unchanged until a reboot), its own retest can never succeed in that node (the trigger never clears,
  so the executor re-fires the action forever). Emit it as a lone action tool and let the dedicated
  REBOOT_* + RETEST_* nodes apply and confirm. (Applies to RESET_APN_MMS: tool reset_apn_settings
  only; REBOOT_MMS reboots, RETEST_MMS re-checks can_send_mms.)
- (see also the [M] explicit-mapping rule under tools_ir SHAPE.)

============ [R] HAZARD HANDLING (flag only — do NOT bake in) ============
Do NOT add anti-error / disambiguation CAVEATS to any field mapping (e.g. "Excellent here is
signal not speed", "watch out for the word cannot"). Put any such hazard ONLY as a short note
under tools_ir "vocab_collision"/"sentinel". The `sets` mappings stay EXPLICIT (both branches,
per the tools_ir shape) but carry NO warnings. (These caveats are injected later by run-log
repair, never here.)

============ [PROTOCOL] FORMAT EXAMPLE (unrelated domain — a smart thermostat) ============
{"workflow_ir":{
  "phases":{"prefix":["identifyUnit"],"path1":["checkPower","fixBattery"]},
  "phase_precond":{"prefix":null,"path1":null},
  "families":{"no_heat":{"goal_field":"heating","goal_value":"on","phases":["prefix","path1"],"terminal":"verifyHeat"}},
  "nodes":{
    "identifyUnit":{"type":"IDENTIFY_UNIT","tools":["get_unit"],"writes":["unit_id"],"trigger":"task_state.unit_id == null","no_resolved_prefix":true},
    "checkPower":{"type":"CHECK_POWER","tools":["read_power"],"writes":["battery_low"],"trigger":"task_state.battery_low == null"},
    "fixBattery":{"type":"FIX_BATTERY","tools":["swap_battery","read_power"],"writes":["battery_low","heating"],"trigger":"task_state.battery_low == true","fix":true},
    "verifyHeat":{"type":"VERIFY_HEAT","tools":["read_power"],"writes":["heating"],"trigger":"","terminal":true}}},
 "tools_ir":{
  "get_unit":{"kind":"backend","args":["serial"],"returns":"Unit object","sets":{"unit_id":"Unit.id"}},
  "read_power":{"kind":"device","args":[],"returns":"Battery: LOW/OK | Heating: on/off","sets":{"battery_low":"from 'Battery: LOW/OK': LOW->true, OK->false","heating":"from 'Heating: on/off': on|off"}},
  "swap_battery":{"kind":"device","args":[],"returns":"Battery swapped.","sets":{"battery_low":"false"}}}}
