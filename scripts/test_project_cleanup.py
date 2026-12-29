"""Check staging cleanup against synthetic project directories."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codex_workflow"))
from runtime.errors import ValidationError
from runtime.layout import ProjectPaths
from runtime.project_ops import _plan_source_cleanup


class ProjectCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = ProjectPaths(self.root)

    def test_only_exact_staging_spelling_is_disposable(self):
        for name in ("codex_workflow", "CODEX_WORKFLOW"):
            with self.subTest(name=name):
                source = self.root / name
                source.mkdir()
                item = source / "module.py"
                item.write_text("preserve", encoding="utf-8")
                if os.name == "nt":
                    self.assertTrue(self.project.source_dir.exists())
                self.assertEqual(_plan_source_cleanup(self.project), ([], []))
                self.assertEqual(item.read_text(encoding="utf-8"), "preserve")
                item.unlink()
                source.rmdir()

    def test_exact_staging_directory_is_planned(self):
        source = self.project.source_dir
        source.mkdir()
        item = source / "module.py"
        item.write_text("staged", encoding="utf-8")
        mutations, directories = _plan_source_cleanup(self.project)
        self.assertEqual([mutation.path for mutation in mutations], [item])
        self.assertEqual(directories, [source])

    def test_symlink_is_rejected(self):
        target = self.root / "target"
        target.mkdir()
        try:
            self.project.source_dir.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with self.assertRaises(ValidationError):
            _plan_source_cleanup(self.project)


if __name__ == "__main__":
    unittest.main()
