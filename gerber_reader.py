"""
Gerber + Excellon reader (rewritten to use pcb-tools)

This module uses pcb-tools (https://pypi.org/project/pcb-tools/) APIs:
- from gerber import load_layer
- from gerber.excellon import read as read_excellon

It parses:
- Copper Gerber (top only) -> extracts trace polylines and flashed pads
- Drill file (Excellon or X2-style Gerber drill layer) -> extracts hole centers
- Silkscreen Gerber (optional) -> extracts stroke polylines

Outputs geometry in absolute XY millimeters and returns the same
data structure used by the rest of the CAM pipeline:

{
  "tracks_xy":      List[List[(x,y)]],  # polylines for traces
  "pads_xy":        List[List[(x,y)]],  # polygon exterior coords for pads
  "silkscreen_xy":  List[List[(x,y)]],  # polylines for silk strokes
  "holes_xy":       List[(x,y)],        # list of drill centers
}
"""

from typing import List, Tuple, Dict, Optional
import logging
import math

from pathlib import Path

# geometry helpers
from shapely.geometry import LineString, Polygon, Point
from shapely.geometry.base import BaseGeometry
from shapely.geometry import mapping

# Use pcb-tools APIs directly (expects package `gerber` from pcb-tools)
import builtins

# Python 3.14 compatibility patch (top-level, persistent)
# pcb-tools 0.1.6 internally uses open(filename, 'rU'), which is removed in
# Python 3.14. Apply a minimal, local monkey-patch at import time so that any
# code (including library internals) calling open(..., 'rU') will instead use
# mode 'r'. This patch is intentionally persistent for the lifetime of the
# process and does not modify site-packages.
__original_open = builtins.open

def __patched_open(file, mode='r', *args, **kwargs):
    if mode == 'rU':
        mode = 'r'
    return __original_open(file, mode, *args, **kwargs)

builtins.open = __patched_open

from gerber import load_layer
from gerber.excellon import read as read_excellon

logger = logging.getLogger(__name__)

XY = Tuple[float, float]
Polyline = List[XY]


def _geom_to_polyline(geom: BaseGeometry) -> Polyline:
    """Return a polyline representation (list of (x, y)) for common Shapely geometries."""
    if geom is None:
        return []
    if isinstance(geom, LineString):
        return [(float(x), float(y)) for x, y in geom.coords]
    if isinstance(geom, Polygon):
        # return exterior ring
        return [(float(x), float(y)) for x, y in geom.exterior.coords]
    if isinstance(geom, Point):
        return [(float(geom.x), float(geom.y))]
    # Generic fallback: try to extract coordinates
    try:
        geo = mapping(geom)
        coords = geo.get("coordinates", [])
        result: List[XY] = []

        def _extract(c):
            if not c:
                return
            if isinstance(c[0], (float, int)):
                result.append((float(c[0]), float(c[1])))
            else:
                for sub in c:
                    _extract(sub)

        _extract(coords)
        return result
    except Exception:
        return []


def _get_unit_scale_from_layer(layer) -> float:
    """Return scale factor to convert layer coordinates to millimeters.

    Returns 1.0 for mm, 25.4 for inches. If unknown, assume mm.
    """
    try:
        # pcb-tools may store units in different places; try common ones
        unit = None
        for attr in ("units", "unit", "unit_type"):
            if hasattr(layer, attr):
                unit = getattr(layer, attr)
                break
        if unit is None and hasattr(layer, "meta"):
            unit = layer.meta.get("units") if isinstance(layer.meta, dict) else None
        if unit is None:
            return 1.0
        unit_str = str(unit).lower()
        if "in" in unit_str:
            return 25.4
        return 1.0
    except Exception:
        return 1.0


def _get_unit_scale_from_excellon(ex) -> float:
    """Return scale factor for an Excellon object (inches -> mm)."""
    try:
        unit = None
        if hasattr(ex, "units"):
            unit = ex.units
        elif hasattr(ex, "unit"):
            unit = ex.unit
        elif hasattr(ex, "meta") and isinstance(ex.meta, dict):
            unit = ex.meta.get("units")
        if unit is None:
            return 1.0
        unit_str = str(unit).lower()
        if "in" in unit_str:
            return 25.4
        return 1.0
    except Exception:
        return 1.0


