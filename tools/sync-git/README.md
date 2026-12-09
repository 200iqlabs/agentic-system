# tools/sync-git — narzędzia obiegu z originem

Trzy skrypty wywoływane przez skill [`sa-sync-git`](../../skills/sa-sync-git/SKILL.md). Istnieją, bo przy rebasie kilkudziesięciu commitów agent i tak napisze sobie takie narzędzie — a pisane od nowa w każdym przebiegu jest psute od nowa (29.09.2026 trzy klasy kolizji rozstrzygnięto skryptami pisanymi na miejscu). Polityka ma mieć jeden dom, tak samo jak każdy inny fakt w tym repozytorium.

| Skrypt | Co rozstrzyga | Krok skilla |
|---|---|---|
| `resolve.py` | konflikty scalania w listach, tabelach i sekcjach generowanych | 5b |
| `task_ids.py` | kolizje numerów zadań | 0.5, 5c, 7 |
| `counters.py` | kolizje numerów z innych liczników — decyzji i reguł w rejestrze decyzji, sprawdzeń lintera, tasków OS | 0.5, 5c, 7 |

Czwarte, `commit_refs.py`, przepisywało po rebasie numery naszych commitów wpisane w pliki; odeszło 21.10.2026, bo przy scalaniu numery się nie zmieniają, a zaległe odwołania poprawiono jednorazowo.

Skrypty uruchamia się przez `tools/py`, z korzenia repozytorium albo z worktree rebase'u — same przechodzą do korzenia drzewa, w którym stoją.

## `resolve.py` — konflikty scalania

```bash
tools/py tools/sync-git/resolve.py list <file>                    # hunki z kotwicami
tools/py tools/sync-git/resolve.py auto <file> [<file>…]           # to, co mechaniczne
tools/py tools/sync-git/resolve.py pick <file> <anchor> <mode>    # reszta, punktowo
```

`auto` rozstrzyga trzy klasy i nie dotyka niczego poza nimi: strony identyczne, hunk
w całości wewnątrz `<!-- AUTO:START/END -->` (bierze stronę upstreamu — i tak przeliczy
to regen) oraz **skalar daty** rozpoznawany po kształcie, nie po liście nazw: ten sam
klucz po obu stronach, wartość to data. Łapie `Last updated:`, `updated:` z timestampem
ISO i `due:` w nagłówku zadania.

Tryby `pick`: `ours`, `theirs`, `both-ours-first`, `both-theirs-first`, `union-rows`
(suma wierszy tabeli, dedup po `` `PREFIX-N` ``), `union-rows-bydate` (to samo,
uporządkowane chronologicznie malejąco).

**Data wpisu w `union-rows-bydate`** to najnowsza data, którą wiersz podaje, nie późniejsza niż dziś: ISO (`2026-10-02`, z godziną lub bez — liczy się sam dzień, więc godzina nie wyprzedza wiersza z tego samego dnia) albo dzień i miesiąc, jak w tablicach zamkniętych (`zamknięte 02.10`, także `26.04.2024`). Nie liczą się daty w celu odnośnika — `[raport](outputs/…/2026-10-02-audyt/…)` to data pliku, nie wiersza (02.10.2026 taki wiersz trafił przez to na dół) — ani daty przyszłe, bo termin to nie dzień wpisu. `DD.MM` bez roku dostaje ostatni rok, w którym ten dzień już minął, więc `30.12` czytane 03.01 to grudzień poprzedniego roku. Przy równej dacie zostaje kolejność nasze najpierw. **Wiersze bez daty wpisu idą pod datowane**, w kolejności nasze najpierw, a skrypt podaje ich liczbę — o ich miejscu rozstrzyga data commita (krok 5 skilla, `git log`).

⚠️ **Kotwica jest fragmentem treści, nie numerem hunka.** Indeks przesuwa się po każdej
rozwiązanej pozycji, więc adresowanie numerem trafia po pierwszej edycji w sąsiada.

Skrypt sam wykrywa, czy trwa rebase czy merge — od tego zależy, która strona konfliktu
jest nasza (przy rebasie `HEAD` to upstream, nie my).

## `task_ids.py` — kolizje identyfikatorów

```bash
tools/py tools/sync-git/task_ids.py collisions                     # drzewo robocze
tools/py tools/sync-git/task_ids.py collisions --against origin/main   # zapowiedź
tools/py tools/sync-git/task_ids.py plan    [--upstream REF]
tools/py tools/sync-git/task_ids.py rewrite [--upstream REF] --apply
tools/py tools/sync-git/task_ids.py verify
```

