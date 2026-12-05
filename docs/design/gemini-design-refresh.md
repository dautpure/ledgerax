# Gemini design refresh (2026)

Generated with `gemini-3.1-pro-preview` by `scripts/gemini_design.py`. This is the design direction; the implemented tokens live in `assets/app.css`.

---

### 1. Visual Direction
*   **High-contrast monochromes:** Replace mid-tone greys with stark black/white contrasts to frame data, reducing cognitive load.
*   **Tactile depth over flat fills:** Drop flat grey borders for subtle micro-shadows and layered z-indexes to establish spatial hierarchy (Linear-style).
*   **Typographic rigor:** Rely on `Inter` with strict tracking adjustments; use weight and color, rather than just size, to define hierarchy.
*   **Intentional density:** Compact, data-rich layouts (14px base text) that remain breathable through precise padding, eliminating scrolling for core tasks.
*   **Motionless by default:** No bouncy animations. State changes via HTMX are instant, supported only by snap-transitions (150ms) on hover/focus.

### 2. Brand & Neutral Scales
**Brand: "Electric Cobalt"**
Replaces the dusty slate. It is energetic but authoritative. 600 is the primary button/link color, ensuring WCAG 2.1 AA contrast (4.5:1+) on white.
*   `50`: `#EEF2FF`
*   `100`: `#E0E7FF`
*   `200`: `#C7D2FE`
*   `300`: `#A5B4FC`
*   `400`: `#818CF8`
*   `500`: `#5468FF`
*   `600`: `#3D4DF5` *(Primary action)*
*   `700`: `#313BD9` *(Hover state)*
*   `800`: `#2931B3`
*   `900`: `#24298F`
*   `950`: `#171A5C`

**Neutral: "Graphite"**
A cool, desaturated slate that avoids the muddy brown undertones of standard greys.
*   `50`: `#F9FAFB` *(App background)*
*   `100`: `#F3F4F6`
*   `200`: `#E5E7EB` *(Standard borders)*
*   `300`: `#D1D5DB` *(Input borders)*
*   `400`: `#9CA3AF` *(Icons, empty states)*
*   `500`: `#6B7280` *(Secondary text)*
*   `600`: `#4B5563`
*   `700`: `#374151`
*   `800`: `#1F2937`
*   `900`: `#111827` *(Primary text)*
*   `950`: `#0B0F19` *(Sidebar background)*

### 3. Surfaces, Borders, Shadows & Radii
*   **Radii:** Hyper-crisp. Inputs and buttons: `4px` (`rounded`). Cards, modules, and dropdowns: `8px` (`rounded-lg`). No pills or large bubbles.
*   **Surfaces:** Base canvas is Neutral 50. Content cards are `#FFFFFF`.
*   **Borders:** 
    *   Cards: `1px solid #E5E7EB` (Neutral 200).
    *   Inputs: `1px solid #D1D5DB` (Neutral 300), transitioning to `1px solid #3D4DF5` (Brand 600) on focus.
*   **Shadows:**
    *   **Cards:** `box-shadow: 0 1px 2px rgba(11, 15, 25, 0.04)`
    *   **Buttons (Primary):** `box-shadow: 0 1px 2px rgba(11, 15, 25, 0.1), inset 0 1px 0 rgba(255, 255, 255, 0.15)`
    *   **Dropdowns/Modals:** `box-shadow: 0 4px 6px -1px rgba(11, 15, 25, 0.05), 0 10px 15px -3px rgba(11, 15, 25, 0.1), 0 0 0 1px rgba(11, 15, 25, 0.05)` (Simulates a 1px border via shadow for perfect z-index rendering).

### 4. App Shell
*   **Sidebar:** Dark theme. Background `Neutral 950`, text `Neutral 400`. 
    *   *Workspace Switcher:* Top-left, full width of sidebar padding. White text, small KVK number in Neutral 500 below the BV name. A subtle `Neutral 800` chevron on the right.
    *   *Nav States:* Hover: Text `#FFF`, Background `Neutral 800`. Active: Text `#FFF`, Background `Neutral 800`, Left border `2px solid #3D4DF5`.
*   **Top Bar:** Background `#FFFFFF`, Height `56px`, Bottom border `1px solid #E5E7EB`.
    *   *Breadcrumbs:* 13px Inter. `Neutral 500` (e.g., "Ledger") > `/` > `Neutral 900` (e.g., "Q3 2026 BTW").
    *   *Search:* Right-aligned, width `240px`. Background `Neutral 50`, border `Neutral 200`. Placeholder: "Search..." Inside right edge: a `24px` tall `<kbd>` element with `#FFFFFF` background, `1px` border, containing `⌘K` in 11px `Neutral 500`.

### 5. Dashboard (Empty New Company)
*   **Greeting:** "Good morning, [Name]." (24px, Inter Medium, `Neutral 900`).
*   **KPI Cards (Top Row):** 3-up grid (Revenue, Outstanding, VAT Liability).
    *   *Empty State Execution:* Do not use fake charts. Display large numbers as `€0,00` in `Neutral 300` to visually communicate absence. 