def _parse_gerber_layer(path: str) -> (List[Polyline], List[Polyline]):
    """Parse a Gerber layer using pcb-tools load_layer.

    Returns:
      (tracks, pads)
      - tracks: list of polylines (LineString-like primitives)
      - pads: list of polygon exterior coords (from flashed apertures)
    """
    layer = load_layer(path)
    scale = _get_unit_scale_from_layer(layer)

    tracks: List[Polyline] = []
    pads: List[Polyline] = []

    # pcb-tools often provides primitives via 'primitives' attribute
    primitives = getattr(layer, "primitives", None)
    if primitives is None:
        # Some versions expose a .items or .elements; fall back to iterable
        primitives = list(layer)

    for prim in primitives:
        geom = None
        # Preferred: primitives that can convert to shapely
        if hasattr(prim, "to_shapely"):
            try:
                geom = prim.to_shapely()
            except Exception:
                geom = None

        # Fallbacks for common primitives
        if geom is None:
            # Some primitives expose .points
            if hasattr(prim, "points"):
                pts = getattr(prim, "points") or []
                if len(pts) == 1:
                    geom = Point(pts[0])
                else:
                    try:
                        geom = LineString(pts)
                    except Exception:
                        geom = None
            # Others expose polygon attribute
            elif hasattr(prim, "polygon"):
                try:
                    geom = Polygon(getattr(prim, "polygon"))
                except Exception:
                    geom = None
            # Try bounding or flash position attributes
            elif hasattr(prim, "position"):
                try:
                    pos = getattr(prim, "position")
                    geom = Point(pos)
                except Exception:
                    geom = None

        if geom is None:
            # skip unknown primitive
            continue

        # Convert and scale coordinates to mm
        # Use shapely mapping to iterate coordinates safely
        if isinstance(geom, Polygon):
            poly = _geom_to_polyline(geom)
            if poly:
                scaled = [(x * scale, y * scale) for x, y in poly]
                pads.append(scaled)
        elif isinstance(geom, LineString):
            line = _geom_to_polyline(geom)
            if line:
                scaled = [(x * scale, y * scale) for x, y in line]
                tracks.append(scaled)
        elif isinstance(geom, Point):
            # treat single points as pads (flashes)
            pt = _geom_to_polyline(geom)
            if pt:
                scaled = [(x * scale, y * scale) for x, y in pt]
                pads.append(scaled)
        else:
            # generic fallback: treat as polyline
            coords = _geom_to_polyline(geom)
            if coords:
                scaled = [(x * scale, y * scale) for x, y in coords]
                tracks.append(scaled)

    return tracks, pads


def _parse_excellon_drill(path: str) -> List[XY]:
    """Parse Excellon drill file using pcb-tools read_excellon().

    Supports:
      - native Excellon files (e.g., .drl, .txt)
      - If the 'drill' input is a Gerber X2 drill layer (*.gbr with PTH/NPTH in name),
        parse it as a Gerber layer and extract flashed points (center of flashes).

    Returns list of (x_mm, y_mm) tuples.
    """
    p = Path(path)
    name = p.name.lower()

    # If this looks like a Gerber X2 drill layer (e.g., *-PTH-drl.gbr), parse as Gerber
    if p.suffix.lower() in (".gbr", ".gerber") and ("pth" in name or "npth" in name) and "drl" in name:
        logger.debug("Drill path appears to be X2 Gerber drill layer; parsing as gerber: %s", path)
        # Extract flash centers from the gerber layer
        tracks, pads = _parse_gerber_layer(path)
        # For drill layer, pads correspond to flashed drills — take their centroids
        holes: List[XY] = []
        for poly in pads:
            if not poly:
                continue
            # compute simple centroid (average of polygon points)
            xs = [pt[0] for pt in poly]
            ys = [pt[1] for pt in poly]
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)
            holes.append((cx, cy))
        return holes

    # Otherwise try to read as Excellon
    try:
        ex = read_excellon(path)
        scale = _get_unit_scale_from_excellon(ex)
        holes: List[XY] = []

        # pcb-tools Excellon objects vary; try several common attributes
        # Common: ex.holes -> list of (x, y) or point-like objects
        if hasattr(ex, "holes") and getattr(ex, "holes") is not None:
            for h in ex.holes:
                # h may be a tuple or an object with x,y
                if isinstance(h, (tuple, list)) and len(h) >= 2:
                    x, y = float(h[0]) * scale, float(h[1]) * scale
                    holes.append((x, y))
                elif hasattr(h, "position"):
                    x, y = h.position
                    holes.append((float(x) * scale, float(y) * scale))
                elif hasattr(h, "x") and hasattr(h, "y"):
                    holes.append((float(h.x) * scale, float(h.y) * scale))
        # Another common API: ex.tools (mapping of tool->holes)
        elif hasattr(ex, "tools") and getattr(ex, "tools") is not None:
            # iterate hole positions in tools
            for t in ex.tools.values():
                try:
                    for pos in getattr(t, "holes", []) or []:
                        if isinstance(pos, (tuple, list)) and len(pos) >= 2:
                            x, y = float(pos[0]) * scale, float(pos[1]) * scale
                            holes.append((x, y))
                except Exception:
                    continue

        # Some versions provide drills as features (ex.drills)
        elif hasattr(ex, "drills") and getattr(ex, "drills") is not None:
            for d in ex.drills:
                if isinstance(d, (tuple, list)) and len(d) >= 2:
                    holes.append((float(d[0]) * scale, float(d[1]) * scale))
                elif hasattr(d, "position"):
                    x, y = d.position
                    holes.append((float(x) * scale, float(y) * scale))

        # Fallback: attempt to parse text coordinates directly (simple regex)
        if not holes:
            logger.debug("No holes found via Excellon API; falling back to regex coordinate parse")
            import re
            text = Path(path).read_text(encoding="utf-8", errors="ignore")
            pattern = re.compile(r"[Xx](-?\d*\.?\d+)[Yy](-?\d*\.?\d+)")
            for m in pattern.finditer(text):
                try:
                    x = float(m.group(1)) * 1.0
                    y = float(m.group(2)) * 1.0
                    holes.append((x, y))
                except Exception:
                    continue

        # Ensure values are floats and in mm (scale already applied)
        cleaned: List[XY] = []
        for x, y in holes:
            cleaned.append((float(x), float(y)))
        return cleaned

    except Exception as e:
        # Last resort: attempt naive coordinate regex parse
        logger.debug("Excellon parsing failed (%s); falling back to regex parsing", e)
        import re
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
        pattern = re.compile(r"[Xx](-?\d*\.?\d+)[Yy](-?\d*\.?\d+)")
        holes: List[XY] = []
        for m in pattern.finditer(text):
            try:
                x = float(m.group(1))
                y = float(m.group(2))
                holes.append((x, y))
            except Exception:
                continue
        return holes


