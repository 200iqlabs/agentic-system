#!/usr/bin/env python3
"""Kolizje numerów z liczników rejestrów — decyzje, sprawdzenia lintera — przy syncu z originem.

    counters.py collisions --against REF [--ours REF]      zapowiedź PRZED rebase'em
    counters.py plan    --upstream REF --old OLD           po rebasie: nasze, cudze, mieszane
    counters.py rewrite --upstream REF --old OLD --apply   zapis naszych wystąpień
    counters.py verify                                     numery w rejestrach bez duplikatów

Wspólna opcja: --config PATH (domyślnie config.yaml obok skryptu) — rejestry, formy
odwołań i ścieżki wyłączone. Kod nie zna żadnej ścieżki repozytorium.

REGUŁA. Numer, który stoi na originie, zostaje; nasze numery nadane od punktu rozejścia,
od pierwszego skolidowanego w górę, dostają kolejne wolne numery w tej samej kolejności
(na przykład nasze D3–D5 → D7–D9, bo origin nadał wcześniej D3–D6). Kolejność
zostaje, więc rejestr dalej idzie rosnąco.

PRZYNALEŻNOŚĆ WYSTĄPIENIA rozstrzyga `git blame UPSTREAM..HEAD` na przepiętym drzewie.
Przed rebase'em nasze commity znały wyłącznie nasze numery, a commity originu — wyłącznie
swoje, więc wiersz z naszego przepiętego commita niesie nasz numer, a wiersz z originu —
cudzy. Wyjątkiem jest wiersz scalony ręcznie przy rozwiązywaniu konfliktu: jego treści nie
ma w naszym drzewie sprzed rebase'u (--old), może więc nieść numery obu stron naraz
(29.09: jeden wiersz specyfikacji lintera miał „#25” z originu i dwa nasze). Taki wiersz
narzędzie wykrywa, podpowiada z kontekstu i oddaje agentowi — nie przepisuje go samo.

REJESTR-FOLDER (`per_file: true`). Rejestrem może być folder, nie plik: wpisem jest każdy plik `*.md` pod
nim, na dowolnej głębokości (także `_archive/`), a numer czyta wzorzec `entry` wyłącznie w nagłówku YAML
pliku, od pierwszej linii `---` do następnej. Tożsamością wpisu jest nazwa pliku bez folderu: przeniesienie
do archiwum po jednej stronie nie jest kolizją, ta sama nazwa po obu stronach to jeden wpis, a różna treść
pod tą samą ścieżką to konflikt treści, nie kolizja numeru (jak w `task_ids.py`). `verify` czyta takie
pliki z dysku, więc liczy też wpis jeszcze bez commita.

LOSOWANIE (`renumber: draw`). Numer, który losuje kontrakt (taski OS, `OS-4821`), nie ma kolejności do
zachowania: ustępuje wyłącznie skolidowany i dostaje nowy z DRAW_LOW…DRAW_HIGH, którego nie ma żaden wpis
rejestru w bazie, u nas ani u nich, ani nie nadano go wcześniej w tym przebiegu. Ziarnem losowania jest
numer i tożsamość naszego wpisu, więc `collisions`, `plan` i `rewrite --apply` dają ten sam numer. Numer
w starym kształcie (`OS-37`) też dostaje losowanie. `verify` nie sprawdza wtedy kolejności.

PRZEMIANOWANIE PLIKU. Przy rejestrze-folderze nasz plik z nazwą kończącą się na `-<stary>.md` po zapisie
treści przechodzi `git mv` do końcówki `-<nowy>.md` w tym samym folderze (`<slug>.md` zostaje), a każde
wystąpienie starej nazwy (link) przepisuje się bez blame, bo nazwa należy tylko do naszego pliku; pomija
się `exclude` i sekcje AUTO. Zajęta nazwa docelowa, plik nieznaleziony albo linia
`id:` mieszana lub niepewna: plik zostaje pod starą nazwą, linki też, a pozycja idzie do NIEPEWNYCH (kod 1).

IDENTYFIKATOR WYLOSOWANY. Licznik może deklarować też drugi kształt: `<prefiks encji>-<litera>NNNN`
, wylosowany pod prefiksem encji zamiast kolejnego numeru serii — pola `drawn_entry`
i `drawn_reference` z grupą `id`. Kluczem takiego wpisu jest cały identyfikator, nie liczba: `org-D<NNNN>`
i `acme-D<NNNN>` to dwa różne. Kolizja to ten sam identyfikator nadany po obu stronach z różną
tożsamością; ustępuje tylko on — nowe losowanie w tym samym prefiksie i z tą samą literą, bo prefiks
mówi, gdzie decyzja się urodziła, a wylosowane nie mają kolejności, którą trzeba by zachować. Losowanie
jest powtarzalne (ziarnem jest identyfikator i tożsamość wiersza), więc `plan` i `rewrite --apply` dają
ten sam nowy identyfikator. Odwołanie kształtu serii wewnątrz wylosowanego nie
jest odwołaniem do serii.
"""
import argparse, os, posixpath, random, re, subprocess, sys
from collections import Counter, defaultdict

