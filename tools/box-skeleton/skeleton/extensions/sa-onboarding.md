---
description: "Rozszerzenie skilla onboardingu w dziale {{NAME}} — pytania podstawowych bloków pudełka ze szkieletu działu i zasady plików bloków; skill `sa-onboarding` czyta je przed przebiegiem `/sa-onboarding {{NAME}}`."
---

# sa-onboarding — rozszerzenie działu {{NAME}}

Skill `sa-onboarding` czyta ten plik przed przebiegiem pudełka działu (rdzeń reguł → *Foundation Skills and Company Content*); procedurę — jedna rzecz naraz, znaczniki w stanie przebiegu, plan przed zapisem danych osoby, raport na końcu — niesie skill, tu są tylko pytania bloków działu. To bloki podstawowe, z którymi dział przyszedł ze szkieletu; gdy do działu dochodzą jego procesy, skille i systemy, dochodzą też jego własne bloki i pytania (onboarding dedykowany pudełka) — nowy plik w `onboarding/` i nowa sekcja tutaj.

## Przebieg pudełka

Stan bloków liczy skrypt, nie rozmowa: `tools/py tools/onboarding/onboarding.py status --department {{NAME}}`, następne sprawdzenie — `next --department {{NAME}}`, na końcu `report --department {{NAME}}`. Bloki idą w kolejności plików w `onboarding/`: `10-people-and-roles` (osoby i role), `60-tool-deployment` (wdrożenie narzędzi).

## Pliki bloków

- **Jeden plik na blok**, `onboarding/<blok>.yaml` w formacie `onboarding-checks/1` (`tools/onboarding/README.md`); nazwa pliku jest nazwą bloku, którą raport i odmowa skilla podają przy sprawdzeniu. Nazwa bloku jest identyfikatorem, więc po angielsku, kebab-case, z prefiksem liczbowym co dziesięć — skrypt czyta pliki w kolejności nazw, więc prefiks ustala miejsce bloku w przebiegu, a nowy blok działu dostaje numer między sąsiadami; pytania i teksty w pliku są w języku firmy.
- **Identyfikator sprawdzenia zaczyna się od prefiksu działu** — musi być unikalny we wszystkich warstwach i we wszystkich działach założonych ze szkieletu.
- **`blocks` dopisuje skill działu**, który potrzebuje danych bloku, w tej samej zmianie, w której powstaje, i po niej `tools/py tools/onboarding/onboarding.py check-config`; nazwy skilla, którego jeszcze nie ma, sprawdzenie konfiguracji nie przyjmie. Do tego czasu sprawdzenia bloku są w tle raportu i niczego nie wstrzymują. Od chwili wpisu skill bez danych odmawia startu i nazywa blok, a tylko sprawdzenie zrobione zdejmuje odmowę — znacznik osoby (pominięte, odmowa, „nie wiem”, odroczone) jej nie zdejmuje.
- **Dział bez czegoś, o co pyta blok** — na przykład bez narzędzi — to odpowiedź, nie luka: oznacz sprawdzenie `declined` z powodem słowami osoby.

## Blok osoby i role

- Kto pracuje w dziale? Każda osoba dopisuje dział do swoich działów sama, we własnym onboardingu — nie wpisujesz działu za kolegę, nawet gdy ktoś inny wie, że w nim pracuje.
- Która rola z rejestru osób odpowiada za dział i zatwierdza zmiany jego reguł? Rola idzie do `covering_role` w `rules.yaml` działu; rola, której nikt w rejestrze nie ma, to sygnał, że brakuje wpisu osoby, nie powód, żeby wpisać inną.
- Kto prowadzi który proces działu i kto zastępuje go pod nieobecność? Odpowiedź idzie do karty działu (`department.md`, sekcja o ludziach i rolach); karty żadna sonda nie czyta, więc zapisz ją także wtedy, gdy sprawdzenia bloku są już zrobione.

## Blok wdrożenie narzędzi

- Dla każdego klucza, który sonda wypisze: jaka jest wartość tego wdrożenia — identyfikator bazy, tabeli, przestrzeni, kanału? Wartość idzie do `deployment.yaml` narzędzia, wspólnego dla wszystkich stacji.
- O sekret nie pytasz w rozmowie: osoba kładzie klucz sama w `.env` stacji, a ty mówisz, w którym pliku i pod jaką nazwą.
- Klucz, który na tym wdrożeniu żyje gdzie indziej niż w `.env` — w rejestracji serwera MCP, w konektorze aplikacji — sprawdza sonda pytająca tam; brak takiej sondy przy narzędziu to luka do nazwania, nie powód, żeby szukać klucza w `.env`.

Narzędzie, którego dział jeszcze nie ma, przynosi swoje klucze i swoje sprawdzenia stacji razem ze sobą.
