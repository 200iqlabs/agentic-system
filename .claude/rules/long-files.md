---
paths:
  - "registry/task-index.md"
  - "events/**"
  - "**/state/**"
  - "**/runs/**"
  - "**/*.jsonl"
  - "**/rejestr-decyzji.md"
  - "registry/decisions/_index.md"
  - "**/_changelog.md"
  - "**/status_archive.md"
  - "**/*transkrypt*"
  - "**/*transcript*"
  - "rules.yaml"
  - "company/rules.yaml"
  - "departments/*/rules.yaml"
  - "tools/context-lint/config.yaml"
  - "tools/context-lint/text_length_old.txt"
  - ".foundation/manifest.yaml"
---
# Plik długi z założenia — czytaj skryptem, nie w całości

Ten plik rośnie z każdym zdarzeniem, przebiegiem, sesją albo zadaniem. Nie czytaj go
w całości: `grep` po identyfikatorze albo wierszu, `tail` dla najnowszych wpisów albo
narzędzie, które już odpowiada na pytanie — `/today`; zadania rejestru filtrem
`tools/py tools/tasks/index_query.py` (encja, właściciel, stan, grupa, `--id` także dla zadania
z archiwum); decyzje filtrem `tools/py tools/decisions/decisions.py list --all --match <słowa>`
(widoki rejestru decyzji pokazują tylko przyjęte, które wiążą — reszta: `--status open|carried|closed`, a `--lead N` dodaje pierwsze zdanie decyzji);
wiersz tablicy `ID → ścieżka` rejestru zadań znaleziony `grep`-em; blokady z dziennika zdarzeń przez
`tools/py tools/events/project.py`; magazyn reguł przez `tools/py tools/rules/view.py --home <dom>`; spis zastanych przekroczeń standardu długości przez `tools/py tools/context-lint/text_length.py list --only old` albo `grep` po nazwie pliku. Jeśli właśnie wczytałeś go w całości, weź z niego to,
czego potrzebujesz, i nie czytaj go drugi raz.

Reguła i powód: `FOUNDATION.md` → „Long Files — Read With a Script”. Lista ścieżek
wyżej to rodzaje plików długich każdego wdrożenia, liczone pomiarem z 29.09 i uzupełnione 15.10 (pliki rosnące bez końca, rejestry rosnące z każdym wpisem — magazyny reguł — i pliki ponad 100 kB: indeksy i rejestry) — nowy rodzaj długiego pliku dopisz tutaj, a konkretny długi plik jednego wdrożenia (katalog działu, plik danych) — do reguły wdrożenia w podfolderze, `.claude/rules/company/long-files.md`.

Lista ścieżek — razem z listą reguły wdrożenia — jest też wyjątkiem od limitu ogólnego 100 kB sprawdzenia `file-size` lintera (`tools/context-lint/README.md`): plik z listy nie jest tam mierzony, o ile nie ma własnego rodzaju z limitem (indeks, katalog, widok rejestru decyzji). Wpis dotyczy pliku czytanego skryptem, nie takiego, który agent otwiera w całości, i niesie powód w commicie.
