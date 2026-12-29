"""What mac-again.yml does after a try that didn't work, with a stand-in for GitHub: python3 mac/test_again.py"""

import contextlib
import io
import json
import os
import re
import subprocess
import textwrap
import unittest
from pathlib import Path
from unittest import mock

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
AGAIN, MAC = ((WORKFLOWS / name).read_text(encoding="utf-8") for name in ("mac-again.yml", "mac.yml"))
SCRIPT = compile(textwrap.dedent(AGAIN.split("        run: |\n")[1]), "mac-again.yml", "exec")
MOST = int(re.search(r"MOST = (\d+)", AGAIN).group(1))
# The notes GitHub leaves at a job it calls cancelled, word for word
BY_HAND, BY_FORCE = "The run was canceled by @someone.", "The run was canceled forcefully by @someone."
REPLACED = "Canceling since a higher priority waiting request for adding-to-v0.24.0 exists"
HUNG, SHUT_DOWN = "The job has exceeded the maximum execution time of 30m0s", "The operation was canceled."


def a_try(mac="success", windows="success", release="success", run=None, note=None):
    """A try as GitHub lists it. The first of v0.23.0 had no Mac: a cancelled job without a computer, in a run that failed."""
    def job(n, name, end):
        return {"id": n, "name": name, "conclusion": "cancelled" if end == "no computer" else end,
                "runner_id": {"no computer": 0, "skipped": None}.get(end, 1000000199)}
    jobs = [job(1, "Which release", release), job(2, "Install it on Windows", windows), job(3, "Make the Mac version and add it", mac)]
    worked = {release, windows, mac} == {"success"}
    return {"conclusion": run or ("success" if worked else "failure"), "jobs": jobs, "notes": {3: [note] if note else []}}


NO_MAC, BROKEN, DONE = a_try("no computer"), a_try("failure"), a_try()


def cancelled(note, mac="cancelled"):
    return a_try(mac, run="cancelled", note=note)


class GitHub:
    """Answers gh as GitHub does. Each request meets the next of the troubles: "down", "hangs", "nonsense", "lost" (it is done,
    but the answer gets lost) or "never" (it is accepted, and nothing comes of it)."""

    def __init__(self, tries, newest=None, trouble=()):
        self.tries, self.newest, self.trouble = tries, newest or len(tries), list(trouble)
        self.started, self.slept, self.known = 0, [], False

    def run(self, cmd, **options):
        trouble = self.trouble.pop(0) if self.trouble else None
        what = cmd[2].removeprefix("repos/o/r/").split("/")
        assert cmd[:2] == ["gh", "api"]
        starting, known, self.known = what[-1] == "rerun-failed-jobs", self.known, False
        assert known or not starting, "it starts one without having seen which is the newest"
        if trouble == "hangs":
            raise subprocess.TimeoutExpired(cmd, options["timeout"])
        if trouble == "nonsense":
            return subprocess.CompletedProcess(cmd, 0, "<html>", "")
        if trouble == "down":
            return subprocess.CompletedProcess(cmd, 1, '{"message":"Server Error"}', "gh: Server Error (HTTP 502)")
        if starting:
            assert what == ["actions", "runs", "7", "rerun-failed-jobs"] and cmd[3:] == ["--method", "POST"]
            if self.newest > len(self.tries):
                return subprocess.CompletedProcess(cmd, 1, "{}", "gh: This workflow is already running (HTTP 403)")
            self.newest += trouble != "never"
            self.started += trouble != "never"
            answer = {}
        elif what[0] == "check-runs":
            answer = [{"message": note} for note in next(t["notes"].get(int(what[1]), []) for t in reversed(self.tries))]
        elif "attempts" in what:
            found = self.tries[int(what[4]) - 1]
            answer = {"jobs": found["jobs"]} if what[-1] == "jobs" else {"conclusion": found["conclusion"]}
        else:
            answer, self.known = {"run_attempt": self.newest}, trouble != "lost"
        return subprocess.CompletedProcess(cmd, trouble == "lost", json.dumps(answer), "")


def after(tries, **options):
    """What the workflow does after the last of these tries: how it ends, what it says, and GitHub as it is then."""
    github, said, code = GitHub(tries, **options), io.StringIO(), 0
    if tries[-1]["conclusion"] == "success":
        return 0, "", github  # its "if" leaves these out
    env = {"GH_TOKEN": "t", "REPO": "o/r", "RUN": "7", "TRY": str(len(tries)), "END": tries[-1]["conclusion"], "PAGE": "https://example.com/run"}
    with mock.patch.dict(os.environ, env), mock.patch("subprocess.run", github.run), mock.patch("time.sleep", github.slept.append):
        with contextlib.redirect_stdout(said):
            try:
                exec(SCRIPT, {"__name__": "again"})
            except SystemExit as end:
                code = end.code or 0
    return code, said.getvalue(), github


