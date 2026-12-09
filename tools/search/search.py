#!/usr/bin/env python3
"""Full-text search over the repository — a local SQLite3 index ranked with BM25.

It runs next to graft for a trial (decision of 29.09 recorded in the decision register:
evaluation of graft as a foundation candidate): graft indexes code only, and this
repository is mostly Markdown. During the trial agents ask both and a script over the session
transcripts counts whose results they went on to use — see README.md.

Three questions, the three the evaluation measured:

    tools/py tools/search/search.py find "<question in plain words>" [-n 8]   ranked files
    tools/py tools/search/search.py occ "<literal>" [--limit 200]             every file holding it
    tools/py tools/search/search.py deps <path>                               what points at a file
    tools/py tools/search/search.py build [--rebuild]                         (re)build the index
    tools/py tools/search/search.py stats

Every query brings the index up to date first — files changed, added or removed since the last
query are re-read, the rest is not touched — so an answer describes the working tree as it is,
uncommitted edits included. The index is a local cache (tools/search/.state/, ignored by git).
Set-aside material the working rules say not to read (archive/, output/, communication/, inbox/,
tasks/_archive/, status_archive.md) is not indexed.
"""
import argparse, json, os, re, sqlite3, subprocess, sys, time, unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
EXTS = {".md", ".py", ".yaml", ".yml", ".sh", ".js", ".mjs", ".toml"}
SKIP_SEGMENTS = {"archive", "output", "communication", "inbox", "_archive"}
SKIP_PREFIXES = ("sessions/", "graft/", "tools/search/.state/")
MAX_BYTES = 5_000_000
MD_WINDOW, CODE_WINDOW = 50, 60
# The same weights the evaluation measured (data/graft-ocena/): path, heading, body.
WEIGHTS = (6.0, 3.0, 1.0)
STOP = set("""a o i w z u na do od po za ze we dla przez jak jest sa czy co to sie gdzie ktory ktora ktore
ktorych jaki jaka jakie ile kto kiedy oraz lub albo ten ta te tego tej tym jako przy bez nad pod the of and
in to is for an""".split())


class NoFts5(RuntimeError):
    pass


def fold(s):
    """For comparing text with text in Python: accents removed and `ł` made `l`. Never for a MATCH query."""
    s = s.replace("ł", "l").replace("Ł", "L")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


def words(s):
    """The words of a MATCH query, lower-cased and otherwise left to the index's tokenizer, which removes
    accents itself. `unicode61` keeps `ł` (it has no accent to remove), so a word folded by `fold` would
    never meet the index: `materiał` is stored as `materiał`, not `material`."""
    return re.findall(r"[^\W_]+", s.lower())


TRACKED = ["ls-files", "-z"]
UNTRACKED = ["ls-files", "--others", "--exclude-standard", "-z"]


