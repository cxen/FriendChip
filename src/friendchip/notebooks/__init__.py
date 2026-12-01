from __future__ import annotations

import importlib.resources
import shutil
from pathlib import Path


def install_notebook(template_name: str, dest_dir: Path) -> Path:
    """Copy a bundled notebook template into dest_dir. Overwrites if already present."""
    pkg_files = importlib.resources.files("friendchip")
    template = pkg_files / "notebooks" / template_name
    dest = Path(dest_dir) / template_name
    with importlib.resources.as_file(template) as src_path:
        shutil.copyfile(src_path, dest)
    return dest
