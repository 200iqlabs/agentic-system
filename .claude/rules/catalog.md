---
paths:
  - "**/catalog.md"
---
# Entity catalogs generated from headers

**Entity catalogs are generated from file headers.** The lists of `data/` and `deliverables/` files in an entity's `catalog.md` stand between the markers `<!-- AUTO-CATALOG:START <directory> -->` / `<!-- AUTO-CATALOG:END -->`, and the pre-commit hook recounts them from the `description` field of the files' headers ([`tools/catalog/`](../../tools/catalog/README.md)). So a file's description is written in its header — the core (`FOUNDATION.md` → *Context Files & Data Storage Rules*, rule 2) — not in the catalog, and nothing between the markers is edited by hand. Step 4 of the core's index protocol ("update `catalog.md`") covers only the hand-written part of a catalog: navigation, topic groups and the entries the generator does not list (files other than Markdown, folders with no index). A file with no description is an error of the linter (check `catalog-description`).

*Exception path:* the generated section has drifted from the files (a commit without the hook, a merge conflict) — `tools/py tools/catalog/catalog.py generate --entity <entity path from the root>`, not an edit; a new file with no description in its header — give it a `description`, not an entry in the catalog.
