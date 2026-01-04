"""
Process sequencer for PCB CAM MVP.

Implements a fixed, unconditional manufacturing sequence (no optimization):

1. Class A -> Ink
2. Tool change
3. Class B -> Drill
4. Tool change
5. Class C -> Ink

API:
- create_process_plan(class_a, class_b, class_c) -> List[dict]

Each plan item is a dict with keys: step, name, class, action, features

This module intentionally contains no conditionals or sequencing logic beyond the
fixed sequence required for the MVP.
"""

from typing import List, Dict, Any


def create_process_plan(
    class_a: Dict[str, Any],
    class_b: Dict[str, Any],
    class_c: Dict[str, Any],
    has_drill: bool = True,
    has_silkscreen: bool = True,
) -> List[Dict[str, Any]]:
    """Create a conditional process plan based on which layers are available.

    Rules applied:
    - If has_silkscreen is False: Class A features will be taken from class_a but
      any feature with kind 'silkscreen' will be excluded.
    - If has_drill is False: do not include Drill steps nor Class B nor Class C.
    - Class C (pads) is included ONLY when has_drill is True.

    Args:
      class_a, class_b, class_c: classification dictionaries produced by the classifier
      has_drill: whether drilling is available
      has_silkscreen: whether silkscreen is available

    Returns:
      A list of ordered steps (each a dict) representing the manufacturing plan.
    """
    plan: List[Dict[str, Any]] = []
    step_no = 1

    # Prepare Class A features: optionally filter out silkscreen features
    a_features = []
    for f in class_a.get("features", []):
        if not has_silkscreen and f.get("kind") == "silkscreen":
            continue
        a_features.append(f)

    # Add Class A ink step if there are features
    if a_features:
        plan.append({
            "step": step_no,
            "name": "Ink Class A",
            "class": "A",
            "action": "Ink",
            "features": a_features,
        })
        step_no += 1

    # Add Drill (Class B) if drilling is available and there are hole features
    b_features = class_b.get("features", []) if has_drill else []
    if has_drill and b_features:
        # Tool change before drilling
        plan.append({
            "step": step_no,
            "name": "Tool Change",
            "class": None,
            "action": "ToolChange",
            "features": [],
        })
        step_no += 1

        plan.append({
            "step": step_no,
            "name": "Drill Class B",
            "class": "B",
            "action": "Drill",
            "features": b_features,
        })
        step_no += 1

    # Add Class C (pads) only if drilling exists and class_c has features
    c_features = class_c.get("features", []) if has_drill else []
    if has_drill and c_features:
        # Tool change before ink for pads
        plan.append({
            "step": step_no,
            "name": "Tool Change",
            "class": None,
            "action": "ToolChange",
            "features": [],
        })
        step_no += 1

        plan.append({
            "step": step_no,
            "name": "Ink Class C",
            "class": "C",
            "action": "Ink",
            "features": c_features,
        })
        step_no += 1

    return plan


if __name__ == "__main__":
    # Simple demonstration using minimal sample data
    sample_a = {"features": [{"id": "A-0001", "kind": "track", "coords": [(0, 0), (1, 1)]}, {"id": "A-0002", "kind": "silkscreen", "coords": [(2,2),(3,3)]}]}
    sample_b = {"features": [{"id": "B-0001", "kind": "hole", "coords": [(2, 2)]}]}
    sample_c = {"features": [{"id": "C-0001", "kind": "pad", "coords": [(3, 3), (3, 4), (4, 4), (4, 3)]}]}

    plan = create_process_plan(sample_a, sample_b, sample_c, has_drill=True, has_silkscreen=False)
    for step in plan:
        print(f"{step['step']}: {step['name']} -> action={step['action']} features={len(step['features'])}")