def _start(root, args):
    return subprocess.Popen(["git", "-C", root] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _listed(proc, args):
    out, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {err.decode('utf-8', 'replace').strip()}")
    return [p for p in out.decode("utf-8").split("\0") if p]


def git_paths(root):
    """The tracked files, then the untracked ones git does not ignore."""
    return _listed(_start(root, TRACKED), TRACKED) + _listed(_start(root, UNTRACKED), UNTRACKED)


def stat_all(root, paths):
    """→ {path: os.stat_result} for the paths that exist. One listing of each folder instead of a stat a file: on
    Windows the listing carries the same modification time and size a stat would ask each file for, at a third of
    the cost (16 thousand files, 3.12.2026). A path the listing does not show by its exact name — letter case that
    differs on disk, a folder that cannot be listed, a file gone — gets a stat of its own, so the answer is a
    stat's answer either way."""
    folders = {}
    for p in paths:
        folder, _, name = p.rpartition("/")
        folders.setdefault(folder, set()).add(name)
    out = {}
    for folder, names in folders.items():
        try:
            with os.scandir(os.path.join(root, folder) if folder else root) as entries:
                for e in entries:
                    if e.name in names:
                        try:
                            out[f"{folder}/{e.name}" if folder else e.name] = e.stat()
                        except OSError:
                            pass
        except OSError:
            pass
    for p in paths:
        if p not in out:
            try:
                out[p] = os.stat(os.path.join(root, p))
            except OSError:
                pass
    return out


def indexable(path):
    if os.path.splitext(path)[1] not in EXTS or path.startswith(SKIP_PREFIXES) or path.endswith("status_archive.md"):
        return False
    return not (SKIP_SEGMENTS & set(path.split("/")[:-1]))


def chunk(path, lines):
    """→ [(start_line, end_line, heading, body)], 1-based inclusive: Markdown at headings, code in windows."""
    if not path.endswith(".md"):
        return [(i + 1, min(i + CODE_WINDOW, len(lines)), os.path.basename(path), "\n".join(lines[i:i + CODE_WINDOW]))
                for i in range(0, max(len(lines), 1), CODE_WINDOW)]
    sections, start, heading = [], 0, os.path.basename(path)
    for i, ln in enumerate(lines):
        if ln.startswith("#") and i > start:
            sections.append((start, i, heading))
            start, heading = i, ln.lstrip("#").strip()
        elif ln.startswith("#"):
            heading = ln.lstrip("#").strip()
    sections.append((start, len(lines), heading))
    out = []
    for s, e, h in sections:
        for w in range(s, max(e, s + 1), MD_WINDOW):
            out.append((w + 1, min(w + MD_WINDOW, e), h, "\n".join(lines[w:min(w + MD_WINDOW, e)])))
    return out


def connect(db):
    os.makedirs(os.path.dirname(db), exist_ok=True)
    con = sqlite3.connect(db, timeout=60)
    con.execute("PRAGMA journal_mode=WAL")
    try:
        con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(path, heading, body, "
                    "tokenize='unicode61 remove_diacritics 2')")
    except sqlite3.OperationalError as e:
        if "fts5" in str(e).lower():
            raise NoFts5("this Python's SQLite has no FTS5 module — the index cannot be built on this station") from e
        raise
    con.execute("CREATE TABLE IF NOT EXISTS meta(id INTEGER PRIMARY KEY, path TEXT, start INT, end INT)")
    con.execute("CREATE INDEX IF NOT EXISTS meta_path ON meta(path)")
    con.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime_ns INT, size INT)")
    con.execute("CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT)")
    return con


def drop_file(con, path):
    ids = [r[0] for r in con.execute("SELECT id FROM meta WHERE path = ?", (path,))]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        con.execute(f"DELETE FROM chunks WHERE rowid IN ({marks})", part)
        con.execute(f"DELETE FROM meta WHERE id IN ({marks})", part)
    con.execute("DELETE FROM files WHERE path = ?", (path,))