from common import DEFAULT_CONFIG, excluded, generated_lines, load_yaml, read, sh, to_root, write

NOT_COMMITTED = "0" * 40
# Numer wylosowanego identyfikatora: cztery cyfry bez zera na początku — jak losuje tools/tasks/id_alloc.py
# (LOW, HIGH, DRAW_ATTEMPTS) dla zadań i tools/decision-number/decision_number.py dla decyzji.
DRAW_LOW, DRAW_HIGH, DRAW_ATTEMPTS = 1000, 9999, 200
DRAWN_PARTS = re.compile(r"^(?P<pfx>.+)-(?P<letter>[A-Z]+)(?P<num>\d+)$")
# Tryby nadawania numeru skolidowanemu: kolejne po największym zajętym albo nowe losowanie (nagłówek modułu).
RENUMBER = ("sequence", "draw")


def load_config(path):
    cfg = load_yaml(path)
    cfg["counters"] = cfg.get("counters") or []
    cfg["exclude"] = cfg.get("exclude") or []
    for c in cfg["counters"]:
        for k in ("name", "registry", "entry", "reference"):
            if k not in c:
                sys.exit(f"konfiguracja {path}: licznik bez pola `{k}`")
        c["entry_rx"] = re.compile(c["entry"])
        c["reference_rx"] = re.compile(c["reference"])
        c["not_context_rx"] = re.compile(c["not_context"]) if c.get("not_context") else None
        c["keyed_rx"] = re.compile(c["keyed"]) if c.get("keyed") else None
        if bool(c.get("drawn_entry")) != bool(c.get("drawn_reference")):
            sys.exit(f"konfiguracja {path}: licznik `{c['name']}` — `drawn_entry` i `drawn_reference` idą w parze")
        c["drawn_entry_rx"] = re.compile(c["drawn_entry"]) if c.get("drawn_entry") else None
        c["drawn_reference_rx"] = re.compile(c["drawn_reference"]) if c.get("drawn_reference") else None
        for k in ("drawn_entry_rx", "drawn_reference_rx"):
            if c[k] is not None and "id" not in c[k].groupindex:
                sys.exit(f"konfiguracja {path}: licznik `{c['name']}` — `{k[:-3]}` bez grupy `id`")
        per_file = c.get("per_file")
        if per_file is None:
            per_file = False
        if not isinstance(per_file, bool):
            sys.exit(f"konfiguracja {path}: licznik `{c['name']}` — `per_file` musi być wartością logiczną "
                     f"(true albo false), jest `{per_file}`")
        c["per_file"] = per_file
        renumber = c.get("renumber")
        if renumber is None:
            renumber = "sequence"
        if renumber not in RENUMBER:
            sys.exit(f"konfiguracja {path}: licznik `{c['name']}` — `renumber` musi być jednym z: "
                     f"{', '.join(RENUMBER)}, jest `{renumber}`")
        c["renumber"] = renumber
    return cfg


def fmt(c, n):
    """Numer w formie odwołania (#26) — do wydruku; identyfikator wylosowany jest sam sobą."""
    if isinstance(n, str) and n:
        return n
    m = re.search(r"\(\?P<num>", c["reference"])
    return (c["reference"][:m.start()].replace("\\b", "") if m else "") + str(n)


def order(n):
    """Porządek kluczy: najpierw numery serii rosnąco, potem identyfikatory wylosowane alfabetycznie."""
    return (1, n) if isinstance(n, str) else (0, n)


# --- rejestr: kto nadał jaki numer ----------------------------------------------------

def entries(text, counter):
    """{numer: tożsamość} — tożsamością jest klucz wpisu, a bez niego cały wiersz."""
    out = {}
    for line in text.splitlines():
        m = counter["entry_rx"].search(line)
        if m:
            out[int(m.group("num"))] = m.groupdict().get("key") or line.strip()
    return out


def drawn_entries(text, counter):
    """{identyfikator wylosowany: tożsamość} — wiersze `drawn_entry`; pusto, gdy licznik go nie deklaruje."""
    out = {}
    rx = counter.get("drawn_entry_rx")
    if rx is None:
        return out
    for line in text.splitlines():
        m = rx.search(line)
        if m:
            out[m.group("id")] = m.groupdict().get("key") or line.strip()
    return out


