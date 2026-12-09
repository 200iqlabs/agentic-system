"""Tests of the lease in a git ref — on throwaway repositories, with real git, on any system.

    tools/py -m unittest tools/sync-lease/tests/test_lease.py
"""
from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "lease.py"
spec = importlib.util.spec_from_file_location("sync_lease", SCRIPT)
lease = importlib.util.module_from_spec(spec)
sys.modules["sync_lease"] = lease
spec.loader.exec_module(lease)

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com")


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=GIT_ENV)
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout.strip()


def cli(root: Path, *args: str) -> tuple[int, dict]:
    r = subprocess.run([sys.executable, str(SCRIPT), *args, "--root", str(root)], capture_output=True, text=True,
                       encoding="utf-8")
    return r.returncode, json.loads(r.stdout)


class Repo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", ".")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "init")
        self.now = lease.utcnow()

    def tearDown(self):
        self._tmp.cleanup()


class TakeAndGiveBack(Repo):
    def test_free_then_held_then_released(self):
        self.assertEqual(lease.status(self.root)["result"], "free")
        got = lease.acquire(self.root, "helper:run-1", ttl=600)
        self.assertEqual(got["result"], "acquired")
        self.assertNotIn("token", got["lease"], "the token is returned once, never in a view of the lease")
        self.assertEqual(lease.status(self.root)["result"], "held")
        other = lease.acquire(self.root, "helper:run-2", ttl=600)
        self.assertEqual(other["result"], "held")
        self.assertEqual(other["lease"]["holder"], "helper:run-1")
        self.assertEqual(lease.release(self.root, "not-the-token")["result"], "not-held")
        self.assertEqual(lease.status(self.root)["result"], "held", "a wrong token releases nothing")
        self.assertEqual(lease.release(self.root, got["token"])["result"], "released")
        self.assertEqual(lease.status(self.root)["result"], "free")
        self.assertEqual(lease.release(self.root, got["token"])["result"], "not-held")

    def test_expired_lease_is_taken_over_and_the_old_holder_can_neither_renew_nor_release(self):
        first = lease.acquire(self.root, "a", ttl=60, now=self.now)
        later = self.now + timedelta(seconds=61)
        self.assertEqual(lease.status(self.root, now=later)["result"], "expired")
        second = lease.acquire(self.root, "b", ttl=60, now=later)
        self.assertEqual(second["result"], "acquired")
        self.assertEqual(second["took_over"]["why"], "expired")
        self.assertEqual(lease.renew(self.root, first["token"], now=later)["result"], "lost")
        self.assertEqual(lease.release(self.root, first["token"], now=later)["result"], "not-held")
        self.assertEqual(lease.status(self.root, now=later)["lease"]["holder"], "b")

    def test_renew_moves_the_expiry(self):
        got = lease.acquire(self.root, "a", ttl=60, now=self.now)
        later = self.now + timedelta(seconds=50)
        renewed = lease.renew(self.root, got["token"], ttl=60, now=later)
        self.assertEqual(renewed["result"], "renewed")
        self.assertEqual(lease.status(self.root, now=self.now + timedelta(seconds=100))["result"], "held")
        self.assertEqual(lease.release(self.root, got["token"])["result"], "released",
                         "the token survives a renewal")

    def test_an_unreadable_lease_holds_nothing(self):
        junk = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=str(self.root), input="not json",
                              capture_output=True, text=True).stdout.strip()
        git(self.root, "update-ref", lease.REF, junk)
        self.assertEqual(lease.status(self.root)["result"], "unreadable")
        got = lease.acquire(self.root, "a")
        self.assertEqual(got["result"], "acquired")
        self.assertEqual(got["took_over"]["why"], "unreadable")

    def test_bad_arguments(self):
        with self.assertRaises(lease.LeaseError):
            lease.acquire(self.root, "", ttl=60)
        with self.assertRaises(lease.LeaseError):
            lease.acquire(self.root, "a", ttl=0)
        with self.assertRaises(lease.LeaseError):
            lease.acquire(self.root, "a", ttl=lease.MAX_TTL + 1)
        for ref in ("refs/heads/main", "refs/worktree/lease", "lease", "refs/sync mechanical/lease"):
            with self.assertRaises(lease.LeaseError, msg=ref):
                lease.check_ref(self.root, ref)
        self.assertEqual(lease.check_ref(self.root, "refs/sync-mechanical/lease"), "refs/sync-mechanical/lease")


class ProcessOfTheHolder(Repo):
    def test_a_dead_process_on_this_station_frees_the_lease_before_it_expires(self):
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        lease.acquire(self.root, "a", ttl=600, pid=child.pid)
        self.assertEqual(lease.status(self.root)["result"], "dead")
        got = lease.acquire(self.root, "b", ttl=600)
        self.assertEqual(got["result"], "acquired")
        self.assertEqual(got["took_over"]["why"], "dead")

    def test_a_live_process_keeps_it(self):
        lease.acquire(self.root, "a", ttl=600, pid=os.getpid())
        self.assertEqual(lease.acquire(self.root, "b", ttl=600)["result"], "held")

    def test_another_station_is_never_judged_by_its_process_id(self):
        lease.acquire(self.root, "a", ttl=600, pid=999999)
        sha, body = lease.read(self.root)
        body["station"] = "some-other-station"
        git(self.root, "update-ref", lease.REF, lease.write_blob(self.root, body), sha)
        self.assertEqual(lease.status(self.root)["result"], "held")

    def test_pid_alive_here(self):
        self.assertTrue(lease.pid_alive(os.getpid()))
        self.assertIsNone(lease.pid_alive(None))
        self.assertIsNone(lease.pid_alive(0))
        self.assertIsNone(lease.pid_alive(True))


