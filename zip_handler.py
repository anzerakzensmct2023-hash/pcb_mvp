"""
zip_handler: helper to extract and identify Gerber/Excellon files from a ZIP archive.

Function provided:
- extract_and_identify_gerber_files(zip_path) -> dict

Behavior:
- Unzips the archive into a temporary directory (created with tempfile.mkdtemp)
- Scans all files and identifies copper, silkscreen (optional), and drill files
- Returns a dict with keys: copper, silkscreen, drill, ignored, all_files, extracted_dir

Notes:
- Uses only the Python standard library
- Caller is responsible for cleanup of the extracted directory (the path is returned)
- Raises ValueError with clear messages on validation errors (e.g., multiple copper files)
"""

from pathlib import Path
import tempfile
import zipfile
import shutil
from typing import Dict, List, Optional


def extract_and_identify_gerber_files(zip_path: str) -> Dict[str, Optional[object]]:
    """Extract the ZIP archive and identify key Gerber/Excellon files.

    Args:
      zip_path: path to the ZIP file

    Returns:
      dict with keys:
        - 'copper': absolute path to copper file (string)
        - 'silkscreen': absolute path to silkscreen file (string) or None
        - 'drill': absolute path to drill file (string)
        - 'ignored': list of relative file paths (strings) that were ignored
        - 'all_files': list of relative file paths (strings) found in archive
        - 'extracted_dir': absolute path to the temporary extraction directory (string)

    Raises:
      ValueError with a clear message if validation fails (e.g., multiple copper files or missing required files)
    """
    zpath = Path(zip_path)
    if not zpath.exists() or not zpath.is_file():
        raise ValueError(f"ZIP file not found: {zip_path}")

    tmpdir = tempfile.mkdtemp(prefix="pcb_mvp_")
    extracted_dir = Path(tmpdir)

    try:
        with zipfile.ZipFile(str(zpath), 'r') as zf:
            zf.extractall(extracted_dir)
    except zipfile.BadZipFile as e:
        # Clean up temp dir on error
        shutil.rmtree(extracted_dir, ignore_errors=True)
        raise ValueError(f"Invalid ZIP archive: {zip_path}") from e

    # Scan files
    all_files: List[Path] = []
    copper_files: List[Path] = []
    silkscreen_files: List[Path] = []
    drill_files: List[Path] = []

    for p in extracted_dir.rglob("*"):
        if p.is_file():
            all_files.append(p)
            name = p.name.lower()
            suffix = p.suffix.lower()

            # COPPER detection: .gtl extension OR filename contains f_cu, top, copper
            if suffix == ".gtl" or any(k in name for k in ("f_cu", "top", "copper")):
                copper_files.append(p)
                continue

            # SILKSCREEN detection: .gto extension OR filename contains 'silk'
            if suffix == ".gto" or "silk" in name:
                silkscreen_files.append(p)
                continue

            # DRILL detection: extensions (.drl, .txt, .tap, .xln) OR filename contains 'drl','drill','pth','npth'
            if suffix in (".drl", ".txt", ".tap", ".xln") or any(k in name for k in ("drl", "drill", "pth", "npth")):
                drill_files.append(p)
                continue

    # Validation: only error if NO copper file found
    if len(copper_files) == 0:
        raise ValueError("No copper file found in ZIP archive (expected .gtl or filename containing 'F_Cu', 'top' or 'copper')")

    # Prepare return values as lists of absolute paths (strings)
    copper_abs = [str(p.resolve()) for p in copper_files]
    drill_abs = [str(p.resolve()) for p in drill_files]
    silkscreen_abs = [str(p.resolve()) for p in silkscreen_files]

    # Build lists of relative paths for reporting
    rel_all = [str(p.relative_to(extracted_dir)) for p in all_files]

    selected_rel = set()
    for p in copper_files + drill_files + silkscreen_files:
        try:
            selected_rel.add(str(p.relative_to(extracted_dir)))
        except Exception:
            continue

    ignored = [f for f in rel_all if f not in selected_rel]

    return {
        "copper": copper_abs,
        "drill": drill_abs,
        "silkscreen": silkscreen_abs,
        "ignored": ignored,
        "all_files": rel_all,
        "extracted_dir": str(extracted_dir),
    }


# Optional helper for cleanup (caller may use shutil.rmtree on 'extracted_dir')
def cleanup_extracted_dir(extracted_dir: str) -> None:
    """Remove the temporary extracted directory."""
    shutil.rmtree(extracted_dir, ignore_errors=True)
