"""Ask Google Gemini for a UI design brief and save it under docs/design/.

The Ledgerax UI direction is produced with Gemini (the product owner's choice)
and then implemented by hand in Tailwind. Re-run this script when the design
direction needs revisiting; the prompt lives in this file so the brief is
reproducible.

Usage:
    GEMINI_API_KEY=... python scripts/gemini_design.py [--brief base|refresh] [--model MODEL]
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.request

PROMPT = """You are a senior product designer for B2B financial software.
Design the visual system for "Ledgerax", a web app for Dutch freelancers and
small companies (BV holdings and operating BVs) and their accountants. It
covers CRM, timesheets, invoices, credit notes, VAT (btw) returns, bank
reconciliation, general ledger, payroll and a compliance calendar.

Audience: owner-directors and accountants who live in the app daily. The UI
must feel trustworthy, calm, precise and professional (think Linear, Stripe
Dashboard, Exact Online but more modern). Dense tables of money are common.

Stack constraints: server-rendered Django templates + HTMX + Tailwind CSS v4.
No component framework. Must meet WCAG 2.1 AA.

Deliver, in Markdown:
1. Design principles (5 bullets).
2. Colour tokens as CSS custom properties with hex values: brand primary
   (and 50-900 scale), neutral grey scale, success, warning, danger, info,
   surface, border, text levels. Light theme only for now.
3. Typography: font families (free Google Fonts), scale (px/rem), weights,
   tabular numerals for money.
4. Spacing, radius, shadow tokens.
5. App shell layout: left sidebar navigation (sections and items for the
   modules above), top bar with company switcher (an account holds many
   companies), user menu, search. Describe widths and behaviour.
6. Component specs: buttons (primary, secondary, ghost, danger), inputs,
   tables (money right-aligned), status badges (draft, sent, paid, overdue,
   filed, locked), KPI cards, empty states, flash messages, page header.
7. The dashboard layout for the first screen after login.
8. Login screen layout.
Keep it concrete and implementable; no prose padding.
"""

REFRESH_PROMPT = """You are a principal product designer. Ledgerax is a B2B
finance web app for Dutch freelancers, BV holdings and their accountants
(invoices, VAT, ledger, bank reconciliation, payroll, compliance calendar).
Stack: server-rendered Django + HTMX + Tailwind CSS v4, self-hosted Inter
font, no third-party CDNs, WCAG 2.1 AA.

The owner says the first version looks old-fashioned: a dusty slate-blue
brand (#3a567a), flat white boxes with grey borders, a plain white sidebar,
stock Django admin styling and a centred box login. Redesign it so it is on
par with Linear, Stripe Dashboard, Mercury and Moneybird in 2026: crisp,
confident, calm, precise, not a generic template.

Deliver, in Markdown, concrete and implementable (hex values, px):
1. Visual direction in 5 bullets: what makes it feel modern and trustworthy.
2. A new brand colour (50-950 scale) and neutral scale. Explain the choice.
3. Surfaces, borders, shadows and radii (cards, inputs, buttons, menus).
4. App shell: sidebar (colour, workspace/company switcher placement, nav
   item states), top bar (breadcrumbs, search with keyboard hint).
5. Dashboard for an empty new company: greeting, KPI cards, a getting-started
   checklist, how to make empty states look intentional, no fake data.
6. Login: layout (split screen or not), what goes on the brand side.
7. Admin console (Django admin re-skin through CSS variables and overrides):
   header, modules, tables, buttons, forms; keep it consistent with the app.
8. Five specific details that separate a polished SaaS UI from a template.
Keep it tight; no prose padding.
"""


def main() -> int:
    """Call the Gemini API with the design prompt and write the brief to disk.

    Returns:
        Process exit code: 0 on success, 1 when the key is missing or the
        API returns no text.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gemini-3.1-pro-preview")
    parser.add_argument(
        "--brief",
        choices=["base", "refresh"],
        default="base",
        help="base: the original design system; refresh: the 2026 modernisation brief.",
    )
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    design_dir = pathlib.Path(__file__).resolve().parent.parent / "docs/design"
    prompt = REFRESH_PROMPT if args.brief == "refresh" else PROMPT
    out = args.out or str(
        design_dir
        / ("gemini-design-refresh.md" if args.brief == "refresh" else "gemini-design-brief.md")
    )
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("GEMINI_API_KEY is not set", file=sys.stderr)
        return 1
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{args.model}:generateContent"
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key}
    )
    with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310 - fixed https URL
        data = json.load(resp)
    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    text = "".join(p.get("text", "") for p in parts)
    if not text:
        print(json.dumps(data, indent=2), file=sys.stderr)
        return 1
    title = "Gemini design refresh (2026)" if args.brief == "refresh" else "Gemini design brief"
    header = (
        f"# {title}\n\n"
        f"Generated with `{args.model}` by `scripts/gemini_design.py`. "
        "This is the design direction; the implemented tokens live in "
        "`assets/app.css`.\n\n---\n\n"
    )
    pathlib.Path(out).write_text(header + text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
