"""
Main CLI for the PCB CAM MVP (FINAL CORRECTED VERSION)

- User selects a Gerber ZIP via file dialog
- ZIP is scanned automatically
- Copper / Silkscreen / Drill files are detected
- Invalid or incomplete ZIPs are rejected safely
- G-code is generated only if data is valid
"""

import argparse
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))

try:
    import yaml
except Exception:
    yaml = None

import gerber_reader
import feature_classifier
import process_sequencer
import gcode_writer

logger = logging.getLogger(__name__)


# ---------------- CONFIG ---------------- #

def load_config(path: str) -> dict:
    if path and Path(path).exists() and yaml is not None:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def merge_overrides(cfg: dict, pressure=None, rpm=None) -> dict:
    cfg = dict(cfg)
    if pressure is not None:
        cfg["pressure_value"] = float(pressure)
    if rpm is not None:
        cfg["rpm"] = float(rpm)
    return cfg


# ---------------- FILE DIALOG ---------------- #

def ask_zip_file():
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        print("ERROR: tkinter not available. Please run with --zip <file.zip>")
        sys.exit(1)

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)

    zip_path = filedialog.askopenfilename(
        title="Select Gerber ZIP file",
        filetypes=[("ZIP files", "*.zip")]
    )
    root.destroy()

    if not zip_path:
        print("ERROR: No ZIP selected. Exiting.")
        sys.exit(1)

    return str(Path(zip_path).resolve())


# ---------------- MAIN ---------------- #

