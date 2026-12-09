#!/usr/bin/env python3
"""Rozwiązywanie konfliktów scalania wg doktryny `/sync-git` krok 5b.

Istnieje, bo przy rebasie kilkudziesięciu commitów agent i tak napisze sobie taki
skrypt — a pisany od nowa w każdym przebiegu jest psuty od nowa. Polityka ma jeden
dom, tak samo jak każdy inny fakt w tym repozytorium.

    resolve.py list   <file>                  hunki z kotwicami
    resolve.py auto   <file> [...]            rozstrzyga to, co mechaniczne
    resolve.py pick   <file> <anchor> <mode> resztę, punktowo

Tryby `pick`: ours | theirs | both-ours-first | both-theirs-first |
              union-rows | union-rows-bydate

KOTWICA JEST FRAGMENTEM TREŚCI, NIE NUMEREM. Indeks hunka przesuwa się po każdej
rozwiązanej pozycji, więc adresowanie numerem trafia po pierwszej edycji w sąsiada —
kosztowało to jedno cofanie nagłówka `catalog.md` 08.09.2026.
"""
import io, os, re, subprocess, sys
from datetime import date

# diff3 (z sekcją bazy) i zwykły; sekcja bazy jest ignorowana
RX = re.compile(
    r"<<<<<<< [^\n]*\n(?P<a>.*?)\n?(?:\|\|\|\|\|\|\| [^\n]*\n.*?\n?)?"
    r"=======\n(?P<b>.*?)\n?>>>>>>> [^\n]*\n", re.S)

# data w dowolnym używanym w repo kształcie: 2026-09-08, 2026-09-08T09:00:00Z, z sekundami lub bez;
# nie kawałek dłuższej liczby (12026-10-01, 2026-10-011)
DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?(?!\d)")
# dzień i miesiąc z wierszy tablic („zamknięte 02.10”), z rokiem albo bez; nie kawałek numeru wersji (1.10.12)
DAY_MONTH = re.compile(r"(?<![\d.])(\d{2})\.(\d{2})(?:\.(\d{4}))?(?!\.?\d)")
# cel odnośnika Markdown: data w ścieżce pliku nie jest datą wpisu
LINK_TARGET = re.compile(r"\]\([^)]*\)")
# klucz wiersza: identyfikator zadania w obu kształtach — `REPO-12` albo `org-4821`
# `<entity prefix>-NNNN` — a copy of task_header.ENTITY_RANDOM_SHAPE (tools/tasks/task_header.py); tools/tasks/test_id_alloc.py holds the copies to it.
ROW_KEY = re.compile(r"`([A-Z]+-\d+|[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-\d{4})`")


def rebasing():
    """Podczas rebase'u HEAD to strona, NA którą przepinamy (upstream), a etykietowana
    to nasz odtwarzany commit. Przy zwykłym merge'u jest odwrotnie."""
    g = subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True, text=True, encoding="utf-8")
    d = g.stdout.strip() or ".git"
    return os.path.isdir(os.path.join(d, "rebase-merge")) or os.path.isdir(os.path.join(d, "rebase-apply"))


def sides(m, reb):
    """Zwraca (upstream, nasze) niezależnie od tego, czy to rebase czy merge."""
    return (m.group("a"), m.group("b")) if reb else (m.group("b"), m.group("a"))


def load(p):
    return io.open(p, encoding="utf-8").read()


def save(p, s):
    io.open(p, "w", encoding="utf-8").write(s)


def hunks(s):
    return list(RX.finditer(s))


def in_auto(s, pos):
    a = s.rfind("<!-- AUTO:START -->", 0, pos)
    b = s.rfind("<!-- AUTO:END -->", 0, pos)
    return a != -1 and a > b


def date_scalar(up, ou):
    """Jeden wiersz po obu stronach, identyczny poza samą datą — czyli skalar,
    którego trzymanie w dwóch egzemplarzach nie ma sensu."""
    if "\n" in up or "\n" in ou:
        return None
    if not (DATE.search(up) and DATE.search(ou)):
        return None
    if DATE.sub("", up).strip() != DATE.sub("", ou).strip():
        return None
    return up if DATE.search(up).group(0) >= DATE.search(ou).group(0) else ou


def anchor_of(text):
    for line in text.splitlines():
        line = line.strip()
        if len(line) > 12:
            return line[:60]
    return (text.strip()[:60] or "(pusto)")


def day_of(y, mo, d):
    """Dzień kalendarzowy albo None, gdy taki dzień nie istnieje (`2026-05-00`, `31.02`)."""
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def row_date(line, today):
    """Data wpisu wiersza: najnowszy dzień, który wiersz podaje, nie późniejszy niż dziś.
    Liczy się dzień, nie godzina — `2026-10-01T12:00` to ten sam dzień co `2026-10-01`,
    więc przy nim zostaje nasze najpierw. Pomija cele odnośników (ścieżka
    `outputs/…/2026-10-02-…` to data pliku, nie wiersza), dni, których nie ma w kalendarzu,
    i daty przyszłe (termin to nie dzień wpisu). `DD.MM` bez roku dostaje ostatni rok,
    w którym ten dzień już minął — tablica zapisuje to, co się stało; `29.02` szuka wstecz
    roku przestępnego. Brak daty → None."""
    text, found = LINK_TARGET.sub("]", line), []
    for m in DATE.finditer(text):
        y, mo, d = m.group(0)[:10].split("-")
        found.append(day_of(int(y), int(mo), int(d)))
    for m in DAY_MONTH.finditer(text):
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        if y:
            found.append(day_of(int(y), mo, d))
            continue
        # osiem lat wstecz zawsze obejmuje rok przestępny, także przez lukę stulecia (2100)
        for year in range(today.year, today.year - 9, -1):
            when = day_of(year, mo, d)
            if when and when <= today:
                found.append(when)
                break
    found = [f for f in found if f and f <= today]
    return max(found) if found else None


