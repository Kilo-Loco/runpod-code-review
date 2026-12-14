import base64, json, os, sys, unittest, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.update(RUNPOD_API_KEY="k", INKLING_ENDPOINT_ID="abc", INKLING_MODEL="org/Inkling-2-Mini")
import common, publish, review

PATCH = "@@ -1,3 +1,4 @@\n a\n-b\n+B\n+C\n d\n@@ -10,2 +11,2 @@\n x\n+y"
FILES = [{"filename": "f.py", "patch": PATCH}]
FINDINGS = [
    {"severity": "BLOCKER", "title": "t <!-- x", "file": "f.py", "line": 3, "why": "w", "fix": "f"},
    {"severity": "MAJOR", "title": "m", "file": "f.py", "line": 7, "why": "w", "fix": "f"},
    {"severity": "MAJOR", "title": "n", "file": "g.py", "line": 1, "why": "w", "fix": "f"},
]


def result(**kw):
    return {"verdict": "BLOCKED", "summary": "does a thing", "blockers": [FINDINGS[0]], "majors": [FINDINGS[1]],
            "resolved": [1], "still_open": [2],
            "stats": {"proposed": 3, "unverified": 0, "dropped": 0, "lookups": 2}, **kw}


class Publish(unittest.TestCase):
    def setUp(self):
        self._gh, self._paged = publish.gh, publish.gh_paged

    def tearDown(self):
        publish.gh, publish.gh_paged = self._gh, self._paged

    def test_right_lines(self):
        self.assertEqual(publish.right_lines(PATCH), {1, 2, 3, 4, 11, 12})

    def test_inline_comments_only_on_diff_lines_and_defanged(self):
        c = publish.inline_comments(FINDINGS, FILES, "a" * 40)
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["line"], 3)
        self.assertIn("n=1 sha=aaaaaaa", c[0]["body"])
        self.assertNotIn("t <!-- x", c[0]["body"])

    def test_render_parse_round_trip(self):
        pr = {"head": {"sha": "b" * 40}}
        body = review.render(pr, result(), {"rule_names": ["README.md"], "symbols": ["foo"]}, {}, 12,
                             [{"title": "old one"}, {"title": "old two"}], "c" * 40)
        self.assertIn("Since `ccccccc`", body)
        self.assertIn("✔ Resolved: old one", body)
        self.assertIn("✖ Still open: old two", body)
        m = publish.REVIEW_RE.search(body)
        self.assertEqual((m.group(1), m.group(2)), ("b" * 40, "BLOCKED"))
        self.assertEqual([f["title"] for f in publish._decode(publish.FINDINGS_RE, body)], ["t <!-- x", "m"])

    def test_post_review_falls_back_when_github_refuses(self):
        def fake(path, method="GET", body=None, accept=None):
            if method == "POST" and path.endswith("/reviews"):
                if body.get("comments"):
                    raise urllib.error.HTTPError(path, 422, "x", {}, None)
                if body["event"] == "REQUEST_CHANGES":
                    raise urllib.error.HTTPError(path, 403, "x", {}, None)
                return {"id": 9}
            return {}
        publish.gh, publish.gh_paged = fake, lambda p: []
        self.assertEqual(publish.post_review("o/r", 1, "b" * 40, "body", "BLOCKED", FINDINGS, FILES), 9)

    def test_latest_review_newest_wins_and_old_format_still_read(self):
        enc = lambda o: base64.b64encode(json.dumps(o).encode()).decode()
        new = (f"{common.REVIEW_MARKER} sha={'b' * 40} verdict=BLOCKED -->\n"
               f"{common.FINDINGS_MARKER}{enc([{'title': 'a'}, {'title': 'b'}])} -->")
        old = (f"x\n{common.REVIEW_MARKER} sha={'d' * 40} verdict=FOLLOWUP -->\n"
               f"{common.MAJORS_MARKER}{enc([{'title': 'z'}])} -->")
        bot = common.BOT
        publish.gh_paged = lambda p: (
            [{"user": {"login": bot}, "body": new, "submitted_at": "2026-12-11T10:00:00Z"}] if p.endswith("/reviews") else
            [{"user": {"login": bot}, "body": old, "created_at": "2026-12-10T10:00:00Z"},
             {"user": {"login": "human"}, "body": new, "created_at": "2026-12-12"}])  # a human can't forge it
        sha, verdict, found = publish.latest_review("o/r", 1)
        self.assertEqual((sha, verdict, len(found)), ("b" * 40, "BLOCKED", 2))
        publish.gh_paged = lambda p: [] if p.endswith("/reviews") else [
            {"user": {"login": bot}, "body": old, "created_at": "x"}]
        sha, verdict, found = publish.latest_review("o/r", 1)
        self.assertEqual((verdict, found[0]["severity"]), ("FOLLOWUP", "MAJOR"))


if __name__ == "__main__":
    unittest.main()
