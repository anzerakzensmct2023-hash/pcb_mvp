"""
GUI frontend for PCB CAM MVP

- Uses only standard libraries (tkinter, ttk, filedialog, messagebox)
- Calls existing backend modules (zip_handler, gerber_reader, feature_classifier,
  process_sequencer, gcode_writer) without changing them.

Run: python gui_app.py
"""

import threading
import traceback
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

# Backend imports
from zip_handler import extract_and_identify_gerber_files, cleanup_extracted_dir
import gerber_reader
import feature_classifier
import process_sequencer
import gcode_writer

# Reuse config helpers from main1 if available (non-invasive)
try:
    import main1 as _main1
    load_config = _main1.load_config
    merge_overrides = _main1.merge_overrides
except Exception:
    # Fallback: simple config loader (minimal, robust)
    def load_config(path: str) -> dict:
        cfg = {}
        p = Path(path)
        if not p.exists():
            return cfg
        try:
            text = p.read_text(encoding='utf-8')
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip()
                    v = v.split("#", 1)[0].strip()
                    try:
                        val = float(v)
                    except Exception:
                        val = v
                    cfg[k] = val
        except Exception:
            pass
        return cfg

    def merge_overrides(cfg: dict, pressure=None, rpm=None) -> dict:
        cfg = dict(cfg)
        if pressure is not None:
            cfg["pressure_value"] = float(pressure)
        if rpm is not None:
            cfg["rpm"] = float(rpm)
        return cfg


