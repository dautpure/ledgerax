# Help center and academy

The app serves the user help at **`/help/`** and short courses at
**`/academy/`** (sidebar section *Help*). Both are rendered from the Markdown
in `docs/help/` and `docs/academy/`, the same files this MkDocs site builds,
so the help ships with every release and rolls back with it. Code:
`ledgerax/helpcenter` (loader, search, views).

## Writing a help page

One file per screen or feature in `docs/help/`, with front matter:

```yaml
---
title: Invoices
summary: One sentence for lists and search results.
section: Sales          # one of helpcenter.content.SECTIONS
order: 3               # position in the section
screens: [sales:invoices, sales:create]   # URL names whose Help button opens this page
audience: customer admins                 # optional badge
keywords: [factuur]                       # extra search words, Dutch terms welcome
---
```

The body starts with `## What it is for` (the business process in plain
words, Dutch context), then `## How to do it in Ledgerax` with numbered clicks
and *Check:* lines, then optional *What to check* and *Good to know*. Link
other pages with relative `.md` links; the app rewrites them.

## Writing a course

A folder in `docs/academy/` with `index.md` (front matter: `title`, `summary`,
`order`, `level`, `audience`, `help_pages`) and 3 to 6 lessons named
`01-….md`, `02-….md` (front matter: `title`, `summary`, `minutes`). Each lesson
explains why, shows the steps and ends with `## Check yourself` questions in
`<details><summary>Question</summary>Answer</details>`.

Add every new file to the `nav` in `mkdocs.yml`; `ledgerax/helpcenter/tests`
fails when a file is missing there, a link is broken, a screen name is unknown
or a sidebar module has no help page.

## For the AI assistant

`uv run python manage.py export_help --output help.jsonl` writes one JSON
object per page, course and lesson (title, summary, keywords, screens,
headings, plain text, source file), ready to index for retrieval.
