---
description: Narzędzie katalogu encji — generator sekcji `AUTO-CATALOG` w `catalog.md` z pól `description` w nagłówkach plików, sprawdzenie obecności opisu, migracja opisów z dzisiejszych katalogów do nagłówków oraz plan i zapis fali opisów pisanych przez podagentów; otwórz, gdy uruchamiasz któreś z poleceń, przygotowujesz encję do katalogu generowanego albo zmieniasz to, co narzędzie listuje.
updated: 2026-11-11
review: przy każdej zmianie tego, co narzędzie listuje albo sprawdza
---

# tools/catalog — katalog encji generowany z nagłówków plików

## Po co

Opis pliku mieszkał dotąd wyłącznie w `catalog.md` encji: plik nie wiedział, czym jest, a utrzymanie drugiego domu dotykało co piątego commita. Od tej zmiany opis mieszka w nagłówku pliku, który opisuje (`description:` — jedno zdanie, pisane raz, przy tworzeniu pliku, jak każe rdzeń reguł → *Context Files & Data Storage Rules*, reguła 2), a sekcje `catalog.md`, które listują katalog, powstają z tych nagłówków. Utrzymanie katalogu znika z pracy agenta, zamiast tanieć. Specyfikacja i decyzje: zmiana `openspec/changes/opis-pliku-w-naglowku-katalog-generowany/` (D2–D5 w `design.md`).

Narzędzie leży w fundamencie tego repozytorium (D5).

## Polecenia

```bash
tools/py tools/catalog/catalog.py generate --entity <entity path> [--dry-run] [--stats]
tools/py tools/catalog/catalog.py generate --all [--dry-run] [--stats]
tools/py tools/catalog/catalog.py stage                   # hak przed commitem: z migawki indeksu
tools/py tools/catalog/catalog.py verify [--ref REF]      # po fakcie: czy commit ma przeliczone katalogi
tools/py tools/catalog/catalog.py check [--summary]       # pliki w zakresie bez opisu
tools/py tools/catalog/catalog.py migrate [--dry-run | --write] [--entity <path> ...] [--json] [--limit N]
tools/py tools/catalog/catalog.py describe-plan [--budget-chars N] [--head-chars N] [--entity <path> ...] [--json]
tools/py tools/catalog/catalog.py describe-apply WYNIK.json [WYNIK.json ...] [--dry-run]
tools/py tools/catalog/catalog.py measure --since DATA --until DATA [--ref REF] [--json]   # miara zmiany z historii gita
```

Opcje wspólne, przed podkomendą: `--root` (domyślnie repozytorium, w którym leży narzędzie) i `--config` (domyślnie `tools/catalog/config.yaml` pod korzeniem).

| Podkomenda | Co robi | Zapisuje | Kody wyjścia |
|---|---|---|---|
| `generate` | przelicza sekcje `AUTO-CATALOG` w `catalog.md` wskazanych encji (`--entity`, można kilka) albo wszystkich (`--all`) z katalogu roboczego | tak; z `--dry-run` nic, tylko nazywa katalogi do przeliczenia | 0; 1 — encja wskazana jawnie bez znaczników, znaczniki źle zbudowane; 2 — konfiguracja |
| `stage` | dla haka przed commitem: przelicza katalogi encji, których pliki w sekcjach commit niesie, z migawki indeksu, i wkłada wynik do indeksu | indeks; w katalogu roboczym tylko sekcje tych samych katalogów | zawsze 0 — awarię mówi na stderr i nie blokuje commita |
| `verify` | sprawdza commit (`--ref`, domyślnie `HEAD`): wypisuje `catalog.md`, których sekcje różnią się od przeliczenia z tego, co commit trzyma | nic | 0 zgodne, 1 różnice, 2 nie da się sprawdzić |
| `check` | sprawdzenie obecności opisu: plik w zakresie bez niepustego `description` → `ERROR` | nic | 0 czysto, 1 jest `ERROR`, 2 nie da się uruchomić |
| `migrate` | migracja opisów z dzisiejszych `catalog.md` do nagłówków plików; domyślnie przebieg kontrolny z raportem | z `--write` — nagłówki plików; bez niego nic | 0; 2 — konfiguracja |
| `describe-plan` | wykaz tego, co ma opisać fala podagentów (pliki w zakresie bez opisu i wiersze podkatalogów bez źródła opisu), podzielony na partie według tego, co podagent przeczyta | nic | 0; 2 — konfiguracja, błędna liczba albo encja spoza układu |
| `describe-apply` | wpisanie opisów oddanych przez podagentów do nagłówków (plik) albo do `_index.md` / `README.md` (podkatalog), z walidacją każdej pozycji; `--dry-run` tylko waliduje | tak; z `--dry-run` nic | 0, także gdy są pozycje odrzucone (raport je wylicza); 2 — wynik nie daje się wczytać |
| `measure` | miara zmiany: w oknie historii gita liczy commity bez scaleń i automatycznych (zakres `events` albo człon `zamkniecie`), z nich dotykające `catalog.md` i zmieniające jego część ręczną — tekst poza sekcjami `AUTO-CATALOG` (przeliczenie hakiem się nie liczy). | nic | 0 policzone, 2 git odmówił |

