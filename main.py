"""
Main CLI for the PCB CAM MVP.

Responsibilities:
- Load `config.yaml` (or a user-specified config file)
- Call `gerber_reader.read_gerber_project`
- Call `feature_classifier.classify_features`
- Call `process_sequencer.create_process_plan`
- Call `gcode_writer.write_gcode`
- Print succinct success messages (no GUI)

Keep CLI simple and well commented.
"""

import argparse
import logging
import os
import sys
from pathlib import Path

# Ensure local package modules can be imported when running script directly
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


def load_config(path: str) -> dict:
    cfg = {}
    if path and Path(path).exists() and yaml is not None:
        with open(path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    return cfg


def merge_overrides(cfg: dict, pressure: float = None, rpm: float = None) -> dict:
    out = dict(cfg)
    if pressure is not None:
        out["pressure_value"] = float(pressure)
    if rpm is not None:
        out["rpm"] = float(rpm)
    return out


def main(argv=None):
    # Beginner-friendly CLI usage. Primary usage:
    #   python main.py --zip <gerber_zip_file>
    parser = argparse.ArgumentParser(
        usage="python main.py --zip <gerber_zip_file> [--pressure <value>] [--rpm <value>] [--verbose]",
        description="PCB CAM MVP — Command-line tool to generate G-code from a Gerber ZIP archive. Provide a ZIP containing one copper layer and a drill file (silkscreen optional)."
    )

    parser.add_argument("--zip", required=True, dest="zipfile",
                        help="Path to ZIP archive containing Gerber (copper) and drill (.drl) files. The ZIP must include exactly one copper layer and one drill file; silkscreen is optional.")
    parser.add_argument("--config", required=False, default=str(Path(__file__).with_name("config.yaml")),
                        help="Path to a config YAML file for defaults (optional).")
    parser.add_argument("--output", required=False, default="output.gcode",
                        help="Output G-code filename (default: output.gcode in project root).")
    parser.add_argument("--pressure", required=False, type=float,
                        help="Optional: override ink pressure (controller-specific units).")
    parser.add_argument("--rpm", required=False, type=float,
                        help="Optional: override drill spindle RPM (e.g., 8000).")
    parser.add_argument("--verbose", action="store_true",
                        help="Enable verbose logging for debugging.")

    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s: %(message)s")

    try:
        # Use helper to extract and identify files
        from zip_handler import extract_and_identify_gerber_files, cleanup_extracted_dir

        identified = extract_and_identify_gerber_files(args.zipfile)
        copper_path = identified.get("copper")
        silkscreen_path = identified.get("silkscreen")
        drill_path = identified.get("drill")
        ignored = identified.get("ignored", [])
        all_files = identified.get("all_files", [])
        extracted_dir = identified.get("extracted_dir")

        # Print dashboard (CLI only, before any processing)
        header = "=" * 48
        print()
        print(f"{header}")
        print("================ GERBER ZIP ANALYSIS ================")
        print(f"Total files in ZIP      : {len(all_files)}")
        print()

        # Detection lines (required: copper & drill; silkscreen optional)
        if copper_path:
            print(f"✔ Copper layer detected : {Path(copper_path).name}")
        else:
            print("✖ Copper layer missing - aborting.")
            sys.exit(1)

        if drill_path:
            print(f"✔ Drill file detected   : {Path(drill_path).name}")
        else:
            print("✖ Drill file missing - aborting.")
            sys.exit(1)

        if silkscreen_path:
            print(f"✔ Silkscreen detected   : {Path(silkscreen_path).name}")
        else:
            print("  Silkscreen not detected")

        print()
        print("Ignored files:")
        if ignored:
            for n in ignored:
                print(" -", n)
        else:
            print(" - None")
        print(f"{header}")
        print()
        # STEP 2: Load config and apply CLI overrides
        cfg = load_config(args.config)
        cfg = merge_overrides(cfg, pressure=args.pressure, rpm=args.rpm)

        # STEP 3: Call gerber reader using the identified file paths
        logger.info("Reading Gerber/Excellon files (from ZIP identified files)...")
        geom = gerber_reader.read_gerber_project(copper_path, drill_path, silkscreen_path)
        logger.info("Geometry extracted: tracks=%d pads=%d silkscreen=%d holes=%d",
                    len(geom.get("tracks_xy", [])), len(geom.get("pads_xy", [])), len(geom.get("silkscreen_xy", [])), len(geom.get("holes_xy", [])))

        logger.info("Classifying features...")
        classes = feature_classifier.classify_features(
            geom.get("tracks_xy", []),
            geom.get("pads_xy", []),
            geom.get("silkscreen_xy", []),
            geom.get("holes_xy", []),
        )
        logger.info("Classification counts: A=%d B=%d C=%d",
                    classes["class_a"]["count"], classes["class_b"]["count"], classes["class_c"]["count"])

        logger.info("Creating process plan...")
        plan = process_sequencer.create_process_plan(classes["class_a"], classes["class_b"], classes["class_c"])
        logger.info("Process plan contains %d steps", len(plan))

        # Ensure output is written to project root as `output.gcode`
        project_root = Path(__file__).resolve().parents[1]
        output_filename = "output.gcode"
        output_path = project_root / output_filename

        logger.info("Writing G-code to %s...", output_path)
        outpath = gcode_writer.write_gcode(plan, output_path=str(output_path), config=cfg)

        # Verify file exists
        if not Path(outpath).exists():
            logger.error("G-code file was not created: %s", outpath)
            sys.exit(1)

        # Final process summary (CLI only)
        zip_name = Path(args.zipfile).name
        copper_name = Path(copper_path).name if copper_path else "NONE"
        drill_name = Path(drill_path).name if drill_path else "NONE"
        silkscreen_name = Path(silkscreen_path).name if silkscreen_path else "NONE"

        h = "=" * 47
        print()
        print(f"{h}")
        print("================ PROCESS SUMMARY ================")
        print(f"Input ZIP file          : {zip_name}")
        print(f"Copper layer used       : {copper_name}")
        print(f"Drill file used         : {drill_name}")
        print(f"Silkscreen used         : {silkscreen_name}")
        print()
        print("Manufacturing sequence:")
        print("1. Class A (Tracks + Silkscreen)")
        print("2. Tool change → Drill")
        print("3. Class B (Holes)")
        print("4. Tool change → Ink")
        print("5. Class C (Pads)")
        print()
        print("Output G-code file:")
        if Path(outpath).exists():
            print(f"✔ {Path(outpath).name} generated successfully")
        else:
            print(f"✖ {Path(outpath).name} NOT generated")
        print(f"{h}")
        print()

        # Cleanup extracted files
        try:
            cleanup_extracted_dir(extracted_dir)
        except Exception:
            pass

    except ValueError as ve:
        print("ERROR:", ve)
        sys.exit(1)
    except Exception as exc:
        logger.error("Processing failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
