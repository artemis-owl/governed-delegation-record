"""Tests for verify.sh: defects it must refuse, and records it must accept.

    python3 test_verify.py

Each test copies the record to a temporary directory, plants one defect, then does what a normal
publish does (./verify.sh --write-sums, and the README quotes refreshed) and expects verify.sh to
refuse the record by name. The record itself is never written. Standard library only.
"""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent
LOCAL = "inference/corr-157d158779c45a55"    # confidential data, allowed on route local
HOSTED = "inference/corr-87850c72eaeb402d"   # internal data, allowed on a hosted route
SESSION = "sessions/0070-cloud-run-audit"
PACKET = "packets/cloud-0079-cloud-ingest-never-accepts-silence"


class Record(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name) / "record"
        shutil.copytree(SRC, self.r, ignore=shutil.ignore_patterns(".git"))

    def run_v(self, *args):
        p = subprocess.run(["./verify.sh", *args], cwd=self.r, capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def edit(self, rel, fn):
        """fn changes the first JSON object of a .jsonl file in place."""
        f = self.r / rel
        lines = f.read_text().splitlines()
        obj = json.loads(lines[0])
        fn(obj)
        f.write_text("\n".join([json.dumps(obj)] + lines[1:]) + "\n")

    def publish(self):
        """Refresh the sums and the two README quotes, as an honest publisher would."""
        self.assertEqual(self.run_v("--write-sums")[0], 0)
        readme = self.r / "README.md"
        table = self.run_v("--overhead")[1].rstrip("\n")
        text = re.sub(r"(<!-- overhead:begin -->\n```text\n).*?(\n```)",
                      lambda m: m[1] + table + m[2], readme.read_text(), flags=re.S)
        out = self.run_v()[1].splitlines()
        oks = [l for l in out if l.startswith("ok ") and "(j)" not in l]
        n = lambda pat: re.search(pat, "\n".join(oks))[1]
        dirs = lambda d: sum(p.is_dir() for p in (self.r / d).iterdir())
        if any(l.startswith("ok   (k)") for l in oks):   # only (j) is left to satisfy
            oks += ["ok   (j) readme: the quoted verifier output and the overhead table in README.md match this run",
                    f"PASS: record is internally consistent — rows: {n(r'[(]([0-9]+) rows in')}, "
                    f"delivered: {n(r'[(]([0-9]+) delivered')}, packets: {dirs('packets')}, "
                    f"resumed runs: {n(r'not failed [(]([0-9]+)')}, sessions: {dirs('sessions')}, "
                    f"inference packets: {dirs('inference')}"]
        block = "\n".join(oks)
        text = re.sub(r"(<!-- verify:begin -->\n```text\n).*?(\n```)",
                      lambda m: m[1] + block + m[2], text, flags=re.S)
        readme.write_text(text)
        return self.run_v()

    def refused(self, why, check):
        rc, out = self.publish()
        self.assertNotIn("Traceback", out)
        self.assertEqual(rc, 1, f"{why}\nverify.sh accepted it: {out.splitlines()[-1]}")
        self.assertIn(f"FAIL ({check})", out)

    def test_unmodified_record_passes(self):
        self.assertEqual(self.publish()[0], 0)

    def test_confidential_allowed_off_machine(self):
        self.edit(f"{HOSTED}/decision_traces.jsonl",
                  lambda t: t["request"]["attributes"].update(data_classification="confidential"))
        self.refused("confidential in the attribute (l) reads", "l")

    def test_plain_email_is_refused(self):
        with open(self.r / PACKET / "cloud/run_log.txt", "a") as f:
            f.write('\n"mail someone@example.com"\n')
        self.refused("plain address", "k")

    def test_trace_classified_confidential_allowed_off_machine(self):
        self.edit(f"{HOSTED}/decision_traces.jsonl", lambda t: t.update(data_classification="confidential"))
        self.refused("the trace's own data_classification is 'confidential', allowed on a hosted route", "l")

    def test_classification_missing_from_attributes(self):
        def f(t):
            t["data_classification"] = "confidential"
            del t["request"]["attributes"]["data_classification"]
        self.edit(f"{HOSTED}/decision_traces.jsonl", f)
        self.refused("confidential trace with no attribute copy, allowed on a hosted route", "l")

    def test_evidence_shows_a_different_route_than_was_allowed(self):
        self.edit(f"{LOCAL}/evidence.jsonl", lambda e: e["details"].update(
            summary="route=anthropic/claude-haiku-5-5 model=claude-haiku-5-5 input_tokens=42"))
        self.refused("confidential data allowed on 'local'; the evidence says it went to a hosted model", "l")

    def test_evidence_names_no_route(self):
        self.edit(f"{LOCAL}/evidence.jsonl", lambda e: e["details"].pop("summary"))
        self.refused("nothing in the evidence says which route the call took", "l")

    def test_escaped_home_path(self):
        with open(self.r / PACKET / "cloud/run_log.txt", "a") as f:
            f.write('{"cwd": "\\/Users\\/someone\\/repo"}\n')
        self.refused("a home path with JSON-escaped slashes", "k")

    def test_decorator_after_escaped_newline_is_not_an_address(self):
        with open(self.r / PACKET / "cloud/run_log.txt", "a") as f:
            f.write(json.dumps({"diff": "\n@pytest.fixture\n\t@app.command"}) + "\n")
        self.assertEqual(self.publish()[0], 0)

    def test_email_after_escaped_newline(self):
        with open(self.r / PACKET / "cloud/run_log.txt", "a") as f:
            f.write(json.dumps({"text": "Reviewer:\nsomeone@example.com"}) + "\n")
        self.refused("an e-mail address right after a JSON-escaped newline", "k")

    def test_email_in_escaped_angle_brackets(self):
        with open(self.r / PACKET / "cloud/run_log.txt", "a") as f:
            f.write('{"author": "Someone \\u003csomeone@example.com\\u003e"}\n')
        self.refused("an e-mail address inside \\u003c...\\u003e, the way Go writes <...>", "k")

    def test_session_with_no_decision_trace(self):
        f = next((self.r / SESSION).glob("packet/corr-*/decision_traces.jsonl"))
        f.write_text("")
        self.refused("a session packet whose decision trace file is empty", "f")

    def test_pr_refs_missing_for_a_packet_with_a_pr(self):
        (self.r / PACKET / "pr_refs.txt").unlink()
        self.refused("the packet has a PR and no pr_refs.txt; (d) prints that pr_refs.txt agrees", "d")

    def test_ledger_line_pasted_twice(self):
        f = self.r / "rows/lark.jsonl"
        lines = f.read_text().splitlines()
        f.write_text("\n".join(lines + [lines[0]]) + "\n")
        self.refused("an identical ledger line, same timestamp, counted as a resumed run and a second delivery", "c")

    def test_row_filed_under_the_wrong_tenant(self):
        a, b = self.r / "rows/lark.jsonl", self.r / "rows/korlith.jsonl"
        lines = a.read_text().splitlines()
        b.write_text(b.read_text() + lines[0] + "\n")
        a.write_text("\n".join(lines[1:]) + "\n")
        self.refused("a row saying instance 'lark' in rows/korlith.jsonl", "a")

    def test_impossible_timestamp(self):
        self.edit("rows/lark.jsonl", lambda r: r.update(timestamp="2026-13-45T99:99:99Z"))
        self.refused("month 13, day 45", "a")

    def test_passing_audit_is_not_a_failed_audit(self):
        old = self.run_v("--overhead")[1]
        s = self.r / SESSION
        a = json.loads((s / "source/audit.json").read_text())
        a["verdict"] = "PASS"
        (s / "source/audit.json").write_text(json.dumps(a))
        self.edit(next(s.glob("packet/corr-*/decision_traces.jsonl")).relative_to(self.r),
                  lambda t: t["policy"].update(decision="allow"))
        self.assertEqual(self.publish()[0], 0)
        total = lambda t: int(re.search(r"^all .* (\d+)$", t, re.M)[1])
        self.assertEqual(total(self.run_v("--overhead")[1]), total(old) - 1,
                         "a session whose audit passed is still counted under 'failed audits kept as sessions'")


if __name__ == "__main__":
    unittest.main()
