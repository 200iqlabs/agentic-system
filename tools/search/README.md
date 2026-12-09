---
description: "Wyszukiwanie pełnotekstowe po repozytorium — lokalny indeks SQLite z rankingiem BM25: co indeksuje, polecenia find/occ/deps, gdzie leży indeks, wymagania i znane granice."
updated: 2026-12-03
review: przy zmianie poleceń, zakresu indeksu albo wymagań stacji
---

# tools/search — wyszukiwanie po repozytorium (SQLite + BM25)

Lokalny indeks pełnotekstowy całego repozytorium: każdy śledzony i nieśledzony (a nieignorowany) plik tekstowy — Markdown, Python, YAML, skrypty powłoki, JavaScript — pocięty na fragmenty (Markdown po nagłówkach, kod oknami) w tabeli FTS5 z rankingiem BM25 i zdjętymi polskimi znakami. Materiału odłożonego (`archive/`, `output/`, `communication/`, `inbox/`, `tasks/_archive/`, `status_archive.md`) nie indeksuje, tak jak reguły każą go nie czytać.

**Po co.** Agent szukający pliku, faktu albo wszystkich wystąpień literału w bazie wiedzy potrzebuje indeksu, który rozumie Markdown — narzędzia indeksujące sam kod go nie czytają, a przeglądanie folderów po kolei kosztuje kontekst. `git grep` zostaje na pytania, na które wynik wyszukiwarki nie wystarcza.

## Polecenia

```bash
tools/py tools/search/search.py find "gdzie jest tabela zakresów commitów"   # pliki w kolejności trafności, ze wskazaniem linii
tools/py tools/search/search.py occ "org-0042"                               # każdy plik z tym literałem, dokładnie
tools/py tools/search/search.py deps tools/tasks/schema.yaml                 # co wskazuje na plik: linki i ścieżki w kodzie z grafu powiązań + wzmianki nazwą
tools/py tools/search/search.py build [--rebuild]                            # budowa od zera albo odświeżenie
tools/py tools/search/search.py stats
```

`--json` przy każdym poleceniu daje wynik maszynowy; `find -n 8` ustawia liczbę plików, `occ --limit 200` liczbę wypisanych plików.

**Każde zapytanie najpierw odświeża indeks** — pliki zmienione, dodane albo usunięte od poprzedniego zapytania są czytane na nowo, reszta nie. Odpowiedź opisuje więc katalog roboczy razem z niezacommitowanymi zmianami, bez osobnego kroku budowy. Datę i rozmiar plików bierze z jednego odczytu każdego folderu, a nie z osobnego pytania o każdy plik, a listę plików nieśledzonych git składa w tym czasie obok; zapis do indeksu idzie pod blokadą, więc dwa zapytania puszczone naraz nie dodają nowego pliku dwa razy. Przy 16,5 tysiąca plików budowa od zera trwa około 20 sekund, a zapytanie z odświeżeniem około sekundy na stacji z Windows (pomiar 3.12.2026).

`deps` bierze jawne krawędzie z ostatniej opublikowanej budowy grafu powiązań (`.graph/graph.json`, rdzeń → „The link graph”) i dokłada pliki, które nazywają cel ścieżką albo nazwą; datę budowy grafu podaje w nagłówku odpowiedzi.

## Gdzie leży indeks

`tools/search/.state/index.sqlite` — pamięć podręczna, ignorowana przez gita (przy 10 tysiącach plików około 140 MB). Skasowanie jej nic nie psuje: następne zapytanie zbuduje indeks od nowa.

## Wymagania i znane granice

- Python ze standardowym `sqlite3` z modułem FTS5 — na macOS jest. Gdy modułu nie ma, narzędzie kończy się kodem 3 i komunikatem, zamiast udawać pusty wynik.
- `find` przycina polskie końcówki prostą regułą (około 70% długości słowa) i sumuje słowa — nie rozumie pytania; przejrzyj wszystkie linie wyniku, nie tylko pierwszą.
- Pliki `.json`, `.html` i tekstowe dane nie są indeksowane, więc `deps` nie widzi zależności zapisanych tylko w nich.
- Indeks zdejmuje polskie znaki poza `ł`, które nie ma czego zdjąć: słowo z `ł` trzeba napisać z `ł` (`okolo` nie znajdzie `około`). Do 3.12.2026 zapytanie zamieniało `ł` na `l` i dlatego nie trafiało w indeks: `occ "około 5 minut"` dawało 0 wystąpień.
- `occ` wybiera pliki, w których literał stoi jako całe słowa — plik, który ma tylko `materiałów` albo tylko `REPO-71`, nie trafi do wyniku dla `materiał` albo `REPO-7` — a w wybranym pliku wypisuje każdą linię, która literał zawiera, także tę z `materiałów`. Odmiany słowa w pozostałych plikach łapie `find`.

## Testy

```bash
tools/py -m unittest tools/search/test_search.py
```
