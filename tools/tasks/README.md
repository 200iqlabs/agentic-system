---
description: The task and board tools (tools/tasks) and the full rules of the status protocol that the board follows — the legend, the next step of every open matter and the day we go back to an outside party, reading and writing a board, the separation of roles, closed rows ageing out, the two shapes of a task identifier and how a new one is handed out (id_alloc.py), the seed tasks a release brings (seed.py), the public JSON reads of the registry and the report, the contract keys a repository with its own tools sets and the interface of its instance tools (reminders, session material); open it before writing a row in a status.md, before creating seed tasks, when a task needs a number, when a board and a task disagree, or before reading the registry from another tool
updated: 2026-12-05
review: when the status protocol, the close pass (close.py), the id scheme (id_alloc.py), the seed task format (seed.py), the `--json` reads, the contract keys or the instance tools' interface change
---
# tools/tasks — the task registry's tools and the status protocol

The scripts in this folder generate and check the task registry and the boards: `regen.py` (the registry index and the `AUTO` section of every `status.md`), `regen_today.py` (the `/today` report), `close.py` (the close pass after every commit: archiving, successors, closed rows), `successor.py`, `seed.py` (the seed tasks a release brings), `relink.py` (dead links), `serve.py` (the task view), `checks.py` (the five checks of the registry), `layout.py` (where the entities are) and the contract they all read, `schema.yaml`. The task model is in [`skills/sa-tasks/task-registry.md`](../../skills/sa-tasks/task-registry.md).

## The status protocol in full