def front_matter_entry(lines, counter):
    """(nr linii, dopasowanie) pierwszego wiersza `entry` w nagłówku YAML pliku-wpisu, od pierwszej linii
    `---` do następnej, albo None. Numer w treści pod nagłówkiem (wzmianka, wiersz tabeli) nie nadaje
    numeru. Linie dzieli się po znaku nowej linii, jak w `analyse`, więc numer linii zgadza się z wystąpieniami."""
    inside = False
    for i, line in enumerate(lines, 1):
        if line.lstrip("﻿").strip() == "---":
            if inside:
                return None
            inside = True
        elif inside:
            m = counter["entry_rx"].search(line)
            if m:
                return i, m
    return None


def registry_files_at(ref, counter):
    """[(ścieżka, treść)] plików `*.md` rejestru-folderu w danym commicie, na dowolnej głębokości.

    Treść idzie jednym `git cat-file --batch`, nie `git show` na plik (kilkaset plików). Folder nieobecny
    w ref daje pustą listę; błąd gita kończy narzędzie, bo pusty wynik wyglądałby jak brak kolizji."""
    reg = counter["registry"].rstrip("/")
    r = sh("git", "ls-tree", "-r", "-z", "--name-only", ref, "--", reg)
    if r.returncode:
        sys.exit(f"błąd: git ls-tree {ref} -- {reg}: {r.stderr.strip()} — bez listy plików rejestru "
                 "kolizja wyglądałaby na jej brak")
    paths = [p for p in r.stdout.split("\0") if p.endswith(".md")]
    if not paths:
        return []
    req = "".join(f"{ref}:{p}\n" for p in paths).encode("utf-8")
    r = subprocess.run(["git", "cat-file", "--batch"], input=req, capture_output=True)
    if r.returncode:
        sys.exit(f"błąd: git cat-file --batch ({ref}:{reg}): {r.stderr.decode('utf-8', 'replace').strip()}")
    out, data, pos = [], r.stdout, 0
    for p in paths:
        nl = data.find(b"\n", pos)
        if nl < 0:
            sys.exit(f"błąd: git cat-file --batch urwał odpowiedź przy {ref}:{p}")
        head = data[pos:nl].decode("utf-8", "replace")
        pos = nl + 1
        parts = head.split(" ")
        if len(parts) != 3 or not parts[2].isdigit():
            sys.exit(f"błąd: git cat-file --batch nie dał {ref}:{p} ({head})")
        size = int(parts[2])
        out.append((p, data[pos:pos + size].decode("utf-8", "replace")))
        pos += size + 1
    return out


def registry_files_on_disk(counter):
    """Ścieżki plików `*.md` rejestru-folderu w drzewie roboczym (z `/`, od korzenia); None bez folderu."""
    reg = counter["registry"].rstrip("/")
    if not os.path.isdir(reg):
        return None
    out = []
    for d, dirs, files in os.walk(reg):
        dirs.sort()
        out += [os.path.join(d, f).replace(os.sep, "/") for f in sorted(files) if f.endswith(".md")]
    return out


def draw_number(counter, n, identity, taken):
    """Nowy numer dla skolidowanego przy `renumber: draw`: z DRAW_LOW…DRAW_HIGH, spoza `taken`; losowanie
    powtarzalne (ziarnem numer i tożsamość naszego wpisu), więc zapowiedź, plan i zapis dają ten sam."""
    rng = random.Random(f"{fmt(counter, n)}|{identity}")
    for _ in range(DRAW_ATTEMPTS):
        candidate = rng.randint(DRAW_LOW, DRAW_HIGH)
        if candidate not in taken:
            return candidate
    sys.exit(f"błąd: brak wolnego numeru {fmt(counter, '')}{DRAW_LOW}–{DRAW_HIGH} dla {fmt(counter, n)} "
             f"po {DRAW_ATTEMPTS} losowaniach")


def registry_at(ref, counter):
    """{numer serii albo identyfikator wylosowany: tożsamość} rejestru w danym commicie."""
    if counter.get("per_file"):
        # Rejestr-folder: {numer: nazwa pliku}. Tożsamością jest nazwa bez folderu, więc przeniesienie
        # do `_archive/` po jednej stronie nie jest kolizją.
        out = {}
        for path, text in registry_files_at(ref, counter):
            hit = front_matter_entry(text.split("\n"), counter)
            if hit:
                out[int(hit[1].group("num"))] = posixpath.basename(path)
        return out
    r = sh("git", "show", f"{ref}:{counter['registry']}")
    if r.returncode:
        return {}
    return {**entries(r.stdout, counter), **drawn_entries(r.stdout, counter)}


