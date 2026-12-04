"""Ask Google Gemini for a UI design brief and save it under docs/design/.

The Ledgerax UI direction is produced with Gemini (the product owner's choice)
and then implemented by hand in Tailwind. Re-run this script when the design
direction needs revisiting; the prompt lives in this file so the brief is
reproducible.

Usage:
    GEMINI_API_KEY=... python scripts/gemini_design.py [--model MODEL]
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


def main() -> int:
    """Call the Gemini API with the design prompt and write the brief to disk.

    Returns:
        Process exit code: 0 on success, 1 when the key is missing or the
        API returns no text.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gemini-3.1-pro-preview")
    parser.add_argument(
        "--out",
        default=str(
            pathlib.Path(__file__).resolve().parent.parent / "docs/design/gemini-design-brief.md"
        ),
    )
    args = parser.parse_args()
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("GEMINI_API_KEY is not set", file=sys.stderr)
        return 1
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{args.model}:generateContent"
    body = json.dumps({"contents": [{"parts": [{"text": PROMPT}]}]}).encode()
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
    header = (
        "# Gemini design brief\n\n"
        f"Generated with `{args.model}` by `scripts/gemini_design.py`. "
        "This is the design direction; the implemented tokens live in "
        "`assets/app.css`.\n\n---\n\n"
    )
    pathlib.Path(args.out).write_text(header + text, encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