`--stats` podaje dla każdej encji rozmiar sekcji, jaki by powstał (bajty, wiersze, ile plików, katalogów i wierszy bez opisu), obok rozmiaru dzisiejszego `catalog.md`, a dla spisu ponad próg rozmiaru — ile podkatalogów zwinął i rozmiar przed i po; encja bez znaczników dostaje sekcje hipotetyczne — po jednej na każdy katalog z `listed_dirs`.

## Sekcja generowana — znaczniki i co listuje

Sekcję zamykają dwa znaczniki, a pierwszy nazywa listowany katalog względem korzenia encji (D4):

```markdown
<!-- AUTO-CATALOG:START data -->
- [`notes.md`](data/notes.md) — notatka w katalogu
- [`sales/x.md`](data/sales/x.md) — plik w podkatalogu
- [`kierunek/`](data/kierunek/) — opis z `_index.md` tego katalogu
<!-- AUTO-CATALOG:END -->
```

- **Treść między znacznikami nadpisuje generator; wszystko poza nimi zostaje bajt w bajt** — nagłówki, proza, grupowania, końce linii (także CRLF). Sekcji nie edytuje się ręcznie.
- **Generator czyta wyłącznie nagłówki** — plik do zamykającego `---`, linia po linii, bez treści. Pola świeżości (`updated`, `review`) do katalogu nie trafiają.
- **Katalog nazwany w znaczniku jest listowany per plik**, rekurencyjnie, po ścieżce: każdy plik `.md` poza plikami zaczynającymi się od `_` i plikami strukturalnymi — także wtedy, gdy nazwa katalogu stoi na liście katalogów indeksowanych folderami (u nas `deliverables`).
- **Podkatalog w nim dostaje jeden wiersz i generator do niego nie schodzi**, gdy jego nazwa stoi na tej liście albo gdy ma własny `_index.md`. Opis wiersza pochodzi z `description` jego `_index.md`, a bez niego — z `README.md`; bez obu wiersz jest bez opisu. Podkatalog opisuje się więc sam, tą samą zasadą co plik (D6); opis, który daje mu dziś katalog, przenosi tam migracja.
- **Czego generator nie wystawia** — pliku innego niż Markdown (`.yaml`, `.py`, `.html`, `.csv`, `.txt`), katalogu bez żadnego pliku `.md` i katalogu z samym `README.md` bez `_index.md` (pliki strukturalne nie dostają wiersza, a taki katalog nie dostaje wiersza katalogu). Taka pozycja zostaje w katalogu **ręcznie**, poza znacznikami, jako krótka linia z nazwą i jednym zdaniem — przy przepisaniu katalogów 12.10 pod zdaniem „Poza wykazem generowanym”. Sprawdzenie opisu ich nie obejmuje; gdy katalog dostanie `_index.md` albo `README.md` z opisem i wiersz w sekcji, ręczną linię się usuwa.
- **Kilka sekcji w jednym katalogu** — wolno (`data` i osobno `data/sales`, gdy podział jest grupowaniem, które ma przeżyć); sekcja `data` pomija wtedy `data/sales`.
- **Odnośnik w wierszu jest względny wobec `catalog.md`**, więc check #1 lintera go rozwiązuje, a nazwa pliku pada w tekście; ścieżka ze spacją idzie w `<…>`.
- **Encja bez znaczników nie jest ruszana.** Wskazana jawnie — generator odmawia (kod 1, „encja nieprzygotowana”); z `--all` — pomija i wypisuje liczbę oraz listę takich encji. Znacznik źle sparowany, ten sam katalog w dwóch sekcjach albo katalog, którego nie ma — błąd, plik bez zmian. Znaczniki w bloku kodu są tekstem.

### Spis ponad limit rozmiaru — podkatalog jednym wierszem

Sprawdzenie #35 lintera trzyma `catalog.md` w limicie rozmiaru. **Gdy cały spis — każda sekcja plik po pliku, razem z częścią ręczną, w bajtach tak, jak trzyma je git — przekracza `warn_at` limitu, generator sam wpisuje podkatalogi sekcji jednym wierszem każdy**, aż spis zejdzie do `clean_to` limitu albo nie będzie czego zwinąć. Liczby (limit, `warn_at`, `clean_to`) czyta z limitów rozmiaru lintera (`file_size:` w jego konfiguracji), z rodzaju, który nazywa `size_kind` w `config.yaml` narzędzia — nie trzyma żadnej kopii.

