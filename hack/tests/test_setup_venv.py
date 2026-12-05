# SPDX-License-Identifier: Apache-2.0
"""Tests for author-composition's setup_venv.py.

The script installs the models from the directory `up` writes them to, which depends on the
project file: `.up/python` for upbound.yaml; for crossplane-project.yaml (up v1) its
spec.paths.schemas, `schemas` by default and `.up` after `up project migrate`. With the models
missing it stops before creating a venv and names the directory it looked in.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "skills" / "author-composition" / "scripts" / "setup_venv.py"

CROSSPLANE = "apiVersion: dev.crossplane.io/v1alpha1\nkind: Project\nspec:\n  repository: example.com/x\n"


class SetupVenvTest(unittest.TestCase):
    def run_in(self, files: dict[str, str]) -> str:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        for name, content in files.items():
            (root / name).write_text(content)
        (root / "functions").mkdir()
        p = subprocess.run([sys.executable, str(SCRIPT), "--project", str(root / "functions")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        return p.stderr

    def test_upbound_project_looks_in_dot_up(self):
        self.assertIn("ERROR: no .up/python/models.", self.run_in({"upbound.yaml": ""}))

    def test_crossplane_project_looks_in_schemas(self):
        err = self.run_in({"crossplane-project.yaml": CROSSPLANE})
        self.assertIn("ERROR: no schemas/python/models.", err)

    def test_migrated_crossplane_project_looks_in_paths_schemas(self):
        err = self.run_in({"crossplane-project.yaml": CROSSPLANE + "  paths:\n    schemas: .up\n"})
        self.assertIn("ERROR: no .up/python/models.", err)

    def test_no_project_names_both_project_files(self):
        self.assertIn("no crossplane-project.yaml or upbound.yaml", self.run_in({}))


if __name__ == "__main__":
    unittest.main()
