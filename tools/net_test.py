#!/usr/bin/env python3
"""Tests of the Hub Network (`python tools/hub.py net ...`). Usage: python tools/net_test.py [-v]

Self-contained: no network access, no GitHub, nothing installed on the machine. Every run builds a fresh
timestamped folder in the system temp directory (or NET_TEST_DIR; old runs are left in place) holding a local bare repository
as the board's remote and private copies of this hub's engine for hubs alpha, beta and gamma. Git runs with a
private global config (neutral test identity) so the machine's own settings never leak in. Standard library
only; Python 3.8+.

Covers acceptance 0.4 of the spec: network off = status and guard unchanged; init seeds the template once and
is idempotent; join adds a second hub without duplicates or overwrites; no workflows; the pre-commit lint
refuses a staged fake token without printing it; the claim race (the first pushed claim wins, the loser is
told who won); collision-free ids; stale claims and PRs by injected time; takeover; broadcasts and ACKs;
concurrent appends; status --brief; doctor's PASS/FAIL list; scheduler --print.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings

HUB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The board clones must sit outside every git repository (net init refuses otherwise), so the run folder lives
# in the system temp directory unless NET_TEST_DIR names another place outside any repository.
RUN = os.path.join(os.environ.get("NET_TEST_DIR") or tempfile.gettempdir(),
                   "claude-hub-net-test-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
FAKE_TOKEN = "API_TOKEN=" + "Qw7" * 9
ENGINE = ["tools", "orchestration", os.path.join(".claude", "hooks"), "control", "project"]


def sh(args, cwd=None, env=None, inp=None):
    r = subprocess.run(args, cwd=cwd, env=env, input=inp, capture_output=True, timeout=600)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class Net(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        warnings.simplefilter("ignore", ResourceWarning)
        os.makedirs(RUN)
        gc = os.path.join(RUN, "gitconfig")
        with open(gc, "w", encoding="utf-8") as fh:
            fh.write("[user]\n\tname = Test Hub\n\temail = hub@example.invalid\n[init]\n\tdefaultBranch = main\n"
                     "[core]\n\tautocrlf = false\n")
        cls.env = dict(os.environ, GIT_CONFIG_GLOBAL=gc, GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1",
                       GIT_TERMINAL_PROMPT="0")
        cls.env.pop("HUB_NET_TEST_STALE_FIRST", None)
        cls.remote = os.path.join(RUN, "demo-hubs.git")
        code, out, err = sh(["git", "init", "-q", "--bare", "-b", "main", cls.remote], env=cls.env)
        assert code == 0, err
        cls.hubs = {}
        for name in ("alpha", "beta", "gamma", "pristine"):
            root = os.path.join(RUN, "hub-" + name)
            for part in ENGINE:
                shutil.copytree(os.path.join(HUB, part), os.path.join(root, part),
                                ignore=shutil.ignore_patterns("network", "__pycache__", "*.err"))
            cls.hubs[name] = root
        cls.clones = dict((n, os.path.join(RUN, "board-" + n)) for n in cls.hubs)
        cls.today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        cls.day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    # ---------------------------------------------------------------------------------------- helpers
    def hub(self, name, *args, env=None):
        e = dict(self.env)
        e.update(env or {})
        return sh([sys.executable, os.path.join(self.hubs[name], "tools", "hub.py")] + list(args), env=e)

    def ok(self, name, *args, env=None):
        code, out, err = self.hub(name, *args, env=env)
        self.assertEqual(code, 0, "hub.py %s failed:\n%s\n%s" % (" ".join(args), out, err))
        return out

    def git(self, repo, *args):
        code, out, err = sh(["git", "-C", repo] + list(args), env=self.env)
        self.assertEqual(code, 0, err)
        return out

    def remote_file(self, path):
        code, out, _ = sh(["git", "--git-dir", self.remote, "show", "main:" + path], env=self.env)
        return out if code == 0 else None

    def remote_commits(self):
        return int(sh(["git", "--git-dir", self.remote, "rev-list", "--count", "main"], env=self.env)[1].strip()
                   or 0)

    def now_plus(self, hours):
        t = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=hours)
        return t.strftime("%Y-%m-%dT%H:%MZ")

    def write(self, path, text, append=False):
        with open(path, "a" if append else "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    # ------------------------------------------------------------------------------------------ tests
    def test_00_network_off_is_unchanged(self):
        out = self.ok("pristine", "status", "--brief")
        self.assertNotIn("network", out)
        self.assertIn("profile:", out)
        code, out, err = self.hub("pristine", "net", "sync")
        self.assertEqual(code, 2)
        self.assertIn("network is off", err)
        # a brief status is read by scripts and status lines: "off" is a state, exit 0
        out = self.ok("pristine", "net", "status", "--brief")
        self.assertIn("net: off", out)
        # credentials in a remote are refused before anything is cloned, stored or printed
        secret = "s3cr3t" + "Tok"
        code, out, err = self.hub("pristine", "net", "join", "https://someone:%s@example.invalid/x/demo-hubs.git" % secret,
                                  "--hub-name", "beta")
        self.assertEqual(code, 2, out + err)
        self.assertIn("credentials", err)
        self.assertNotIn(secret, out + err)
        code, out, err = self.hub("pristine", "net", "init", "--project", "demo", "--hub-name", "beta",
                                  "--remote=--upload-pack=x")
        self.assertEqual(code, 2, out + err)
        self.assertIn("may not start with '-'", err)
        cfg = open(os.path.join(self.hubs["pristine"], "control", "hub-config.json"), encoding="utf-8").read()
        self.assertNotIn(secret, cfg)
        code, out, err = sh([sys.executable, os.path.join(self.hubs["pristine"], "tools", "guard_test.py")],
                            env=self.env)
        self.assertEqual(code, 0, out[-600:])
        self.assertIn("all covered", out)

    def test_01_init_seeds_once(self):
        out = self.ok("alpha", "net", "init", "--project", "demo", "--hub-name", "alpha", "--remote",
                      self.remote, "--dest", self.clones["alpha"])
        self.assertIn("hub-alpha", out)
        for f in ("README.md", "PROTOCOL.md", "CHEATSHEET.md", "BOARD.md", "REQUESTS.md", "BROADCASTS.md",
                  "REVIEWS.md", "PROBLEMS.md", "GOALS.md", "PRIORITIES.md", "DAILY.md", "hubs/_TEMPLATE.md",
                  "hubs/hub-alpha.md", "control/INBOX/_TEMPLATE.md", "strategy/DECISIONS.md",
                  "scripts/secret-lint.sh", "scripts/secret_lint.py", ".gitattributes"):
            self.assertIsNotNone(self.remote_file(f), f)
        names = self.git(self.clones["alpha"], "ls-tree", "-r", "--name-only", "HEAD")
        self.assertNotIn(".github/", names)
        self.assertLessEqual(len(self.remote_file("CHEATSHEET.md").splitlines()), 40)
        self.assertIn("{{HUB_NAME}}", self.remote_file("hubs/_TEMPLATE.md"))
        self.assertIn("demo-hubs", self.remote_file("README.md"))
        cfg = json.load(open(os.path.join(self.hubs["alpha"], "control", "hub-config.json"), encoding="utf-8"))
        self.assertEqual(cfg["schema_version"], 2)
        self.assertTrue(cfg["network"]["enabled"])
        self.assertEqual(cfg["network"]["hub_name"], "hub-alpha")
        self.assertIn(self.clones["alpha"], cfg["write_roots"])
        repos = open(os.path.join(self.hubs["alpha"], "project", "REPOSITORIES.md"), encoding="utf-8").read()
        self.assertIn("push_policy: coordination", repos)
        self.assertIn("kind: coordination", repos)
        # idempotent
        before = self.remote_commits()
        out = self.ok("alpha", "net", "init", "--project", "demo", "--hub-name", "alpha", "--remote",
                      self.remote, "--dest", self.clones["alpha"])
        self.assertIn("nothing duplicated", out)
        self.assertEqual(self.remote_commits(), before)
        repos2 = open(os.path.join(self.hubs["alpha"], "project", "REPOSITORIES.md"), encoding="utf-8").read()
        self.assertEqual(repos2.count("## demo-hubs"), 1)
        msgs = self.remote_file("messages/%s.md" % self.day)
        self.assertEqual(msgs.count("from hub-alpha to all"), 1)
        self.assertIn("network: hub-alpha", self.ok("alpha", "status", "--brief"))

    def test_02_join_second_hub(self):
        alpha_file = self.remote_file("hubs/hub-alpha.md")
        out = self.ok("beta", "net", "join", self.remote, "--hub-name", "beta", "--dest", self.clones["beta"])
        self.assertIn("hub-beta", out)
        self.assertIsNotNone(self.remote_file("hubs/hub-beta.md"))
        self.assertEqual(self.remote_file("hubs/hub-alpha.md"), alpha_file)
        before = self.remote_commits()
        self.ok("beta", "net", "join", self.remote, "--hub-name", "beta", "--dest", self.clones["beta"])
        self.assertEqual(self.remote_commits(), before)
        code, out, err = self.hub("gamma", "net", "join", self.remote, "--hub-name", "alpha", "--dest",
                                  self.clones["gamma"])
        self.assertEqual(code, 2)
        self.assertIn("already taken", err)
        self.assertEqual(self.remote_file("hubs/hub-alpha.md"), alpha_file)
        code, out, err = self.hub("gamma", "net", "join", self.remote, "--hub-name", "coordinator", "--dest",
                                  os.path.join(RUN, "board-gamma2"))
        self.assertEqual(code, 2)
        self.assertIn("reserved", err)
        code, out, err = self.hub("gamma", "net", "join", self.remote, "--hub-name", "Bad Name!", "--dest",
                                  os.path.join(RUN, "board-gamma3"))
        self.assertEqual(code, 2)
        self.assertIn("ASCII slug", err)

    def test_03_secret_lint(self):
        clone = self.clones["alpha"]
        idx = os.path.join(RUN, "lint-index")
        e = dict(self.env, GIT_INDEX_FILE=idx)
        sh(["git", "-C", clone, "read-tree", "HEAD"], env=e)
        blob = sh(["git", "-C", clone, "hash-object", "-w", "--stdin"], env=e, inp=(FAKE_TOKEN + "\n").encode())[1]
        sh(["git", "-C", clone, "update-index", "--add", "--cacheinfo", "100644,%s,notes/leak.md" % blob.strip()],
           env=e)
        head = self.git(clone, "rev-parse", "HEAD").strip()
        code, out, err = sh(["git", "-C", clone, "commit", "-m", "chore: add notes"], env=e)
        self.assertNotEqual(code, 0, "the pre-commit hook let a fake token through")
        self.assertIn("notes/leak.md:1", out + err)
        self.assertNotIn("Qw7Qw7Qw7", out + err)
        self.assertEqual(self.git(clone, "rev-parse", "HEAD").strip(), head)
        # .env refused as a file
        blob = sh(["git", "-C", clone, "hash-object", "-w", "--stdin"], env=e, inp=b"X=1\n")[1]
        sh(["git", "-C", clone, "update-index", "--add", "--cacheinfo", "100644,%s,.env.local" % blob.strip()], env=e)
        code, out, err = sh(["git", "-C", clone, "commit", "-m", "chore: add env"], env=e)
        self.assertNotEqual(code, 0)
        self.assertIn(".env.local", out + err)
        # the Python checker on HEAD is clean; the POSIX variant agrees on a fake file
        self.assertIn("clean", self.ok("alpha", "net", "lint", "--rev", "HEAD"))
        leak = os.path.join(RUN, "leak.txt")
        self.write(leak, "ok\n" + FAKE_TOKEN + "\nghp_" + "a1" * 18 + "\n")
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import hub_net
        shell = hub_net.posix_sh()
        if shell:
            code, out, _ = sh([shell, os.path.join(clone, "scripts", "secret-lint.sh"), leak], env=self.env)
            self.assertEqual(code, 1)
            self.assertIn(":2: secret-assignment", out)
            self.assertIn(":3: github-token", out)
            self.assertNotIn("Qw7Qw7", out)
        code, out, _ = sh([sys.executable, os.path.join(clone, "scripts", "secret_lint.py"), leak], env=self.env)
        self.assertEqual(code, 1)
        self.assertIn(":2: secret-assignment", out)
        # publish refuses a secret in an edited board file
        self.write(os.path.join(clone, "PROBLEMS.md"), "\nDB note: " + FAKE_TOKEN + "\n", append=True)
        code, out, err = self.hub("alpha", "net", "publish", "-m", "problems: note")
        self.assertEqual(code, 2)
        self.assertIn("secret lint refused", err)
        self.assertNotIn("Qw7Qw7", err)
        text = open(os.path.join(clone, "PROBLEMS.md"), encoding="utf-8").read().replace(
            "\nDB note: " + FAKE_TOKEN + "\n", "")
        self.write(os.path.join(clone, "PROBLEMS.md"), text)

    def test_04_ids_and_claim_race(self):
        ids = [self.ok("alpha", "net", "next-id", "T").strip() for _ in range(3)]
        self.assertEqual(len(set(ids)), 3, ids)
        self.assertTrue(all(i.startswith("T-alpha-%s-" % self.today) for i in ids), ids)
        rb = self.ok("beta", "net", "next-id", "REQ").strip()
        self.assertTrue(rb.startswith("REQ-beta-"), rb)
        letter = self.ok("beta", "net", "next-id", "IN", "--to", "all", "--slug", "Cache headers").strip()
        self.assertRegex(letter, r"^IN-\d{8}-\d{4}-all-cache-headers$")
        out = self.ok("alpha", "net", "add-task", "Fix cart total rounding", "--goal", "L1", "--areas",
                      "src/cart/**")
        tid = re.search(r"(T-alpha-\d{8}-\d+)", out).group(1)
        self.assertNotIn(tid, ids)
        type(self).tid = tid
        self.ok("beta", "net", "sync")                # beta now knows the row as todo
        out = self.ok("alpha", "net", "claim", tid, "--branch", "alpha/cart-rounding")
        self.assertIn("claimed", out)
        # beta claims from its stale view: its push is rejected, it re-reads, and it is refused by name
        code, out, err = self.hub("beta", "net", "claim", tid, env={"HUB_NET_TEST_STALE_FIRST": "1"})
        self.assertEqual(code, 2, out + err)
        self.assertIn("already claimed by hub-alpha", err)
        board = self.remote_file("BOARD.md")
        row = [l for l in board.splitlines() if l.startswith("| " + tid)][0]
        self.assertIn("hub-alpha", row)
        self.assertNotIn("hub-beta", row)
        self.assertIn("claimed", row)
        # claiming again is a no-op for the owner
        self.assertIn("already yours", self.ok("alpha", "net", "claim", tid))

    def test_05_status_stale_takeover(self):
        tid = self.tid
        out = self.ok("alpha", "net", "status", "--brief")
        self.assertIn("my claims 1", out)
        self.assertIn("nothing stale", self.ok("beta", "net", "stale"))
        later = self.ok("beta", "net", "--now", self.now_plus(30), "stale")
        self.assertIn("claim %s (hub-alpha" % tid, later)
        self.assertIn("takeover", later)
        self.assertIn("product PR check skipped", later)
        out2 = self.ok("alpha", "net", "add-task", "Speed up search", "--goal", "L2", "--areas", "src/search/**")
        t2 = re.search(r"(T-alpha-\d{8}-\d+)", out2).group(1)
        self.ok("alpha", "net", "claim", t2)
        code, out, err = self.hub("beta", "net", "takeover", t2)
        self.assertEqual(code, 2)
        self.assertIn("not stale", err)
        out = self.ok("beta", "net", "--now", self.now_plus(30), "takeover", t2, "--note", "limit reached")
        self.assertIn("took over", out)
        row = [l for l in self.remote_file("BOARD.md").splitlines() if l.startswith("| " + t2)][0]
        self.assertIn("hub-beta", row)
        day = self.now_plus(30)[:10]                  # the message is dated by the injected clock
        self.assertIn("Takeover of %s" % t2, self.remote_file("messages/%s.md" % day))
        # the owner moves its first row to PR; idle PRs are reported after pr_hours
        self.ok("alpha", "net", "release", tid, "PR", "--pr", "alpha/cart-rounding#12", "--build", "green")
        code, out, err = self.hub("beta", "net", "release", tid, "merged")
        self.assertEqual(code, 2)
        self.assertIn("belongs to hub-alpha", err)
        self.assertIn("PR %s (hub-alpha) idle" % tid, self.ok("beta", "net", "--now", self.now_plus(50), "stale"))

    def test_06_broadcast_ack_and_publish_rules(self):
        a, b = self.clones["alpha"], self.clones["beta"]
        bc = self.ok("alpha", "net", "next-id", "BC").strip()
        self.write(os.path.join(a, "BROADCASTS.md"),
                   "\n## %s — 2026-01-05 13:20Z\n\n- From: owner via hub-alpha\n- To: all\n- Priority: P1\n"
                   "- Directive: pin the formatter version in every product repository\n- Scope / acceptance: "
                   "lockfile updated\n- Implements: hub-alpha\n- Board: —\n\n### ACK\n"
                   "| hub | status | time | evidence (PR/commit) | note |\n"
                   "|-----|--------|------|----------------------|------|\n"
                   "| hub-alpha | ack | 2026-01-05 13:20Z | | |\n" % bc, append=True)
        self.ok("alpha", "net", "publish", "-m", "broadcast %s" % bc)
        out = self.ok("beta", "net", "sync")
        self.assertIn("ACK FIRST: %s" % bc, out)
        self.assertIn("pending_bc", json.dumps(json.load(open(os.path.join(self.hubs["beta"], "control",
                                                                           "network", "cursor.json")))))
        self.assertNotEqual(self.ok("beta", "net", "next-id", "BC", "--peek").strip(), bc)
        self.ok("beta", "net", "ack", bc, "done", "--evidence", "beta/formatter@abc1234")
        self.assertRegex(self.remote_file("BROADCASTS.md"), r"\| hub-beta \| done \|")
        self.assertNotIn("ACK FIRST", self.ok("beta", "net", "sync"))
        # another hub's file is refused; deletions are refused
        self.write(os.path.join(b, "hubs", "hub-alpha.md"), "\n- Next: edited by beta\n", append=True)
        code, out, err = self.hub("beta", "net", "publish", "-m", "touch alpha")
        self.assertEqual(code, 2)
        self.assertIn("belongs to another hub", err)
        self.git(b, "checkout", "--", "hubs/hub-alpha.md")
        # concurrent appends to the same day's messages file are both kept (union merge, no conflict)
        day = self.day
        self.write(os.path.join(a, "messages", day + ".md"), "\n## 10:00 UTC from hub-alpha to all\nA line.\n",
                   append=True)
        self.write(os.path.join(b, "messages", day + ".md"), "\n## 10:01 UTC from hub-beta to all\nB line.\n",
                   append=True)
        self.ok("alpha", "net", "publish", "-m", "message from alpha")
        self.ok("beta", "net", "publish", "-m", "message from beta")
        msgs = self.remote_file("messages/%s.md" % day)
        self.assertIn("A line.", msgs)
        self.assertIn("B line.", msgs)
        self.assertNotIn("<<<<<<<", msgs)
        self.assertIn("message from beta", self.ok("alpha", "net", "sync"))
        self.assertIn("0 new commit(s)", self.ok("alpha", "net", "sync"))

    def test_07_doctor_schedule_status(self):
        code, out, err = self.hub("alpha", "net", "doctor")
        for line in ("PASS  clone exists", "PASS  clone lies outside", "PASS  clone path is in write_roots",
                     "PASS  board files present", "PASS  no .github/workflows",
                     "PASS  pre-commit secret lint installed",
                     "PASS  guard: plain `git push origin main` from the clone allowed",
                     "PASS  fetch from the board works", "PASS  hubs/hub-alpha.md has a Plan",
                     "PASS  hello message recorded", "SKIP  privacy check"):
            self.assertIn(line, out)
        if shutil.which("sh") or shutil.which("bash"):
            self.assertIn("PASS  pre-commit refuses a staged fake token", out)
        self.assertIn("FAIL  hourly pull scheduled", out)    # never installed by the tests
        self.assertEqual(code, 1)
        out = self.ok("alpha", "net", "schedule", "--print", "--platform", "all")
        self.assertIn("schtasks /Create", out)
        self.assertIn("StartInterval", out)
        self.assertIn("net sync --quiet", out)
        self.ok("alpha", "net", "sync", "--quiet")
        self.assertRegex(self.ok("alpha", "status", "--brief"), r"network: hub-alpha in board-alpha \| last pull 0m ago")
        self.assertIn("== network ==", self.ok("alpha", "status"))

    def test_08_no_values_in_cursor_or_board(self):
        for name in ("alpha", "beta"):
            text = open(os.path.join(self.hubs[name], "control", "network", "cursor.json"), encoding="utf-8").read()
            self.assertNotIn("Qw7", text)
        code, out, _ = sh([sys.executable, os.path.join(self.clones["alpha"], "scripts", "secret_lint.py"),
                           "--rev", "HEAD"], cwd=self.clones["alpha"], env=self.env)
        self.assertEqual(code, 0, out)

    def test_09_default_hub_name_is_this_computer(self):
        sys.path.insert(0, os.path.join(self.hubs["gamma"], "tools"))
        import hub_net
        name = hub_net.default_hub_name()
        if not name:
            self.skipTest("this computer's name is not a usable slug")
        out = self.ok("gamma", "net", "join", self.remote, "--dest", os.path.join(RUN, "board-gamma4"))
        self.assertIn("hub name: %s" % name, out)
        self.assertTrue(os.path.isfile(os.path.join(RUN, "board-gamma4", "hubs", "hub-%s.md" % name)))


if __name__ == "__main__":
    print("net_test run folder: %s" % RUN)
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[sys.argv[0]])
