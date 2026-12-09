---
description: "Indeks decyzji całego repozytorium — po jednym wierszu na decyzję każdej encji, z identyfikatorem, datą, encją, stanem i tytułem z odnośnikiem do pliku; generowany z plików decyzji, nigdy pisany ręcznie. Czytają go synchronizacja gita i narzędzie numeru decyzji; ludzie czytają widok rejestru swojej encji."
---

# Decyzje repozytorium — indeks

## Czym jest ten plik

Każda decyzja repozytorium — Firmy, działów i projektów — ma tu jeden wiersz. Identyfikator decyzji to prefiks encji, w której się urodziła, i `D` z czterema cyframi losowanymi przy zapisie (`<prefiks>-DNNNN`); ten plik zbiera je w jednym miejscu, żeby synchronizacja gita i narzędzie numeru decyzji widziały każdy identyfikator, a dwie decyzje nie dostały tego samego. Domem decyzji jest jej plik w `decisions/` encji, a jej widokiem — `data/rejestr-decyzji.md` tej encji; ten indeks generuje narzędzie decyzji (`tools/py tools/decisions/decisions.py series`) i nikt go nie pisze ręcznie.

<!-- AUTO:START -->
<!-- AUTO:END -->