def main():
    parser = argparse.ArgumentParser(
        description="PCB CAM MVP — Generate G-code from Gerber ZIP"
    )

    parser.add_argument("--zip", dest="zipfile", help="Optional Gerber ZIP file")
    parser.add_argument("--pressure", type=float, help="Ink pressure override")
    parser.add_argument("--rpm", type=float, help="Drill RPM override")
    parser.add_argument("--verbose", action="store_true")

    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)

    # STEP 1 — Get ZIP file
    zip_path = args.zipfile if args.zipfile else ask_zip_file()
    zip_path = str(Path(zip_path).resolve())

    if not Path(zip_path).exists():
        print(f"ERROR: ZIP file not found: {zip_path}")
        sys.exit(1)

    # STEP 2 — Extract & identify files
    from zip_handler import extract_and_identify_gerber_files, cleanup_extracted_dir

    identified = extract_and_identify_gerber_files(zip_path)

    copper_files = identified.get("copper", []) or []
    drill_files = identified.get("drill", []) or []
    silkscreen_files = identified.get("silkscreen", []) or []
    ignored = identified.get("ignored", [])
    extracted_dir = identified.get("extracted_dir")
    all_files = identified.get("all_files", [])

    # Flags
    has_copper = len(copper_files) > 0
    has_drill = len(drill_files) > 0
    has_silkscreen = len(silkscreen_files) > 0

    # STEP 3 — Validate copper (mandatory, single-layer only)
    if not has_copper:
        cleanup_extracted_dir(extracted_dir)
        print("ERROR: No copper file found in the ZIP archive. Aborting.")
        sys.exit(1)
    if len(copper_files) > 1:
        cleanup_extracted_dir(extracted_dir)
        names = ", ".join([Path(p).name for p in copper_files])
        print(f"ERROR: Multiple copper files detected (multilayer not supported): {names}")
        sys.exit(1)

    # Choose primary files (first match). For optional files, prefer the first and log if multiples.
    copper = str(Path(copper_files[0]).resolve())

    if has_drill:
        if len(drill_files) > 1:
            logger.warning("Multiple drill files found; using first: %s", Path(drill_files[0]).name)
        drill = str(Path(drill_files[0]).resolve())
    else:
        drill = None

    if has_silkscreen:
        if len(silkscreen_files) > 1:
            logger.warning("Multiple silkscreen files found; using first: %s", Path(silkscreen_files[0]).name)
        silkscreen = str(Path(silkscreen_files[0]).resolve())
    else:
        silkscreen = None

    # STEP 4 — Dashboard (professional, self-explanatory)
    print("\n================ PCB CAM INPUT ANALYSIS =================")
    print()
    print("INPUT SUMMARY:")
    print(f"- ZIP file name           : {Path(zip_path).name}")
    print(f"- Total files in ZIP      : {len(all_files)}")
    print()
    print("File list (detected role):")

    # Create fast lookup sets by basename for role detection
    copper_basenames = {Path(p).name for p in copper_files}
    drill_basenames = {Path(p).name for p in drill_files}
    silk_basenames = {Path(p).name for p in silkscreen_files}

    for rel in all_files:
        name = Path(rel).name
        role = "[IGNORED]"
        if name in copper_basenames:
            role = "[COPPER]"
        elif name in drill_basenames:
            role = "[DRILL] "
        elif name in silk_basenames:
            role = "[SILK]  "
        print(f"    {role} {name}")

    print()
    print("DETECTION STATUS:")
    print(f"✔ Copper layer        : {'DETECTED' if has_copper else 'NOT PROVIDED'}")
    print(f"✔ Drill data          : {'DETECTED' if has_drill else 'NOT PROVIDED'}")
    print(f"✔ Silkscreen          : {'DETECTED' if has_silkscreen else 'NOT PROVIDED'}")

    print()
    print("SUPPORTED FORMATS:")
    print("- Copper formats supported      : GTL, GBR")
    print("- Drill formats supported       : DRL, TXT, TAP, X2")
    print("- Silkscreen formats supported  : GTO, GBR")

    print()
    print("PROCESS ENABLEMENT:")
    print(f"✔ Track deposition    : {'ENABLED' if has_copper else 'DISABLED'}")
    print(f"✔ Silkscreen printing : {'ENABLED' if has_silkscreen else 'DISABLED'}")
    print(f"✔ Hole drilling       : {'ENABLED' if has_drill else 'DISABLED'}")
    # Pad reinforcement depends on drill presence per CAM rules
    print(f"✔ Pad reinforcement   : {'ENABLED' if has_drill else 'DISABLED'}")

    # Warnings
    warnings = []
    if not has_drill:
        warnings.append("⚠ No drill file — hole drilling skipped")
    if not has_silkscreen:
        warnings.append("⚠ No silkscreen — cosmetic layer skipped")

    if warnings:
        print()
        print("WARNINGS:")
        for w in warnings:
            print(w)

    print("\n========================================================\n")

    # STEP 5 — Load config
    cfg = load_config("config.yaml")
    cfg = merge_overrides(cfg, args.pressure, args.rpm)

    # STEP 6 — Read geometry
    geom = gerber_reader.read_gerber_project(copper, drill, silkscreen)

    # STEP 7 — Classify
    classes = feature_classifier.classify_features(
        geom["tracks_xy"],
        geom["pads_xy"],
        geom["silkscreen_xy"],
        geom["holes_xy"]
    )

    # STEP 8 — Sequence (pass flags to sequencer)
    plan = process_sequencer.create_process_plan(
        classes["class_a"],
        classes["class_b"],
        classes["class_c"],
        has_drill=has_drill,
        has_silkscreen=has_silkscreen,
    )

    # STEP 9 — Write G-code
    output_path = Path(__file__).parent / "output.gcode"
    gcode_writer.write_gcode(plan, output_path=str(output_path), config=cfg, has_drill=has_drill, has_silkscreen=has_silkscreen)

    if not output_path.exists():
        cleanup_extracted_dir(extracted_dir)
        print("ERROR: G-code generation failed.")
        sys.exit(1)

    # Build a human-friendly manufacturing sequence from the final plan
    seq_lines = []
    for step in plan:
        act = step.get("action")
        cls = step.get("class")
        if act == "Ink" and cls == "A":
            if has_silkscreen:
                seq_lines.append("Class A (Tracks + Silkscreen)")
            else:
                seq_lines.append("Class A (Tracks only)")
        elif act == "Ink" and cls == "C":
            seq_lines.append("Class C (Pads)")
        elif act == "Drill":
            seq_lines.append("Class B (Holes)")
        elif act == "ToolChange":
            seq_lines.append("Tool change")
        else:
            seq_lines.append(f"{act}")

    print("\n================ PROCESS SUMMARY ====================")
    print("Manufacturing sequence:")
    for idx, line in enumerate(seq_lines, start=1):
        print(f"{idx}. {line}")
    print(f"\n✔ {output_path.name} generated successfully")
    print("====================================================")

    # FINAL PROCESS SUMMARY (concise, user-friendly)
    print("\n================ PROCESS SUMMARY =================")
    print()
    print("Input completeness:")
    print(f"- Copper      : {'YES' if has_copper else 'NO'}")
    print(f"- Drill       : {'YES' if has_drill else 'NO'}")
    print(f"- Silkscreen  : {'YES' if has_silkscreen else 'NO'}")
    print()
    print("Manufacturing steps executed:")
    step_idx = 1
    print(f"{step_idx}. Track deposition")
    step_idx += 1
    if has_silkscreen:
        print(f"{step_idx}. Silkscreen printing")
        step_idx += 1
    if has_drill:
        print(f"{step_idx}. Hole drilling")
        step_idx += 1
        print(f"{step_idx}. Pad reinforcement")
        step_idx += 1
    print()
    print("Output artifacts:")
    if Path(output_path).exists():
        print(f"✔ {output_path.name} generated")
    else:
        print(f"✖ {output_path.name} NOT generated")
    print("✔ CAM pipeline completed successfully")
    print()
    print("=================================================")

    cleanup_extracted_dir(extracted_dir)

if __name__ == "__main__":
    main()
