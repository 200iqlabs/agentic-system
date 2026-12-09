"""Data-loss drill on a copy of this repository — not part of the unit suite, because it clones
the whole repository twice (two stations) behind a local bare origin.

    tools/py tools/sync-mechanical/tests/drill_repo_copy.py [--keep] [--json PATH]

Four scenarios on real data, with the real generators and the real collision tools of the
copied repository:

1. typical — both stations add a task and regenerate the registry, station A also carries
   work in progress (a modified file, a staged file, an untracked file); expected `ok`, both
   tasks on origin, a merge commit whose first parent is A's HEAD, every commit of A on
   origin with the hash and the committer date it had, the work in progress byte for byte as
   before;
2. content conflict and dirty files — both stations change the same line of a task file and A
   carries work in progress, part of it on files origin changes; expected `konflikt` with every
   version reachable: ours by ref, theirs on origin, both in the run directory, the merge left
   under way in the worktree, the work in progress untouched;
3. dirty file in the way — no content conflict, but A's uncommitted change sits on a file
   origin changes, so the fast-forward refuses; expected `konflikt` with the working copy, our
   version and the result saved, nothing pushed;
4. identifier collision — both stations allocate the next task number; expected `konflikt`
   before any merge, no worktree, nothing changed.

Nothing here touches this repository: the origin is a bare clone in a temporary directory,
and the guard reads an empty transcript directory, since this drill tests the synchronisation
itself and the guard has its own tests. The stations work on the branch the clone checks out —
the one this checkout stands on — so the drill runs from a linked worktree on another branch
as well as from the main directory on master.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
sys.path.insert(0, str(TOOL))
import sync as S  # noqa: E402

TASK_DIR = "departments/EXAMPLE_DEPARTMENT/tasks"
# A task file both stations edit on one line — from the archive, where it no longer moves.
TARGET = f"{TASK_DIR}/_archive/sync-mechaniczny-czyste-drzewo-kolizje-od-razu.md"
NOTE = "departments/EXAMPLE_DEPARTMENT/data/cwiczenie-synchronizacji.md"


def git(cwd, *args, ok=True):
    r = subprocess.run(["git", "-c", "gc.auto=0", *args], cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if ok and r.returncode:
        raise SystemExit(f"git {' '.join(args)} in {cwd}: {r.stderr}")
    return r.stdout.strip()


def py(cwd, *args):
    r = subprocess.run([sys.executable, *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONUTF8="1"))
    if r.returncode:
        raise SystemExit(f"{' '.join(args)} in {cwd}: {r.stdout}{r.stderr}")
    return r.stdout.strip()


def rmtree(path):
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


def task(num: int, slug: str) -> str:
    return (f'---\nid: LABS-{num}\ntitle: "Ćwiczenie synchronizacji — {slug}"\nowner: alice\nstatus: todo\n'
            f"priority: low\ncreated: 2026-09-30\n---\n\nZadanie ćwiczeniowe na kopii repozytorium.\n")


class Station:
    def __init__(self, path: Path, branch: str):
        self.path = path
        self.branch = branch

    def read(self, rel) -> bytes:
        return (self.path / rel).read_bytes()

    def write(self, rel, data: bytes | str):
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)

    def append(self, rel, text: str):
        self.write(rel, self.read(rel) + text.encode("utf-8"))

    def replace(self, rel, old: str, new: str):
        text = self.read(rel).decode("utf-8")
        assert text.count(old) == 1, (rel, old)
        self.write(rel, text.replace(old, new))

    def regen(self):
        py(self.path, "tools/tasks/regen.py", "--schema", "tools/tasks/schema.yaml")

    def next_id(self) -> int:
        """The next number of the old series. Numbers drawn per entity (`entity-random`) have no
        "next"; the drill needs two stations choosing the same number, and this gives it that."""
        index = self.read("registry/task-index.md").decode("utf-8")
        return max(int(n) for n in re.findall(r"LABS-(\d+)", index)) + 1

    def changed(self) -> list[str]:
        raw = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=str(self.path),
                             capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        return [entry[3:] for entry in raw.split("\0") if len(entry) > 3]

    def commit(self, msg, paths) -> str:
        git(self.path, "add", "--", *paths)
        git(self.path, "commit", "-q", "-m", msg, "--", *paths)
        return self.head()

    def push(self) -> str:
        git(self.path, "push", "-q", "origin", f"HEAD:{self.branch}")
        return self.head()

    def head(self) -> str:
        return git(self.path, "rev-parse", "HEAD")

    def status(self, skip: str | None = None) -> list[str]:
        raw = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=str(self.path),
                             capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        return [x for x in raw.split("\0") if x and not (skip and x[3:].startswith(skip))]

    def verify_summary(self) -> tuple[int, int, str]:
        """Duplicates and live dangling references from the task-number verifier — compared
        before and after a run, because the copied repository may be red already."""
        r = subprocess.run([sys.executable, "tools/sync-git/task_ids.py", "verify"], cwd=str(self.path),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        line = (r.stdout.strip().splitlines() or [""])[-1]
        m = re.search(r"duplikatów: (\d+), wiszących w treści żywej: (\d+)", line)
        return (int(m.group(1)), int(m.group(2)), line) if m else (-1, -1, line)

    def worktrees(self) -> int:
        return sum(1 for x in git(self.path, "worktree", "list", "--porcelain").splitlines() if x.startswith("worktree "))

    def reset_to_origin(self):
        git(self.path, "fetch", "-q", "origin")
        git(self.path, "reset", "-q", "--hard", f"origin/{self.branch}")
        git(self.path, "clean", "-qfd")

    def work_in_progress(self, *, on_origin_path: bool) -> tuple[dict[str, bytes], str]:
        """A modified file, a file staged and then edited again, an untracked file — aged past
        the guard's window, as the work of a session that is not writing right now."""
        self.append("company/data/company.md", "\nw toku A\n" if not on_origin_path else "\nw toku A — na drodze zmian B\n")
        self.write("drill-untracked.md", "nieśledzony A\n")
        self.append("departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md", "\nzastagowane A\n")
        git(self.path, "add", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md")
        self.append("departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md", "potem jeszcze w toku\n")
        wip = {p: self.read(p) for p in ("company/data/company.md", "drill-untracked.md", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md")}
        past = time.time() - 3 * 3600
        for p in wip:
            os.utime(self.path / p, (past, past))
        return wip, git(self.path, "ls-files", "-s", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--keep", action="store_true", help="leave the temporary directory for inspection")
    ap.add_argument("--json", help="write the summary here")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="smd-"))
    saved_env = dict(os.environ)
    os.environ.update({"CLAUDE_CONFIG_DIR": str(tmp / "claude"), "CLAUDE_CODE_SESSION_ID": "drill-session",
                       "EVENTS_WRITER": "alice"})
    os.environ.pop(S.RUNNING_ENV, None)
    (tmp / "claude" / "projects").mkdir(parents=True)
    summary: dict = {"repo_head": git(REPO, "rev-parse", "HEAD"), "scenarios": [], "events": []}
    t0 = time.time()
    origin = tmp / "origin.git"
    try:
        git(tmp, "clone", "-q", "--bare", str(REPO), str(origin))
        git(origin, "config", "gc.auto", "0")
        branch = git(origin, "symbolic-ref", "--short", "HEAD")
        summary["branch"] = branch
        st = {}
        for name in ("a", "b"):
            git(tmp, "clone", "-q", str(origin), str(tmp / name))
            for key, value in (("user.name", f"Drill {name.upper()}"), ("user.email", f"drill-{name}@example.com"),
                               ("gc.auto", "0")):
                git(tmp / name, "config", key, value)
            st[name] = Station(tmp / name, branch)
        A, B = st["a"], st["b"]
        summary["setup_s"] = round(time.time() - t0, 1)
        cfg = S.load_config(S.DEFAULT_CONFIG)

        def origin_head():
            return git(origin, "rev-parse", branch)

        def is_ancestor(sha, tip):
            return subprocess.run(["git", "merge-base", "--is-ancestor", sha, tip], cwd=str(origin)).returncode == 0

        def execute():
            started = time.time()
            res = S.execute(A.path, cfg)
            res["sync_s"] = round(time.time() - started, 1)
            for p in sorted((A.path / "events").glob("*/*/*.jsonl")):
                for x in p.read_text(encoding="utf-8").splitlines()[1:]:
                    e = json.loads(x) if x.strip() else {}
                    if e.get("typ") == "przebieg_synchronizacji" and e not in summary["events"]:
                        summary["events"].append(e)
            v = subprocess.run([sys.executable, "tools/events/validate.py"], cwd=str(A.path), capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
            res["ledger_validate_rc"] = v.returncode
            return res

        def scenario(name, t, res, checks, **extra):
            summary["scenarios"].append({"name": name, "seconds": round(time.time() - t, 1), "result": res,
                                         "checks": checks, **extra})

        # ── 1. typical ──
        t = time.time()
        n = A.next_id()
        B.write(f"{TASK_DIR}/cwiczenie-b.md", task(n + 100, "stacja B"))
        B.regen()
        B.commit("drill(B): zadanie stacji B", B.changed())
        theirs = B.push()
        start = A.head()
        A.write(f"{TASK_DIR}/cwiczenie-a.md", task(n + 101, "stacja A"))
        A.regen()
        A.commit("drill(A): zadanie stacji A", A.changed())
        A.write(NOTE, "---\ndescription: ćwiczenie synchronizacji\n---\n\nA\n")
        old = A.commit("drill(A): notatka", [NOTE])
        wip, staged = A.work_in_progress(on_origin_path=False)
        ours = git(A.path, "rev-list", f"{start}..{old}").splitlines()
        dates = {sha: git(A.path, "show", "-s", "--format=%cI", sha) for sha in ours}
        verify_before = A.verify_summary()
        res = execute()
        subjects = git(origin, "log", "--first-parent", "--format=%s", "-8", branch).splitlines()
        index = git(origin, "show", f"{branch}:registry/task-index.md")
        merge = git(origin, "rev-list", "--merges", "-1", branch)
        parents = git(origin, "rev-list", "--parents", "-n", "1", merge).split()[1:] if merge else []
        verify_after = A.verify_summary()
        scenario("1. typowy: oba zadania, indeks rejestru w konflikcie, praca w toku", t, res, {
            "wynik ok": res["result"] == "ok",
            "oba zadania w indeksie na originie": f"LABS-{n + 100}" in index and f"LABS-{n + 101}" in index,
            "commit scalający: pierwszy rodzic = HEAD A, drugi = origin z commitem B": parents == [old, theirs],
            "hashe naszych commitów na originie bez zmian": bool(ours) and all(is_ancestor(sha, origin_head())
                                                                               for sha in ours),
            "daty commitera naszych commitów bez zmian": all(git(origin, "show", "-s", "--format=%cI", sha) == d
                                                             for sha, d in dates.items()),
            "gałąź A = origin": A.head() == origin_head(),
            "praca w toku A bajt w bajt": all(A.read(p) == d for p, d in wip.items()),
            "zastagowanie A zachowane": git(A.path, "ls-files", "-s", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md") == staged,
            "bez pozostawionego worktree": A.worktrees() == 1,
            "weryfikator numerów zadań: nic nowego po przebiegu": verify_after[:2] == verify_before[:2],
            "wpis w dzienniku przechodzi walidację": res["ledger_validate_rc"] == 0,
        }, before=old, ours=ours, merge=merge, origin_log=subjects,
            task_ids_verify={"przed": verify_before[2], "po": verify_after[2]})

        # ── 2. content conflict and dirty files ──
        t = time.time()
        A.reset_to_origin()
        B.reset_to_origin()
        B.replace(TARGET, "## Kontekst", "## Kontekst (wersja stacji B)")
        B.append("company/data/company.md", "\nzmiana B\n")
        B.commit("drill(B): nagłówek kontekstu i firma", [TARGET, "company/data/company.md"])
        theirs = B.push()
        A.replace(TARGET, "## Kontekst", "## Kontekst (wersja stacji A)")
        old = A.commit("drill(A): nagłówek kontekstu", [TARGET])
        wip, staged = A.work_in_progress(on_origin_path=True)
        before = A.status()
        res = execute()
        run = res.get("run")
        base = Path(res["handoff"]).parent if res.get("handoff") else tmp / "none"

        def saved(sub, rel):
            p = base / sub / rel
            return p.read_bytes().replace(b"\r", b"").decode("utf-8") if p.exists() else ""

        checks = {
            "wynik konflikt": res["result"] == "konflikt",
            "HEAD A bez zmian": A.head() == old,
            "origin bez zmian": origin_head() == theirs,
            "status A bez zmian (poza wpisem przebiegu w dzienniku)": A.status(skip="events/") == before,
            "praca w toku A bajt w bajt": all(A.read(p) == d for p, d in wip.items()),
            "zastagowanie A zachowane": git(A.path, "ls-files", "-s", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md") == staged,
            "ref ours = nasz HEAD": git(A.path, "rev-parse", f"refs/sync-mechanical/{run}/ours", ok=False) == old,
            "ref upstream = origin": git(A.path, "rev-parse", f"refs/sync-mechanical/{run}/upstream", ok=False) == theirs,
            "wersja nasza w katalogu przebiegu": "wersja stacji A" in saved("ours", TARGET),
            "wersja cudza w katalogu przebiegu": "wersja stacji B" in saved("theirs", TARGET),
            "worktree zostawiony agentowi": A.worktrees() == 2,
        }
        state = base / "state.json"
        wt = json.loads(state.read_text(encoding="utf-8"))["worktree"] if state.exists() else None
        checks["scalenie w toku w worktree"] = bool(wt) and (
            Path(git(Path(wt), "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").exists()
        second = execute()
        checks["drugi przebieg czeka na pierwszy, bez drugiego worktree"] = (
            second["result"] == "konflikt" and A.worktrees() == 2)
        scenario("2. konflikt treści i brudne pliki", t, res, checks)
        if wt:
            git(Path(wt), "merge", "--abort", ok=False)
            git(A.path, "worktree", "remove", "--force", wt)

        # ── 3. dirty file in the way ──
        t = time.time()
        A.reset_to_origin()
        B.reset_to_origin()
        B.append("company/data/company.md", "\nzmiana B, druga\n")
        B.commit("drill(B): firma", ["company/data/company.md"])
        theirs = B.push()
        A.write(NOTE, "---\ndescription: ćwiczenie synchronizacji\n---\n\nA, druga\n")
        old = A.commit("drill(A): notatka, druga", [NOTE])
        wip, staged = A.work_in_progress(on_origin_path=True)
        res = execute()
        run = res.get("run")
        base = Path(res["handoff"]).parent if res.get("handoff") else tmp / "none"
        result_ref = git(A.path, "rev-parse", f"refs/sync-mechanical/{run}/result", ok=False)
        scenario("3. brudny plik na drodze zmian z originu", t, res, {
            "wynik konflikt": res["result"] == "konflikt",
            "HEAD A bez zmian": A.head() == old,
            "origin bez zmian — nic nie wypchnięto": origin_head() == theirs,
            "praca w toku A bajt w bajt": all(A.read(p) == d for p, d in wip.items()),
            "zastagowanie A zachowane": git(A.path, "ls-files", "-s", "departments/EXAMPLE_DEPARTMENT/data/consultant-profile.md") == staged,
            "kopia robocza w katalogu przebiegu": saved("working", "company/data/company.md").endswith("na drodze zmian B\n"),
            "nasza wersja w katalogu przebiegu": "zmiana B, druga" not in saved("ours", "company/data/company.md"),
            "wersja wyniku w katalogu przebiegu": "zmiana B, druga" in saved("result", "company/data/company.md"),
            "ref wyniku: pierwszy rodzic to nasz commit z niezmienionym numerem":
                git(A.path, "rev-parse", f"{result_ref}^1", ok=False) == old,
        })
        wt = json.loads((base / "state.json").read_text(encoding="utf-8")).get("worktree")
        if wt:
            git(A.path, "worktree", "remove", "--force", wt)

        # ── 4. identifier collision ──
        t = time.time()
        A.reset_to_origin()
        B.reset_to_origin()
        num = A.next_id()
        B.write(f"{TASK_DIR}/kolizja-b.md", task(num, "kolizja B"))
        B.commit("drill(B): zadanie z następnym numerem", [f"{TASK_DIR}/kolizja-b.md"])
        B.push()
        A.write(f"{TASK_DIR}/kolizja-a.md", task(num, "kolizja A"))
        old = A.commit("drill(A): zadanie z tym samym numerem", [f"{TASK_DIR}/kolizja-a.md"])
        res = execute()
        text = Path(res["handoff"]).read_text(encoding="utf-8") if res.get("handoff") else ""
        scenario("4. kolizja numeru zadania", t, res, {
            "wynik konflikt": res["result"] == "konflikt",
            "numer z kolizji w handoff.md": f"LABS-{num}" in text,
            "bez worktree": A.worktrees() == 1,
            "HEAD A bez zmian": A.head() == old,
        })
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        summary["total_s"] = round(time.time() - t0, 1)
        if a.keep:
            summary["tmp"] = str(tmp)
        else:
            for name in ("a", "b"):
                if not (tmp / name).exists():
                    continue
                for line in git(tmp / name, "worktree", "list", "--porcelain", ok=False).splitlines():
                    if line.startswith("worktree ") and Path(line[9:]).resolve() != (tmp / name).resolve():
                        git(tmp / name, "worktree", "remove", "--force", line[9:], ok=False)
            rmtree(tmp)

    failed = 0
    for sc in summary["scenarios"]:
        print(f"\n## {sc['name']} ({sc['seconds']} s, z tego przebieg {sc['result'].get('sync_s')} s) — "
              f"{sc['result']['result']}")
        print(f"   {sc['result']['sentence']}")
        for name, ok in sc["checks"].items():
            print(f"   {'OK ' if ok else 'ŹLE'} {name}")
            failed += not ok
    print("\nwpisy przebiegu w dzienniku: "
          + "; ".join(f"{e.get('wynik')} {e.get('przed')}→{e.get('po')}" for e in summary["events"]))
    print(f"przygotowanie {summary.get('setup_s')} s, całość {summary['total_s']} s; "
          f"sprawdzeń: {sum(len(s['checks']) for s in summary['scenarios'])}, nieudanych: {failed}")
    if a.json:
        Path(a.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
