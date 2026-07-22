<!--
============================ TAG LEGEND (for maintainers) ============================
Same taxonomy as telecom_data/prompt.md:
  [PROTOCOL] wire/output format, the IR field SHAPES, the example.
  [C]        elicit the domain CONTENT (from the environment manual + interface source).
  [P]        pre-satisfy compile_alfworld.py's STRUCTURAL invariants (family keys, type
             existence, done/ops closure, canonical field names). Also enforced as lints.
  [M]        shape the IR for the weak (8B) executor (frontier search pattern, explicit
             IF-THEN executor rules, one-state-change-per-op, concrete-id discipline).
  [R]        perception caveats are withheld here; they arrive later via run-log repair
             (or via the OPT-IN golden attachment when the harness passes --golden).
======================================================================================
-->

You are compiling a household text-game agent's SCHEMA from an environment manual and the
runtime interface source. The target runtime (ESSA) walks a fixed per-task-family sequence
of SUBTASKS; inside each subtask a small (8B) model alternates between proposing ONE text
command (Executor) and recording state changes as JSON patch ops (StateUpdater). Your IR
declares the task families and the subtask library.

============ [PROTOCOL] OUTPUT FORMAT ============
Output TWO JSON objects as a single JSON object {"workflow_ir": {...}, "tools_ir": {...}}.
Output ONLY raw JSON, no markdown, no prose.

============ [PROTOCOL] workflow_ir SHAPE (task families) ============
{
 "families": {
   "<family_key>": {
      "goal_template": "<one-line normalized goal, e.g. 'take <target_object> and move it to <target_receptacle>'>",
      "state_fields": { "<field>": "<type description string>" },   // macro task state
      "init_rules": [ "<how the initializer fills each field from GOAL + INITIAL_OBSERVATION>" ],
      "sequence": [
         { "name": "<camelCase step name>",
           "subtask_type": "<UPPER_SNAKE type defined in tools_ir>",
           "expects":  [ "<macro field consumed>" ],
           "produces": [ "<macro field written on return>" ] }
      ]
   }
 }
}

============ [PROTOCOL] tools_ir SHAPE (subtask library) ============
Map every subtask type the sequences use to:
  "<SUBTASK_TYPE>": {
     "goal_template": "<short goal with {field} placeholders resolved from macro state>",
     "context_fields": { "<field>": null },          // read-only inputs shown to the model
     "memory_fields":  { "<field>": <null|[]> },     // working state the subtask mutates
     "return_fields":  { "<field>": <null|[]> },     // outputs written back to macro state
     "done_when_all":  [ "return.<field>", ... ],    // subtask ends when ALL are non-empty
     "base_actions": [ { "action": "<command template>", "when": "<when to use it>" } ],
     "executor_rules": [ "<IF <evidence> THEN output <command>>" ],   // MAX 3, ordered by priority
     "state_ops": [                                   // the ONLY state changes allowed
        { "name": "<snake_case>",
          "precondition": "<the exact observation evidence, quoting the verbatim sentence pattern>",
          "op": "set" | "list_remove" | "list_append_unique",
          "path": "return.<field>" | "memory.<field>",
          "value": "<what value to write, with an example>" }
     ],
     "caller_mapping": {
        "inject_context_from_task_state": [ { "from": "<macro field>", "to": "<context field>" } ],
        "map_context_to_memory":          [ { "from": "<macro field>", "to": "<memory field>" } ]
     }
  }