def redraw(drawn_id, taken, seed):
    """Nowy identyfikator dla skolidowanego wylosowanego: ten sam prefiks i litera, numer z 1000–9999,
    którego `taken` nie ma; losowanie powtarzalne z ziarna."""
    m = DRAWN_PARTS.match(drawn_id)
    if not m:
        sys.exit(f"błąd: `{drawn_id}` nie ma kształtu <prefiks>-<litera><liczba>")
    rng = random.Random(seed)
    for _ in range(DRAW_ATTEMPTS):
        candidate = f"{m.group('pfx')}-{m.group('letter')}{rng.randint(DRAW_LOW, DRAW_HIGH)}"
        if candidate not in taken:
            return candidate
    sys.exit(f"błąd: brak wolnego numeru pod `{m.group('pfx')}-{m.group('letter')}` po {DRAW_ATTEMPTS} losowaniach")


def build_map(base, ours_ref, theirs_ref, counter):
    """Mapa naszych numerów → nowych (pusta, gdy nic nie koliduje) i opis stron.

    Kolizja: ten sam numer nadany po obu stronach od punktu rozejścia, z różną tożsamością.
    Ustępują nasze — od najmniejszego skolidowanego w górę, w tej samej kolejności, na
    kolejne numery po największym zajętym. Skolidowany identyfikator wylosowany ustępuje sam:
    nowe losowanie w tym samym prefiksie, wolne po obu stronach."""
    b = registry_at(base, counter)
    o = registry_at(ours_ref, counter)
    t = registry_at(theirs_ref, counter)
    ours_added = {n: v for n, v in o.items() if n not in b}
    theirs_added = {n: v for n, v in t.items() if n not in b}
    clash = sorted((n for n in set(ours_added) & set(theirs_added) if ours_added[n] != theirs_added[n]), key=order)
    info = {"ours_added": ours_added, "theirs_added": theirs_added, "collisions": clash}
    if not clash:
        return {}, info
    mapping = {}
    seq_clash = [n for n in clash if not isinstance(n, str)]
    if seq_clash and counter.get("renumber") == "draw":
        # Numery losowane nie mają kolejności: ustępuje tylko skolidowany, nowym losowaniem wolnym
        # w bazie, u nas, u nich i w tym przebiegu.
        taken_nums = {n for side in (b, o, t) for n in side if not isinstance(n, str)}
        for n in seq_clash:
            new = draw_number(counter, n, ours_added[n], taken_nums)
            taken_nums.add(new)
            mapping[n] = new
    elif seq_clash:
        moving = sorted(n for n in ours_added if not isinstance(n, str) and n >= seq_clash[0])
        nxt = max([n for n in t if not isinstance(n, str)]
                  + [n for n in o if not isinstance(n, str) and n not in moving] + [0]) + 1
        mapping.update({n: nxt + i for i, n in enumerate(moving)})
    taken = {n for side in (b, o, t) for n in side if isinstance(n, str)}
    for n in (n for n in clash if isinstance(n, str)):
        new = redraw(n, taken, f"{n}|{ours_added[n]}")
        taken.add(new)
        mapping[n] = new
    return mapping, info


# --- wystąpienia w przepiętym drzewie -------------------------------------------------

def candidates(counter, mapping, keys, lines):
    """Wystąpienia numerów z mapy: [(nr linii, start, koniec, stary numer)].

    Pozycje wskazują grupę `num` w linii — tylko ją się przepisuje. Goła liczba (wiersz
    tabeli, pozycja listy) liczy się wyłącznie w linii niosącej klucz wpisu o tym numerze:
    `| 25 |` w tabeli triażu korpusu to numer filmu, a nie sprawdzenie lintera. Identyfikator
    wylosowany (`drawn_reference`) przepisuje się w całości, a numer serii stojący wewnątrz niego
    (`D<NNNN>` w `org-D<NNNN>`) nie jest odwołaniem do serii."""
    gen, out = generated_lines(lines), []
    drawn_rx = counter.get("drawn_reference_rx")
    for i, line in enumerate(lines, 1):
        if i in gen:
            continue
        inside = []
        if drawn_rx is not None:
            for m in drawn_rx.finditer(line):
                inside.append((m.start("id"), m.end("id")))
                if m.group("id") in mapping:
                    out.append((i, m.start("id"), m.end("id"), m.group("id")))
        for m in counter["reference_rx"].finditer(line):
            n = int(m.group("num"))
            if n not in mapping:
                continue
            if any(a <= m.start("num") < b for a, b in inside):
                continue
            if counter["not_context_rx"] and counter["not_context_rx"].search(line[:m.start()]):
                continue
            out.append((i, m.start("num"), m.end("num"), n))
        if counter["keyed_rx"] is not None and keys:
            m = counter["keyed_rx"].search(line)
            if m and int(m.group("num")) in keys and f"`{keys[int(m.group('num'))]}`" in line:
                out.append((i, m.start("num"), m.end("num"), int(m.group("num"))))
    return sorted(set(out))


