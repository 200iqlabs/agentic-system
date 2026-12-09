---
description: Neutralne ustawienia narzędzi fundamentu (kontrakt zadań, konfiguracje lintera, grafu i ustawień, szkielet działu) — wzorce, na których biegną testy, bez nazw naszej Firmy; otwórz, gdy test szuka neutralnego pliku albo gdy zmieniasz domyślne ustawienia narzędzia.
updated: 2026-10-22
review: gdy test narzędzia zacznie potrzebować kolejnego neutralnego pliku
---

# Neutralne ustawienia dla testów

Testy narzędzi fundamentu sprawdzają, że narzędzie działa u każdego klienta, a nie tylko z naszą konfiguracją — więc potrzebują ustawień bez nazw firmy wdrożenia: kontraktu zadań, konfiguracji lintera, grafu powiązań i hooków, szkieletu działu z przykładową encją.

Układ odwzorowuje korzeń repozytorium: `tools/_neutral/tools/tasks/schema.yaml` to neutralny odpowiednik `tools/tasks/schema.yaml`. Pliki są kopiami bajt w bajt tego, co szablon dawał testom w chwili przeniesienia; zmienia się je razem z testem, który ich potrzebuje, nigdy dla naszej konfiguracji (ta leży obok narzędzi).

To są atrapy testów, nie konfiguracja repozytorium: tej używają narzędzia z plików obok siebie.

Folder z podkreśleniem na początku nie jest narzędziem: nic tu nie jest uruchamiane, a rejestr narzędzi, dowiązania skilli i generator zadań go nie widzą.