Bez `--upstream` REF to `origin/<gałąź główna>` — `main_branch` w [`tools/deployment/deployment.yaml`](../deployment/deployment.yaml).

`collisions` bez argumentu widzi wyłącznie **scalone** drzewo, więc przed rebasem odpowiada
zero — obu stron nie ma jeszcze razem. `--against REF` porównuje numery **nadane po obu
stronach od punktu rozejścia** i podaje też pierwszy wolny numer po scaleniu, dzięki czemu
kolizja jest znana, zanim cokolwiek ruszysz.

**Kolizja to ten sam numer pod różnymi ścieżkami.** Ten sam numer pod tą samą ścieżką po obu stronach to jedno zadanie: rezerwacja numeru pushem ([`tools/task-reserve/`](../task-reserve/README.md)) kładzie nowe zadanie na originie i ten sam plik na gałęzi lokalnej. Różna treść pod tą samą ścieżką to konflikt treści — zatrzyma rebase, nie zapowiedź numerów (06.10.2026).

**Kopia rezerwacji przeniesiona po jednej stronie to też jedno zadanie** (od 21.10.2026). Zadanie zarezerwowane, a potem zamknięte i przeniesione do archiwum po jednej stronie przed synchronizacją, nosi ten sam numer pod różnymi ścieżkami — 11.10 zapowiedź zgłosiła tak zadanie o roli naprawczej, a `plan` dawał mu nowy numer. Dowód bez zgadywania: tę samą ścieżkę dodano z tą samą treścią po obu stronach od punktu rozejścia — `collisions --against` wypisuje wtedy „jedno zadanie, nie kolizja” i nie liczy go do kolizji. Po scaleniu `plan` rozpoznaje kopię po tym, że jej ścieżkę dodały w historii dwa commity z tą samą treścią, a drugi plik powstał z niej przeniesieniem; numer zostaje, a `rewrite --apply` usuwa kopię (`git rm`), gdy jest taka, jak położyła ją rezerwacja — zmienioną zostawia agentowi. Historię czyta z `--full-history`: bez niego git na commicie scalającym idzie tylko stroną, z której wziął plik, i widzi jedno dodanie zamiast dwóch.

**Pierwszy wolny numer liczy się z całego rejestru obu stron** — największy numer zadania w `HEAD` i w `REF`, z `_archive/` włącznie, plus jeden. To reguła generatora rejestru (`regen.py --next-id`) i ten sam numer, od którego po rebasie zaczyna `plan`. Do 30.09.2026 brał się z samych zadań założonych od punktu rozejścia, więc obieg bez nowych zadań dostawał jako pierwszy wolny numer 1 — przy rejestrze sięgającym numeru 590. Gdy drzewa `REF` nie da się przeczytać, polecenie kończy się błędem z kodem 2 zamiast zapowiedzi — nieistniejący ref dostawał wcześniej „0 kolizji” z kodem 0, czyli odpowiedź nieodróżnialną od czystego zwiadu.

**Kto dostaje nowy numer** — trzy kryteria, po kolei, wszystkie mechaniczne:

1. **stoi na upstreamie czy nie** — numer opublikowany mógł już zostać zacytowany spoza
   tego repozytorium i tego nie naprawi żaden grep; ustępuje ten drugi;
2. **mniej odwołań do przepisania** — gdy obie strony są opublikowane albo obie nie;
3. **nowsze `created:` ustępuje** — chronologia jako rozstrzygnięcie ostatnie.

**Co narzędzie przepisuje samo:** pole `id:` oraz odwołania w formie
`[REPO-N](ścieżka)`, gdzie cel dowodzi ścieżką, o które zadanie chodzi — w obie strony,
więc mówi też „to wskazuje na cudze, zostaje".

**Czego nie przepisuje:** gołego numeru w prozie. Wypisuje takie wystąpienia z wycinkiem
linii **wyśrodkowanym na dopasowaniu** i oddaje agentowi do przeczytania. Zgadywanie po
encji pliku przetestowano na danych z 08.09.2026 i **myli się**: plik danych jednego działu rutynowo
cytuje zadania innego działu, więc heurystyka „ten sam katalog encji" wskazałaby dwa
odwołania na złe zadanie.