*   **Getting Started Checklist:** Center-stage card. 
    *   Header: "Set up [BV Name]" with a subtle HTMX-powered progress bar (`4px` height, Brand 600) beneath the title.
    *   List: 4 actionable rows (1. Add KVK & VAT ID, 2. Connect Rabobank/ING, 3. Set fiscal year, 4. Create first invoice).
    *   Hovering a row reveals a Brand 600 "→" arrow.
*   **Empty Tables (e.g., Recent Transactions):** No generic illustrations. Use a `Neutral 50` box with a `1px dashed #D1D5DB` border, a single 24px crisp feather icon (`Neutral 400`), and a centered 14px "No transactions yet" message above a secondary button.

### 6. Login
*   **Layout:** 50/50 Split screen (widescreen), stacked on mobile.
*   **Left (Action):** Pure white background. A centered container (`max-w-[360px]`). Minimal Ledgerax wordmark in `Neutral 950` at the top. Stack: SSO (eHerkenning/Microsoft) via white buttons with 1px borders, an "or" divider (`Neutral 200` line with `Neutral 500` text), and razor-sharp email/password inputs. 
*   **Right (Brand):** Edge-to-edge `Brand 950` (`#171A5C`) background. In the center, a 70% opacity, softly blurred screenshot of a perfectly reconciled ledger table. It communicates calm, precision, and security without distracting from the login form.

### 7. Admin Console (Django Admin Overrides)
Inject a single CSS file to override CSS variables and target structural classes, matching the consumer app without touching templates:
*   `--primary: #3D4DF5;`, `--header-bg: #0B0F19;`, `--header-color: #FFFFFF;`, `--body-bg: #F9FAFB;`
*   **Header:** Adopts the `Neutral 950` of the app sidebar.
*   **Modules (`.module`):** 
    *   `background: #FFF; border-radius: 8px; border: 1px solid #E5E7EB; box-shadow: 0 1px 2px rgba(11,15,25,0.04);`
    *   Override module headers (`caption`, `h2`): Background `Neutral 50`, text `Neutral 900`, `font-weight: 500`, border-bottom `1px solid #E5E7EB`.
*   **Tables:** Remove default zebra striping (`tr.row1`, `tr.row2 { background: #FFF; }`). Add `border-bottom: 1px solid #F3F4F6;` to rows.
*   **Buttons (`.button.default`):** `background: #3D4DF5; border-radius: 4px; border: none; text-transform: none; font-weight: 500;`
*   **Forms:** Inputs target `input[type=text], select` with `border: 1px solid #D1D5DB; border-radius: 4px; padding: 6px 12px; font-family: Inter;`. Focus swaps to `outline: 2px solid #3D4DF5; outline-offset: 1px;`.

### 8. Five Defining Polish Details
1.  **Tabular Numerals:** Apply `font-variant-numeric: tabular-nums;` to all tables, invoices, and ledgers. Financial data must align vertically down to the cent without jittering.
2.  **Intentional Focus Rings:** Disable browser defaults (`outline: none`). Use Tailwind v4's `ring-2 ring-brand-600 ring-offset-1 ring-offset-white`. It looks engineered, not accidental.
3.  **Micro-Typography Hierarchy:** Use `text-[11px] uppercase tracking-wider font-semibold text-neutral-500` for table headers and form labels. It creates a crisp, technical framing for the 14px regular data below it.
4.  **HTMX State Indication:** Instead of inline spinners that shift layouts, bind HTMX requests to a top-edge, 2px high indeterminate loading bar (Brand 600) attached to the top of the specific card or main `#content` container.
5.  **Perfect Alignments:** Text inside buttons and inputs must sit on exactly the same baseline. Use `h-8` (32px) for secondary inputs/buttons and `h-10` (40px) for primary ones, with `flex items-center` to guarantee mathematical centering.
---

## How it was implemented

Claude implemented this brief in December 2026, with a few deliberate deviations:

* **Radii**: buttons and inputs use 6px and cards 12px instead of 4px/8px; 4px read as dated next to
  Linear and Stripe.
* **Login**: no SSO buttons yet (Cognito sign-in redirects before this page is shown). The brand panel
  shows an illustrative VAT-return card built in HTML rather than a blurred screenshot.
* **Admin console**: plain CSS in `static/css/admin-theme.css` (Tailwind's preflight would fight the
  admin stylesheet), a card-grid home page in `templates/admin/index.html`, and the admin's dark-mode
  toggle removed so it matches the light-only app.
* **Getting-started checklist**: only steps the database can verify are ticked; steps for future modules
  show their roadmap phase.

## Before and after

![Login](screenshots/login-before-after.png)
![Dashboard](screenshots/dashboard-before-after.png)
![Admin console](screenshots/admin-before-after.png)
![Admin list](screenshots/admin-list-before-after.png)
![Demo data tools](screenshots/demo-tools-before-after.png)
