"""
Feature classifier for PCB CAM MVP.

This module classifies input geometry into three classes according to the rules:

- CLASS A: tracks_xy + silkscreen_xy
- CLASS B: holes_xy
- CLASS C: pads_xy

Primary API:
- classify_features(tracks_xy, pads_xy, silkscreen_xy, holes_xy) -> dict

Returned structure (example):
{
  'class_a': { 'type': 'A', 'description': 'tracks and silkscreen', 'count': N, 'features': [ ... ]},
  'class_b': { 'type': 'B', 'description': 'holes', 'count': M, 'features': [ ... ]},
  'class_c': { 'type': 'C', 'description': 'pads', 'count': K, 'features': [ ... ]},
}

Each feature is a dict with keys: id, kind, coords, bbox, centroid
"""

from typing import List, Tuple, Dict, Any
import logging

logger = logging.getLogger(__name__)

XY = Tuple[float, float]
Polyline = List[XY]
Feature = Dict[str, Any]


def _bbox(coords: List[XY]) -> Tuple[float, float, float, float]:
    """Compute a simple bounding box (minx, miny, maxx, maxy)."""
    if not coords:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return (min(xs), min(ys), max(xs), max(ys))


def _centroid(coords: List[XY]) -> XY:
    """Compute a simple centroid as the average of points."""
    if not coords:
        return (0.0, 0.0)
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def _make_feature(prefix: str, idx: int, kind: str, coords: List[XY]) -> Feature:
    """Create a standardized feature dict with id, kind, coords, bbox, centroid."""
    fid = f"{prefix}-{idx:04d}"
    bb = _bbox(coords)
    cent = _centroid(coords)
    return {
        "id": fid,
        "kind": kind,
        "coords": coords,
        "bbox": bb,
        "centroid": cent,
    }


def classify_features(
    tracks_xy: List[Polyline],
    pads_xy: List[Polyline],
    silkscreen_xy: List[Polyline],
    holes_xy: List[XY],
    ) -> Dict[str, Dict[str, Any]]:
    """Classify the provided geometry into three classes.

    Args:
      tracks_xy: list of polylines representing traces
      pads_xy: list of polygons or point-like pads
      silkscreen_xy: list of silkscreen polylines/polygons
      holes_xy: list of (x,y) drill centers

    Returns:
      A dict with keys 'class_a', 'class_b', 'class_c' each containing a
      structured dict with metadata and a `features` list.
    """
    features_a: List[Feature] = []
    features_b: List[Feature] = []
    features_c: List[Feature] = []

    # CLASS A: tracks and silkscreen
    idx = 1
    for t in tracks_xy:
        features_a.append(_make_feature("A", idx, "track", t))
        idx += 1

    for s in silkscreen_xy:
        features_a.append(_make_feature("A", idx, "silkscreen", s))
        idx += 1

    # CLASS B: holes
    idx = 1
    for h in holes_xy:
        # ensure each hole is represented as a single-point coords list
        coords = [h] if isinstance(h, tuple) and len(h) == 2 else list(h)
        features_b.append(_make_feature("B", idx, "hole", coords))
        idx += 1

    # CLASS C: pads
    idx = 1
    for p in pads_xy:
        features_c.append(_make_feature("C", idx, "pad", p))
        idx += 1

    class_a = {
        "type": "A",
        "description": "tracks and silkscreen",
        "count": len(features_a),
        "features": features_a,
    }

    class_b = {
        "type": "B",
        "description": "holes",
        "count": len(features_b),
        "features": features_b,
    }

    class_c = {
        "type": "C",
        "description": "pads",
        "count": len(features_c),
        "features": features_c,
    }

    logger.debug("Classification results: A=%d B=%d C=%d", len(features_a), len(features_b), len(features_c))

    return {
        "class_a": class_a,
        "class_b": class_b,
        "class_c": class_c,
    }


if __name__ == "__main__":
    # Lightweight smoke test / demonstration
    sample_tracks = [[(0, 0), (1, 1)], [(2, 2), (3, 3)]]
    sample_pads = [[(10, 10), (10, 11), (11, 11), (11, 10)]]
    sample_silk = [[(5, 5), (6, 6)]]
    sample_holes = [(7, 7), (8, 8)]

    out = classify_features(sample_tracks, sample_pads, sample_silk, sample_holes)
    print("Class A count:", out["class_a"]["count"])  # expected 3
    print("Class B count:", out["class_b"]["count"])  # expected 2
    print("Class C count:", out["class_c"]["count"])  # expected 1
