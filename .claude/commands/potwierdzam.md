---
description: Record that you, the person, confirmed the contents of a file — by this command, or by confirming the file in chat
---

File to confirm (repo-relative path, required): $ARGUMENTS

## What this is

How a `human:` entry reaches a file's `verified` field. The person confirms a file one of two ways — by invoking this command, or by confirming the named file directly and unambiguously in a chat message — and both end in the same tool, run the same way, with one addition for the chat route. The entry is never written any other way. Background, the three trust levels and when words in chat count as a confirmation: the core `AGENTS.md`, *Trust* — the conditions are not repeated here.

## Steps

1. Run the script with the **Bash tool, not PowerShell** (PowerShell mangles UTF-8 and
   Polish text in the file comes back unreadable). Both paths belong to the consuming
   repository, so **pass them explicitly**, the same split that governs the linter:

   ```bash
   tools/py <core>/tools/verified/confirm.py "<path>" \
       --config <repo>/tools/context-lint/config.yaml \
       --schema <repo>/tools/tasks/schema.yaml
   ```

   `<core>` is `.` when this core *is* the repository, and `template` when it is vendored
   into a working repository.

   **After a confirmation given in chat, add `--chat "<the person's words>"`** — their words exactly as written, however short: a bare `1 - ok` with no reason is passed as `1 - ok`, never expanded into what it meant or paraphrased. The entry records the words under `chat`, and the script refuses empty ones. A confirmation by this command passes no `--chat`.

   Scope comes from `verified_scope` in the linter's config, so this command and check
   #23 can never disagree about which files carry settled facts. Identity comes from the station: the `person:` line of its `CLAUDE.local.md`, and the schema's `default_owner` only where the station names nobody (the core, *Task Registry* → *Report*), so the id matches the task registry's and nobody retypes it. A station naming an id outside the schema's `owners`, or its `shared_owner`, is refused with the file named. Add `--owner <id>` only when somebody other than the station's person is confirming; an id outside the schema's `owners` is refused rather than invented, and so is the schema's `shared_owner` — a confirmation records who looked, and the id tasks belonging to everybody carry names nobody who could be asked about it.

2. **If the script refuses, relay the refusal and stop.** Either the file is out of scope
   — material that is put down (`archive/`, `communication/`, `output/`, `inbox/`)
   records what happened and is not confirmed, `tasks/` carries its own header contract,
   and a `data/` nested inside any of those is still put-down material — or the file's
   existing `verified` field is malformed by the linter's own definition, which this
   command reports rather than repairs, or its header cannot be read well enough to say
   whether the field is already there. Do not look for a way around any of them: the
   scope is a decision written in the config, and a broken header is the person's to fix.

   One refusal has a fix the person can make on the spot: a config that declares no
   `verified_scope.dirs` — the state of a repository whose config shipped an empty scope,
   which `/update-tools` never rewrites. Tell the person, in their words, that
   confirmations are switched off in this repository, and show the lines the refusal names.
   On their yes to that change, write exactly those lines as the `verified_scope` key of the
   config, nothing else, and run step 1 again; without it, write nothing.

3. Report what was written — the file, the actor, the timestamp, the words for a confirmation given in chat, and how many entries the file now carries — in the same reply as the confirmation. Then **run the linter over that file** so a malformed header is
   caught here rather than at session close:

   ```bash
   tools/py <core>/tools/context-lint/lint.py "<path>" --config <repo>/tools/context-lint/config.yaml
   ```

4. The change is left **uncommitted**, like every other edit this session makes. It is
   committed with the rest of the scope's work.

## What an agent must never do with this command

- **Never run it, or the script behind it, on its own initiative.** Not for a file that looks important, not because the work that produced the file was just finished, not as a tidy-up at session close.
- **Never run it on words that do not confirm the named file.** "Ok", "yes" or "fine" in the flow of work, approval of a plan, a diff or a send, or "confirmed" with no file it could be about is not a confirmation — ask in one sentence, naming the file, and write nothing until the answer. The line between the two is the core's (*Trust*), and doubt resolves to no.
- **Never write, edit, or repair a `verified` entry by hand**, in any file, for any
  reason — including fixing one the linter reports as malformed in a `human:` entry.
  Report it and let the person decide.

