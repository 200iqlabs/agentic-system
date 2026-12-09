---
description: "Słowniczek wymiany zmian z zespołem — skąd agent i skrypt biorą słowa, którymi mówią człowiekowi o tym, co robi git, kto go czyta i jak dopisać słowo. Otwórz, zanim napiszesz albo zmienisz tekst dla osoby o wymianie zmian."
updated: 2026-11-07
review: 2027-02-06
---

# wording — słowa dla człowieka o wymianie zmian

Osoby, które pracują w systemie, nie muszą znać gita. Gdy agent albo skrypt mówi im o tym, co dzieje się pod spodem — zapis, wysyłka do zespołu, zmiany od zespołu, dwie wersje jednej rzeczy — używa słów skutku, nie mechanizmu. Te słowa mają jeden dom: [`glossary.yaml`](glossary.yaml). Regułę, która każe ich używać, niesie rdzeń reguł ([`FOUNDATION.md`](../../FOUNDATION.md) → *The Exchange of Changes*), a wynika ona z decyzji dostawcy z 6.11.2026, że wymianę zmian z zespołem nazywamy skutkiem.

## Słowniczek

Jeden rekord na pojęcie gita (`schema: wording-glossary/1`):

| Pole | Co niesie |
|---|---|
| `id` | stała nazwa pojęcia — po niej odwołuje się skrypt albo rola |
| `term` | słowa, które w tekście dla człowieka o tym pojęciu nie padają: słowa gita i ich odmiany oraz słowa-pułapki, które brzmią zwyczajnie, a mówią nieprawdę („niezapisane” o pliku, który jest zapisany, tylko nie ma go jeszcze u zespołu) |
| `plain` | słowa dla człowieka; `never` — pojęcie w ogóle się nie pokazuje |
| `fallback` | słowo w ostateczności przy `never` |
| `technical` | co dostaje osoba, która prosi o szczegóły albo sama mówi językiem gita |
| `example`, `note` | gotowe zdanie i uwaga, gdy pomagają |

Plik jest danymi fundamentu, jednakowymi u każdego klienta. Słowa są po polsku (`language: pl`), bo w tym języku pracują dziś wszystkie wdrożenia.

## Kto czyta

- **Każdy agent** — dostaje skrót tego pliku w rdzeniu reguł: model mentalny „mów, gdzie jest praca osoby, nie co zrobił git” i kilka słów-kotwic, w każdej rozmowie i wysoko w rdzeniu, żeby dostało go też narzędzie, które wczytuje tylko początek długiego pliku reguł. Tu sięga po słowo, którego skrót nie daje. Kotwice stoją w rdzeniu, a nie tylko tutaj, bo słowo dobrane z pewnością siebie nie budzi wątpliwości, przy której agent sam by tu zajrzał — tak padło „tak, wszystko jest u zespołu” przy plikach zmienionych tylko u osoby. Całego pliku przy każdym zdaniu agent nie czyta: tekst w kontekście kosztuje, a najważniejsze słowa stabilizują przykłady (7.11).
- **Skrypty, które składają zdania dla człowieka** — przebieg synchronizacji, hak startu — dopiero z etapem mechaniki (zadanie o wymianie zmian w tle, `example-department-2968`, warstwa 1 rekomendacji dostawcy z 6.11.2026); do tego czasu ich zdania są techniczne, a agent mówi je osobie słowami stąd.

## Dwie wersje do uzgodnienia

Gdy dwie osoby zmienią ten sam fragment tekstu różnie, wymiana zmian może zostawić obie wersje w pliku, w bloku oznaczonym `do-uzgodnienia`, i iść dalej (decyzja dostawcy z 6.11.2026). Co blok znaczy i jak go traktować, mówi rdzeń reguł; blok pisze narzędzie epizodu ([`tools/sync-episode/`](../sync-episode/README.md)), a otwarte bloki zgłasza linter. Osobie mówi się o nim słowami rekordu `dispute-block`.

## Jak dopisać albo zmienić słowo

Zmiana słowa to zmiana tego, co słyszą ludzie u każdego klienta, więc idzie tak jak zmiana reguły: z decyzji albo poprawki osoby, jednym commitem z powodem w opisie. Nowe pojęcie dostaje rekord z `id`, `term` i `plain` (albo `never`); słowo, które ma zniknąć, przenosi się do `term` innego rekordu, zamiast znikać bez śladu. Słowo-kotwica stoi też w skrócie w rdzeniu reguł — jego zmiana zmienia oba pliki jednym commitem, a rdzeń podnosi wtedy wersję.

## Pomiar

Miara `git-words-to-people` liczy, jak często odpowiedź agenta do osoby nadal zawiera słowa gita. Liczy ją [`measure.py`](measure.py) z transkryptów sesji głównych tego repozytorium na stacji (bez podagentów), w oknie `--since`/`--until` (domyślnie ostatnie 7 dni).

- **Odpowiedź do osoby** — blok tekstu asystenta w sesji, w której jest co najmniej jedna prawdziwa wiadomość osoby (nie wynik narzędzia, nie wstrzyknięcie haka ani systemu).
- **Trafienie** — odpowiedź z choć jednym słowem z pola `term` słowniczka, bez względu na wielkość liter, na granicach słów, bez rozwijania polskiej odmiany (liczą się tylko wypisane formy).
- **Pomijane w tekście** — kod w grawisach, bloki kodu i cytaty („…”, “…” i "…"): słowo wymienione, żeby o nim powiedzieć, nie jest słowem użytym do osoby.
- **Pomijane rozmowy** — sesja, w której sama osoba w którejś wiadomości użyła słowa ze słowniczka (ta sama zasada dopasowania): to ścieżka wyjątku rdzenia, osoba mówi językiem gita i dostaje odpowiedź w jej terminach. Liczba takich sesji jest w `details`.
- **Wartość** — trafienia podzielone przez odpowiedzi w sesjach wliczonych, ułamek z trzema miejscami; `null` z powodem, gdy odpowiedzi nie ma. Wynik to jeden obiekt JSON pod `git-words-to-people` plus `details` (liczby i dziesięć najczęstszych słów).

**Pomiar bazowy** — okno 2026-10-24 – 2026-11-07 (14 dni): wartość **0.337** (222 trafienia na 658 odpowiedzi; 131 sesji, z czego 79 pominięto). Najczęstsze słowa: repozytorium, commit, linter, hak, pull. Pierwsze dwa tygodnie są punktem odniesienia dla kolejnych odczytów.

## Czego jeszcze nie ma

- **Szablony zdań dla stanów** (`states.yaml`: na bieżąco, w drodze, od zespołu, tylko u Ciebie, do uzgodnienia, spróbuję ponownie, potrzebna pomoc, brak połączenia) — przychodzą z etapem mechaniki, razem ze skryptami, które je składają.
- **Sprawdzenie zakazanych słów** w szablonach — przy szablonach. Pomiar odpowiedzi agenta już jest (sekcja „Pomiar”); **blokada** takich słów to decyzja osoby po dwóch tygodniach pomiaru, nie wcześniej.