def blame(path, upstream):
    """Numer linii → sha commita z zakresu UPSTREAM..HEAD, który ją wprowadził; None dla
    linii spoza zakresu (stoi na originie albo wcześniej). Treść z katalogu roboczego
    (--contents), więc zmiana niezacommitowana daje same zera."""
    r = sh("git", "blame", "--porcelain", "--contents", path, f"{upstream}..HEAD", "--", path)
    if r.returncode:
        return None
    owner, boundary, cur = {}, set(), None
    for line in r.stdout.split("\n"):
        m = re.match(r"^([0-9a-f]{40}) \d+ (\d+)", line)
        if m:
            cur = m.group(1)
            owner[int(m.group(2))] = cur
        elif line == "boundary" and cur:
            boundary.add(cur)
    return {ln: (None if sha in boundary else sha) for ln, sha in owner.items()}


def show(ref, path):
    r = sh("git", "show", f"{ref}:{path}")
    return r.stdout if r.returncode == 0 else ""


def hint(line, a, b, old_text, up_text, pad=18):
    """Podpowiedź do wiersza mieszanego: w którym drzewie stoi fragment wokół numeru."""
    frag = line[max(0, a - pad):min(len(line), b + pad)]
    in_old, in_up = frag in old_text, frag in up_text
    return "nasze" if in_old and not in_up else "cudze" if in_up and not in_old else "nie wiadomo"


def window(line, a, b, pad=80):
    lo, hi = max(0, a - pad), min(len(line), b + pad)
    return ("…" if lo else "") + line[lo:a] + "⟦" + line[a:b] + "⟧" + line[b:hi] + ("…" if hi < len(line) else "")


def grep_files(counter, mapping, keys):
    """Zgrubny filtr plików przez `git grep`; dokładne dopasowanie robi Python.

    Szuka formy odwołania z numerami z mapy (`#25`), a nie samej liczby — inaczej
    ściągnąłby każdy plik, w którym stoi 25. Dla gołej liczby wystarczy klucz wpisu. Gdy
    przedrostek formy jest zwykłym tekstem, idą stałe ciągi (`-F`): na drzewie z 29.09
    trzy razy szybciej niż alternatywa w wyrażeniu regularnym. Identyfikatory wylosowane idą
    zawsze stałymi ciągami, osobnym przebiegiem."""
    found = []
    drawn = sorted(n for n in mapping if isinstance(n, str))
    if drawn:
        args = ["git", "grep", "-l", "-I", "-F"] + [x for n in drawn for x in ("-e", n)]
        found += [p for p in sh(*args, "--", ".").stdout.split("\n") if p]
    numbers = sorted(n for n in mapping if not isinstance(n, str))
    if not numbers:
        return list(dict.fromkeys(found))
    m = re.search(r"\(\?P<num>[^)]*\)", counter["reference"])
    prefix = re.sub(r"^\(\?[a-zA-Z]+\)", "", counter["reference"][:m.start()]).replace("\\b", "")
    if re.escape(prefix) == prefix or prefix == "#":
        pats = [f"{prefix}{n}" for n in numbers] + list(keys.values())
        ci = ["-i"] if counter["reference"].startswith("(?i)") else []
        args = ["git", "grep", "-l", "-I", "-F", *ci] + [x for p in pats for x in ("-e", p)]
    else:
        nums = "(" + "|".join(str(n) for n in numbers) + ")"
        coarse = counter["reference"][:m.start()] + nums + counter["reference"][m.end():]
        # git grep -E nie zna `\\b` ani flag w treści wzorca, a -P zależy od kompilacji gita
        coarse = re.sub(r"^\(\?[a-zA-Z]+\)", "", coarse).replace("\\b", "")
        args = ["git", "grep", "-l", "-I", "-i", "-E", "-e", coarse]
        if keys:
            args += ["-e", "|".join(re.escape(k) for k in keys.values())]
    found += [p for p in sh(*args, "--", ".").stdout.split("\n") if p]
    return list(dict.fromkeys(found))