`verify` jest kontrolą końcową: brak duplikatów i każde `PREFIX-N` w repo rozwiązuje się
do istniejącego zadania. Prefiks bierze z [`tools/tasks/schema.yaml`](../tasks/schema.yaml),
nie z wzorca `[A-Z]+-\d+` — ten łapał `SHA-1`, `PIT-0` i `EXP-001`.

**Dwa kształty identyfikatora.** Obok `<id_prefix>-<liczba>` narzędzie czyta zawsze
`<prefiks encji>-NNNN` (wylosowany, `id_scheme: entity-random` w kontrakcie zadań — opis:
[`tools/tasks/README.md`](../tasks/README.md) → *Identyfikator zadania*). Kolizja wylosowanego
dostaje w `plan` i `rewrite --apply` **nowe losowanie w tym samym prefiksie** (prefiks mówi, gdzie
zadanie się urodziło), numer serii — następny wolny numer serii; losowanie jest powtarzalne
(ziarnem jest stary numer i ścieżka ustępującego pliku), więc `plan` i `rewrite --apply` dają ten
sam nowy numer. Pierwszy wolny numer liczy się tylko z numerów serii. W prozie (`verify`, odwołania
do przepisania) `<prefiks>-NNNN` liczy się wyłącznie pod prefiksami, które repozytorium deklaruje
(Firma, działy, fundament — `tools/tasks/id_alloc.py prefixes`), z obu stron bez sklejenia
z sąsiednim słowem ani `-` — ogólny kształt `słowo-NNNN` brałby `iso-8601` za zadanie. Przy
`entity-random` zapowiedź (`collisions --against`) zamiast pierwszego wolnego numeru mówi, że nowe
numery losuje się w prefiksie encji.

## `counters.py` — kolizje numerów decyzji i sprawdzeń lintera

```bash
tools/py tools/sync-git/counters.py collisions --against origin/<branch>          # krok 0.5, przed rebase'em
tools/py tools/sync-git/counters.py plan    --upstream origin/<branch> --old <OLD>  # po rebasie
tools/py tools/sync-git/counters.py rewrite --upstream origin/<branch> --old <OLD> --apply
tools/py tools/sync-git/counters.py verify                                        # kontrola końcowa
```

`<OLD>` to nasz HEAD sprzed rebase'u — skill zapisuje go w `$TMP/old-head` w kroku 4. Licznik to rejestr, który nadaje numer, i forma odwołania do numeru w treści; oba przychodzą z [`config.yaml`](config.yaml), więc kod nie zna żadnej ścieżki tego repozytorium i przejdzie do szablonu bez zmian. Dziś liczniki są cztery: decyzje (a w repozytorium z identyfikatorami losowanymi `org-D<NNNN>`) i reguły (`R21`) rejestru decyzji, sprawdzenia lintera (`#25`) oraz taski OS (`OS-4821`).

**Reguła: numer z originu zostaje.** Kolizja to numer nadany po obu stronach od punktu rozejścia z inną treścią (sprawdzenie lintera — z innym kluczem, np. `rules-size` wobec `interpreter-by-name`). Ustępują nasze: od najmniejszego skolidowanego w górę, w tej samej kolejności, na kolejne numery po największym zajętym — rejestr dalej idzie rosnąco. Na przykład nasze D3–D5 → D7–D9, bo origin nadał wcześniej D3–D6; nasze sprawdzenia 25 → 26 i 26 → 27, bo 25 to na originie uruchamianie Pythona po nazwie.

**Przynależność wystąpienia rozstrzyga `git blame <origin>..HEAD` na przepiętym drzewie.** Przed rebase'em nasze commity znały wyłącznie nasze numery, a commity originu — wyłącznie swoje, więc linia z naszego przepiętego commita niesie nasz numer, a linia spoza tego zakresu — cudzy albo wspólny sprzed rozejścia. Narzędzie przepisuje tylko nasze, jednym przebiegiem na linię (`D3→D7` i `D7→D9` nie idą łańcuchem, jak przy kolejnych `sed`).