def add_file(con, root, path, st):
    try:
        with open(os.path.join(root, path), encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        text = None
    if text is not None:
        for s, e, h, body in chunk(path, text.splitlines()):
            cur = con.execute("INSERT INTO chunks(path, heading, body) VALUES (?,?,?)", (path.replace("/", " / "), h, body))
            con.execute("INSERT INTO meta(id, path, start, end) VALUES (?,?,?,?)", (cur.lastrowid, path, s, e))
    # A file that cannot be read is still recorded, so it is not retried on every query.
    con.execute("INSERT OR REPLACE INTO files(path, mtime_ns, size) VALUES (?,?,?)", (path, st.st_mtime_ns, st.st_size))


def refresh(con, root, rebuild=False):
    """Bring the index in line with the working tree. → {"files", "changed", "removed", "seconds"}."""
    t0 = time.time()
    others = _start(root, UNTRACKED)        # untracked files are listed while the tracked ones are looked at
    try:
        tracked = [p for p in _listed(_start(root, TRACKED), TRACKED) if indexable(p)]
        stats = stat_all(root, tracked)
        untracked = [p for p in _listed(others, UNTRACKED) if indexable(p)]
    finally:
        if others.poll() is None:
            others.kill()
            others.communicate()
    stats.update(stat_all(root, untracked))
    # One refresh writes at a time, and it reads what the index knows only once it holds the lock: two queries
    # started together would otherwise both find a new file missing and both add its sections.
    if not con.in_transaction:
        con.execute("BEGIN IMMEDIATE")
    try:
        if rebuild:
            con.execute("DELETE FROM chunks"); con.execute("DELETE FROM meta"); con.execute("DELETE FROM files")
        known = {p: (m, s) for p, m, s in con.execute("SELECT path, mtime_ns, size FROM files")}
        seen, changed = set(), 0
        for path in dict.fromkeys(tracked + untracked):
            st = stats.get(path)
            if st is None or st.st_size > MAX_BYTES:
                continue
            seen.add(path)
            if known.get(path) == (st.st_mtime_ns, st.st_size):
                continue
            if path in known:
                drop_file(con, path)
            add_file(con, root, path, st)
            changed += 1
        removed = [p for p in known if p not in seen]
        for p in removed:
            drop_file(con, p)
        con.execute("INSERT OR REPLACE INTO state VALUES ('refreshed', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return {"files": len(seen), "changed": changed, "removed": len(removed), "seconds": round(time.time() - t0, 2)}


def stems(question):
    """Plain-words question → prefixes, a crude stem that meets Polish inflection halfway, as
    {the folded prefix, which finds the line in Python: the prefix as `words` gives it, for MATCH}."""
    out = {}
    for w in words(question):
        t = fold(w)
        if t in STOP or len(t) < 2:
            continue
        p = w[:max(4, round(len(w) * 0.7))] if len(w) >= 6 else w
        out.setdefault(fold(p), p)
    return out


def first_line(root, path, start, end, needles):
    """The first line in [start, end] whose folded text holds any needle; `start` when none does."""
    try:
        with open(os.path.join(root, path), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return start, ""
    for i in range(start - 1, min(end, len(lines))):
        low = fold(lines[i])
        if any(n in low for n in needles):
            return i + 1, lines[i].strip()
    return start, (lines[start - 1].strip() if 0 < start <= len(lines) else "")


def find(con, root, question, n=8):
    terms = stems(question)
    if not terms:
        return []
    q = " OR ".join(f'"{p}"*' for p in terms.values())
    rows = con.execute("SELECT m.path, m.start, m.end, chunks.heading, bm25(chunks, ?, ?, ?) AS r FROM chunks "
                       "JOIN meta m ON m.id = chunks.rowid WHERE chunks MATCH ? ORDER BY r LIMIT 400",
                       (*WEIGHTS, q)).fetchall()
    best = {}
    for path, start, end, heading, _ in rows:
        if path not in best:
            best[path] = (start, end, heading)
        if len(best) >= n:
            break
    out = []
    for path, (start, end, heading) in best.items():
        line, text = first_line(root, path, start, end, list(terms))
        out.append({"path": path, "line": line, "heading": heading, "text": text[:160]})
    return out


def phrase(s):
    toks = words(s)
    return '"' + " ".join(toks) + '"' if toks else None


def occurrences(con, root, literal, max_lines=2):
    """Every indexed file holding the literal exactly: FTS5 phrase narrows the candidates, the text decides."""
    q = phrase(literal)
    if not q:
        return []
    cands = sorted({r[0] for r in con.execute(
        "SELECT m.path FROM chunks JOIN meta m ON m.id = chunks.rowid WHERE chunks MATCH ?", ("{heading body} : " + q,))})
    out = []
    for p in cands:
        try:
            with open(os.path.join(root, p), encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        hits = [(i + 1, ln.strip()) for i, ln in enumerate(lines) if literal in ln]
        if hits:
            out.append({"path": p, "count": len(hits), "lines": [{"line": i, "text": t[:160]} for i, t in hits[:max_lines]]})
    return out


def graph_inbound(root, target):
    """Explicit edges into the target from the link graph's last published build (links and paths in code)."""
    path = os.path.join(root, ".graph", "graph.json")
    try:
        with open(path, encoding="utf-8") as f:
            g = json.load(f)
    except (OSError, ValueError):
        return [], None
    hits = sorted({(src, o.get("line") or 0) for src, outs in g.get("out", {}).items() for o in outs if o.get("to") == target})
    return [{"path": s, "line": ln} for s, ln in hits], g.get("built")


def deps(con, root, target):
    linked, built = graph_inbound(root, target)
    named = {}
    for literal in dict.fromkeys([target, os.path.basename(target)]):
        for hit in occurrences(con, root, literal, max_lines=1):
            if hit["path"] != target and hit["path"] not in named:
                named[hit["path"]] = hit["lines"][0]["line"]
    linked_paths = {h["path"] for h in linked}
    return {"linked": linked, "named": [{"path": p, "line": ln} for p, ln in sorted(named.items()) if p not in linked_paths],
            "graph_built": built}


def main():
    ap = argparse.ArgumentParser(description="Full-text search over the repository (SQLite3 + BM25), in trial next to graft.")
    ap.add_argument("cmd", choices=["find", "occ", "deps", "build", "stats"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("-n", type=int, default=8, help="find: how many files (default 8)")
    ap.add_argument("--limit", type=int, default=200, help="occ: how many files to print (default 200)")
    ap.add_argument("--rebuild", action="store_true", help="build: drop the index and read every file again")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=os.path.abspath(os.path.join(HERE, "..", "..")))
    ap.add_argument("--db", help="index file (default: <root>/tools/search/.state/index.sqlite)")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    db = a.db or os.path.join(root, "tools", "search", ".state", "index.sqlite")
    if a.cmd in ("find", "occ", "deps") and not a.arg:
        ap.error(f"{a.cmd} needs an argument")
    try:
        con = connect(db)
    except NoFts5 as e:
        print(f"tools/search: {e}", file=sys.stderr)
        return 3
    t0 = time.time()
    ref = refresh(con, root, rebuild=a.rebuild and a.cmd == "build")
    if a.cmd in ("build", "stats"):
        chunks = con.execute("SELECT count(*) FROM meta").fetchone()[0]
        res = dict(ref, chunks=chunks, bytes=os.path.getsize(db), db=os.path.relpath(db, root))
        print(json.dumps(res) if a.json else
              f"index: {res['files']} files, {chunks} chunks, {res['bytes'] // 1_000_000} MB in {res['db']} — "
              f"{res['changed']} re-read, {res['removed']} removed, {res['seconds']} s")
        return 0
    if a.cmd == "find":
        res = find(con, root, a.arg, a.n)
    elif a.cmd == "occ":
        res = occurrences(con, root, a.arg)
    else:
        res = deps(con, root, a.arg[2:] if a.arg.startswith("./") else a.arg)
    took = round(time.time() - t0, 2)
    if a.json:
        print(json.dumps({"query": a.arg, "command": a.cmd, "results": res, "index": ref, "seconds": took}, ensure_ascii=False))
        return 0
    head = f"(index {ref['files']} files, {ref['changed']} re-read; {took} s)"
    if a.cmd == "find":
        print(f'tools/search find — "{a.arg}" — {len(res)} files {head}')
        for i, r in enumerate(res, 1):
            print(f"{i}. {r['path']}:{r['line']}  [{r['heading']}]  {r['text']}")
    elif a.cmd == "occ":
        total = sum(r["count"] for r in res)
        print(f'tools/search occ — "{a.arg}" — {total} occurrences in {len(res)} files {head}')
        for r in res[:a.limit]:
            for ln in r["lines"]:
                print(f"{r['path']}:{ln['line']}: {ln['text']}")
            if r["count"] > len(r["lines"]):
                print(f"{r['path']}: … {r['count'] - len(r['lines'])} more")
        if len(res) > a.limit:
            print(f"… {len(res) - a.limit} more files (--limit)")
    else:
        print(f"tools/search deps — {a.arg} — linked from {len(res['linked'])} files, named in {len(res['named'])} more "
              f"{head}; link graph built {res['graph_built'] or 'never (run the link graph once)'}")
        for h in res["linked"]:
            print(f"  <- {h['path']}:{h['line']} (link or path in code)")
        for h in res["named"]:
            print(f"  <- {h['path']}:{h['line']} (named)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
