import contextlib
import io
import json
import os
import tempfile
import unittest
from ast_three_way_merge_resolver import AstThreeWayMerger
from ast_three_way_merge_resolver.cli import main


class TestAstThreeWayMergeResolver(unittest.TestCase):
    def test_concurrent_function_edits_merge_cleanly(self):
        base = "def a():\n    return 1\n\ndef b():\n    return 2\n"
        ours = "def a():\n    return 10\n\ndef b():\n    return 2\n"
        theirs = "def a():\n    return 1\n\ndef b():\n    return 20\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertTrue(res.clean)
        self.assertIn("return 10", res.merged_code)
        self.assertIn("return 20", res.merged_code)

    def test_class_method_level_three_way_merge(self):
        base = "class Repo:\n    def get(self):\n        return 1\n"
        ours = "class Repo:\n    def get(self):\n        return 1\n    def put(self, x):\n        return x\n"
        theirs = "class Repo:\n    def get(self):\n        return 1\n    def delete(self, k):\n        return k\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertTrue(res.clean)
        self.assertIn("def put(", res.merged_code)
        self.assertIn("def delete(", res.merged_code)

    def test_import_union_and_deletion_respected(self):
        base = "import os\nimport sys\n"
        ours = "import os\nimport json\n"
        theirs = "import os\nimport sys\nfrom pathlib import Path\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertTrue(res.clean)
        self.assertNotIn("import sys", res.merged_code)
        self.assertIn("import json", res.merged_code)
        self.assertIn("from pathlib import Path", res.merged_code)

    def test_whitespace_only_changes_do_not_conflict(self):
        base = "def f(x):\n    return x + 1\n"
        ours = "def f( x ):\n    return  x + 1\n"
        theirs = "def f(x):\n    return (x + 1)\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertTrue(res.clean)

    def test_conflicting_edits_emit_markers(self):
        base = "def calc(x):\n    return x + 1\n"
        ours = "def calc(x):\n    return x + 2\n"
        theirs = "def calc(x):\n    return x * 3\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertFalse(res.clean)
        self.assertEqual(len(res.conflicts), 1)
        self.assertIn("<<<<<<< ours", res.merged_code)
        self.assertIn(">>>>>>> theirs", res.merged_code)

    def test_delete_vs_modify_raises_conflict(self):
        base = "def old():\n    return 1\n"
        ours = ""
        theirs = "def old():\n    return 2\n"
        res = AstThreeWayMerger().merge(base, ours, theirs)
        self.assertFalse(res.clean)
        self.assertEqual(res.conflicts[0].reason, "Deleted in ours, modified in theirs")

    def test_cli_default_and_file_args(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(buf.getvalue())["clean"])

        with tempfile.TemporaryDirectory() as tmp:
            p_b = os.path.join(tmp, "b.py")
            p_o = os.path.join(tmp, "o.py")
            p_t = os.path.join(tmp, "t.py")
            p_out = os.path.join(tmp, "out.py")
            for p, content in [
                (p_b, "def x():\n    return 1\n"),
                (p_o, "def x():\n    return 2\n"),
                (p_t, "def x():\n    return 3\n"),
            ]:
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(content)
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = main(["--base", p_b, "--ours", p_o, "--theirs", p_t, "--output", p_out])
            self.assertEqual(rc2, 1)
            self.assertTrue(os.path.exists(p_out))