- **Co się zwija**: podkatalog leżący wprost w katalogu sekcji, którego pliki sekcja listuje po kolei — z całym poddrzewem, także z podfolderami z własnym `_index.md`. Kolejność: od podkatalogu, który oszczędza najwięcej bajtów (wiersze, które znikają, minus wiersz, który je zastępuje), remis rozstrzyga ścieżka; podkatalog, którego jeden wiersz nie jest krótszy od jego wierszy, się nie zwija.
- **Wiersz** ma postać każdego wiersza podkatalogu: nazwa, odnośnik do folderu, opis z `description` jego `_index.md`, a bez niego z `README.md`; bez obu — wiersz bez opisu (tak jak dziś podkatalog z `_index.md` bez opisu). Takiego wiersza nie zgłasza żadne sprawdzenie i nie obejmuje go `describe-plan` (plan liczy wiersze spisu niezwiniętego).
- **Bez migotania**: o zwinięciu rozstrzyga rozmiar spisu niezwiniętego, nigdy dzisiejszy `catalog.md` — ten sam stan plików daje ten sam spis, a zwinięty spis nie rozwija się w następnym przebiegu tylko dlatego, że sam jest już mały. Spis przełącza się wyłącznie wtedy, gdy rozmiar niezwinięty przekroczy próg w którąś stronę.
- **Poniżej progu spis jest bajt w bajt taki jak bez tej reguły**; bez `size_kind` (albo bez `file_size:` w konfiguracji lintera) nic się nie zwija; limity nieczytelne albo bez rodzaju z `size_kind` — nic się nie zwija, a `generate` mówi dlaczego (raz na przebieg).
- **Nie schodzi do `clean_to`**, gdy reszta to pliki w samych katalogach sekcji i część ręczna — wtedy zwija się wszystko, co się da, a `generate` (i `--stats`) mówi, ile zostało; resztę sprząta człowiek, jak każe sprawdzenie #35.
- **Zwinięcie zmienia tylko to, jak spis wymienia plik.** Plik w zwiniętym folderze zostaje w zakresie wymogu opisu (`check`, sprawdzenie `catalog-description`) i standardu długości (#34), bo oba liczą zakres z wierszy niezwiniętych (`scope_files`); check #1 lintera uznaje go za ujęty w spisie przez wiersz folderu — o listę zwiniętych folderów pyta generator (`fold_of`), więc obie strony mają jedną definicję. Graf powiązań (sprawdzenie #20) pyta o to samo (`resolve_folded` w `tools/context-graph/graph.py`): odnośnik spisu do zwiniętego folderu daje krawędź do każdego pliku, który ten wiersz zastąpił, więc plik osiągalny przed zwinięciem nie staje się sierotą; odnośnik do folderu niezwiniętego, jak dotąd, nie prowadzi do żadnego pliku.
- `_index.md` za ludzi generator nie zakłada nigdy: indeks zmienia, jak podkatalog traktują linter i graf, i zwalnia jego pliki ze sprawdzeń.

Reguły „który podkatalog dostaje jeden wiersz” i „które pliki są strukturalne” nie są tu powtórzone: narzędzie czyta je z konfiguracji lintera (`catalog_exclude_dirs`, `self_index_marker`, `structural_files` w `tools/context-lint/config.yaml`), z której korzysta check #1. Encje wyznacza moduł układu encji (`tools/tasks/layout.py`) z kontraktu zadań; encje zagnieżdżone (projekty i kolekcje działu) są encjami osobno i przejście działu do nich nie schodzi.

## Zakres wymogu opisu i sprawdzenie

**W zakresie jest każdy plik, który sekcja listowałaby per plik** — w katalogach z `listed_dirs` (`data`, `deliverables`) na dowolnej głębokości encji, więc `KLIENT/ZAANGAZOWANIE/data/` liczy się tak samo jak `data/` encji — z pominięciem poddrzew dostających wiersz katalogu, plików `_*` i strukturalnych, materiału odłożonego (np. `archive/data/`) oraz poddrzew z `description_exclude`, każde z powodem. Generator i sprawdzenie liczą ten zbiór tym samym kodem, więc nie mogą się rozjechać.

`check` zgłasza `ERROR` ze ścieżką pliku, gdy nagłówka nie ma, gdy nie ma pola `description`, gdy pole jest puste albo same spacje (puste pole to brak opisu), i — pod osobnym identyfikatorem `header` — gdy nagłówek nie parsuje się jako YAML. **Nie porównuje sekcji generowanej ze stanem plików**: świeżość derywatu zgłasza sygnał heartbeatu, a linter pilnuje wyłącznie faktu o pliku (D2). Bez `listed_dirs` milczy. `--summary` daje zamiast znalezisk liczby: pliki w zakresie, z opisem, bez opisu, z nagłówkiem nieczytelnym, wyłączone — łącznie i na encję.

Wynik ma kształt sprawdzenia zewnętrznego lintera (`LEVEL<tab>check<tab>ścieżka<tab>komunikat`, kody 0/1/2) i **jest wpięty** w `external_checks` [konfiguracji lintera](../context-lint/config.yaml) pod etykietą `catalog-description` — od 13.10, za zgodą operatora, dopiero gdy migracja opisów dała zero zaległości (D1, zadania 2.3 i 4.4 zmiany), żeby `ERROR` nie został ogłoszony nad istniejącym długiem. Plik bez opisu linter zgłasza więc jako błąd, a widzi go też heartbeat.

## Hak przed commitem i sprawdzenie po fakcie

`stage` i `verify` idą drogą generatora rejestru zadań (`tools/tasks/regen.py --stage` / `--verify`) i projekcji blokad (`tools/events/project.py`), a jego funkcje — migawka indeksu, drzewo commita, wkładanie do indeksu przez indeks roboczy z zachowaniem trybu pliku, filtrów `.gitattributes` i bitów `assume-unchanged`/`skip-worktree` — biorą przez import, nie kopiują.

- **`stage`** bierze ścieżki commita z `git diff --cached --name-status -M` (dodane, zmienione, usunięte i oba końce przeniesienia), wyznacza encje, i dla każdej, której `catalog.md` w wersji z indeksu ma znaczniki, a commit niesie plik w jednym z katalogów jej sekcji albo sam `catalog.md`, przelicza sekcje **z migawki indeksu** — lista plików z indeksu, nagłówki z blobów (z bloba parsowany jest tylko nagłówek) — i wkłada wynik do indeksu. Cudza niezacommitowana zmiana w `catalog.md` nie wchodzi więc do commita i nie znika z katalogu roboczego: w nim przeliczane są wyłącznie sekcje tych samych katalogów, dla oka. Encje nietknięte i bez znaczników — bez zmian, cisza. Awaria nie blokuje commita: jest powiedziana na stderr, a commit bez przeliczenia złapie `verify`.
- **`verify`** przelicza sekcje każdego `catalog.md` ze znacznikami na drzewie commita i wypisuje te, które się różnią, po jednej ścieżce na linię; katalog ze znacznikami źle zbudowanymi liczy jako nieprzeliczony i mówi dlaczego. Pokazuje stację bez haka, commit z `--no-verify` i rebase.

**Wpięte 12.10** (zadanie 5.2 zmiany): blok 19 haka `tools/hooks/pre-commit` woła `stage` po bloku sekcji blokad, gdy commit niesie plik Markdown, a sygnał „indeksy, które się nie przeliczyły” woła `verify --ref` jako czwartą część (`--root`, ścieżki na stdout, kody 0/1/2), z naprawą `generate --all` i commitem. Forma `fix` sygnału (krok indeksów przebiegu nocnego) katalogów jeszcze nie przelicza. **Od 24.10 blok jest fundamentu** — funkcja `stage_catalog_sections` haka fundamentu (`tools/hooks/foundation/pre-commit`, test `test_catalog_block.py`), którą nasz hak woła w miejscu bloku 19: wcześniej repozytorium zbudowane z szablonu katalogów przy commicie nie przeliczało, a linter zgłaszał każdy nowy plik do ręcznego `generate`.

⚠️ **`catalog.md` nie trafia do sterownika scalania** ze zmiany `stop-index-merge-conflicts` (D2): plik jest derywowany tylko częściowo, a sterownik przepuszcza jedną stronę całego pliku i zjadłby ręcznie pisaną prozę.

**Konflikt przy scaleniu w sekcji generowanej** rozwiązuje się przeliczeniem, nie ręcznie: między znacznikami weź dowolną stronę, część ręczną scal jak zwykły tekst, potem `tools/py tools/catalog/catalog.py generate --entity <entity>`. Wiersz, który druga strona dopisała ręcznie do starej listy plików, znika — plik wejdzie do sekcji z opisem z własnego nagłówka, a gdy go nie ma, pokaże go `check`.

## Migracja opisów

`migrate` odwraca kierunek jednorazowo: opis z dzisiejszego `catalog.md` idzie do nagłówka pliku (D3). Przenosi tylko to, co dowodzi system plików, resztę wypisuje człowiekowi.

**Czytanie katalogu.** Które wiersze są pozycjami i jak sklejać pozycję zawiniętą na kilka linii, rozstrzyga ta sama funkcja, którą mierzy check #21 lintera (`catalog_entries`), brana przez import. Pozycja to wiersz punktowany otwierający się code spanem, odnośnikiem albo pogrubioną nazwą pliku, albo wiersz tabeli z plikiem na początku komórki; opis to tekst po pliku (wiersz punktowany) albo pierwsza niepusta komórka po komórce z plikiem, a gdy jej nie ma — przed nią (tabela). Pozycja główna to wiersz punktowany albo plik w pierwszej kolumnie tabeli; tabela „pytanie → plik” daje pozycję nawigacyjną.

**Rozwiązywanie ścieżki** — pierwsza próba, która trafia w istniejący plik albo katalog, wygrywa:

1. odnośnik — względem `catalog.md`; gdy nie trafia, a zaczyna się od katalogu najwyższego poziomu encji (`context/`, `departments/`, `company/` — liczone z układu encji) — od korzenia repozytorium;
2. ścieżka zaczynająca się od takiego katalogu — wyłącznie od korzenia repozytorium;
3. pozycja zagnieżdżona pod inną pozycją — względem katalogu pozycji nadrzędnej;
4. **względem nagłówka sekcji** — najbliższy nagłówek, którego tekst otwiera się ścieżką zakończoną `/` (`## data/`, `### data/sales/`, ``## `deliverables/` ``, `### Baza kontaktów/`); podnagłówek czytany względem sekcji wyżej (`### copy/` pod `## data/` to `data/copy/`), a nagłówek bez ścieżki dziedziczy ją po wyższym;
5. względem sekcji wyżej (ścieżka powtarzająca ogon sekcji, `pipeline-inputs/x.md` pod `### data/pipeline-inputs/`);
6. od korzenia encji — dopiero gdy reguły sekcji nie trafiły (ścieżka zapisana od korzenia encji pod nagłówkiem sekcji);
7. od korzenia repozytorium, gdy pierwszy człon jest katalogiem w korzeniu — wyłącznie po to, żeby nazwać przyczynę braku.

Raport podaje trafialność tej reguły i dla porównania rozwiązywania naiwnego od korzenia encji, łącznie i osobno dla pozycji bez odnośnika (tam reguła sekcji ma znaczenie), z rozbiciem trafień według reguły.

**Kategorie.** Pozycja dowiedziona — trafia w istniejący plik w zakresie tej encji. Niedowiedziona, z powodem: `no-file` (z kandydatem po nazwie, gdy jest jeden), `ambiguous` (wzorzec albo kilku kandydatów), `cross-entity` (plik innej encji — opis cudzego pliku nie idzie do nagłówka tego pliku), `out-of-scope` (z przyczyną: nie `.md`, plik strukturalny, podkatalog z wierszem katalogu, poza katalogami z `listed_dirs`, poza encjami). Pozycja wskazująca katalog to osobna kategoria; raport mówi, ile z nich dostałoby w sekcji wiersz katalogu i ile nie miałoby skąd wziąć opisu (katalog bez `_index.md` albo `README.md` z `description`).

**Plik z dwiema pozycjami o różnych opisach.** Gdy pozycje główne dają dokładnie jeden opis, wygrywa on: wiersz punktowany i plik w pierwszej kolumnie tabeli mówią, czym plik jest, a wiersz tabeli nawigacyjnej — na jakie pytanie odpowiada. Taki plik idzie do zapisu jak każdy dowiedziony, a raport liczy go osobno („rozstrzygnięte pozycją główną”) i wypisuje z obydwoma opisami i wynikiem, żeby człowiek mógł przejrzeć. Dwie pozycje główne z różnymi opisami albo same wiersze nawigacyjne zostają do rozstrzygnięcia i nie są zapisywane. Liczy się jeden opis z pozycji głównych, nie jedna pozycja: dwie pozycje główne o tym samym opisie też go dają. Plik z niepustym opisem w nagłówku zostaje bez zmian i tu.

**Opis wiersza podkatalogu (D6).** Pozycja, która rozwiązuje się na podkatalog dostający w sekcji generowanej jeden wiersz — w katalogu z `listed_dirs`, z nazwą z listy katalogów indeksowanych folderami albo z własnym `_index.md`; o tym, które to wiersze, rozstrzyga funkcja `listing` generatora — i ma w katalogu opis, gdy podkatalog nie ma źródła opisu, oddaje ten opis podkatalogowi: do nagłówka istniejącego `_index.md`, a bez niego — istniejącego `README.md` (kolejność, w jakiej czyta generator); bez obu migracja zakłada `README.md` z samym nagłówkiem. Wyjątek stanowi katalog wpisany do `generated_indexes` w konfiguracji (ścieżka → powód): jego `_index.md` generuje skrypt spoza tego repozytorium i nadpisuje go przy każdym przebiegu, więc opis wpisany do indeksu by zniknął — migracja pomija wtedy indeks i wpisuje opis do ręcznie pisanego `README.md`, istniejącego albo nowego (generator czyta oba źródła jak dotąd). Podkatalog nazwany dwiema pozycjami o różnych opisach rozstrzyga się tak samo jak plik. Nowego `_index.md` migracja nie zakłada nigdy: indeks zmienia to, jak podkatalog traktują check #1 lintera i generator. Pozycje wskazujące katalogi spoza sekcji generowanych (`skills/`, `extensions/` w korzeniu encji) zostają w ręcznej części katalogu i migracja ich nie dotyka.

Nowy `README.md` to trzy linie — `---`, `description: …`, `---` — bez treści: plik z samym nagłówkiem nie ma tekstu poza sekcją, więc `tools/py tools/sections/sections.py check` niczego w nim nie zgłasza, a reguła 2 rdzenia dostaje swoje minimum. Nie staje się też sierotą dla checku #20 lintera, choć wiersz podkatalogu odsyła do katalogu, nie do pliku: `README.md` zakładany jest wyłącznie w podkatalogu bez `_index.md`, a taki dostaje jeden wiersz tylko dlatego, że jego nazwa stoi w `catalog_exclude_dirs` — a to ta sama lista, z której graf powiązań bierze regułę zwolnienia (plik pod katalogiem z tej listy nie jest sierotą). Opis wpisany do istniejącego `_index.md` też nie jest: indeks podkatalogu zwalnia ta sama reguła poddrzewa indeksującego się samodzielnie. Testy budują graf na fiksturze i to sprawdzają.

**Raport** (domyślny tryb, także `--json`): na encję i łącznie — pozycje, dowiedzione, niedowiedzione z listą i powodem, opisy do wpisania, pliki z niepustym `description` zgodnym albo różnym od katalogowego (różny — do rozstrzygnięcia, nie nadpisywany), pliki z dwiema pozycjami o różnych opisach — rozstrzygnięte pozycją główną (z listą obu opisów i wynikiem) i do rozstrzygnięcia, pliki w zakresie bez pozycji, pliki z nagłówkiem nieczytelnym, opisy, z którymi wiersz sekcji przekroczyłby próg długości pozycji (`catalog_row_max_chars` z konfiguracji lintera; także wiersze podkatalogów), i **ile plików w zakresie zostanie bez opisu po zapisie** — tyle znalezisk dałoby sprawdzenie. Dla podkatalogów: ile opisów trafi do istniejącego `_index.md`, ile do istniejącego `README.md`, ile nowych `README.md` (z listą: podkatalog, plik, opis), podkatalogi z dwiema pozycjami do rozstrzygnięcia i z nagłówkiem nieczytelnym, oraz **ile wierszy podkatalogów zostanie bez opisu po zapisie** — z listą i powodem (żadna pozycja nie wskazuje podkatalogu, pozycja bez opisu, do rozstrzygnięcia, nagłówek nieczytelny); te dostaną opis w fali podagentów (D7; sekcja *Fala opisów — plan i zapis* niżej). Przebieg kontrolny niczego nie zapisuje; `git status` przed i po jest taki sam.

**Zapis (`--write`)** wstawia `description: <description>` do nagłówka **na poziomie tekstu**: plik z nagłówkiem dostaje jedną linię zaraz po otwierającym `---`, reszta nagłówka i pliku zostaje bajt w bajt (`zrodla`, `verified`, `updated`, `review`, końce linii CRLF); plik bez nagłówka dostaje `---`, `description` i `---` przed treścią; puste `description:` jest wypełniane w miejscu; plik z niepustym opisem zostaje bez zmian, a nagłówek nieczytelny — bez zmian, z powodem w raporcie. Opis jest jedną linią, zacytowaną, gdy YAML przeczytałby go inaczej (dwukropek ze spacją, `#`, wskaźnik na początku, wartość wyglądająca na datę albo liczbę); po zapisie nagłówek jest parsowany z powrotem i musi dać ten sam opis, inaczej plik zostaje bez zmian. **Odnośniki względne w opisie zamieniane są na sam tekst odnośnika** — opis pokazuje się w dwóch miejscach o różnych bazach (nagłówek pliku i katalog, do którego wpisuje go generator), więc odnośnik względny byłby poprawny najwyżej w jednym z nich; odnośniki bezwzględne zostają. Opis podkatalogu wchodzi do `_index.md` albo `README.md` tą samą drogą; nowy `README.md` powstaje wyłącznie wtedy, gdy pliku pod tą ścieżką nie ma (zapis z wyłącznością — plik, który pojawił się w międzyczasie, nie jest nadpisywany). W repozytorium gita zapis pomija encję, której `catalog.md` ma niezacommitowane zmiany, i plik z własnymi niezacommitowanymi zmianami — to praca w toku innego czatu (zadanie 2.1 zmiany); tak samo `README.md` usunięty i niezacommitowany: nie jest zakładany od nowa. Liczniki zapisu podkatalogów mają przedrostek `directory-` (np. `directory-_index.md-created`, `directory-new-README.md`).

**Zapis na plikach encji czeka** na przenosiny projektów do działów 12.10 i słowo operatora po przejrzeniu raportu (zadania 1.4 i 2.1 zmiany).

## Fala opisów — plan i zapis

Po migracji zostają pliki bez opisu — przede wszystkim te, których katalog nie wymieniał — i wiersze podkatalogów bez źródła opisu. Opisy piszą podagenci, partiami, po jednym zdaniu (D7 w `design.md` zmiany: model Haiku 5.5, a operator sprawdza próbkę, zanim sprawdzenie opisu stanie się błędem lintera). Dwie podkomendy ramują tę pracę i same nie piszą żadnego opisu: `describe-plan` dzieli robotę na partie, `describe-apply` wpisuje to, co podagenci oddali.

### describe-plan — co opisać i w jakich partiach

Wykaz składa się z dwóch rodzajów pozycji i listy osobnej:

- **pliki** — dokładnie te, o których `check` mówi „brak opisu”: ten sam kod (`run_check`, zawężony do wskazanych encji) wyznacza zbiór, więc plan i sprawdzenie nie mogą się rozjechać. Pliki z nagłówkiem nieczytelnym **nie wchodzą do partii** — trafiają do osobnej listy `unreadable_headers` do poprawy ręcznej, bo podagent nie ma jak wstawić opisu do nagłówka, którego YAML się nie parsuje;
- **podkatalogi** — wiersze sekcji generowanych, które nie mają `description` ani w `_index.md`, ani w `README.md` (reguła migracji, funkcja `listing` generatora). Każdy niesie plik docelowy z `dir_target`: istniejący indeks, a bez niego istniejący `README.md`, a bez obu nowy `README.md`; katalog z wpisu `generated_indexes` dostaje `README.md`, nie indeks. Podkatalog, którego plik docelowy ma nagłówek nieczytelny, ląduje na liście nieczytelnych razem z tym plikiem;
- **stan katalogu roboczego** — plan liczy z tego, co jest na dysku. Uruchomiony przed zapisem migracji obejmie też podkatalogi, którym opis da katalog (migracja `--write`), więc plan pisze się po migracji.

**Koszt pozycji** to liczba znaków, które podagent przeczyta:

| Pozycja | Koszt |
|---|---|
| plik | `min(rozmiar pliku w znakach, --head-chars)` + znaki wyjścia `tools/sections/sections.py tree <file>` |
| podkatalog | suma rozmiarów jego plików `.md` (rekurencyjnie), najwyżej `--head-chars` — podagent dostaje listę plików podkatalogu i jego istniejący `README.md` albo `_index.md`, które leżą wśród tych plików |

Drzewo nagłówków liczy się wywołaniem modułu `sections` (ładowanego po ścieżce, tak jak szablon eksportuje bibliotekę), a nie przybliża — tytuły wszystkich sekcji kosztują ułamek treści i dają podagentowi cały dokument, nie tylko wstęp. Plik, który nie jest UTF-8, nie ma drzewa i kosztuje samą głowę; rozmiar jest w znakach po zdekodowaniu z zastąpieniem błędnych bajtów.

**Partie** powstają zachłannie, po kolei ścieżek (pliki i podkatalogi razem, posortowane po ścieżce): pozycja wchodzi do otwartej partii, dopóki suma kosztów nie przekracza `--budget-chars` (równość się mieści), a ta, która się nie mieści, otwiera następną. Pozycja droższa od całego budżetu idzie sama — zamyka otwartą partię, bierze jedną dla siebie, a kolejna pozycja otwiera nową.

| Opcja | Domyślnie | Co robi |
|---|---|---|
| `--budget-chars N` | 150000 | ile znaków może kosztować jedna partia |
| `--head-chars N` | 6000 | ile początku pliku czyta podagent (wartość z D7) |
| `--entity ŚCIEŻKA` | wszystkie encje | zawęża plan do wskazanych encji (powtarzalna) |
| `--json` | tekst | plan w postaci maszynowej |

`--json` ma kształt:

```json
{"head_chars": 6000, "budget_chars": 150000,
 "batches": [{"number": 1, "chars": 147643,
              "items": [{"kind": "file", "path": "…", "chars": 5120},
                        {"kind": "directory", "path": "…", "target": "…/README.md", "chars": 800, "md_files": 3}]}],
 "unreadable_headers": [{"kind": "file", "path": "…", "reason": "YAML: …"},
                        {"kind": "directory", "path": "…", "target": "…/_index.md", "reason": "YAML: …"}]}
```

`md_files` (tylko przy podkatalogu) mówi, ile plików `.md` leży pod nim — gdy jest ich bardzo dużo, lista plików, którą dostanie podagent, jest długa i warto o tym wiedzieć przed zleceniem. Bez `--json` plan wypisuje podsumowanie: liczbę pozycji, partii i znaków, jedną linię na partię (zakres ścieżek) i listę nagłówków nieczytelnych.

### describe-apply — wpisanie opisów z wyniku fali

Wynik podagenta to plik JSON z listą `{"path": …, "description": …}`; klucz `file` jest czytany jak `path`, bo tak oddają go niektóre podagenty. Mapa z dokładnie jedną listą jest czytana jako ta lista, a kilka plików wyniku naraz — jako jedna lista. Ścieżka jest względna wobec korzenia repozytorium (bezwzględna spod korzenia też przechodzi); ścieżka podkatalogu może kończyć się `/`.

Plik dostaje opis w nagłówku, podkatalog — w `_index.md` albo `README.md` z `dir_target` (nowy `README.md` ma wtedy trzy linie, jak w migracji), tą samą wstawką tekstową `add_description`: jedna linia, reszta nagłówka i pliku bajt w bajt, nagłówek po zapisie parsowany z powrotem. Każdą pozycję sprawdza się przed zapisem, w tej kolejności; pierwsza napotkana przeszkoda rozstrzyga:

| Co | Wynik | Powód |
|---|---|---|
| pozycja nie jest mapą, bez ścieżki, ścieżka poza repozytorium, ścieżka nie wskazuje istniejącego pliku ani katalogu, ścieżka powtórzona w wyniku (liczy się pierwsza) | odrzucona | nie ma czego zapisać albo nie wiadomo gdzie |
| ścieżka spoza zakresu: plik, którego sekcja nie listuje per plik (poza `listed_dirs`, pod wierszem katalogu, `_*`, plik strukturalny), plik w poddrzewie z `description_exclude`, katalog, który nie jest wierszem sekcji generowanej | odrzucona | opis nie ma gdzie się pokazać albo nie jest wymagany |
| plik albo podkatalog już ma niepusty opis | pominięta | opis pisany raz; nagłówka się nie nadpisuje |
| opis pusty albo nie jest tekstem; opis z odnośnikiem Markdown (`](`) | odrzucona | opis pokazuje się w dwóch miejscach o różnych bazach, a odnośnik względny jest poprawny najwyżej w jednym |
| wiersz katalogu z tym opisem (`render_row`) dłuższy niż `catalog_row_max_chars` z konfiguracji lintera | odrzucona | opis do skrócenia — check #21 zgłosiłby wiersz |
| plik docelowy ma niezacommitowane zmiany (także nowy `README.md` usunięty i niezacommitowany) | pominięta | praca w toku innego czatu, jak w migracji |
| nagłówek pliku docelowego nieczytelny albo nie da się wstawić opisu jedną linią | odrzucona | do poprawy ręcznej |

Białe znaki w opisie są sklejane w pojedyncze spacje, więc opis wieloliniowy trafia do nagłówka jako jedna linia — odrzucany jest dopiero ten z odnośnikiem. Opis, który YAML przeczytałby inaczej (dwukropek ze spacją, `#`, wartość wyglądająca na datę), jest cytowany.

Raport ma trzy listy — zapisane (ścieżka → plik docelowy i wynik: `inserted`, `created`, `filled`, `new-readme`), pominięte i odrzucone, każda pozycja z powodem — oraz liczby na górze. `--dry-run` przechodzi całą walidację i wypisuje to samo, ale pod nagłówkiem „Do zapisu” i nic nie zapisuje. Drugi przebieg tego samego wyniku nic nie zmienia: pliki ze świeżo wpisanym opisem są pominięte jako opisane. Kod wyjścia to 0 także przy odrzuconych pozycjach — wynik fali jest zwykle niedoskonały i rozstrzyga o tym raport; 2 oznacza, że wynik nie da się wczytać (brak pliku, nie JSON, nie lista) albo konfiguracja jest zła.

## Konfiguracja

`tools/catalog/config.yaml` — każdy klucz z komentarzem, po co jest:

| Klucz | Co niesie |
|---|---|
| `lint_config` | konfiguracja lintera, z której narzędzie czyta reguły katalogowania folderami |
| `task_schema` | kontrakt zadań, z którego moduł układu wyznacza encje |
| `listed_dirs` | katalogi listowane per plik i objęte wymogiem opisu — nazwy na dowolnym poziomie encji; pusta lista wyłącza sprawdzenie |
| `description_exclude` | poddrzewa wyłączone z wymogu opisu, ścieżka → powód; wyjątek bez powodu to błąd konfiguracji (kod 2) |
| `generated_indexes` | katalogi, których `_index.md` generuje skrypt spoza repozytorium, ścieżka → powód; migracja wpisuje opis wiersza takiego podkatalogu do jego `README.md`, nie do indeksu; wpis bez powodu to błąd konfiguracji (kod 2) |
| `size_kind` | `id` rodzaju pliku w limitach rozmiaru lintera, który trzyma `catalog.md` (u nas `catalog`); spis ponad `warn_at` jego limitu zwija podkatalogi (sekcja *Spis ponad limit rozmiaru*); brak klucza — nic się nie zwija; wartość niebędąca nazwą to błąd konfiguracji (kod 2) |

## Testy

```bash
tools/py -m unittest discover -s tools/catalog -p 'test_*.py' -v
```

Testy budują drzewo w katalogu tymczasowym (dla `stage` i `verify` — tymczasowe repozytorium gita) i niczego nie ruszają w tym repozytorium.
