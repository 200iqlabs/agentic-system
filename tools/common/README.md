# tools/common/

Moduły współdzielone przez narzędzia fundamentu w `tools/`.

| Moduł | Do czego |
|---|---|
| `minischema.py` | walidator podzbioru JSON Schema bez zależności (typ, enum, wzorzec, format daty, pola wymagane, mapy kluczowane, `if/then`, `$ref`) oraz `load_yaml()`, który zostawia daty jako tekst — wspólny dla dziennika zdarzeń (`tools/events/`), organu łatki stanu (`tools/state/`) i rejestru sesji (`tools/sessions/`); nieznane słowo kluczowe schematu podnosi błąd, więc schemat nie obiecuje reguły, której nikt nie sprawdza |
| `shell_command.py` | odczyt polecenia powłoki (Bash, PowerShell) na proste polecenia — słowa bez cudzysłowów, łączniki `&&` `||` `;` `|` `&`, nawiasy, program po przypisaniach i opakowaniach (`timeout`, `sudo`), kod, który powłoka albo interpreter dostaje w `-c` albo heredokiem na wejściu (`bash <<EOF`); treść heredoca to jedno słowo w cudzysłowie polecenia, które go dostaje, nie ciąg poleceń (od 3.11: `git commit -F - <<EOF` ze słowem `rm` w opisie nie jest kasowaniem); `escapes=True` czyta backslash jak bash (`\;` to `;`), a PowerShell zostaje przy domyślnym — tylko biblioteka standardowa |

**Ten katalog niesie tylko kod fundamentu.**

## Czytnik polecenia powłoki

Hak przed poleceniem Bash albo PowerShell musi wiedzieć, co polecenie uruchamia, i żaden z dwóch haków nie trzyma własnego czytnika: `shell_command.py` jest jego jedynym domem. Czyta sam tekst — żadnego pliku, procesu ani gita — więc ładowanie go nic nie kosztuje; czego z tekstu nie da się odczytać (zmienna, nazwa złożona z kawałków, `case`), tego nie zgaduje, tylko mówi, że zagnieżdżenia nie odczyta (`segments` zwraca flagę), a hak decyduje, co z tym zrobić. Nazwy bez podkreślenia na początku (`Word`, `Break`, `Segment`, `words`, `segments`, `base`, `program_at`, `inline_code` i stałe) są biblioteką; reszta zmienia się razem ze skryptem.

Narzędzie spoza tego folderu ładuje moduł po jego ścieżce, przez `importlib`, pod własną nazwą i z głośnym błędem, gdy się nie załaduje — zasady i powód: [`tools/README.md`](../README.md) → *What the template exports as a library*. Testy: `tools/py -m unittest tools/common/test_shell_command.py`.

## Kluczy stacji nie trzyma się w tym folderze

W tym folderze nie zakłada się pliku `.env`. Wąskie narzędzia, które go używają — dziś fundamentu i działu sprzedaży — mają w swoich plikach `minischema.py`, więc serwer wąskich narzędzi sprawdza przed każdym wywołaniem cały ten folder. Plik ignorowany przez git leżący tutaj wstrzymuje te narzędzia na stacji, która go ma (zadanie o pliku klucza blokującym narzędzia).