**Wiersz mieszany idzie do agenta.** Linia z naszego commita, której treści nie ma w naszym drzewie sprzed rebase'u, powstała przy rozwiązywaniu konfliktu i może nieść numery obu stron naraz — 29.09 jeden wiersz specyfikacji lintera miał „#25” z originu i dwa nasze. Plan wypisuje każde wystąpienie z wycinkiem i podpowiedzią, w którym drzewie stoi fragment wokół numeru (sprzed rebase'u → „nasze”, origin → „cudze”); zapis go pomija. Linia zmieniona w katalogu roboczym, a niezacommitowana, wraca jako „niepewne” — dlatego `counters.py` idzie pierwszy, przed innymi przepisaniami. Linie porównuje się bez końcowego `\r`: checkout z `core.autocrlf=true` pisze plik z CRLF, a drzewo sprzed rebase'u przychodzi z `git show` z LF — 04.10.2026 na stacji Windows każdy nasz wiersz szedł przez to do mieszanych; zapis zostawia plikowi jego końce linii.

**Decyzja wylosowana.** Repozytorium z `id_scheme: entity-random` w ustawieniach narzędzia decyzji (`tools/decisions/config.yaml`) daje decyzji identyfikator `<prefiks encji>-D<NNNN>` zamiast kolejnego numeru serii. Licznik `decyzje` czyta go polami `drawn_entry` (wiersz rejestru) i `drawn_reference` (odwołanie w treści), z grupą `id` — cały identyfikator jest kluczem, więc `org-D<NNNN>` i `alpha-D<NNNN>` to dwa różne. Kolizja to ten sam identyfikator po obu stronach z inną treścią wiersza; origin zostaje, a nasz dostaje **nowe losowanie w tym samym prefiksie i z tą samą literą** — tylko on, bo wylosowane nie mają kolejności do zachowania; losowanie jest powtarzalne (ziarnem identyfikator i wiersz), więc `plan` i `rewrite --apply` dają ten sam nowy. Przepisuje się cały identyfikator, tą samą regułą przynależności co numer serii; numer serii stojący wewnątrz wylosowanego (`D<NNNN>` w `org-D<NNNN>`) nie jest odwołaniem do serii. `verify` zgłasza wylosowany dwa razy w rejestrze. W odwołaniu prefiks czyta się od początku łańcucha słów z łącznikiem, więc `decyzja-org-D<NNNN>` to dla narzędzia inny identyfikator (`decyzja-org`) i zostaje — slug pliku decyzji pisze go małą literą, więc go nie dotyczy.


**Formy odwołań.** Numer z przedrostkiem (`#26`) liczy się w każdym pliku; wzorzec `not_context` odrzuca tylko formy, które numerem licznika być nie mogą (numer PR, kolor `bg="#25"`). Goła liczba — wiersz tabeli `| 25 |`, pozycja listy `25. **…**` — liczy się wyłącznie w linii, która niesie klucz sprawdzenia o tym numerze (`` `rules-size` ``): ta sama postać w tabeli triażu korpusu to numer filmu. Sekcje AUTO i ścieżki z `exclude` (rejestr sesji, indeks rejestru zadań) zostają nietknięte.

**Sprawdzone na danych z 29.09.2026** (tag odwrotu `sync-git-backup-20260929-164536`, origin `7aa31ffe`, przepięte drzewo `86aa4fd4`): plan pokrył się z poprawkami `904a4df2`…`cbaa343d` pozycja po pozycji — decyzje 93 wystąpienia w 74 wierszach i 30 plikach, sprawdzenia lintera 45 naszych plus wiersz mieszany, w którym podpowiedź trafnie wskazała dwa nasze i jedno cudze. Zero wystąpień brakujących i zero nadmiarowych.

**Granica.** Blame nie odróżni naszego wiersza, który przed syncem świadomie cytował numer originu (np. przeczytany przez `git show origin/main:…`), od wiersza z naszym numerem — oba są „nasze”. Przed syncem numerów drugiej strony zwykle nie widać, więc to rzadkie; plan wypisuje każde wystąpienie, zanim cokolwiek zapisze.

## `config.yaml` i testy

[`config.yaml`](config.yaml) niesie liczniki (rejestr, forma wiersza i odwołania) i ścieżki wyłączone; opis pól jest w samym pliku. Testy idą na repozytoriach próbnych z prawdziwym rebase'em i konfliktem; repozytorium próbne ma `core.autocrlf=false` w konfiguracji lokalnej, więc wynik nie zależy od konfiguracji gita stacji, a checkout z CRLF sprawdza osobny test z `true`:

```bash
tools/py -m unittest discover -s tools/sync-git/tests
```

Testy `resolve.py` sprawdzają porządek wierszy wprost na funkcji, z dniem dzisiejszym podanym w teście, a komendę `pick` — na pliku z konfliktem w kształcie tego z 02.10.2026.