def read_gerber_project(copper_path: str, drill_path: Optional[str] = None, silkscreen_path: Optional[str] = None) -> Dict[str, object]:
    """High-level reader that returns only XY geometry in mm.

    Arguments:
      - copper_path: path to copper Gerber file (required)
      - drill_path: path to drill Excellon OR X2-style Gerber drill (optional)
      - silkscreen_path: path to silkscreen Gerber (optional)

    Returns:
      {
        "tracks_xy": List[List[(x,y)]],
        "pads_xy": List[List[(x,y)]],
        "silkscreen_xy": List[List[(x,y)]],
        "holes_xy": List[(x,y)]
      }
    """
    # Validate required input
    if not copper_path:
        raise ValueError("No copper file path provided to read_gerber_project")

    # Parse copper top layer (tracks and pads)
    logger.debug("Parsing copper layer: %s", copper_path)
    tracks_xy, pads_xy = _parse_gerber_layer(copper_path)

    # Parse silkscreen if provided
    silkscreen_xy: List[Polyline] = []
    if silkscreen_path:
        logger.debug("Parsing silkscreen layer: %s", silkscreen_path)
        s_tracks, s_pads = _parse_gerber_layer(silkscreen_path)
        # Silkscreen often contains strokes; include both strokes and small fills
        silkscreen_xy.extend(s_tracks)
        silkscreen_xy.extend(s_pads)

    # Parse drill file if provided (Excellon or X2 Gerber drill)
    holes_xy: List[XY] = []
    if drill_path:
        logger.debug("Parsing drill file: %s", drill_path)
        holes_xy = _parse_excellon_drill(drill_path)
    else:
        logger.debug("No drill path provided; skipping drill parsing")

    # Final returned structure follows the original interface expectations
    return {
        "tracks_xy": tracks_xy,
        "pads_xy": pads_xy,
        "silkscreen_xy": silkscreen_xy,
        "holes_xy": holes_xy,
    }


if __name__ == "__main__":
    # Very small interactive demo / smoke-check (won't run without sample files)
    import argparse

    ap = argparse.ArgumentParser(description="Gerber reader smoke-check")
    ap.add_argument("--copper", required=True)
    ap.add_argument("--drill", required=False)
    ap.add_argument("--silks", required=False)
    args = ap.parse_args()

    res = read_gerber_project(args.copper, args.drill, args.silks)
    print("tracks:", len(res["tracks_xy"]))
    print("pads:", len(res["pads_xy"]))
    print("silks:", len(res["silkscreen_xy"]))
    print("holes:", len(res["holes_xy"]))