The ground is worth keeping in view: a field the agent can award itself measures exactly what its absence measures, while looking like evidence — and nothing downstream can tell the difference afterwards, because an entry written by an agent is byte-identical to one written after the person confirmed. The linter checks shape, never truth. What keeps a confirmation in chat honest is that it rests on a message the person wrote: the entry carries those words, and the transcript lets an audit hold the two against each other.

## What this command does not do

- **It does not decide what needs confirming.** The agent never proposes a list of files to confirm; picking what gets confirmed is the person's judgement and is the act being recorded. Asking about one file by name — the one the person has just been shown — is not a proposal of that kind: it is the question the chat route needs, and the person's answer to it is the confirmation.
- **It does not remove or amend entries.** The field is append-only — a confirmation is
  something that happened on a date, and a record of it is not improved by editing.
- **It does not mean the contents are true.** It records that somebody looked.

## Zakres plików z polem `verified` w tym repozytorium

Przeniesione z części firmowej reguł (`company/RULES.md`, sekcja *Encje — specyfika tego repo → Ślad potwierdzenia*, pierwszy etap budżetu rdzenia): w pliku wczytywanym zawsze zostaje skrót, a pełna treść leży tutaj.


Czym jest pole `verified`, skąd biorą się trzy poziomy zaufania, bezwarunkowy zakaz
przyznawania sobie wpisu `human:` przez agenta i obowiązek nazwania poziomu w odpowiedzi:
rdzeń (`FOUNDATION.md` → *Trust*). Poniżej wyłącznie to, których plików to u nas
dotyczy.

**W zakresie są pliki niosące ustalenia**: `data/` i `deliverables/` encji kuratorowanych oraz pojedyncze pliki z `verified_scope.files`. Do `data/` i `deliverables/` należą też `company/data/` i `company/deliverables/` — dane Firmy, także plik kont bankowych Firmy, jeśli wdrożenie go ma; potwierdza się tą samą drogą (`/potwierdzam`).
**Poza zakresem**: materiał odłożony (`archive/`, `communication/`, `output/`, `inbox/`),
`tasks/` — mają własny kontrakt nagłówka — oraz `outputs/` w korzeniu. Rozstrzyga
`verified_scope` w [`tools/context-lint/config.yaml`](../../tools/context-lint/config.yaml): tam
patrzy check #23 i tam dopisuje się wyłączenie, nie tutaj. **Odłożenie wygrywa z nazwą
katalogu**: `<ENTITY>/archive/2026/data/x.md` zostaje poza zakresem, bo leży pod `archive/` —
inaczej wystarczyłoby przenieść plik do archiwum razem z jego `data/`, żeby potwierdzać go
tam, gdzie nikt już nie zagląda.

Wyłączenia konkretnych folderów wdrożenie wpisuje w `verified_scope` razem z powodem; które foldery wyłączyło i dlaczego, mówi jego plik rozszerzenia Firmy dla tej komendy (`company/extensions/potwierdzam.md`), który czytasz przed krokiem 1, jeśli istnieje.

**Wpis `human:` powstaje wyłącznie z potwierdzenia operatora — komendą `/potwierdzam <path>` albo bezpośrednim i jednoznacznym potwierdzeniem nazwanego pliku w jego wiadomości w czacie.** Nie przy `/sa-close-session` i nie z inicjatywy agenta. Kiedy zdanie w czacie jest takim potwierdzeniem, a kiedy nie, i dlaczego wpis powstaje wyłącznie narzędziem, mówi rdzeń (*Trust*). Po potwierdzeniu w czacie agent uruchamia to samo narzędzie co komenda, ze słowami operatora (`--chat`), i w tej samej odpowiedzi mówi, co zapisał: plik, kto, kiedy. Tożsamość narzędzie bierze z pliku stacji — linii `person:` w `CLAUDE.local.md`, zakładanego przez [`tools/people/identity.py`](../../tools/people/identity.py) — a z `default_owner` w [`tools/tasks/schema.yaml`](../../tools/tasks/schema.yaml) dopiero wtedy, gdy stacja nie wskazuje nikogo; identyfikator jest więc ten sam co w rejestrze zadań i nie podaje się go przy wywołaniu.

*Ścieżka wyjątku:* potwierdza ktoś inny niż osoba stacji — narzędzie dostaje jego identyfikator w `--owner` (opis `/potwierdzam`); nie wiesz, kto potwierdza, albo czy zdanie dotyczy tego pliku — nic nie zapisuj, zapytaj jednym zdaniem, nazywając plik.
