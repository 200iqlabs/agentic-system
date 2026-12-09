---
description: Kontrakt ustawień skilla fundamentu — deklaracja w `skills/<skill>/settings.yaml`, wartość w sekcji `## Settings` pliku rozszerzenia, scalanie Firmy i działów, wynik polecenia `extensions.py settings` i błędy, przy których skill staje. Otwórz, gdy dodajesz ustawienie do skilla albo gdy `settings` kończy się kodem 1.
updated: 2026-12-05
review: po zmianie formatu `settings.yaml` albo wyniku polecenia `settings`
---

# tools/extensions — specyfikacja

Opis narzędzia i polecenia: [`README.md`](README.md). Tu kontrakt, którego README nie niesie.

## Settings

Rozszerzenie wygrywa w treści, a w procedurze rozstrzyga skill — więc rozszerzenie, które ma wybrać **tryb kroku**, nie może tego zrobić prozą. Robi to ustawieniem, które skill sam zadeklarował (zmiana `skille-fundamentu-dla-instancji`, decyzja D4 jej projektu):

- **Deklaracja** — `skills/<skill>/settings.yaml`, część skilla, przychodzi z aktualizacją fundamentu. Klucz `settings` mapuje nazwę na deklarację: `description`, `default` (wymagany) i albo `values` (lista dozwolonych wartości), albo `type`: `text` (dowolny tekst) lub `pattern` (tekst z polami `{nazwa}`; `allowed` — dozwolone pola, `required` — pola, które muszą stać dokładnie raz).
- **Wartość** — w pliku rozszerzenia sekcja `## Settings` z jednym blokiem ```` ```yaml ````, mapą nazwa → wartość. Reszta pliku jak dotąd; hak podaje blok razem z treścią.
- **Odczyt** — `settings <skill> [--department <folder działu>]` drukuje JSON: `values` (domyślna ← Firma ← dział), `sources` (skąd każda wartość) i `unapplied` (wartości działów bez `--department`, po dziale i nazwie — sprawdzone jak reszta, niezastosowane, ale widoczne). Skill bierze wartości z tego wyniku, nie z czytania prozy.
- **Błąd** — nieznana nazwa, wartość spoza listy, wzorzec z polem spoza `allowed` albo bez pola z `required`, blok bez ```` ```yaml ```` albo nieczytelny, w pliku Firmy albo **któregokolwiek** działu: kod 1 i linia na problem. Skill wtedy staje i pyta osobę; wartości domyślnej w miejsce złej nie bierze.

Skill bez `settings.yaml` ma pusty wynik; blok w rozszerzeniu skilla bez deklaracji to błąd (każda nazwa jest nieznana). Ustawienia mają dziś `sa-close-session`, `sa-tasks` i `sa-night-work`.
