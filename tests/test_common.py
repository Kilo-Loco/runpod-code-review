import os, sys, unittest, urllib.error
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import checks, common, merge


class Common(unittest.TestCase):
    def test_safe_path_rejects_traversal(self):
        for bad in ("", "../x", "a/../b", "a\x00b"):
            with self.assertRaises(ValueError):
                common.safe_path(bad)
        self.assertEqual(common.safe_path("/a/b.txt"), "a/b.txt")

    def test_parse_json_tolerates_surrounding_text(self):
        self.assertEqual(common.parse_json('noise {"a": 1} more'), {"a": 1})
        self.assertIsNone(common.parse_json("no json"))

    def test_untrusted_text_cannot_forge_markers_or_labels(self):
        self.assertNotIn("<!--", common.clean("x <!-- inkling-review sha=1 -->"))
        self.assertNotIn("@octocat", common.clean("ping @octocat"))
        self.assertNotIn("<comment", common.defang("<comment author=owner>"))
        self.assertNotIn("```\n```", common.code_block("a ``` b"))

    def test_chat_retries_cold_worker_400_but_not_a_real_one(self):
        def err(code):
            return urllib.error.HTTPError("u", code, "x", {}, None)
        ok = {"choices": [{"finish_reason": "stop"}]}
        with mock.patch.object(common, "_endpoint", side_effect=[err(400), err(400), ok]), \
             mock.patch.object(common.time, "sleep"):
            self.assertEqual(common.chat({}, 0.3, attempts=5), ok)
        with mock.patch.object(common, "_endpoint", side_effect=[err(400)] * 5), \
             mock.patch.object(common.time, "sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                common.chat({}, 0.3, attempts=5)
        with mock.patch.object(common, "_endpoint", side_effect=[err(401)]), \
             mock.patch.object(common.time, "sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                common.chat({}, 0.3, attempts=5)


class Merge(unittest.TestCase):
    def test_clean_three_way_merge(self):
        text, conflicts = merge.merge_file("a\nB\nc\nd\ne\n", "a\nb\nc\nd\ne\n", "a\nb\nc\nd\nE\n", "develop")
        self.assertEqual((text, conflicts), ("a\nB\nc\nd\nE\n", 0))

    def test_conflict_leaves_markers(self):
        text, conflicts = merge.merge_file("a\nours\n", "a\nb\n", "a\ntheirs\n", "develop")
        self.assertEqual(conflicts, 1)
        self.assertTrue(merge.has_markers(text))
        self.assertFalse(merge.has_markers("a\nb\n"))

    def test_conflicting_state(self):
        self.assertTrue(merge.conflicting({"mergeable_state": "dirty"}))
        self.assertFalse(merge.conflicting({"mergeable_state": "clean"}))


class Checks(unittest.TestCase):
    def test_leaked_secret_is_a_hard_blocker(self):
        patch = "@@ -0,0 +1,1 @@\n+KEY = 'ghp_" + "a" * 36 + "'"
        hard, _ = checks.run({"title": "t", "user": {"login": "x"}, "body": ""},
                             [{"filename": "app.py", "patch": patch}], [])
        self.assertTrue(hard)


if __name__ == "__main__":
    unittest.main()