class Again(unittest.TestCase):
    def play(self, *ends):
        """The whole story of a run whose tries end like these, and like the last of them from then on: the number of tries it
        took, and why it was the last."""
        tries = []
        while True:
            tries.append(ends[min(len(tries), len(ends) - 1)])
            code, said, github = after(tries)
            if not github.started:
                error = re.search("(?m)^::error title=No Mac version yet::(.*)", said)
                self.assertEqual(code, 1 if error else 0)
                return len(tries), error.group(1) if error else tries[-1]["conclusion"]
            self.assertEqual((code, github.started), (0, 1))

    def test_without_a_mac_it_goes_on_until_there_is_one(self):
        self.assertEqual(self.play(*[NO_MAC] * 5, DONE), (6, "success"))
        self.assertEqual(self.play(*[a_try("no computer", windows="failure")] * 5, DONE), (6, "success"))
        self.assertEqual(self.play(*[a_try("skipped", windows="skipped", release="no computer")] * 5, DONE), (6, "success"))
        self.assertEqual(sum(after([NO_MAC])[2].slept), 10)  # it starts at once, and looks whether it began

    def test_but_not_for_ever(self):
        tries, why = self.play(NO_MAC)
        self.assertEqual(tries, MOST)
        self.assertIn(f"in {MOST} tries", why)

    def test_what_fails_is_tried_once_more_after_a_while(self):
        self.assertEqual(self.play(BROKEN, DONE), (2, "success"))
        self.assertEqual(self.play(NO_MAC, BROKEN, NO_MAC, BROKEN, DONE), (5, "success"))
        refused = {"conclusion": "startup_failure", "jobs": [], "notes": {}}  # the workflow's file itself
        wordless = cancelled(HUNG)
        wordless["notes"][3].insert(0, None)  # as GitHub's description of a note allows
        for broken in (BROKEN, a_try("skipped", windows="skipped", release="failure"), cancelled(HUNG), cancelled(SHUT_DOWN), wordless, refused):
            self.assertEqual(max(after([broken])[2].slept), 600)
            tries, why = self.play(broken)
            self.assertEqual(tries, 2)
            self.assertIn("twice in a row", why)
            self.assertIn("https://example.com/run", why)

    def test_what_somebody_cancelled_is_left_alone(self):
        for note in (BY_HAND, BY_FORCE, REPLACED):
            self.assertEqual(self.play(cancelled(note)), (1, "cancelled"))
            self.assertEqual(self.play(cancelled(note, mac="no computer")), (1, "cancelled"))
            self.assertEqual(self.play(NO_MAC, cancelled(note)), (2, "cancelled"))
        self.assertEqual(after([cancelled(BY_HAND), BROKEN])[2].started, 1)  # started again by hand: that is its first
        # While Windows was at work the note is there, and while the run waited for another one there are no jobs yet
        self.assertEqual(self.play(a_try("no computer", windows="cancelled", run="cancelled")), (1, "cancelled"))
        for jobs in ([], DONE["jobs"][:1]):
            self.assertEqual(self.play({"conclusion": "cancelled", "jobs": jobs, "notes": {}}), (1, "cancelled"))

    def test_if_github_does_not_say_who_cancelled_it_that_is_said(self):
        for note, trouble in ((None, []), (HUNG, ["down"] * 4), (HUNG, [None] + ["down"] * 4)):
            code, said, github = after([cancelled(note)], trouble=trouble)
            self.assertEqual((code, github.started), (1, 0))
            self.assertRegex(said, "(?m)^::error title=No Mac version yet::It was cancelled, and GitHub doesn't say why")
        self.assertEqual(self.play(cancelled(HUNG), DONE), (2, "success"))
        self.assertEqual(after([cancelled(HUNG)], trouble=["down"] * 3 + [None] + ["down"] * 3)[2].started, 1)

    def test_a_mac_version_that_is_out_is_left_alone(self):
        for windows in ("no computer", "failure"):  # GitHub calls the whole run a failure for the first
            self.assertEqual(self.play(a_try(windows=windows, run="failure")), (1, "failure"))

    def test_one_that_was_started_again_meanwhile_is_left_alone(self):
        for before in (NO_MAC, BROKEN):
            code, said, github = after([before], newest=2)
            self.assertEqual((code, github.started), (0, 0))
            self.assertIn("Try 2 has begun", said)

    def test_trouble_at_github_is_waited_out(self):
        seen = [None, None]  # how it ended, and which try is the newest: next it is started
        for trouble in (["down"] * 2, ["down"] * 13, ["hangs"] * 13, ["nonsense"] * 13, ["lost"] * 13, [None] + ["down"] * 9,
                        seen + ["down", None] * 9, seen + ["never"], seen + ["never", None] * 9, seen + ["lost"]):
            code, said, github = after([NO_MAC], trouble=trouble)
            self.assertEqual((code, github.started, github.newest), (0, 1, 2), trouble)
        for trouble in (["down"] * 99, seen + ["never", None] * 20):
            code, said, github = after([NO_MAC], trouble=trouble)
            self.assertEqual((code, github.started), (1, 0))
            self.assertRegex(said, "(?m)^::error title=No Mac version yet::GitHub didn't start it again")
            self.assertGreater(sum(github.slept), 3600)
            self.assertLess(sum(github.slept) / 60, int(re.search(r"timeout-minutes: (\d+)", AGAIN).group(1)) - 30)

    def test_it_fits_the_workflow_it_watches(self):
        self.assertEqual(re.search(r"workflows: \[(.*)\]", AGAIN).group(1), re.search(r"(?m)^name: (.*)$", MAC).group(1))
        names = re.findall(r'\["name"\] [!=]= "(.*?)"', AGAIN)
        self.assertEqual(len(names), 2)
        for name in names:
            self.assertIn(f"    name: {name}\n", MAC)
        self.assertIn("    if: github.event.workflow_run.conclusion != 'success' && "
                      "github.event.workflow_run.head_repository.full_name == github.repository\n", AGAIN)
        for part in ("types: [completed]", "actions: write", "checks: read", "RUN: ${{ github.event.workflow_run.id }}",
                     "TRY: ${{ github.event.workflow_run.run_attempt }}", "END: ${{ github.event.workflow_run.conclusion }}"):
            self.assertIn(part, AGAIN)
        self.assertTrue(30 <= MOST <= 50)


if __name__ == "__main__":
    unittest.main()