def plan_renames(cfg, it):
    """Przemianowanie naszego pliku rejestru-folderu i linki ze starą nazwą: do `it["renames"]` i
    `it["links"]`, a pozycja, której nie da się przenieść pewnie, do `it["rename_unknown"]`.

    Plik przenosi się tylko wtedy, gdy jego nazwa kończy się na `-<stary>.md`; `<slug>.md` zostaje.
    Nazwa należy wyłącznie do naszego pliku (plik originu ma inną), więc każde jej wystąpienie
    przepisuje się bez blame; pomija się tylko `exclude` i sekcje AUTO."""
    c = it["counter"]
    on_disk = registry_files_on_disk(c) or []
    for n, new in sorted(it["mapping"].items(), key=lambda kv: order(kv[0])):
        name, tail = it["info"]["ours_added"].get(n), f"-{n}.md"
        if isinstance(n, str) or not isinstance(name, str) or not name.endswith(tail):
            continue
        found = [p for p in on_disk if posixpath.basename(p) == name]
        if len(found) != 1:
            why = (f"nie znaleziono naszego pliku `{name}` pod {c['registry']}" if not found
                   else "nasza nazwa stoi pod kilkoma ścieżkami: " + ", ".join(found))
            it["rename_unknown"].append((found[0] if found else f"{c['registry']}/{name}", n, why))
            continue
        src = found[0]
        dst = posixpath.join(posixpath.dirname(src), name[:-len(tail)] + f"-{new}.md")
        why = None
        if os.path.exists(dst):
            why = f"nazwa docelowa {dst} już istnieje"
        else:
            try:
                hit = front_matter_entry(read(src).split("\n"), c)
            except (OSError, UnicodeDecodeError):
                hit = None
            ln = hit[0] if hit and int(hit[1].group("num")) == n else None
            if ln is None:
                why = f"w nagłówku pliku nie ma linii `id:` z {fmt(c, n)}"
            elif any(p == src and q == ln for p, q, *_ in it["mixed"]):
                why = "linia `id:` jest mieszana"
            elif any(p == src and q == ln for p, q, *_ in it["unknown"]):
                why = "linia `id:` jest niepewna"
            elif not any(p == src and q == ln for p, q, *_ in it["ours"]):
                why = "linia `id:` nie wypadła jako nasza"
        if why:
            it["rename_unknown"].append((src, n, why))
            continue
        it["renames"].append((src, dst))
        new_name = posixpath.basename(dst)
        rx = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])")
        for path in [p for p in sh("git", "grep", "-l", "-I", "-F", "-e", name, "--", ".").stdout.split("\n") if p]:
            try:
                lines = read(path).split("\n")
            except (OSError, UnicodeDecodeError):
                continue
            gen = generated_lines(lines)
            hits = [(path, i, m.start(), m.end(), name, new_name)
                    for i, line in enumerate(lines, 1) if i not in gen for m in rx.finditer(line)]
            if not hits:
                continue
            if excluded(path, cfg["exclude"]):
                it["skipped"][path] += len(hits)
            else:
                it["links"] += hits


def verify_per_file(c):
    """`verify` rejestru-folderu: numery z nagłówków plików na dysku (wpis bez commita też się liczy),
    same duplikaty, bez kolejności. Zwraca liczbę duplikatów."""
    paths = registry_files_on_disk(c)
    if paths is None:
        print(f"{c['name']}: brak rejestru {c['registry']}")
        return 0
    listed = []
    for p in paths:
        try:
            hit = front_matter_entry(read(p).split("\n"), c)
        except (OSError, UnicodeDecodeError):
            continue
        if hit:
            listed.append(int(hit[1].group("num")))
    dup = sorted(n for n, k in Counter(listed).items() if k > 1)
    print(f"{c['name']}: wpisów {len(listed)}, duplikatów {len(dup)}"
          + (f" — {', '.join(fmt(c, n) for n in dup)}" if dup else ""))
    return len(dup)


def analyse(cfg, upstream, old):
    base = sh("git", "merge-base", old, upstream, check=True).stdout.strip()
    report = []
    for c in cfg["counters"]:
        mapping, info = build_map(base, old, upstream, c)
        keys = {}
        if c["keyed_rx"] is not None:
            keys = {n: k for n, k in info["ours_added"].items() if n in mapping and not k.startswith("|")}
        it = {"counter": c, "mapping": mapping, "info": info,
              "ours": [], "theirs": [], "mixed": [], "unknown": [], "skipped": Counter(),
              "renames": [], "links": [], "rename_unknown": []}
        report.append(it)
        if not mapping:
            continue
        for path in grep_files(c, mapping, keys):
            try:
                lines = read(path).split("\n")
            except (OSError, UnicodeDecodeError):
                continue
            found = candidates(c, mapping, keys, lines)
            if not found:
                continue
            if excluded(path, cfg["exclude"]):
                it["skipped"][path] += len(found)
                continue
            owners = blame(path, upstream)
            old_set = old_text = up_text = None
            for ln, a, b, n in found:
                sha = None if owners is None else owners.get(ln)
                if owners is None:
                    it["unknown"].append((path, ln, a, b, n, "git blame odmówił"))
                elif sha is None:
                    it["theirs"].append((path, ln, a, b, n))
                elif sha == NOT_COMMITTED:
                    it["unknown"].append((path, ln, a, b, n, "zmiana niezacommitowana — uruchom przed innymi przepisaniami"))
                else:
                    # Bez końcowego `\r` po obu stronach: `git show` daje treść z repozytorium
                    # (LF), a checkout z core.autocrlf=true pisze plik z CRLF — na stacji
                    # Windows każdy nasz wiersz szedł przez to do mieszanych (04.10.2026).
                    if old_set is None:
                        old_text = show(old, path)
                        old_set = {x.rstrip("\r") for x in old_text.split("\n")}
                    line = lines[ln - 1].rstrip("\r")
                    if line in old_set:
                        it["ours"].append((path, ln, a, b, n))
                    else:
                        if up_text is None:
                            up_text = show(upstream, path)
                        it["mixed"].append((path, ln, a, b, n, line, hint(line, a, b, old_text, up_text)))
        if c.get("per_file"):
            plan_renames(cfg, it)
    return report


