"""Kolizje identyfikatorów zadań po zaciągnięciu origin — wykrycie, plan, przepisanie.

    task_ids.py collisions                  które id noszą dwa zadania (drzewo robocze)
    task_ids.py collisions --against REF    zapowiedź kolizji PRZED scaleniem
    task_ids.py plan  [--upstream REF]      kto dostaje nowy numer i dlaczego
    task_ids.py rewrite [--upstream REF] --apply
    task_ids.py verify                      czy każde odwołanie rozwiązuje się do zadania
    task_ids.py duplicates --at REF [--known REF]…   numer pod dwiema ścieżkami w REF, którego
                                            żadna ze stron `--known` nie miała tak samo (strażnik
                                            przed wysyłką synchronizacji)

Bez `--upstream` REF to `origin/<gałąź główna>` — `main_branch` w tools/deployment/deployment.yaml.

Dlaczego to jest narzędziem, a nie akapitem instrukcji: odwołanie do skolidowanego
numeru jest **z definicji dwuznaczne** — ten sam `REPO-343` noszą wtedy dwa różne
zadania, więc `sed` po numerze przepisuje też cudze. 08.09.2026 obie kolidujące
pozycje siedziały w tej samej encji, a odwołania do `REPO-334` i `REPO-340` z pliku
danych jednego działu wskazywały na zadania innego działu — globalna zamiana zerwałaby je bez słowa.

PODZIAŁ PRACY. Narzędzie przepisuje samo tylko to, co **dowodzi ścieżką**: pole `id:`
oraz odwołania w formie `[REPO-N](ścieżka)`. Reszta — goły numer w prozie — trafia
na listę do rozstrzygnięcia przez agenta, z pełnym kontekstem linii. Zgadywanie po
encji pliku przetestowano i **myli się**: plik danych jednego działu rutynowo cytuje zadania innego działu.

DWA KSZTAŁTY. Identyfikator to `<id_prefix>-<liczba>` z jednej serii repozytorium albo
`<prefiks encji>-NNNN`, wylosowany (kontrakt zadań: `id_scheme`). Oba są ważne zawsze. Kolizja
pierwszego dostaje następny numer serii, drugiego — nowe losowanie w tym samym prefiksie
(tools/tasks/id_alloc.py), bo prefiks mówi, gdzie zadanie się urodziło. W prozie numer
`<prefiks encji>-NNNN` rozpoznaje się tylko pod prefiksami, które repozytorium deklaruje (Firma,
działy, fundament) — ogólny kształt `słowo-NNNN` brałby `iso-8601` za zadanie.
"""
import io, os, random, re, subprocess, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import read, write  # noqa: E402

SCHEMA = "tools/tasks/schema.yaml"
GENERATED = {"registry/task-index.md"}


def sh(*a):
    """Git podaje ścieżki i treść w UTF-8 — kodowanie musi być jawne.

    Samo `text=True` dekoduje stroną kodową systemu (na polskim Windowsie cp1250), więc
    `Baza kontaktów/` wracało jako `Baza kontaktĂłw/` i 35 śledzonych plików „nie istniało”:
    `verify` wywracał się na pierwszym z nich, a `collisions --against` pomijał je po cichu."""
    return subprocess.run(a, capture_output=True, text=True, encoding="utf-8")