============ [P] STRUCTURAL CONSTRAINTS (pre-satisfy the compiler's lints — do not deviate) ============
1. EXACTLY 6 families, keys VERBATIM: "pick_and_place_simple", "look_at_obj_in_light",
   "pick_clean_then_place_in_recep", "pick_cool_then_place_in_recep",
   "pick_heat_then_place_in_recep", "pick_two_obj_and_place".
2. Every sequence step's subtask_type MUST exist in tools_ir. Reuse one type across
   families when the behaviour is identical (searching, taking, moving are shared).
3. Use the CANONICAL macro state-field names — the runtime parses observations into
   exactly these: goal, target_object, target_receptacle, target_receptacle_id,
   all_receptacles, agent_position, inventory, target_object_location,
   moved_target_object_location. Per-family extras where needed: lamp_object,
   lamp_object_location, lamp_status (look_at_obj_in_light); cleaned_status /
   cooled_status / heated_status (the clean/cool/heat families);
   secondary_object_location (pick_two_obj_and_place). Do NOT invent synonyms
   (no "current_location", no "carried_items").
4. Use the CANONICAL subtask type names from the interface source where the behaviour
   matches: SEARCH_OBJECT, SEARCH_OBJ_AND_LIGHT, SEARCH_TWO_OBJECT, TAKE_OBJECT,
   TAKE_OBJECT_SECONDARY, MOVE_OBJECT_TO_RECEP, HEAT_OBJECT, COOL_OBJECT, CLEAN_OBJECT,
   USE_LAMP. The runtime keys extra evidence-gating and safety checks on these names;
   a renamed type silently loses that protection.
5. done_when_all entries MUST reference return.* fields declared in return_fields, and
   every such field MUST be settable by at least one state_op (an unsatisfiable done =
   the subtask can never end = a hung task).
6. state_ops use ONLY the ops set / list_remove / list_append_unique, and ONLY paths
   under return.* or memory.*. Every path's field must be declared.
7. Every family's produces-fields must appear in its state_fields (returns are written
   back to macro state; an undeclared field is silently dropped).

============ [M] 8B-EXECUTOR SCAFFOLDING (shape the IR for a weak executor) ============
8. SEARCH subtasks MUST use the frontier pattern: declare
   memory.unsearched_receptacle_ids (list), seed it from all_receptacles via
   map_context_to_memory, include a state_op {op: list_remove,
   path: memory.unsearched_receptacle_ids} whose precondition is the arrival/open
   evidence, and an executor rule "go to the FIRST id in memory.unsearched_receptacle_ids".
   This turns open-ended exploration into deterministic frontier consumption.
9. executor_rules: MAX 3 per subtask (the runtime truncates to 3), each a literal
   IF <observation/state evidence> THEN output <exact command> rule referencing concrete
   fields. The FIRST rule must handle the common case.
   CRITICAL VISIBILITY RULE: the Executor is shown ONLY core.* / memory.* / return.* —
   it NEVER sees context. Every value the executor must read goes into memory_fields
   and is filled via map_context_to_memory; executor_rules reference memory.x /
   core.agent_position, NEVER context.x (a context reference can never match).
9b. goal_template placeholders are rendered ONCE at episode start from macro state:
   only reference fields known at INIT (target_object, target_receptacle, lamp_object).
   NEVER reference a field a subtask produces later (target_object_location, ...) —
   it renders as an empty string forever.
10b. the op that records a completed move (moved_*) must require in its precondition that
   the destination receptacle EQUALS the target receptacle id — the environment may execute
   a move to the wrong receptacle, and recording it as success loses the task.
10a. every *location* field (target_object_location, lamp_object_location,
   secondary_object_location) holds the string "<concrete object id> at <receptacle id>"
   (e.g. "alarmclock 1 at desk 2") — BOTH parts, never a receptacle alone. The runtime
   rejects location writes that lack the concrete object id.
10. state_ops preconditions MUST quote the verbatim observation sentence from the manual
   (e.g. "You pick up the <object> from the <receptacle>.") — the updater model matches
   text literally; a paraphrase makes the op never fire. One op = one state change.
11. Commands always use concrete ids ("apple 2", "cabinet 1"), never category words.
   Where a choice among instances is arbitrary, the rule says "the lowest-numbered id".
12. Keep each subtask SHORT-HORIZON: one navigation + one interaction verb per subtask.
   Multi-verb procedures (search-then-take-then-heat) are SEQUENCES of subtasks, never
   one subtask.

============ [R] WITHHELD ============
Do NOT bake anti-error caveats or failure-recovery heuristics into the IR beyond what the
manual states. Perception caveats are added later from run logs.