def print_plan(report):
    todo = 0
    for it in report:
        c, mp, info = it["counter"], it["mapping"], it["info"]
        print(f"\n# {c['name']} — rejestr {c['registry']}")
        if not mp:
            print(f"  brak kolizji (nasze nowe: {len(info['ours_added'])}, z originu: {len(info['theirs_added'])})")
            continue
        print(f"  kolizje: {', '.join(fmt(c, n) for n in info['collisions'])} — numer z originu zostaje")
        print("  mapa naszych: " + ", ".join(f"{fmt(c, a)}→{fmt(c, b)}" for a, b in sorted(mp.items(), key=lambda kv: order(kv[0]))))
        print(f"  wystąpienia: nasze {len(it['ours'])} (w {len({(p, l) for p, l, *_ in it['ours']})} wierszach, "
              f"{len({p for p, *_ in it['ours']})} plikach) · cudze zostają {len(it['theirs'])} · "
              f"mieszane {len(it['mixed'])} · niepewne {len(it['unknown'])} · "
              f"w ścieżkach wyłączonych {sum(it['skipped'].values())}")
        for p, ln, a, b, n in it["ours"]:
            print(f"    nasze   {p}:{ln}  {fmt(c, n)}→{fmt(c, mp[n])}")
        for p, ln, a, b, old_name, new_name in it.get("links", []):
            print(f"    link    {p}:{ln}  {old_name}→{new_name}")
        for src, dst in it.get("renames", []):
            print(f"    plik    {src} → {dst}")
        if it["skipped"]:
            print("  wyłączone z konfiguracji, nieruszane — nie przepisuj ich "
                  "ręcznie: " + ", ".join(f"{p} ({k})" for p, k in sorted(it["skipped"].items())))
        if it["mixed"]:
            print("  WIERSZE MIESZANE — scalone przy rozwiązywaniu konfliktu, więc mogą nieść numery obu")
            print("  stron. Narzędzie ich nie przepisuje: przeczytaj i przepisz sam wystąpienia nasze.")
            print("  Podpowiedź mówi, w którym drzewie stoi fragment wokół numeru (sprzed rebase'u / origin):")
            for p, ln, a, b, n, line, h in it["mixed"]:
                print(f"    {p}:{ln}  {fmt(c, n)}→{fmt(c, mp[n])} jeśli nasze · podpowiedź: {h}")
                print(f"      {window(line, a, b)}")
        for p, ln, a, b, n, why in it["unknown"]:
            print(f"    NIEPEWNE {p}:{ln}  {fmt(c, n)} — {why}")
        for p, n, why in it.get("rename_unknown", []):
            print(f"    NIEPEWNE {p}  {fmt(c, n)} — plik zostaje pod starą nazwą: {why}")
        todo += len(it["mixed"]) + len(it["unknown"]) + len(it.get("rename_unknown", []))
    return todo