def union_rows(up, ou, bydate, today=None):
    """Suma wierszy tabeli, klucz = `PREFIX-N`. Domyślnie nasze najpierw; z `bydate`
    porządek chronologiczny malejąco po dacie wpisu (`row_date`), bo tablice w tym repo
    idą najnowsze u góry. Przy równej dacie zostaje nasze najpierw; wiersze bez daty
    idą pod datowane, w tej samej kolejności — o nich rozstrzyga data commita."""
    seen, rows = set(), []
    for line in [l for l in ou.splitlines() if l.strip()] + [l for l in up.splitlines() if l.strip()]:
        m = ROW_KEY.search(line)
        k = m.group(1) if m else line.strip()
        if k in seen:
            continue
        seen.add(k)
        rows.append(line)
    if bydate:
        when = [row_date(l, today or date.today()) for l in rows]
        dated = sorted((i for i, d in enumerate(when) if d), key=lambda i: when[i], reverse=True)
        rows = [rows[i] for i in dated] + [l for l, d in zip(rows, when) if not d]
    return "\n".join(rows)


def cmd_list(path):
    s, reb = load(path), rebasing()
    hs = hunks(s)
    if not hs:
        print("brak konfliktów")
        return 0
    print(f"# {path} — {len(hs)} hunk(ów), tryb: {'rebase' if reb else 'merge'}")
    for m in hs:
        up, ou = sides(m, reb)
        auto = "AUTO" if in_auto(s, m.start()) else ("skalar-daty" if date_scalar(up, ou) else "—")
        print(f"\n--- kotwica: {anchor_of(ou) or anchor_of(up)!r}   [mechaniczne: {auto}]")
        print("  upstream:", " / ".join(up.splitlines()[:3])[:200] or "(puste)")
        print("  nasze:   ", " / ".join(ou.splitlines()[:3])[:200] or "(puste)")
    return 0


def cmd_auto(path):
    s, reb = load(path), rebasing()
    out, last, done = [], 0, {"auto": 0, "skalar": 0, "identyczne": 0}
    for m in hunks(s):
        up, ou = sides(m, reb)
        rep = None
        if up.strip() == ou.strip():
            rep, k = up, "identyczne"
        elif in_auto(s, m.start()):
            # sekcja generowana — rozstrzyga regen z pól `status:`, nie scalanie.
            # Bierzemy stronę upstreamu, żeby plik nie odjeżdżał od origin bez potrzeby.
            rep, k = up, "auto"
        else:
            d = date_scalar(up, ou)
            if d is not None:
                rep, k = d, "skalar"
        if rep is None:
            continue
        out.append(s[last:m.start()])
        out.append(rep + "\n" if rep else "")
        last = m.end()
        done[k] += 1
    out.append(s[last:])
    save(path, "".join(out))
    left = len(hunks(load(path)))
    print(f"{path}: identyczne={done['identyczne']} AUTO={done['auto']} skalar={done['skalar']} → pozostało {left}")
    return 0 if left == 0 else 1


def cmd_pick(path, anchor, mode):
    s, reb = load(path), rebasing()
    hits = []
    for m in hunks(s):
        up, ou = sides(m, reb)
        if anchor in up or anchor in ou:
            hits.append((m, up, ou))
    if len(hits) != 1:
        print(f"kotwica {anchor!r} pasuje do {len(hits)} hunków — uściślij", file=sys.stderr)
        return 2
    m, up, ou = hits[0]
    rep = {
        "ours": ou,
        "theirs": up,
        "both-ours-first": ou + "\n" + up,
        "both-theirs-first": up + "\n" + ou,
        "union-rows": union_rows(up, ou, False),
        "union-rows-bydate": union_rows(up, ou, True),
    }[mode]
    save(path, s[:m.start()] + rep + "\n" + s[m.end():])
    print(f"{path}: {mode} → pozostało {len(hunks(load(path)))}")
    if mode == "union-rows-bydate":
        bez = sum(1 for l in rep.splitlines() if not row_date(l, date.today()))
        if bez:
            print(f"  {bez} wiersz(y) bez daty wpisu — stoją pod datowanymi, nasze najpierw; "
                  "ich porządek sprawdź datą commita (git log, krok 5 skilla sa-sync-git)")
    return 0


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "list":
        sys.exit(cmd_list(sys.argv[2]))
    if cmd == "auto":
        rc = 0
        for p in sys.argv[2:]:
            rc |= cmd_auto(p)
        sys.exit(rc)
    if cmd == "pick":
        sys.exit(cmd_pick(sys.argv[2], sys.argv[3], sys.argv[4]))
    sys.exit(f"nieznana komenda: {cmd}")


if __name__ == "__main__":
    main()