Moved here from the rules core (`FOUNDATION.md` → *Status Protocol*, first stage of the core's budget): the core keeps the rules in short form; this section holds the reasons and the cases.


`status.md` in the entity folder is the **only** source of truth about the state of
work. This holds for every entity in every scope.

*Exception path:* state met outside `status.md` — a line in `catalog.md` or `data/`, a
sentence in a message — is a claim, not state: answer from the board and name the
difference; once the user confirms the change, record it as `Writing` says. An entity with
no `status.md` — say so, and do not rebuild its state from its other files.

### Separation of roles — never three copies of state

| File | Role | What is NOT in it |
|---|---|---|
| `status.md` | state of work: what is done, what we wait on, the narrative | file descriptions, **hand-written task rows** |
| `tasks/<slug>.md` | a task: owner, due date, priority (see `Task Registry`) | the state of the entity as a whole |
| `catalog.md` | map of the entity's files | **status** — no column, no section |
| the scope's `_index.md` | one row per entity + date of last activity | any entity's state spelled out |

Same rule as "No duplicates — one source of truth" below: state copied into three places
diverges after the first change somebody forgets to carry across.

**A task is not state.** An atomic item with an owner and a due date lives in `tasks/`,
and `status.md` shows it **only** through the section generated between the
`<!-- AUTO:START -->` / `<!-- AUTO:END -->` markers. A hand-written task row is a
configuration error — the linter reports it as an ERROR.

*Exception path:* an item that could be a task or a row — ask whether anybody on our side
has something to do: if so, it is a task file and the board shows it through `AUTO`; if we
only wait on an outside party and no task covers it, it is a hand-written row. Still
unclear — ask the user; the one outcome ruled out is a task and a row for the same item.

### The legend — closed, four states, two parts of the file

`🟢 DONE` · `🟡 OPEN` (in progress, the ball is on our side) · `🔴 BLOCKED` (waiting on
an outside party) · `⚪ TODO` (queued, not started).

| Part of `status.md` | Allowed markers | Where they come from |
|---|---|---|
| hand-written | `🔴` `🟢` | written by a human or an agent |
| generated (`AUTO`) | `⚪` `🟡` | the `status` field in `tasks/` files |

`⚪` and `🟡` never appear outside the `AUTO` section — they correspond to the `todo`
and `open` values in the task registry and have no hand-written variant.

A `🟡` or `🔴` row **must name whose side the ball is on** — a colleague for `🟡`, a
specific client, contractor or authority for `🔴`. "Waiting for a reply" without a subject
is useless. Waiting on one of our own people is never `🔴`, in a row or in a blocked task:
it is that person's task, and the sixth registry check (`checks.py`, `waiting`) reports it.

**Do not guess `🟡` vs `🔴`.** When generating a `status.md` from existing prose: if the
files do not say who holds the ball, ask the user rather than picking.

*Exception path:* a thread that ended without being done — dropped, cancelled, overtaken
by events — is closed all the same: `🟢` with the outcome in words, never a marker of your
own. Until the user says whose ball it is, write no row at all and list the thread in your
reply; a guessed marker reads exactly like a settled one.

### Next steps — what, who, by when

The rules core (`FOUNDATION.md` → *Every Open Matter Has a Next Step*) asks every open
matter for its next step, written in the home the matter already has — a next step kept
in a list beside the board is a second home that drifts from it. What it looks like in
each home:

| The matter | Its next step lives in | Who | By when |
|---|---|---|---|
| work on our side | the task | `owner` | `start` (the day it is picked up) or `due` (the deadline) |
| waiting on an outside party, no task covers it | the hand-written `🔴` row | the party, in the "waiting on" cell | the day we go back to them, in parentheses after the party: `Client X (since 3.11, we go back 17.11)` |
| waiting on an outside party, a task covers it | the `blocked` task | the party, first in `blocked_by` | after the party: `blocked_by: "Client X — offer sent 3.11; we go back 17.11"` |
| a meeting or a message with an outside party | the step agreed with them | as above | the date agreed with them, extracted into one of the rows above (`.claude/rules/communication.md`) |

The rows and fields are written in the board's language; the shape is what matters. The
day we go back sits in parentheses in a row and after the first spaced dash in
`blocked_by` because the waiting check (`checks.py`, `waiting`) reads the cell without its
parentheses and `blocked_by` up to that dash — so the date never reads as a party.

The day we go back is a promise to ourselves, not a guess about the other side: when it
comes and the party is still silent, we go back to them and write the next day, or close
the row `🟢` with the outcome in words. No script checks these days yet; the agent reads
them when it reads the board, and names to the person a row or a blocked task with no day,
or with a day already passed.

*Exception path:* the party named its own date ("we'll come back after the board meeting on
the 20th") — that date is the day, condition included, as extraction keeps it; the day is not
yours to set (a colleague's client, a negotiation the person runs) — propose one and ask,
and until they answer write the row without a day and say so; a matter nobody will move is
closed, never left open with no day.

### Reading

1. Read the entity's `status.md` **in full** before proposing any next steps.
2. Do **not** infer state from the prose of `catalog.md` or `_index.md`. They describe
   files, not state.
3. Run `git log --oneline -10 -- <entity path>` and reconcile it against the OPEN/TODO
   rows. A commit may report something shipped that the board never recorded —
   **flag that divergence to the user** before proposing next steps. This works only
   because of the "a commit message names the effect" rule in `Commit Convention`.

*Exception path:* a `status.md` past the long-file threshold — read it in full all the
same, in slices, and tell the user the board needs its closed rows aged out. A commit whose
message does not say whether the event happened settles nothing: keep the board as it is
and name the commit to the user rather than changing a row on the strength of it.

### Writing

After every delivery, sent deliverable, or other state-changing event, record the change
in **exactly one place**:

- event covered by a task in the registry → the `status` field in the task file
  (`done` plus a date in `closed`),
- waiting on an outside party, or closing a thread with no task → a row in the
  hand-written part of `status.md`.

This is part of the definition of "done": a task is not finished until the record has
been written. A `🟢` row in `status.md` for a registry task appears in the archiving step
that follows the commit carrying the closure — the close pass writes it when the board does
not name the task already — not when the `status` field changes.

*Exception path:* unsure whether the event has happened — a draft not confirmed as sent, a
call not confirmed as held — record nothing yet and ask; a record of what did not happen is
worse than a late one. One event that closes two tasks goes into each task's own `status`,
and into no hand-written row.

### Closed rows age out — `status_archive.md`

`status.md` keeps the **newest N closed (🟢) rows** — N is `status_closed_rows_kept` in
the lint config, default 15. Older closed rows are moved into
`<ENTITY>/status_archive.md` by the close pass that follows every commit touching the
entity (`tools/tasks/close.py`): the same table format, grouped by month, newest first. The
80-line threshold stays as a **backstop** (lint check #8), and check #16 warns on the row
count itself. `🔴` rows are **never** archived — they are live state, not history.

A row is not a day: a busy day closes several at once, so a count set to keep "about two
weeks" has to be read as rows, not as dates.

A closed row is a **headline with a link** to the `data/` file that holds the detail, not
the detail itself. Its **length** is watched by check #17, against
`status_row_max_chars` in the same config — because what a board costs to read is how
long its rows are, not only how many there are. A row that has grown into a paragraph is
condensed at `/sa-close-session`, **with the user's approval** — never silently.

Why the harness enforces this rather than the reader: the agent reads `status.md` **in
full** every time, so a board nobody prunes spends context on last month's closures on
every single question. The archive stays on disk — "what did we close in April" is a real
question, it is simply not one that has to be answered on every read.

*Exception path:* a long `🟢` row whose detail exists nowhere else — move the detail into a
`data/` file first, then condense the row with the user's approval as above. A row you
cannot tell closed from live stays on the board, is never archived, and you ask what it is.

## Obowiązki powtarzalne i decyzje otwarte — sprawdzenia rejestru

Przeniesione z części firmowej reguł (`company/RULES.md`, sekcja *Rejestr zadań*, pierwszy etap budżetu rdzenia): w pliku wczytywanym zawsze zostaje skrót, a pełna treść leży tutaj.

**Obowiązek powtarzalny — ustawowy albo nałożony przez firmę na siebie — ma wpis w rejestrze obowiązków encji, która go niesie** (zadanie o rejestrze obowiązków powtarzalnych): `data/duties.yaml` — u nas Firma dla obowiązków całej spółki (podatki, sprawozdanie finansowe, RODO, przegląd dostępów) i dział produktu dla prawa produktu. Wpis wskazuje zadanie cykliczne, które niesie obowiązek; kadencję i najbliższy termin niesie wyłącznie to zadanie. Ten sam skrypt sprawdzeń zgłasza w raporcie `/today` i w heartbeacie obowiązek, którego nie niesie żadne żywe zadanie; miejsce rejestru i nazwy pól wpisu — `duties` w [`tools/tasks/checks.yaml`](checks.yaml). Obowiązek jednorazowy z terminem to zwykłe zadanie z `due`, nie wpis rejestru.

## Odsyłacze i przebieg zamknięcia po commicie — wywołania w tym repozytorium

Przeniesione z części firmowej reguł (`company/RULES.md`, sekcja *Session Hygiene (`/lint`, `/sa-close-session`)*, pierwszy etap budżetu rdzenia): w pliku wczytywanym zawsze zostaje skrót, a pełna treść leży tutaj.

Martwe odsyłacze naprawia narzędzie z szablonu — konfiguracji nie potrzebuje:
`tools/py tools/tasks/relink.py` (samo sprawdzenie), `--apply` (naprawa tego, co
udowodni system plików), `--retarget STARY NOWY` (wykonanie podjętej decyzji). Kolejność
i podział „sam / subagent": rdzeń → *Session Hygiene*; procedura: skill `sa-relink`.

Zamknięcie sesji nie czeka na komendę: po każdym commicie hak uruchamia przebieg zamknięcia z szablonu z naszym kontraktem zadań i naszymi ustawieniami ([`tools/tasks/close.yaml`](close.yaml)) — następca zadania cyklicznego, zadania `done` w archiwum, przepięte odsyłacze, wiersz 🟢 na tablicy i starzenie wierszy, osobnym commitem tylko tych ścieżek. Commit przebiegu niesie dopisek dla właściciela każdego otwartego następcy (linia `Owner-note`, treść domyślna w `close.py`, etykiety `successor_owner_note` i `successor_owner_note_due` ją zastępują), bo hak przy commicie odrzuca nowe zadanie innej osoby bez dopisku — do 5.12.2026 przebieg cofał wtedy całe zamknięcie. Zadanie, którego nazwa jest już zajęta w `_archive/` (zadanie wracające tym samym tytułem), idzie tam jako `<nazwa>-<identyfikator>.md`, a odsyłacze idą za nim, nie do starego pliku o tej nazwie; raport i commit podają nową nazwę, a gdy zajęta jest i ona, zostaje na miejscu tylko to jedno zadanie. Martwy odsyłacz do takiej nazwy narzędzie odsyłaczy zgłasza zamiast naprawiać, bo nazwa nie mówi, o które z zadań chodzi — zadanie znajdziesz po identyfikatorze (`index_query.py --id`). Raport przebiegu wymienia zarchiwizowane zadania; na raport nie odpowiadasz. Ręcznie, dla tego, co przebieg zostawił, i do podglądu:

```bash
tools/py tools/tasks/close.py --schema tools/tasks/schema.yaml --config tools/tasks/close.yaml entity <ścieżka encji> --dry-run
tools/py tools/tasks/close.py --schema tools/tasks/schema.yaml --config tools/tasks/close.yaml pending
```

Następcę tworzy w nim narzędzie z szablonu `successor.py` — bez kontraktu tego repozytorium odmawia, bo identyfikator z jego prefiksem nie pasuje do domyślnego prefiksu szablonu. Kiedy i dlaczego bez pytania: rdzeń → *Task Registry*, „A task that comes back”.

## Identyfikator zadania — dwa kształty, przełącznik `id_scheme`

Decyzja z 25.10.2026. Kontrakt zadań (`schema.yaml`) mówi kluczem `id_scheme`, jak powstaje identyfikator **nowego** zadania:

| `id_scheme` | Kształt | Skąd numer | Kto ma |
|---|---|---|---|
| `sequential` (także brak klucza) | `<id_prefix>-<liczba>`, np. `REPO-1149` | najwyższy numer serii w repozytorium plus jeden (`regen.py --next-id`); rezerwacja pushem (`tools/task-reserve/`) | nasze repozytorium — dziś bez zmian |
| `entity-random` | `<prefiks encji>-NNNN`, np. `org-NNNN` (Firma), `sales-NNNN` (pudełko sprzedaży) | liczba z 1000–9999 losowana (`id_alloc.py`), dopóki żadne zadanie jej nie ma — żywe i w `_archive/`, w katalogu roboczym i na `origin/<gałąź główna>` z ostatniego pobrania; zajęta — losowanie od nowa (limit 200 prób, potem błąd) | repozytorium klienta od startu (`tools/_client/tools/tasks/schema.yaml`) |

**Prefiks encji** mówi, gdzie zadanie się urodziło: Firma — `prefix` z `company/company.yaml`; dział — `number_prefix` z jego `box.yaml`, a gdy go nie ma, `prefix` (`number_prefix` ma dział, którego numery mają mówić co innego niż nazwy jego skilli i ról: na przykład dział sprzedaży numeruje `sales-NNNN`, a jego skille i role zaczynają się od `acme-`); projekt i encja kolekcji — prefiks ich działu, a projektu i encji kolekcji Firmy — prefiks Firmy; zadanie w rejestrze bez encji (tylko gdy kontrakt na to pozwala, `registry_takes_tasks`) — `foundation_prefix` z kontraktu. Prefiks to małe litery i cyfry, słowa łączone `-`, każde od litery (`example-department` też). Encja bez prefiksu — odmowa z nazwą pliku, w który go wpisać; prefiksu się nie zgaduje. **Identyfikator nigdy się nie zmienia**, także przy przenosinach zadania do innej encji: prefiks zostaje ten z narodzin, a walidacja sprawdza tylko kształt.

**Oba kształty są ważne zawsze**, niezależnie od przełącznika: generator, linter (#10), rezerwacja, synchronizacja i jej wykrywacz kolizji, raport, widok i dziennik zdarzeń czytają i `<id_prefix>-<liczba>`, i `<prefiks encji>-NNNN`. Kształty trzyma `task_header.py` (`id_re`, `ENTITY_RANDOM_SHAPE`); narzędzia, które go nie importują, mają kopię wzorca, a `test_id_alloc.py` pilnuje, żeby się nie rozjechała. W prozie (odwołania, weryfikacja synchronizacji) `<prefiks>-NNNN` liczy się tylko pod prefiksami, które repozytorium deklaruje — ogólny kształt `słowo-NNNN` brałby `iso-8601` za zadanie.

```bash
tools/py tools/tasks/regen.py --next-id                        # sequential: następny numer serii
tools/py tools/tasks/regen.py --next-id --entity company       # entity-random: org-NNNN (bez --entity — odmowa z podpowiedzią)
tools/py tools/tasks/regen.py --next-id --entity departments/<DZIAŁ>[/projects/<PROJEKT>]
tools/py tools/tasks/id_alloc.py check                         # czy przełącznik może nadawać numery i czy dwie encje nie deklarują tego samego prefiksu (sonda onboardingu, linter #15)
tools/py tools/tasks/id_alloc.py prefixes                      # prefiksy encji, które repozytorium deklaruje, i skąd każdy pochodzi; ten sam prefiks u dwóch encji — ostrzeżenie
tools/py -m unittest tools/tasks/test_id_alloc.py
```

Kolizja `<prefiks>-NNNN` (dwie stacje wylosowały to samo między pobraniami — przy 9000 numerach rzadko) ma tę samą drogę co kolizja serii: rezerwacja (`reserve.py claim`) i synchronizacja (`tools/sync-git/task_ids.py`) przenumerowują ją **nowym losowaniem w tym samym prefiksie**, a numer serii — następnym numerem serii. Taski OS (`OS-n`) mają własną serię i przełącznik ich nie dotyczy.

## Czytanie rejestru filtrem — `index_query.py`

Indeks zadań (`registry/task-index.md`) ma „Żywe zadania” (bez zadań ⚪ bez dat — liczy je linia pod tabelą, wszystkie ma `--undated`) i tablicę `ID → ścieżka`; czytają go skrypty (`os_tasks`, moduł paska zadań) i sesje w innych repozytoriach. Agent nie wczytuje go w całości — pyta o to, czego potrzebuje:

```bash
tools/py tools/tasks/index_query.py --id REPO-199            # żywe zadanie albo wiersz „archiwum” ze ścieżką do _archive/
tools/py tools/tasks/index_query.py --group <group>          # skład grupy (sekcji „Grupy” w indeksie już nie ma)
tools/py tools/tasks/index_query.py --entity SALES --owner alice --status open
tools/py tools/tasks/index_query.py --undated --count        # zadania bez dat (pula do przeglądu)
tools/py tools/tasks/index_query.py --status done            # domknięte, czekają na archiwizację (sekcji w indeksie już nie ma; stopka je liczy)
tools/py tools/tasks/index_query.py --executor fabryka       # żywe zadania oddane wykonawcy (`executor`); nazwa spoza `executors` kontraktu — kod 2
```

Filtry łączą się (wszystkie muszą być spełnione); wynik to jedna linia na zadanie. Narzędzie czyta pliki zadań, nie indeks, więc nie jest od niego starsze. **Tablica `ID → ścieżka` obejmuje wyłącznie żywe zadania i nie rośnie o archiwum**: martwy odsyłacz do zadania kieruje do `_archive/` obok (rdzeń → *Task Registry*), a identyfikator zarchiwizowanego zadania rozwiązuje `--id`. Sekcje „Grupy” i „Domknięte, czekają na archiwizację” generator wypisuje tylko tam, gdzie kontrakt ma ich etykiety (`groups_heading`, `group_line_due`; `archive_heading`, `archive_line_closed`) — nasz kontrakt ich nie ma.

## Odczyt publiczny — `--json` obu poleceń

Narzędzia repozytorium zbudowanego na fundamencie czytają rejestr i raport dnia poleceniami z `--json` uruchamianymi jako osobny proces, nie importem modułów rejestru (zmiana `mechanizmy-rejestru-dla-instancji`, decyzja D7). Wyjście to jeden obiekt JSON w jednej linii, znaki spoza ASCII jako `\uXXXX`.

**`index_query.py --json`** przyjmuje filtry odpowiedzi tekstowej i `--date RRRR-MM-DD` — dzień, na który liczy się okno (domyślnie dziś). Obiekt ma klucze `version`, `date`, `tasks` i `rejected`; zadanie — `id`, `title`, `status`, `owner`, `priority`, `entity`, `entity_path`, `path`, `status_file`, `window`, `header`.

| Pole | Znaczenie |
|---|---|
| `version`, `date` | wersja odczytu (zasady niżej) i dzień okna jako tekst ISO |
| `tasks` | zadania przepuszczone przez filtry, w kolejności odpowiedzi tekstowej; `status` to słowo (`todo`, `open`, `blocked`, `done`), nie ikona |
| `entity`, `entity_path`, `status_file` | folder encji i ścieżki od korzenia; `null` bez encji, `status_file` także bez tablicy |
| `window` | klasa z `regen_today.partition` w dniu `date`: `overdue`, `due_today`, `in_play` albo `null` (zawsze dla `done`) |
| `header` | pola nagłówka tak, jak je czyta parser; daty jako tekst ISO |
| `rejected` | pliki odrzucone przez reguły nagłówka, bez względu na filtry: jeden wpis (`path`, `problem`) na problem |

**`regen_today.py --json`** przyjmuje opcje raportu (`--owner`, `--date`, `--silence-days`, `--skip-staged`) i `--moves N`. Obiekt ma `version` i `date` jak wyżej oraz:

| Pole | Znaczenie |
|---|---|
| `owner`, `threshold` | czyj raport (osoba albo `all`) i próg Ciszy w dniach |
| `sections` | stałe klucze `overdue`, `due_today`, `in_play`, `blocked_tasks`, `external` z numerami zadań; `null` bez etykiety sekcji (`blocked_task_line`, `external_*`), pusta to `[]` |
| `tasks` | numer → zadanie z sekcji w kształcie `index_query.py --json`, z tym samym oknem |
| `boards` | wiersze 🔴 tablic: `status_file`, `entity`, `topic`, `waiting_on` (`null`, gdy wiersz nie nazywa strony); z `status_columns` komórki z kontraktu, cięte do `status_cell_max_chars` |
| `quiet` | `entity`, `path`, `days` encji bez ruchu ponad próg, najstarsze pierwsze, z repozytorium `--root` |
| `entities` | encje folderowe: `entity`, `path`, `last_activity` (reguła klucza `activity`; `null` bez commita) i `moves` — N ostatnich ruchów (`date`, `subject`) z `--moves N`, inaczej `[]` |
| `rejected` | to samo co w `index_query.py --json` |

Tekst i JSON raportu liczy jedno wyliczenie (`regen_today.day_lists`), więc sekcje mają te same numery. `--moves N` czyta historię każdej encji drugi raz i wydłuża odczyt.

**Wersja.** Pole dodane nie zmienia `version`; usunięte albo o zmienionym znaczeniu podnosi ją o jeden. Zbiory kluczy przypinają `test_index_query.py` i `test_regen_today.py`.

**Kody wyjścia.** 0 — obiekt wypisany, także z pustymi listami. Kod 2 — błąd użycia albo kontrakt nie do użycia (zły klucz, zepsuty walidator): wyjście standardowe puste, komunikat na wyjściu błędów. Obiekt powstaje w całości przed wypisaniem.

**Błędy użycia (kod 2):** `--date` spoza `RRRR-MM-DD`; w `index_query.py` nieznany `--status`, `--json` z `--count`, `--limit` albo `--id`, `--date` bez `--json`; w `regen_today.py` `--json` z `--write` albo `--checks`, `--moves` bez `--json` albo poniżej zera.

## Klucze kontraktu dla instancji z własnymi narzędziami

Klucze kontraktu, które ustawia instancja z własnymi narzędziami (`id_allocation`, `activity`, `repeats`, `stages`, `field_validators`, `board_row_statuses`, `due_without_start`, `status_columns`, `status_cell_max_chars`, `successor`, `instance_tools`), ich wartości domyślne, etykiety raportu i interfejs narzędzi instancji (*Instance tools*) opisuje [`SPEC.md`](SPEC.md) obok. Bez żadnego klucza narzędzia zachowują się jak przed ich wprowadzeniem.

## Pula przeglądu

Miesięczny przegląd puli dostaje pulę w pliku, nie indeks: skrypt puli zapisuje z plików zadań żywe zadania bez `start` i bez `due`, bez zablokowanych, po jednej linii na zadanie (numer · tytuł · właściciel · priorytet) pod nagłówkami encji. Rola pisze propozycje obok, w `state/pool-review/_review-RRRR-MM.md`; liczby na górze tego pliku liczy to samo narzędzie (`write`). Obie ścieżki są poza gitem (`.gitignore`); plik puli rutyna usuwa po przebiegu, a plik propozycji znika w commicie z decyzjami podjętymi na nim (skill `sa-tasks`, tryb *Pool review*). Ręcznie ta sama lista: `index_query.py --undated`.

## Zadania startowe — `seed.py`

Wydanie fundamentu przywozi nie tylko narzędzia, ale i **wzory zadań**, które klient ma dostać na start (poznać raport dnia, założyć pierwszy dział, przejrzeć system po dwóch tygodniach). Wzór nie ma numeru: numer nadaje skrypt `seed.py` w chwili zakładania zadania, w kształcie, który kontrakt repozytorium nadaje nowym zadaniom (`id_scheme`, sekcja wyżej) — u klienta `<prefiks encji>-NNNN`, nadany raz i nigdy niezmieniany. Skrypt nie zna żadnego klienta ani żadnej osoby: bierze wzory z folderu, a zadania kładzie w `tasks/` wskazanej encji.

### Gdzie leżą wzory

| Dla kogo | Folder wzorów | Uwaga |
|---|---|---|
| Firma | `tools/tasks/seed/company/` | wzory fundamentu — jadą z wydaniem i aktualizacja je podmienia, więc własnych tu się nie dopisuje |
| dział | `<DEPARTMENT>/seed-tasks/` | domyślny folder wzorów działu; dom przewiduje rozpiska rozmieszczenia fundamentu, a sprawdzenie lintera nie wymaga wpisów w `catalog.md` (folder jest własną listą, jak `tasks/`) |
| dowolna encja | dowolny folder w repozytorium, opcja `--templates` | gdy wzory leżą gdzie indziej — na przykład w danych działu, z których korzysta skrypt pudełka; encję wskazuje `--home` |

Nazwa pliku wzoru to nazwa pliku zadania (`<slug>.md`). Pliki zaczynające się od `_` i `README.md` nie są wzorami.

### Format wzoru

Nagłówek zadania bez tego, co zna tylko rejestr (`id`, `created`, `status`, `start`, `due`, `source`), i treść Markdown zadania — sekcje jak w zwykłym zadaniu: po co, co zrobić, definicja ukończenia.

```markdown
---
title: "Założyć nocną rutynę"     # wymagane
owner: person                     # wymagane: `person` albo wartość `owners` z kontraktu zadań
priority: high                    # opcjonalnie, wartość `priorities`; bez pola — normal
start_in_days: 0                  # opcjonalnie, pełne dni od dnia założenia (0 = od dziś)
due_in_days: 14                   # opcjonalnie, pełne dni od dnia założenia; nie przed start_in_days
group: wdrozenie                  # opcjonalnie, trafia do pola grupy z kontraktu (`group_field`)
---

## Po co
…
```

- **Daty.** `start_in_days` zapisuje w zadaniu `start` = dziś + liczba dni, `due_in_days` — `due`. Wzór bez żadnego z nich daje zadanie bez dat, czyli wpadające do puli (rdzeń → *The window a task is current in*). Daty trzeba pisać jako liczby dni, nie jako daty: wzór jedzie do wielu repozytoriów w różnym czasie.
- **Właściciel.** `person` oznacza osobę stacji, na której skrypt biegnie (`person:` w `CLAUDE.local.md` albo `STATION_PERSON`, [`station_identity.py`](station_identity.py)). Stacja bez osoby: wzór z `owner: person` jest odmówiony z komunikatem, co dopisać — zadanie nie dostaje właściciela domyślnego, bo cudzy raport na cudzej stacji wygląda jak własny. Inna wartość trafia do zadania dosłownie, po sprawdzeniu z `owners`.
- **Treść** idzie do zadania bez zmian. Odsyłacze w treści pisze się jako ścieżki w znakach `kod`, nie jako linki Markdown: zadanie leży w innym folderze niż wzór i link względny przestałby prowadzić.
- **Błąd wzoru** (brak tytułu lub właściciela, pole spoza listy, pole, które zna tylko rejestr, `start_in_days` niebędące liczbą całkowitą ≥ 0, `due_in_days` przed `start_in_days`, priorytet lub właściciel spoza kontraktu) wymienia plik i powód; reszta wzorów idzie dalej.

Zadanie powstaje w `<encja>/tasks/<slug>.md` z nagłówkiem: `id`, `title`, `owner`, `status: todo`, `priority`, `created` (dziś), `start` i `due` (jeśli wzór je ma), grupa, `source: "seed:<ścieżka wzoru od korzenia repozytorium>"`.

### Polecenia

```bash
tools/py tools/tasks/seed.py plan  --schema tools/tasks/schema.yaml [--home all|company|<encja>] [--templates <folder>]
tools/py tools/tasks/seed.py apply --schema tools/tasks/schema.yaml [--home …] [--templates …]
tools/py tools/tasks/seed.py check --schema tools/tasks/schema.yaml [--home …] [--templates …]
```

| Polecenie | Co robi | Kod wyjścia |
|---|---|---|
| `plan` | wypisuje, które wzory czekają i jakie zadania z nich powstaną — numer, ścieżkę, tytuł, właściciela, daty — i niczego nie zapisuje; wzory już użyte wymienia jako `SKIP` | 0; 2, gdy jakiś wzór jest błędny albo odmówiony |
| `apply` | zakłada te zadania (`CREATED <ścieżka> <numer>`), potem przelicza indeks rejestru i tablice generatorem `regen.py`, tak jak robi to rejestr; nie robi `git add`, commita ani pusha | 0; 2, gdy jakiś wzór jest błędny albo odmówiony (reszta zostaje założona) |
| `check` | nic nie zapisuje i nie łączy się z siecią; sonda bloku onboardingu | 0 — nic nie czeka; 1 — czekają wzory; 2 — błąd |

`--home`: `all` (domyślnie) to Firma i każdy dział, który ma folder `seed-tasks/`; `company` — encja Firmy; inna wartość to ścieżka (od korzenia albo bezwzględna) lub jednoznaczna nazwa folderu encji — bez `--templates` musi to być dział. `--templates` wymaga jednej encji w `--home` i folderu wewnątrz repozytorium (ścieżka wzoru od korzenia jest znacznikiem w `source`). Opcje `plan` i `apply`: `--today RRRR-MM-DD` (dzień założenia, dla testów i powtarzalnych przebiegów), `--no-fetch` (bez kontaktu z siecią). Wspólne: `--root`, `--schema`. Skrypt pudełka, który ma wzory w danych swojego działu, woła: `seed.py apply --templates <folder wzorów> --home <encja>`.

### Numer zadania

Skrypt bierze numer z `regen.py` (`next_id`) dla encji, która dostaje zadanie, nad wszystkimi numerami drzewa roboczego (archiwa z `_archive/` wliczone), a gdy repozytorium ma `origin`, robi najpierw świeży `git fetch` jego gałęzi głównej i liczy też numery z jej wierzchołka (to samo odczytanie robi `tools/task-reserve/reserve.py next`, z tymi samymi ustawieniami zdalnego repozytorium i gałęzi). W `entity-random` każde zadanie dostaje `<prefiks encji>-NNNN` wylosowany pod prefiksem encji docelowej — Firma `org-…`, dział i jego projekty prefiks z `box.yaml` — a encja bez prefiksu odmawia swoich wzorów z nazwą pliku do uzupełnienia. Losowanie ma ziarno ze znacznika wzoru i dnia założenia, więc `plan` pokazuje numer, który `apply` tego dnia nada (a dwie stacje zakładające ten sam wzór tego samego dnia piszą ten sam plik). W `sequential` kilka zadań jednego przebiegu dostaje numery kolejne. Kolejność zakładania: po `start_in_days`, potem po `due_in_days`, potem po nazwie pliku wzoru; brakująca wartość jest za każdą podaną, więc wzór bez startu idzie po wszystkich ze startem, a wzór bez żadnej daty (pula) na końcu. Przebieg mówi jedną linią `numbers: …`, skąd wziął numery; brak `origin` albo nieudane pobranie to tylko adnotacja — numery idą wtedy z drzewa roboczego.

**Skrypt niczego nie wypycha ani nie commituje.** Numer jest zarezerwowany dopiero wtedy, gdy zadanie trafi na `origin`; do tego czasu inna stacja może nadać ten sam. Dlatego wołający zaraz po `apply` robi commit i push (albo oddaje utworzone pliki do `tools/py tools/task-reserve/reserve.py claim`, po jednym wywołaniu na zakres commita — ono przenumeruje zadanie, jeśli numer się zajął). Skrypt nie zna zakresów commitów ani zgody osoby na wypchnięcie, więc ich nie zgaduje.

### Idempotencja

Wzór, którego znacznik `source` jest już na jakimś zadaniu w `tasks/` albo `tasks/_archive/` encji docelowej, jest pomijany: drugi `apply` nic nie zakłada, także gdy zadanie zostało domknięte i zarchiwizowane. Znacznik czytany jest z linii nagłówka, więc zadanie z nagłówkiem, którego generator nie przeczyta, też się liczy. Skutki uboczne: zadanie **skasowane** albo **przeniesione do innej encji** zostanie założone ponownie — żeby zadania nie było, domyka się je (`done`), nie kasuje. Plik o nazwie wzoru, który już stoi w `tasks/` lub `tasks/_archive/` z innym źródłem, odmawia tylko tego jednego wzoru.

### Repozytorium dostawcy

W repozytorium, w którym powstaje fundament — rozpoznanym po znaczniku `tools/template-update/source-repository.md` (`SOURCE_MARKER` w `tools/template-update/update.py`; budowa repozytorium klienta go nie przenosi) — `plan`, `apply` i `check` niczego nie zakładają: wypisują jedną linię, że wzory są dla repozytoriów klientów, i kończą kodem 0 (`check` też 0). Bez tego wzory Firmy i pudełka założyłyby zadania klienta w naszym rejestrze przy onboardingu kolejnej osoby. Opcja `--force-vendor` (tylko do testów) zdejmuje tę blokadę.

### Kto uruchamia

Skrypt zakłada zadania, ale nie decyduje, kiedy: zadania w cudzym rejestrze zakłada się za zgodą osoby. Uruchamia go krok skilla konfiguracji wdrożenia, który pokazuje `plan` i woła `apply` po jej „tak”; sondą tego kroku jest `check`. Krok ten dopisuje ktoś inny — ten README opisuje tylko narzędzie.

### Testy

```bash
tools/py -m unittest tools/tasks/test_seed.py
```
