---
description: Hak, który skillowi uruchamianemu w sesji podaje jego pliki rozszerzeń Firmy i działów (`<company>/extensions/<skill>.md`, `<department>/extensions/<skill>.md`) — kiedy odpowiada, w jakiej kolejności i z jakim pierwszeństwem podaje pliki, co robi z plikiem za długim na hak, jak wziąć rozszerzenia bez haka i gdzie jest kontrakt ustawień skilla. Otwórz, gdy zmieniasz hak albo gdy rozszerzenie nie doszło do przebiegu skilla.
updated: 2026-12-05
review: po zmianie limitu wyjścia haka w Claude Code
---

# tools/extensions — pliki rozszerzeń w przebiegu skilla

## Po co jest

Rdzeń reguł ([`FOUNDATION.md`](../../FOUNDATION.md) → *Foundation Skills and Company Content*) trzyma treść Firmy i działów dla skilla fundamentu poza skillem, w pliku rozszerzenia, i każe agentowi przeczytać go przed uruchomieniem skilla. Do 14.10 to zdanie docierało do przebiegu tylko tam, gdzie `SKILL.md` sam wskazywał plik: `sa-onboarding` go nie wskazuje, a `sa-tasks` — do którego zadanie o budżecie rdzenia (wiersz F8 planu) przenosi sekcję „Rejestr zadań” z części firmowej reguł — rozszerzeń nie czyta wcale. Prośba w pliku reguł bez mechanizmu jest prośbą (reguła `prosba-o-dane-ma-mechanizm`), więc pod zdaniem rdzenia stoi ten hak, zbudowany wzorem haka lekcji skilla (`skills/sa-skill-creator/scripts/lesson_bank.py hook`).

## Kiedy odpowiada

Na tych samych zdarzeniach co hak lekcji, wpięty obok niego w źródle ustawień fundamentu ([`tools/settings/foundation.json`](../settings/foundation.json)), z którego blok haków dostaje każde repozytorium z fundamentu, i w źródle własnym wdrożenia, jeśli je ma ([opis narzędzia ustawień](../settings/README.md)):

| Zdarzenie | Warunek | Skąd nazwa skilla |
|---|---|---|
| `PostToolUse`, narzędzie `Skill` | każde wywołanie | argument `skill` narzędzia |
| `UserPromptSubmit` | wiadomość zaczyna się od `/<skill>`; filtr w powłoce przepuszcza do Pythona tylko wiadomość zaczynającą się od `/` albo od odstępu | słowo po `/` |
| `PostToolUse`, narzędzie `Read` | odczyt pliku `SKILL.md` (filtr w powłoce, jak przy haku lekcji) — tak skill otwiera rola, podagent albo agent, który czyta skill zamiast go wywołać | nazwa folderu, w którym leży `SKILL.md` |

Skill bez pliku rozszerzenia, skill wtyczki (`ss:…`) i każde inne zdarzenie — cisza. Warunek jest deterministyczny (reguła `hook-kontekstu-z-deterministycznym-warunkiem`): plik rozszerzenia o nazwie skilla istnieje albo nie.

## Co podaje

Treść każdego istniejącego pliku — bez nagłówka YAML, między liniami `[początek — …]` i `[koniec — …]` ze ścieżką pliku — w kolejności z rdzenia: najpierw plik Firmy, potem pliki działów, po nazwie działu. Przed plikami stoi zdanie o pierwszeństwie: plik działu wygrywa z plikiem Firmy w treści, rozszerzenie wygrywa ze skillem w treści, w procedurze rozstrzyga skill, a plik działu wiąże tylko przy pracy w tym dziale (jego etykieta mówi to jeszcze raz). Hak nie wie, w którym dziale toczy się praca, więc podaje pliki wszystkich działów z etykietą — wybiera agent.

Gdzie leży Firma i które foldery są działami, mówi moduł układu encji ([`tools/tasks/layout.py`](../../tools/tasks/layout.py)) z kontraktu zadań ([`tools/tasks/schema.yaml`](../tasks/schema.yaml)) — folder działu to folder z `box.yaml`. Hak nie trzyma własnej listy działów. Gdzie wolno położyć plik rozszerzenia, mówi rozpiska rozmieszczenia ([`placement.yaml`](../../placement.yaml), wiersz plików rozszerzeń).

## Limit długości

Claude Code zostawia z wyjścia haka najwyżej 10 000 znaków, a dłuższe zamienia na krótki podgląd ([`tools/rules/README.md`](../rules/README.md), pomiar przy widokach reguł). Hak trzyma się 9500 znaków na całe wyjście, licząc znaki tak jak harness. Pliku, który się nie mieści, nie ucina w połowie: podaje jego ścieżkę i długość z poleceniem przeczytania go narzędziem Read przed pracą skilla, a pliki po nim dalej podaje w całości, jeśli się mieszczą. Gdy nie mieszczą się nawet ścieżki, ostatnia linia odsyła do polecenia `where`. Dziś tak idzie rozszerzenie skilla pomocy (`company/extensions/sa-help.md`, ok. 18 000 znaków) — ten skill i tak czyta je sam.

## Awaria

Hak nigdy nie zatrzymuje przebiegu i zawsze kończy się kodem 0. Plik, którego nie da się odczytać, dostaje jedną linię z jego ścieżką. Kontrakt zadań albo moduł układu, których nie da się wczytać, dają przy uruchomionym skillu jedną linię mówiącą, gdzie agent ma sprawdzić rozszerzenia sam. Każdy inny błąd — cisza.

## Ustawienia skilla

Tryb kroku skilla rozszerzenie ustawia blokiem `## Settings`, nie prozą; skill bierze wartości z polecenia `settings`, a przy kodzie 1 staje i pyta osobę. Kontrakt: [`SPEC.md`](SPEC.md) → *Settings*.

## Polecenia

```bash
tools/py tools/extensions/extensions.py where <skill>    # ścieżki plików rozszerzeń skilla; kod 1, gdy nie ma żadnego
tools/py tools/extensions/extensions.py show <skill>     # tekst, który hak dołożyłby do przebiegu
tools/py tools/extensions/extensions.py settings <skill> [--department <folder>]  # ustawienia skilla jako JSON; kod 1 przy błędzie
tools/py -m unittest tools/extensions/test_extensions.py # testy
```

Tam, gdzie hak nie działa — inne narzędzie niż Claude Code, przebieg bez haków — rozszerzenia skilla bierze się poleceniem `show` przed jego pracą.

## Granice

- Niczego nie zapisuje i nie zmienia ani plików rozszerzeń, ani skilli.
- Skill uruchomiony w sesji kilka razy dostaje rozszerzenia za każdym razem, tak jak lekcje.
- Hak jest częścią fundamentu: od 21.10 stoi w źródle ustawień fundamentu obok haka lekcji, więc jedzie do każdego repozytorium budowanego z fundamentu (sprawdzone 29.10 przy liście wejściowej budowy szablonów).