class FakeKernel32:
    """The three calls of kernel32 the Windows check makes, answering from a table."""

    def __init__(self, handle: int, exit_code: int = lease.STILL_ACTIVE, query_ok: bool = True):
        self.handle, self.exit_code, self.query_ok, self.closed = handle, exit_code, query_ok, []

    def OpenProcess(self, access, inherit, pid):
        assert access == lease.PROCESS_QUERY_LIMITED_INFORMATION and inherit is False
        return self.handle

    def GetExitCodeProcess(self, handle, code_ref):
        ctypes.cast(code_ref, ctypes.POINTER(ctypes.c_ulong)).contents.value = self.exit_code
        return self.query_ok

    def CloseHandle(self, handle):
        self.closed.append(handle)


class WindowsCheck(unittest.TestCase):
    """The Windows path, run on every system against a fake of kernel32."""

    def test_running(self):
        k = FakeKernel32(handle=7)
        self.assertTrue(lease._alive_windows(4242, k, lambda: 0))
        self.assertEqual(k.closed, [7])

    def test_exited(self):
        self.assertFalse(lease._alive_windows(4242, FakeKernel32(handle=7, exit_code=0), lambda: 0))

    def test_no_such_process(self):
        self.assertFalse(lease._alive_windows(4242, FakeKernel32(handle=0), lambda: lease.ERROR_INVALID_PARAMETER))

    def test_access_denied_means_it_exists(self):
        self.assertTrue(lease._alive_windows(4242, FakeKernel32(handle=0), lambda: lease.ERROR_ACCESS_DENIED))

    def test_unknown(self):
        self.assertIsNone(lease._alive_windows(4242, FakeKernel32(handle=0), lambda: 1))
        self.assertIsNone(lease._alive_windows(4242, FakeKernel32(handle=7, query_ok=False), lambda: 0))


class OneLeaseForTheClone(Repo):
    def test_a_linked_worktree_sees_and_respects_the_same_lease(self):
        wt = Path(self._tmp.name) / "wt"
        git(self.root, "worktree", "add", "-q", "--detach", str(wt), "HEAD")
        code, got = cli(wt, "acquire", "--holder", "from-worktree", "--ttl", "600")
        self.assertEqual((code, got["result"]), (0, "acquired"))
        code, seen = cli(self.root, "status")
        self.assertEqual((code, seen["result"], seen["lease"]["holder"]), (0, "held", "from-worktree"))
        code, other = cli(self.root, "acquire", "--holder", "from-main")
        self.assertEqual((code, other["result"]), (1, "held"))
        code, gone = cli(self.root, "release", "--token", got["token"])
        self.assertEqual((code, gone["result"]), (0, "released"))

    def test_of_many_racing_callers_exactly_one_wins(self):
        for _round in range(3):
            procs = [subprocess.Popen([sys.executable, str(SCRIPT), "acquire", "--holder", f"racer-{i}",
                                       "--root", str(self.root)], stdout=subprocess.PIPE, text=True)
                     for i in range(8)]
            results = [(p.wait(), json.loads(p.stdout.read())) for p in procs]
            for p in procs:
                p.stdout.close()
            winners = [r for code, r in results if code == 0]
            self.assertEqual(len(winners), 1, results)
            self.assertTrue(all(r["result"] == "held" for code, r in results if code == 1), results)
            code, gone = cli(self.root, "release", "--token", winners[0]["token"])
            self.assertEqual(code, 0)


class CommandLine(Repo):
    def test_exit_codes_and_errors(self):
        code, got = cli(self.root, "acquire", "--holder", "a", "--ttl", "60")
        self.assertEqual(code, 0)
        self.assertEqual(cli(self.root, "renew", "--token", got["token"])[0], 0)
        self.assertEqual(cli(self.root, "renew", "--token", "x")[0], 1)
        self.assertEqual(cli(self.root, "acquire")[0], 2)
        self.assertEqual(cli(self.root, "release")[0], 2)
        self.assertEqual(cli(self.root, "acquire", "--holder", "a", "--ttl", "0")[0], 2)
        self.assertEqual(cli(self.root, "status", "--ref", "refs/heads/main")[0], 2)
        outside = Path(self._tmp.name) / "not-a-repo"
        outside.mkdir()
        code, err = cli(outside, "status")
        self.assertEqual((code, err["result"]), (2, "error"))

    def test_the_mechanical_runs_prune_leaves_the_lease_alone(self):
        """sync.py prunes refs under refs/sync-mechanical/ whose name starts with a run's time; the lease's
        name is not one, so a prune never deletes a held lease."""
        name = lease.REF[len("refs/sync-mechanical/"):]
        self.assertFalse(name[:8].isdigit())


if __name__ == "__main__":
    unittest.main()