def id_prefix():
    """Prefiks bierze się z kontraktu rejestru, nie z domysłu.

    Wzorzec `[A-Z]+-\\d+` łapie `SHA-1`, `PIT-0`, `MM-01`, `EXP-001` i kilkanaście innych
    oznaczeń żyjących w treści — `verify` tonął wtedy w setkach fałszywych alarmów."""
    try:
        for line in io.open(SCHEMA, encoding="utf-8"):
            m = re.match(r"^id_prefix:\s*(\S+)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return "REPO"


PREFIX = id_prefix()


def _task_modules():
    """(task_header, id_alloc, the task contract) z tools/tasks/ — kształty identyfikatora,
    prefiksy encji i losowanie — albo (None, None, {}), gdy się nie wczytają: wtedy narzędzie
    zna tylko kształt `<id_prefix>-<liczba>`, jak dawniej."""
    folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tasks")
    try:
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import task_header as th  # noqa: PLC0415
        import id_alloc as alloc  # noqa: PLC0415
        import yaml  # noqa: PLC0415
        with io.open(SCHEMA, encoding="utf-8") as f:
            contract = yaml.safe_load(f) or {}
        return th, alloc, contract if isinstance(contract, dict) else {}
    except Exception:  # noqa: BLE001 — bez modułów zostaje dawny kształt, nie awaria synchronizacji
        return None, None, {}


TH, ALLOC, CONTRACT = _task_modules()


def _entity_prefixes():
    if ALLOC is None:
        return []
    try:
        return ALLOC.known_prefixes(os.getcwd(), CONTRACT)
    except Exception:  # noqa: BLE001 — brak prefiksów to tylko węższe rozpoznawanie w prozie
        return []


ENTITY_PREFIXES = _entity_prefixes()
ID_SHAPE = TH.id_pattern(PREFIX) if TH else re.escape(PREFIX) + r"-\d+"
TASK_ID = re.compile(r"^id:\s*(" + ID_SHAPE + r")\s*$", re.M)
REF = re.compile(TH.text_id_pattern(PREFIX, ENTITY_PREFIXES) if TH else r"\b(" + PREFIX + r"-\d+)\b")


def seq_number(tid):
    """Numer identyfikatora serii `<id_prefix>-<liczba>`, None dla wylosowanego `<prefiks>-NNNN`."""
    m = re.fullmatch(re.escape(PREFIX) + r"-(\d+)", tid)
    return int(m.group(1)) if m else None


def id_key(tid):
    """Porządek wypisywania: najpierw seria po numerze, potem wylosowane po prefiksie i numerze."""
    n = seq_number(tid)
    if n is not None:
        return (0, "", n)
    head, _, tail = tid.rpartition("-")
    return (1, head, int(tail) if tail.isdigit() else 0)


def next_free(taken):
    """Pierwszy wolny numer serii — z identyfikatorów serii, nie z wylosowanych."""
    return max([n for n in (seq_number(k) for k in taken) if n is not None] or [0]) + 1


def new_number(tid, taken, nxt, path):
    """(nowy identyfikator dla skolidowanego `tid`, następny wolny numer serii): wylosowany
    dostaje nowe losowanie w tym samym prefiksie, numer serii — następny wolny. Losowanie jest
    powtarzalne — ziarnem jest numer i ścieżka ustępującego pliku — więc `plan` i `rewrite
    --apply` na tym samym drzewie dają ten sam nowy numer."""
    if seq_number(tid) is None and TH is not None and re.fullmatch(TH.ENTITY_RANDOM_SHAPE, tid):
        return ALLOC.redraw(tid, taken, random.Random(f"{tid}|{path}")), nxt
    return f"{PREFIX}-{nxt}", nxt + 1


def random_scheme():
    return bool(TH) and CONTRACT.get("id_scheme") == "entity-random"


def walk_md():
    """Wyłącznie pliki ŚLEDZONE PRZEZ GIT w tym repozytorium.

    Nie `os.walk` — pod `.claude/worktrees/` stoją checkouty innych sesji tego samego
    repo, więc chodzenie po katalogu widzi każde zadanie podwójnie i melduje setki
    nieistniejących kolizji. Ukryty folder odpada osobno (tak samo jak w generatorze zadań): w nim leży
    szablon, publikowany szkielet z własną, fikcyjną encją."""
    for p in sh("git", "ls-files", "-z", "*.md").stdout.split("\0"):
        if p and not _in_hidden_folder(p):
            yield p


def _in_hidden_folder(p):
    return any(part.startswith(".") for part in p.split("/")[:-1])


def is_task_path(p):
    """Plik zadania po ścieżce: Markdown pod `tasks/` (z `_archive/`), poza ukrytym folderem szablonu."""
    return p.endswith(".md") and not _in_hidden_folder(p) and "/tasks/" in "/" + p


def tasks():
    out = defaultdict(list)
    for p in walk_md():
        if not is_task_path(p):
            continue
        m = TASK_ID.search(io.open(p, encoding="utf-8").read())
        if m:
            out[m.group(1)].append(p)
    return out


def in_auto_regions(text):
    """Zakresy sekcji generowanych — odwołań w nich się nie rusza, przepisze je regen."""
    spans, i = [], 0
    while True:
        a = text.find("<!-- AUTO:START -->", i)
        if a == -1:
            return spans
        b = text.find("<!-- AUTO:END -->", a)
        b = len(text) if b == -1 else b
        spans.append((a, b))
        i = b + 1


def occurrences(tid, owners):
    """Wystąpienia poza plikami generowanymi, sekcjami AUTO i plikami-właścicielami."""
    hits = []
    for p in walk_md():
        if p in GENERATED or p in owners:
            continue
        t = io.open(p, encoding="utf-8").read()
        auto = in_auto_regions(t)
        for m in REF.finditer(t):
            if m.group(1) != tid or any(a <= m.start() < b for a, b in auto):
                continue
            ln = t.count("\n", 0, m.start()) + 1
            hits.append((p, ln, t.splitlines()[ln - 1]))
    return hits


def by_link(tid, path, line, owners):
    """Jedyna klasyfikacja, która niczego nie zgaduje: cel linku to ścieżka."""
    for m in re.finditer(r"\[[^\]]*" + re.escape(tid) + r"[^\]]*\]\(([^)]+)\)", line):
        target = os.path.normpath(os.path.join(os.path.dirname(path), m.group(1).split("#")[0]))
        for o in owners:
            if os.path.normpath(o) == target:
                return o
    return None


def window(line, tid, pad=110):
    """Wycinek linii wyśrodkowany na dopasowaniu.

    Nigdy nie ucinaj przed dopasowaniem: 08.09.2026 obcięcie na 190 znakach ukryło
    `REPO-340` w środku długiej linii i to odwołanie zostało nieprzepisane."""
    i = line.find(tid)
    a, b = max(0, i - pad), min(len(line), i + len(tid) + pad)
    return ("…" if a else "") + line[a:b].strip() + ("…" if b < len(line) else "")


def published(path, upstream):
    return sh("git", "cat-file", "-e", f"{upstream}:{path}").returncode == 0


def blob_at(spec):
    r = sh("git", "rev-parse", "--verify", "-q", spec)
    return r.stdout.strip() if r.returncode == 0 else None


def added_blobs(base, ref, path):
    """Treść, z jaką `path` dodawały commity od `base` po stronie `ref` — po jednej na commit."""
    shas = sh("git", "log", "--format=%H", "--full-history", "--no-renames", "--diff-filter=A", f"{base}..{ref}",
              "--", path)
    return {b for b in (blob_at(f"{c}:{path}") for c in shas.stdout.split()) if b}


def reservation_copy(base, against, ours_path, theirs_path):
    """Ścieżka, którą rezerwacja numeru położyła po obu stronach, gdy jedna strona przeniosła
    potem zadanie — albo None.

    Rezerwacja (tools/task-reserve/) dodaje plik na originie i ten sam plik, tą samą treścią,
    na gałęzi lokalnej. Zadanie zamknięte i zarchiwizowane po jednej stronie przed synchronizacją
    stoi wtedy pod dwiema ścieżkami: starą po stronie, która go nie ruszała, nową po tej, która
    je przeniosła. To jedno zadanie, nie kolizja — 11.10.2026 zapowiedź zgłosiła tak zadanie
    o roli naprawczej, a plan dawał mu nowy numer. Dowód bez zgadywania: ta sama
    ścieżka dodana z tą samą treścią po obu stronach od punktu rozejścia."""
    for path in (theirs_path, ours_path):
        if added_blobs(base, "HEAD", path) & added_blobs(base, against, path):
            return path
    return None


def moved_copy_in_tree(owners):
    """Kopia rezerwacji przeniesiona po jednej stronie, już w drzewie po scaleniu: dwa pliki
    z tym samym numerem, z których jeden stoi pod ścieżką dodaną w historii dwa razy z tą samą
    treścią (rezerwacja i jej kopia), a drugi powstał z niej przeniesieniem. Zwraca (kopia,
    zadanie, czy kopię zmieniono od jej dodania) albo None.

    Nie `git log --follow`: ten łączy dwa różne zadania o podobnej treści. Zawsze z
    `--full-history`: bez niego git na commicie scalającym idzie tylko stroną, z której wziął
    plik, i widzi jedno dodanie zamiast dwóch."""
    if len(owners) != 2:
        return None
    for copy, task in (owners, owners[::-1]):
        added = sh("git", "log", "--format=%H", "--full-history", "--no-renames", "--diff-filter=A", "--",
                   copy).stdout.split()
        blobs = {blob_at(f"{c}:{copy}") for c in added}
        if len(added) < 2 or len(blobs) != 1 or None in blobs:
            continue
        moves = sh("git", "log", "--format=", "--full-history", "--name-status", "-M", "--diff-filter=R", "--",
                   copy, task).stdout
        if not any(line.split("\t")[1:] == [copy, task] for line in moves.splitlines() if line.startswith("R")):
            continue
        return copy, task, sh("git", "hash-object", "--", copy).stdout.strip() != blobs.pop()
    return None


def contract_checked():
    """Kontrakt zadań w złym kształcie (`task_header.contract_problems`, bez walidatorów pól, np.
    `id_allocation` z nieznanym kluczem) kończy polecenie kodem 2, zanim cokolwiek policzy — także
    tam, gdzie numerów spoza katalogu roboczego nie trzeba czytać."""
    if TH is None:
        return
    problems = TH.contract_problems(CONTRACT)
    if problems:
        print(f"błąd: kontrakt zadań {SCHEMA}: " + "; ".join(problems), file=sys.stderr)
        sys.exit(2)


def taken_elsewhere():
    """Numery zajęte poza katalogiem roboczym: HEAD, wierzchołek originu i — jak mówi kontrakt
    (`id_allocation`) — inne gałęzie lokalne i zdalne oraz kopie robocze, czytane jednym czytnikiem
    przydziału (`id_alloc.taken_ids`, D1 zmiany `mechanizmy-rejestru-dla-instancji`). Nowy numer
    omija je wszystkie, więc przenumerowanie nie oddaje numeru, który niesie zadanie na innej
    gałęzi. Kształt kontraktu sprawdza najpierw `contract_checked()`. Ostrzeżenia czytnika idą na
    wyjście błędów. Bez modułów zadań — pusty zbiór, jak przed tą zmianą."""
    if TH is None or ALLOC is None or not hasattr(ALLOC, "taken_ids"):
        return set()
    contract_checked()
    try:
        origin_ref = f"refs/remotes/origin/{main_branch()}"
    except SystemExit as exc:  # main_branch() kończy się komunikatem, gdy gałęzi nie da się ustalić
        print(f"uwaga: {exc} — wierzchołka originu nie czytam", file=sys.stderr)
        origin_ref = None
    ids, warnings = ALLOC.taken_ids(os.getcwd(), CONTRACT, origin_ref=origin_ref)
    for line in dict.fromkeys(warnings):
        print(f"uwaga (numery): {line}", file=sys.stderr)
    return set(ids)


def build_plan(upstream):
    tk = tasks()
    dupes = {k: v for k, v in tk.items() if len(v) > 1}
    if not dupes:
        return []
    taken = set(tk) | taken_elsewhere()
    nxt = next_free(taken)
    plan = []
    for tid in sorted(dupes, key=id_key):
        owners = dupes[tid]
        moved = moved_copy_in_tree(owners)
        if moved:
            # Jedno zadanie pod dwiema ścieżkami — numer zostaje, odchodzi kopia rezerwacji.
            plan.append({"old": tid, "drop": moved[0], "keeps": [moved[1]], "changed": moved[2],
                         "owners": owners})
            continue
        pub = [p for p in owners if published(p, upstream)]
        if len(pub) == 1:
            # Numer stojący na upstreamie mógł już zostać zacytowany spoza tego
            # repozytorium — tego nie naprawimy żadnym greppem. Ustępuje ten drugi.
            loser, why = [p for p in owners if p not in pub][0], f"tamten stoi na {upstream}, ten nie"
        else:
            counts = {p: len(occurrences(tid, [q for q in owners if q != p])) for p in owners}
            lo = min(counts.values())
            cands = [p for p in owners if counts[p] == lo]
            if len(cands) == 1:
                loser, why = cands[0], f"mniej odwołań do przepisania ({lo})"
            else:
                def created(p):
                    m = re.search(r"^created:\s*(\S+)", io.open(p, encoding="utf-8").read(), re.M)
                    return m.group(1) if m else "9999"
                loser, why = sorted(cands, key=created)[-1], "równe odwołania — nowsze `created:` ustępuje"
        new, nxt = new_number(tid, taken, nxt, loser)
        taken.add(new)
        plan.append({"old": tid, "new": new, "path": loser,
                     "keeps": [p for p in owners if p != loser], "why": why, "owners": owners})
    return plan


def cmd_plan(upstream, apply_it):
    plan = build_plan(upstream)
    if not plan:
        print("brak kolizji identyfikatorów")
        return 0
    review = []
    for it in plan:
        if "drop" in it:
            print(f"\n{it['old']} — jedno zadanie, nie kolizja: kopia rezerwacji {it['drop']}, przeniesiona do "
                  f"{it['keeps'][0]}; numer zostaje")
            if it["changed"]:
                print(f"    kopię zmieniono od rezerwacji — przenieś zmiany do {it['keeps'][0]} i usuń kopię sam")
            else:
                print("    kopia bez zmian od rezerwacji — `--apply` ją usuwa")
            continue
        print(f"\n{it['old']} → {it['new']}   {it['path']}")
        print(f"    zostaje: {', '.join(it['keeps'])}")
        print(f"    powód:   {it['why']}")
        it["auto"] = []
        for p, ln, line in occurrences(it["old"], it["owners"]):
            who = by_link(it["old"], p, line, it["owners"])
            if who == it["path"]:
                it["auto"].append((p, ln))
                print(f"    ref[link→nasze] {p}:{ln}")
            elif who is not None:
                print(f"    ref[link→cudze] {p}:{ln}  (zostaje)")
            else:
                review.append((it["old"], it["new"], p, ln, window(line, it["old"])))
    if review:
        print(f"\n{'─' * 70}\nDO ROZSTRZYGNIĘCIA PRZEZ AGENTA — {len(review)} gołych odwołań w prozie.")
        print("Przeczytaj treść, ustal, o które z dwóch zadań chodzi, przepisz sam te,")
        print("które wskazują na przenumerowane. Encja pliku NIE rozstrzyga.\n")
        for old, new, p, ln, txt in review:
            print(f"  {old} (→{new} jeśli nasze)  {p}:{ln}\n      {txt}\n")
    if not apply_it:
        print("(plan — dopisz --apply, żeby przepisać `id:` i odwołania linkowe)")
        return 0
    for it in plan:
        if "drop" in it:
            if not it["changed"]:
                # `git rm`, nie samo usunięcie: plik śledzony, którego nie ma na dysku, wywraca
                # każde następne przejście po `git ls-files` (`collisions`, `verify`).
                sh("git", "rm", "-q", "--", it["drop"])
            continue
        # read/write keep the file's own line endings: text mode turned every LF into CRLF on Windows.
        s = read(it["path"])
        write(it["path"], s.replace(f"id: {it['old']}", f"id: {it['new']}", 1))
        byfile = defaultdict(list)
        for p, ln in it["auto"]:
            byfile[p].append(ln)
        for p, lns in byfile.items():
            L = read(p).splitlines(keepends=True)
            for ln in lns:
                L[ln - 1] = L[ln - 1].replace(it["old"], it["new"])
            write(p, "".join(L))
    dropped = sum(1 for it in plan if "drop" in it and not it["changed"])
    print(f"\n[+] przepisano {sum(1 for it in plan if 'drop' not in it)} identyfikatorów i odwołania linkowe"
          + (f"; usunięte kopie rezerwacji: {dropped}." if dropped else "."))
    print("    Zostaje: lista wyżej, potem regen rejestru, na końcu `verify`.")
    return 0


def ids_added(base, ref):
    """Identyfikatory zadań ZAŁOŻONYCH po danej stronie od punktu rozejścia."""
    out = {}
    for p in sh("git", "diff", "--name-only", "--diff-filter=A", "-z", base, ref).stdout.split("\0"):
        if not p or "/tasks/" not in "/" + p:
            continue
        blob = sh("git", "show", f"{ref}:{p}")
        if blob.returncode:
            continue
        m = TASK_ID.search(blob.stdout)
        if m:
            out[m.group(1)] = p
    return out


def tasks_at(ref):
    """{identyfikator: [ścieżki]} WSZYSTKICH zadań w drzewie `ref` — te same pliki, które `tasks()`
    czyta z katalogu roboczego, więc z `_archive/` i bez ukrytych folderów.

    Numer raz nadany nie wraca do puli, także po archiwizacji, więc wolny jest dopiero
    następny po największym w całym rejestrze — tak liczy generator (`regen.py --next-id`)
    i od tego numeru zaczyna `build_plan`.

    Czyta poleceniami niskiego poziomu (`ls-tree`, `cat-file --batch`), nie przez `git grep`:
    ten słucha ustawień osobistych (`grep.lineNumber`, `grep.patternType`, `color.grep`)
    i przy każdym z nich oddaje wynik, z którego nie wychodzi ani jeden numer — po cichu,
    bo brak trafień wygląda jak pusty rejestr (sprawdzone 30.09.2026)."""

    def refuse(why):
        # Numer policzony z części danych wyglądałby jak zapowiedź: do 30.09.2026 nieistniejący
        # ref dostawał „0 kolizji” z kodem 0, czyli odpowiedź nieodróżnialną od czystego zwiadu.
        print(f"błąd: nie da się przeczytać zadań z {ref}: {why}", file=sys.stderr)
        sys.exit(2)

    tree = sh("git", "ls-tree", "-r", "-z", "--name-only", ref)
    if tree.returncode:
        refuse(tree.stderr.strip())
    paths = [p for p in tree.stdout.split("\0") if is_task_path(p)]
    cat = subprocess.run(["git", "cat-file", "--batch"], capture_output=True,
                         input="".join(f"{ref}:{p}\n" for p in paths).encode("utf-8"))
    out, data, i = defaultdict(list), cat.stdout, 0
    for p in paths:
        # Odpowiedź na każdą ścieżkę: `<sha> blob <size>`, treść, nowa linia.
        nl = data.find(b"\n", i)
        head = data[i:nl].split() if nl != -1 else []
        if cat.returncode or len(head) != 3 or head[1] != b"blob":
            refuse(f"{p}: {cat.stderr.decode('utf-8', 'replace').strip() or 'brak obiektu'}")
        size = int(head[2])
        m = TASK_ID.search(data[nl + 1:nl + 1 + size].decode("utf-8", "replace"))
        i = nl + size + 2
        if m:
            out[m.group(1)].append(p)
    return out


def ids_at(ref):
    """Identyfikatory WSZYSTKICH zadań w drzewie `ref` (`tasks_at`)."""
    return set(tasks_at(ref))


def cmd_duplicates(at, known):
    """Strażnik przed wysyłką: numer, który drzewo `at` nosi pod więcej niż jedną ścieżką, a każde
    z drzew `known` pod mniejszą ich liczbą — podwójny numer, który zrobiło dopiero scalenie (synchronizacja mechaniczna woła to przed przesunięciem gałęzi i przed
    pushem, `land` — przed lądowaniem). Podwójny numer, który któraś strona już miała, to czyjś
    wcześniejszy stan, nie skutek tego scalenia — przechodzi, także gdy jedna strona przeniosła
    jedną z jego ścieżek (liczba ścieżek, nie ich zbiór: niezależny przegląd z 12.11). Kod 1
    znaczy wyłącznie podwójny numer, wypisany wierszem `DUPLIKAT`; błąd w środku — kod 2. Czyta tylko drzewa commitów (jak
    `collisions --against`), nie katalog roboczy: `verify` czyta wszystkie pliki Markdown i na tym
    repozytorium trwa kilka sekund (pomiar 12.11.2026: 8,7 s wobec 0,5 s na drzewo), a strony
    `known` czyta dopiero wtedy, gdy `at` w ogóle ma podwójny numer."""
    here = {k: v for k, v in tasks_at(at).items() if len(v) > 1}
    new = {}
    if here:
        before = [tasks_at(ref) for ref in known]
        new = {k: v for k, v in here.items() if len(v) > max((len(b.get(k, ())) for b in before), default=0)}
    for k in sorted(new, key=id_key):
        print(f"DUPLIKAT {k}: {', '.join(sorted(new[k]))}")
    held = len(here) - len(new)
    print(f"{len(new)} nowych duplikatów" + (f" (już podwójnych po jednej ze stron: {held})" if held else ""))
    return 1 if new else 0


def cmd_collisions(against=None):
    if against:
        contract_checked()
        # Przed rebasem obu stron nie ma jeszcze w jednym drzewie, więc samo przejście po
        # katalogu roboczym pokazuje zero. Kolizję widać dopiero przez porównanie numerów
        # NADANYCH po obu stronach od punktu rozejścia — i widać ją, zanim cokolwiek ruszysz.
        base = sh("git", "merge-base", "HEAD", against).stdout.strip()
        ours, theirs = ids_added(base, "HEAD"), ids_added(base, against)
        # Ten sam numer pod tą samą ścieżką po obu stronach to jedno zadanie, nie kolizja:
        # rezerwacja numeru pushem (tools/task-reserve/) kładzie zadanie na originie i ten sam
        # plik na gałęzi lokalnej. Różna treść pod tą samą ścieżką to konflikt treści — ten
        # zatrzyma rebase, nie zapowiedź numerów.
        both = sorted((k for k in set(ours) & set(theirs) if ours[k] != theirs[k]), key=id_key)
        moved = {k: reservation_copy(base, against, ours[k], theirs[k]) for k in both}
        for k in (k for k in both if moved[k]):
            other = ours[k] if moved[k] == theirs[k] else theirs[k]
            print(f"{k} -> jedno zadanie, nie kolizja: kopia rezerwacji {moved[k]}, przeniesiona po jednej "
                  f"stronie do {other}")
        both = [k for k in both if not moved[k]]
        for k in both:
            print(f"{k} -> nasze: {ours[k]}  |  {against}: {theirs[k]}")
        if random_scheme():
            print(f"{len(both)} kolizji zapowiedzianych; nowe numery losuje się w prefiksie encji "
                  "(id_scheme: entity-random)")
        else:
            # Wolny numer liczy się z CAŁEGO rejestru obu stron, nie z zadań założonych od punktu
            # rozejścia: 30.09.2026 żadna strona nie założyła zadania i zwiad podał jako pierwszy
            # wolny numer 1 — przy rejestrze sięgającym numeru 590. Losowanie w prefiksie encji
            # numeru tu nie podaje, więc zajętych spoza obu stron czyta się tylko w tej gałęzi.
            taken = ids_at("HEAD") | ids_at(against) | taken_elsewhere()
            print(f"{len(both)} kolizji zapowiedzianych; po scaleniu wolne numery od {PREFIX}-{next_free(taken)}")
        return 1 if both else 0
    d = {k: v for k, v in tasks().items() if len(v) > 1}
    for k in sorted(d, key=id_key):
        print(k, "->", ", ".join(d[k]))
    print(f"{len(d)} kolizji")
    return 1 if d else 0


LOG_LINE = re.compile(r"^\s*[-*]\s*\d{4}-\d{2}-\d{2}\b")


def archival(path, line):
    """Materiał historyczny wolno odsyłać do rzeczy, których już nie ma.

    Kształty rozpoznawane bez zgadywania:

    - **katalog** `_archive/` albo `archive/` — zapis tego, co było. `openspec/changes/archive/`
      trzyma dodatkowo NUMERY UMYŚLNIE NIEISTNIEJĄCE: `REPO-999999` jest tam przypadkiem
      testowym na odpowiedź 404, więc zgłoszenie go byłoby fałszywym alarmem;
    - **datowany wiersz dziennika** (`- 2026-08-17 …`) w indeksie scope'u — zdanie o tym, co
      wydarzyło się TAMTEGO DNIA. Przepisanie go nie naprawiłoby odwołania, tylko sfałszowało
      zapis; zadanie skreślone później nie czyni wpisu nieprawdziwym."""
    p = "/" + path
    return "/_archive/" in p or "/archive/" in p or bool(LOG_LINE.match(line))


def cmd_verify():
    tk = tasks()
    live, hist = defaultdict(list), defaultdict(list)
    for p in walk_md():
        t = io.open(p, encoding="utf-8").read()
        for m in REF.finditer(t):
            if m.group(1) in tk:
                continue
            line = t[t.rfind("\n", 0, m.start()) + 1:]
            line = line[:line.find("\n") if "\n" in line else len(line)]
            (hist if archival(p, line) else live)[m.group(1)].append(p)
    dupes = {k: v for k, v in tk.items() if len(v) > 1}
    for k, v in sorted(dupes.items()):
        print(f"DUPLIKAT {k}: {v}")
    for k in sorted(live, key=id_key):
        print(f"WISZĄCE (treść żywa)  {k}: {sorted(set(live[k]))[:3]}")
    for k in sorted(hist, key=id_key):
        print(f"wiszące (archiwum)    {k}: {sorted(set(hist[k]))[:2]}")
    print(f"\nzadań: {len(tk)}, duplikatów: {len(dupes)}, "
          f"wiszących w treści żywej: {len(live)} (w archiwum: {len(hist)})")
    return 1 if dupes or live else 0


def main_branch():
    """The repository's main branch on origin — its one home is `main_branch` in
    tools/deployment/deployment.yaml, read by that tool's reader (DEPLOYMENT_MAIN_BRANCH
    overrides it, `main` without either). Asked only when no REF is given."""
    reader = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deployment")
    if not os.path.isfile(os.path.join(reader, "deployment.py")):
        sys.exit(f"brak czytnika konfiguracji wdrożenia ({reader}) — podaj --upstream REF")
    if reader not in sys.path:
        sys.path.insert(0, reader)
    import deployment  # noqa: PLC0415  located at the time of use, see above
    try:
        return deployment.main_branch()
    except deployment.DeploymentError as exc:
        sys.exit(f"gałąź główna nieustalona: {exc} — podaj --upstream REF")


def main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    up = None
    for flag in ("--upstream", "--against"):
        if flag in a:
            up = a[a.index(flag) + 1]
    if up is None and a[0] in ("plan", "rewrite"):
        up = f"origin/{main_branch()}"
    if a[0] == "collisions":
        sys.exit(cmd_collisions(up if "--against" in a else None))
    if a[0] == "plan":
        sys.exit(cmd_plan(up, False))
    if a[0] == "rewrite":
        sys.exit(cmd_plan(up, "--apply" in a))
    if a[0] == "verify":
        sys.exit(cmd_verify())
    if a[0] == "duplicates":
        # Kod 1 to wyłącznie podwójny numer: zły argument i błąd w środku (wyjątek kończy się kodem 1)
        # dają 2, bo synchronizacja czyta 1 jako powód, żeby nie wysłać wyniku.
        if "--at" not in a or a.index("--at") + 1 >= len(a):
            print("duplicates potrzebuje --at REF", file=sys.stderr)
            sys.exit(2)
        known = [a[i + 1] for i, word in enumerate(a[:-1]) if word == "--known"]
        try:
            code = cmd_duplicates(a[a.index("--at") + 1], known)
        except Exception as exc:  # noqa: BLE001 — błąd sprawdzenia to nie podwójny numer
            print(f"błąd sprawdzenia podwójnych numerów: {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.exit(2)
        sys.exit(code)
    sys.exit(f"nieznana komenda: {a[0]}")


main()