class CAMGui(tk.Tk):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.title("PCB CAM MVP – Ink Deposition & Drilling")
        self.geometry("1100x700")
        self.resizable(True, True)

        # Styles
        style = ttk.Style(self)
        style.configure("TFrame", padding=10)
        style.configure("TLabel", padding=4, font=("Segoe UI", 10))
        style.configure("Header.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("TButton", padding=6)
        style.configure("TEntry", padding=4)

        # State
        self.zip_path = tk.StringVar()
        self.pressure_val = tk.StringVar()
        self.rpm_val = tk.StringVar()
        self.status = tk.StringVar(value="Idle")
        self.last_identified = None  # dict from zip_handler
        self.extracted_dir = None

        # Build UI
        self._build_ui()

        # Load defaults from config.yaml
        cfg = load_config("config.yaml")
        if cfg:
            # map known keys
            p = cfg.get("pressure_class_A") or cfg.get("pressure_value") or cfg.get("pressure_class_C")
            r = cfg.get("drill_rpm") or cfg.get("rpm")
            if p is not None:
                self.pressure_val.set(str(p))
            if r is not None:
                self.rpm_val.set(str(r))

    def _build_ui(self):
        # Top frame for file input
        frm_top = ttk.Frame(self)
        frm_top.pack(fill="x", padx=12, pady=(12, 6))

        lbl_zip = ttk.Label(frm_top, text="Gerber ZIP File", style="Header.TLabel")
        lbl_zip.grid(row=0, column=0, sticky="w")

        self.entry_zip = ttk.Entry(frm_top, textvariable=self.zip_path, width=80, state='readonly')
        self.entry_zip.grid(row=1, column=0, padx=(0, 6), sticky="we")

        btn_browse = ttk.Button(frm_top, text="Browse", command=self._on_browse)
        btn_browse.grid(row=1, column=1, sticky="e")

        # Parameters section
        frm_params = ttk.Labelframe(self, text="Parameters")
        frm_params.pack(fill="x", padx=12, pady=6)

        lbl_pressure = ttk.Label(frm_params, text="Ink Pressure:")
        lbl_pressure.grid(row=0, column=0, sticky="w")
        self.entry_pressure = ttk.Entry(frm_params, textvariable=self.pressure_val, width=12)
        self.entry_pressure.grid(row=0, column=1, sticky="w", padx=(6, 20))

        lbl_rpm = ttk.Label(frm_params, text="Drill RPM:")
        lbl_rpm.grid(row=0, column=2, sticky="w")
        self.entry_rpm = ttk.Entry(frm_params, textvariable=self.rpm_val, width=12)
        self.entry_rpm.grid(row=0, column=3, sticky="w", padx=(6, 20))

        # Action section
        frm_actions = ttk.Frame(self)
        frm_actions.pack(fill="x", padx=12, pady=6)

        self.btn_analyze = ttk.Button(frm_actions, text="Analyze Gerber", command=self._on_analyze)
        self.btn_analyze.grid(row=0, column=0, padx=(0, 8))

        self.btn_generate = ttk.Button(frm_actions, text="Generate G-Code", command=self._on_generate)
        self.btn_generate.grid(row=0, column=1, padx=(0, 8))
        self.btn_generate.state(['disabled'])

        # Dashboard section (scrollable text)
        frm_dash = ttk.Labelframe(self, text="Dashboard")
        frm_dash.pack(fill="both", expand=True, padx=12, pady=6)

        self.text_dash = ScrolledText(frm_dash, wrap='word', state='disabled', font=("Segoe UI", 10))
        self.text_dash.pack(fill="both", expand=True)

        # Output / status
        frm_bottom = ttk.Frame(self)
        frm_bottom.pack(fill="x", padx=12, pady=(6, 12))

        self.lbl_status = ttk.Label(frm_bottom, textvariable=self.status)
        self.lbl_status.pack(side="left")

        btn_quit = ttk.Button(frm_bottom, text="Quit", command=self._on_quit)
        btn_quit.pack(side="right")

    def _set_status(self, msg: str):
        self.status.set(msg)
        self.lbl_status.update_idletasks()

    def _append_dash(self, text: str):
        self.text_dash.config(state='normal')
        self.text_dash.insert('end', text + "\n")
        self.text_dash.see('end')
        self.text_dash.config(state='disabled')

    def _clear_dash(self):
        self.text_dash.config(state='normal')
        self.text_dash.delete('1.0', 'end')
        self.text_dash.config(state='disabled')

    def _on_browse(self):
        path = filedialog.askopenfilename(title="Select Gerber ZIP file", filetypes=[("ZIP files", "*.zip")])
        if not path:
            return
        self.zip_path.set(str(Path(path).resolve()))
        # Reset previous analysis
        self.last_identified = None
        self.extracted_dir = None
        self.btn_generate.state(['disabled'])
        self._clear_dash()
        self._set_status("Idle")

    def _on_analyze(self):
        zipf = self.zip_path.get()
        if not zipf:
            messagebox.showwarning("No ZIP selected", "Please select a Gerber ZIP file before analyzing.")
            return
        # Disable UI
        self.btn_analyze.state(['disabled'])
        self.btn_generate.state(['disabled'])
        self._clear_dash()
        self._set_status("Analyzing Gerber...")

        thread = threading.Thread(target=self._analyze_thread, args=(zipf,), daemon=True)
        thread.start()

    def _analyze_thread(self, zipf: str):
        try:
            identified = extract_and_identify_gerber_files(zipf)
            # Save state
            self.last_identified = identified
            self.extracted_dir = identified.get('extracted_dir')

            # Build dashboard output similar to CLI
            lines = []
            zname = Path(zipf).name
            all_files = identified.get('all_files', []) or []
            copper = identified.get('copper', []) or []
            drill = identified.get('drill', []) or []
            silks = identified.get('silkscreen', []) or []
            ignored = identified.get('ignored', []) or []

            has_copper = len(copper) > 0
            has_drill = len(drill) > 0
            has_silks = len(silks) > 0

            lines.append("================ PCB CAM INPUT ANALYSIS =================")
            lines.append("")
            lines.append("INPUT SUMMARY:")
            lines.append(f"- ZIP file name           : {zname}")
            lines.append(f"- Total files in ZIP      : {len(all_files)}")
            lines.append("")
            lines.append("File list (detected role):")

            copper_basenames = {Path(p).name for p in copper}
            drill_basenames = {Path(p).name for p in drill}
            silk_basenames = {Path(p).name for p in silks}

            for rel in all_files:
                name = Path(rel).name
                role = "[IGNORED]"
                if name in copper_basenames:
                    role = "[COPPER]"
                elif name in drill_basenames:
                    role = "[DRILL] "
                elif name in silk_basenames:
                    role = "[SILK]  "
                lines.append(f"    {role} {name}")

            lines.append("")
            lines.append("DETECTION STATUS:")
            lines.append(f"✔ Copper layer        : {'DETECTED' if has_copper else 'NOT PROVIDED'}")
            lines.append(f"✔ Drill data          : {'DETECTED' if has_drill else 'NOT PROVIDED'}")
            lines.append(f"✔ Silkscreen          : {'DETECTED' if has_silks else 'NOT PROVIDED'}")

            lines.append("")
            lines.append("PROCESS ENABLEMENT:")
            lines.append(f"✔ Track deposition    : {'ENABLED' if has_copper else 'DISABLED'}")
            lines.append(f"✔ Silkscreen printing : {'ENABLED' if has_silks else 'DISABLED'}")
            lines.append(f"✔ Hole drilling       : {'ENABLED' if has_drill else 'DISABLED'}")
            lines.append(f"✔ Pad reinforcement   : {'ENABLED' if has_drill else 'DISABLED'}")

            warnings = []
            if not has_drill:
                warnings.append("⚠ No drill file — hole drilling skipped")
            if not has_silks:
                warnings.append("⚠ No silkscreen — cosmetic layer skipped")

            if warnings:
                lines.append("")
                lines.append("WARNINGS:")
                for w in warnings:
                    lines.append(w)

            # Update UI on main thread
            def _update_ui():
                self._clear_dash()
                for l in lines:
                    self._append_dash(l)
                # Enable generate only if copper present and single copper file
                enable = has_copper and len(copper) == 1
                if not enable and has_copper and len(copper) > 1:
                    self._append_dash("")
                    self._append_dash("ERROR: Multiple copper files detected (multilayer not supported). Please provide a single copper top layer ZIP.")
                if enable:
                    self.btn_generate.state(['!disabled'])
                else:
                    self.btn_generate.state(['disabled'])
                self._set_status("Analysis completed")
                self.btn_analyze.state(['!disabled'])

            self.after(10, _update_ui)
        except Exception as e:
            def _show_error():
                self._clear_dash()
                self._append_dash("ERROR during analysis:")
                self._append_dash(str(e))
                self._set_status("Error")
                messagebox.showerror("Analysis error", str(e))
                self.btn_analyze.state(['!disabled'])
                self.btn_generate.state(['disabled'])
            self.after(10, _show_error)

    def _on_generate(self):
        if not self.last_identified:
            messagebox.showwarning("No analysis", "Please analyze a Gerber ZIP before generating G-code.")
            return

        # Ask for output path
        outp = filedialog.asksaveasfilename(title="Save G-code as", defaultextension='.gcode', filetypes=[('G-code files', '*.gcode')])
        if not outp:
            return

        # Disable UI
        self.btn_generate.state(['disabled'])
        self.btn_analyze.state(['disabled'])
        self._set_status("Generating G-Code...")
        self._append_dash("")
        self._append_dash("Starting G-code generation...")

        thread = threading.Thread(target=self._generate_thread, args=(outp,), daemon=True)
        thread.start()

    def _generate_thread(self, outp: str):
        try:
            identified = self.last_identified
            copper = identified.get('copper', []) or []
            drill = identified.get('drill', []) or []
            silks = identified.get('silkscreen', []) or []
            extracted_dir = identified.get('extracted_dir')

            # Choose primary files
            copper_file = str(Path(copper[0]).resolve())
            drill_file = str(Path(drill[0]).resolve()) if drill else None
            silks_file = str(Path(silks[0]).resolve()) if silks else None

            # Load config with overrides from UI
            base_cfg = load_config("config.yaml")
            cfg = merge_overrides(base_cfg, pressure=self.pressure_val.get() or None, rpm=self.rpm_val.get() or None)

            # Read geometry
            geom = gerber_reader.read_gerber_project(copper_file, drill_file, silks_file)

            # Classify
            classes = feature_classifier.classify_features(
                geom["tracks_xy"],
                geom["pads_xy"],
                geom["silkscreen_xy"],
                geom["holes_xy"],
            )

            has_drill = len(drill) > 0
            has_silks = len(silks) > 0

            # Sequence
            plan = process_sequencer.create_process_plan(
                classes["class_a"],
                classes["class_b"],
                classes["class_c"],
                has_drill=has_drill,
                has_silkscreen=has_silks,
            )

            # Write G-code
            outpath = gcode_writer.write_gcode(plan, output_path=outp, config=cfg, has_drill=has_drill, has_silkscreen=has_silks)

            def _on_success():
                self._append_dash("")
                self._append_dash(f"✔ G-code generated: {outpath}")
                self._set_status("Completed successfully")
                messagebox.showinfo("G-code Generated", f"G-code successfully written to:\n{outpath}")
                # Cleanup extracted dir
                if extracted_dir:
                    try:
                        cleanup_extracted_dir(extracted_dir)
                    except Exception:
                        pass
                self.btn_analyze.state(['!disabled'])
                self.btn_generate.state(['!disabled'])

            self.after(10, _on_success)
        except Exception as e:
            tb = traceback.format_exc()
            def _on_error():
                self._append_dash("")
                self._append_dash("ERROR during generation:")
                self._append_dash(str(e))
                self._append_dash("")
                self._append_dash(tb)
                self._set_status("Error")
                messagebox.showerror("Generation error", str(e))
                self.btn_analyze.state(['!disabled'])
                self.btn_generate.state(['!disabled'])
            self.after(10, _on_error)

    def _on_quit(self):
        # attempt cleanup
        if self.extracted_dir:
            try:
                cleanup_extracted_dir(self.extracted_dir)
            except Exception:
                pass
        self.destroy()


def main():
    app = CAMGui()
    app.mainloop()


if __name__ == "__main__":
    main()
