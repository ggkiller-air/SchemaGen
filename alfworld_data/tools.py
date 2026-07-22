"""ALFWorld runtime interface source (distilled from the ESSA harness).

This is the "tool source" analog for the ALFWorld domain: the exact command
vocabulary the executor may emit, the observation regexes the harness parses,
and the runtime hooks that the generated schema must line up with. It is
excerpted from LightWM-teamwork/src/LightWM/env/alfworld/AlfworldObserver.py —
the component that actually gates the agent's state updates at run time.
"""

# ---------------------------------------------------------------------------
# Command vocabulary (the ONLY verbs the environment accepts)
# ---------------------------------------------------------------------------

FULL_ACTION_SPACE = [
    {"action": "inventory",                        "when": "Check your current inventory when needed."},
    {"action": "go to <receptacle>",               "when": "Navigate to a concrete receptacle id."},
    {"action": "open <receptacle>",                "when": "Open a closed receptacle before interacting with contents."},
    {"action": "close <receptacle>",               "when": "Close receptacles only when useful for follow-up actions."},
    {"action": "take <object> from <receptacle>",  "when": "Take a visible concrete object id from a concrete receptacle id."},
    {"action": "move <object> to <receptacle>",    "when": "Place a carried object to a concrete destination receptacle id."},
    {"action": "use <object>",                     "when": "Use a concrete object id (turn on a lamp)."},
    {"action": "heat <object> with <receptacle>",  "when": "Heat an object with a microwave receptacle id."},
    {"action": "clean <object> with <receptacle>", "when": "Clean an object with a sinkbasin receptacle id."},
    {"action": "cool <object> with <receptacle>",  "when": "Cool an object with a fridge receptacle id."},
    {"action": "examine <object>",                 "when": "Examine a concrete object id in place."},
    {"action": "look",                             "when": "Refresh the current observation (safe no-op)."},
]

# Entity ids everywhere: "<name> <N>" (lowercase), e.g. "cabinet 1", "apple 2".
ENTITY_ID_PATTERN = r"\b([a-zA-Z]+)\s+(\d+)\b"

# ---------------------------------------------------------------------------
# Observation patterns the harness parses (VERBATIM regexes from the runtime)
# ---------------------------------------------------------------------------

OBSERVATION_PATTERNS = {
    # -> updates macro task_state.agent_position (lowercased receptacle id)
    "arrival":   r"\bYou arrive at (?:the )?([^\.]+)\.",
    # -> full inventory replacement; "nothing" -> []
    "inventory": r"\bYou are carrying:\s*(.+)$",
    # -> appends the object id to inventory
    "pickup":    r"\bYou pick up the (.+?)(?: from |\.)",
    # -> removes the object id from inventory
    "placement": r"\bYou move the (.+?) to the ",
    # heat / cool / clean confirmations (state-change evidence for those subtasks)
    "heated":    r"\bYou heat the (.+?) using the ",
    "cooled":    r"\bYou cool the (.+?) using the ",
    "cleaned":   r"\bYou clean the (.+?) using the ",
    # lamp confirmation
    "lamp_on":   r"\bYou turn on the (.+?)\.",
    # command failed, state unchanged
    "noop":      r"^Nothing happens\.",
}

# ---------------------------------------------------------------------------
# Runtime harness hooks the schema must line up with
# ---------------------------------------------------------------------------

# The harness copies these macro fields into every subtask's core section each step:
MACRO_FIELDS_IN_SUBTASK_CORE = ["agent_position", "inventory"]

# The harness prefills these memory aliases at subtask start (only if the memory
# section declares them):
MEMORY_PREFILL_ALIASES = {
    "inventory_snapshot": "task_state.inventory",
    "agent_position": "task_state.agent_position",
}

# Evidence gates: the harness REJECTS a patch op unless the paired observation
# evidence is present. Ops on other (subtask_type, path) pairs pass through
# ungated. Schemas that reuse these subtask type + path names get the gating
# for free; schemas that rename them silently lose it.
EVIDENCE_GATES = {
    ("*", "list_remove", "memory.unsearched_receptacle_ids"):
        "requires 'You arrive at' in the observation, or an open action/confirmation",
    ("TAKE_OBJECT", "set", "return.inventory"):
        "requires 'You pick up' in the observation, or action 'inventory' with 'You are carrying:'",
    ("TAKE_OBJECT_SECONDARY", "set", "return.inventory"):
        "same as TAKE_OBJECT",
    ("SEARCH_OBJECT", "set", "return.target_object_location"):
        "value must contain '<target_object> <N>' and observation must contain 'You arrive at'",
    ("SEARCH_OBJ_AND_LIGHT", "set", "return.target_object_location|return.lamp_object_location"):
        "value must contain the respective '<object> <N>' and observation must contain 'You arrive at'",
}

# Extra runtime behaviors keyed on canonical subtask type names:
# - SEARCH_TWO_OBJECT: duplicate writes to return.target_object_location are
#   redirected to return.secondary_object_location; the frontier is auto-pruned.
# - MOVE_OBJECT_TO_RECEP: on return, the moved object is stripped from the
#   macro inventory.
# - TAKE_OBJECT: done is vetoed unless return.inventory contains an id matching
#   '<target_object> <N>'.
CANONICAL_SUBTASK_TYPES = [
    "SEARCH_OBJECT", "SEARCH_OBJ_AND_LIGHT", "SEARCH_TWO_OBJECT",
    "TAKE_OBJECT", "TAKE_OBJECT_SECONDARY", "MOVE_OBJECT_TO_RECEP",
    "HEAT_OBJECT", "COOL_OBJECT", "CLEAN_OBJECT", "USE_LAMP",
]

# Patch ops the state updater may emit (the runtime supports EXACTLY these):
PATCH_OPS = ["set", "list_remove", "list_append_unique"]
# Paths are dot-paths into the subtask state, e.g. "return.target_object_location",
# "memory.unsearched_receptacle_ids". Parent section must exist in the schema.