def apply(report):
    byfile, spans, moves = defaultdict(list), defaultdict(list), []
    for it in report:
        # Linki ze starą nazwą pliku (rejestr-folder): przepisuje się całą nazwę, bez blame.
        for p, ln, a, b, _old_name, new_name in it.get("links", []):
            byfile[p].append((ln, a, b, new_name))
            spans[p].append((ln, a, b))
        moves += it.get("renames", [])
    for it in report:
        for p, ln, a, b, n in it["ours"]:
            if any(q == ln and x <= a < y for q, x, y in spans[p]):
                continue  # numer wewnątrz starej nazwy pliku przepisuje już nowa nazwa
            byfile[p].append((ln, a, b, str(it["mapping"][n])))
    for p, edits in byfile.items():
        L = read(p).split("\n")
        # od prawej do lewej, jednym przebiegiem: D3→D7 i D7→D9 w jednej linii nie
        # mogą przejść łańcuchem, jak przy kolejnych `sed`.
        for ln, a, b, new in sorted(edits, key=lambda e: (e[0], -e[1])):
            L[ln - 1] = L[ln - 1][:a] + new + L[ln - 1][b:]
        write(p, "\n".join(L))
    n = sum(len(v) for v in byfile.values())
    print(f"\n[+] przepisano {n} wystąpień w {len(byfile)} plikach. Wiersze mieszane i niepewne (wyżej) — do ręki.")
    failed = 0
    for src, dst in moves:
        r = sh("git", "mv", src, dst)
        if r.returncode:
            failed += 1
            print(f"[!] git mv {src} → {dst} odmówił: {r.stderr.strip()} — linki wskazują już nową nazwę, "
                  "przenieś plik sam")
    if moves:
        print(f"[+] przeniesiono {len(moves) - failed} z {len(moves)} plików pod końcówkę nowego numeru (git mv)")
    return failed


def cmd_collisions(cfg, against, ours):
    base = sh("git", "merge-base", ours, against, check=True).stdout.strip()
    total = 0
    for c in cfg["counters"]:
        mapping, info = build_map(base, ours, against, c)
        if not mapping:
            print(f"{c['name']}: brak kolizji (nasze nowe {len(info['ours_added'])}, "
                  f"{against}: {len(info['theirs_added'])})")
            continue
        total += len(info["collisions"])
        print(f"{c['name']}: kolizje {', '.join(fmt(c, n) for n in info['collisions'])}; po scaleniu nasze "
              + ", ".join(f"{fmt(c, a)}→{fmt(c, b)}" for a, b in sorted(mapping.items(), key=lambda kv: order(kv[0]))))
    print(f"{total} kolizji zapowiedzianych")
    return 1 if total else 0


def cmd_verify(cfg):
    bad = 0
    for c in cfg["counters"]:
        try:
            if c.get("per_file"):
                bad += verify_per_file(c)
                continue
            text = read(c["registry"])
        except OSError:
            print(f"{c['name']}: brak rejestru {c['registry']}")
            continue
        listed = [int(m.group("num")) for m in map(c["entry_rx"].search, text.splitlines()) if m]
        dup = sorted(n for n, k in Counter(listed).items() if k > 1)
        # Numery losowane (`renumber: draw`) nie mają kolejności — tylko duplikaty.
        desc = ([] if c.get("renumber") == "draw" else
                [f"{fmt(c, a)} przed {fmt(c, b)}" for a, b in zip(listed, listed[1:]) if b < a])
        # Wylosowane nie mają kolejności — tylko duplikaty.
        drawn = ([m.group("id") for m in map(c["drawn_entry_rx"].search, text.splitlines()) if m]
                 if c.get("drawn_entry_rx") is not None else [])
        dup += sorted(n for n, k in Counter(drawn).items() if k > 1)
        print(f"{c['name']}: wpisów {len(listed) + len(drawn)}, duplikatów {len(dup)}"
              + (f" — {', '.join(fmt(c, n) for n in dup)}" if dup else "")
              + (f"; poza kolejnością rosnącą: {'; '.join(desc[:5])}" if desc else ""))
        bad += len(dup)
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["collisions", "plan", "rewrite", "verify"])
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--against", help="collisions: gałąź originu, z którą porównać")
    ap.add_argument("--ours", default="HEAD", help="collisions: nasza strona (domyślnie HEAD)")
    ap.add_argument("--upstream", help="plan/rewrite: ref, na który przepięto nasze commity")
    ap.add_argument("--old", help="plan/rewrite: nasz HEAD sprzed rebase'u (tag odwrotu z kroku 0)")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    cfg = load_config(os.path.abspath(a.config))
    to_root()
    if a.cmd == "collisions":
        if not a.against:
            sys.exit("collisions wymaga --against REF — bez niego drugiej strony nie ma w drzewie")
        sys.exit(cmd_collisions(cfg, a.against, a.ours))
    if a.cmd == "verify":
        sys.exit(cmd_verify(cfg))
    if not (a.upstream and a.old):
        sys.exit(f"{a.cmd} wymaga --upstream REF i --old OLD (nasz HEAD sprzed rebase'u)")
    report = analyse(cfg, a.upstream, a.old)
    todo, failed = print_plan(report), 0
    if a.cmd == "rewrite" and a.apply:
        failed = apply(report)
    elif any(it["ours"] for it in report):
        print("\n(plan — `rewrite --apply` zapisze wystąpienia oznaczone „nasze”)")
    sys.exit(1 if todo or failed else 0)


if __name__ == "__main__":
    main()
