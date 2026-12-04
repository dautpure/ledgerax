# Gemini design brief

Generated with `gemini-3.1-pro-preview` by `scripts/gemini_design.py`. This is the design direction; the implemented tokens live in `assets/app.css`.

---

### 1. Design Principles
*   **High Density, Low Noise:** Maximize data visibility on desktop screens. Favor tight padding, subtle borders, and a 14px base font size to minimize scrolling in heavy ledgers.
*   **Unambiguous Precision:** Financial data must be scannable and perfectly aligned. Enforce right-alignment and tabular numerals for all monetary values. 
*   **Trust Through Restraint:** Use a muted, monochromatic-leaning UI with deliberate pops of semantic color only for status (paid, overdue, error) and primary actions.
*   **Keyboard & Native First:** Design for speed. Standard HTML form structures (ideal for Django + HTMX) with predictable tab orders and visible focus states. 
*   **Contextual Hierarchy:** Clear separation between the BV/Holding layer (top bar switcher) and the operational ledger layer (sidebar).

### 2. Colour Tokens (CSS Custom Properties)
*Designed for Tailwind v4 integration and WCAG 2.1 AA compliance (text/bg contrast > 4.5:1).*

```css
@theme {
  /* Brand: Trustworthy Slate Blue */
  --color-brand-50:  #f0f4f8;
  --color-brand-100: #dce4ef;
  --color-brand-200: #bcccde;
  --color-brand-300: #93adcb;
  --color-brand-400: #688ab4;
  --color-brand-500: #4a6c96;
  --color-brand-600: #3a567a; /* Accessible on white */
  --color-brand-700: #2f4562;
  --color-brand-800: #273a52;
  --color-brand-900: #233145;

  /* Neutrals: Cool Grey */
  --color-neutral-50:  #f8fafc;
  --color-neutral-100: #f1f5f9;
  --color-neutral-200: #e2e8f0;
  --color-neutral-300: #cbd5e1;
  --color-neutral-400: #94a3b8;
  --color-neutral-500: #64748b;
  --color-neutral-600: #475569; /* Accessible on white */
  --color-neutral-700: #334155;
  --color-neutral-800: #1e293b;
  --color-neutral-900: #0f172a;

  /* Semantic */
  --color-success-bg:   #ecfdf5;
  --color-success-text: #047857;
  --color-warning-bg:   #fffbeb;
  --color-warning-text: #b45309;
  --color-danger-bg:    #fef2f2;
  --color-danger-text:  #b91c1c;
  --color-info-bg:      #eff6ff;
  --color-info-text:    #1d4ed8;

  /* Structural mappings */
  --color-bg-app:     var(--color-neutral-50);
  --color-bg-surface: #ffffff;
  --color-border-subtle: var(--color-neutral-200);
  --color-border-strong: var(--color-neutral-300);
  
  /* Text Levels */
  --color-text-primary:   var(--color-neutral-900);
  --color-text-secondary: var(--color-neutral-600);
  --color-text-tertiary:  var(--color-neutral-400);
  --color-text-inverse:   #ffffff;
}
```

### 3. Typography
*   **Primary Font:** `Inter`, sans-serif.
*   **Monospace/Data Font:** `JetBrains Mono`, monospace (used only for IBANs and ledger account codes).
*   **Scale:** Base 14px (0.875rem) for high-density B2B.
    *   `text-xs`: 12px / 16px line-height (Badges, metadata)
    *   `text-sm`: 14px / 20px line-height (Body text, tables, inputs - *Base*)
    *   `text-base`: 16px / 24px line-height (Form labels, card titles)
    *   `text-lg`: 18px / 28px line-height (Sub-headers)
    *   `text-xl`: 20px / 28px line-height (Page headers)
    *   `text-2xl`: 24px / 32px line-height (Dashboard KPIs)
*   **Weights:** Regular (400), Medium (500), Semibold (600).
*   **Tabular Numerals:** Apply `font-variant-numeric: tabular-nums` utility class (`tabular-nums` in Tailwind) globally to all tables and KPI cards to prevent jumping digits during HTMX polling/updates.

### 4. Spacing, Radius, Shadow Tokens
*   **Spacing System (4px base):** 
    *   `0.5` (2px), `1` (4px), `2` (8px), `3` (12px), `4` (16px), `6` (24px), `8` (32px), `12` (48px).
    *   *Applies to:* Standard padding for table cells is `px-3 py-2` (dense).
*   **Radius:** Sharp, professional corners. 
    *   Inputs/Buttons: `rounded-md` (6px).
    *   Cards/Modals: `rounded-lg` (8px).
    *   Badges: `rounded-full` (9999px).
*   **Shadows:** Flat UI with subtle elevation for floating elements.
    *   Cards: `shadow-sm` (0 1px 2px 0 rgb(0 0 0 / 0.05)) + `border border-neutral-200`.
    *   Dropdowns/Menus: `shadow-md` (0 4px 6px -1px rgb(0 0 0 / 0.1)).
    *   Focus Ring: `ring-2 ring-brand-500 ring-offset-1`.

### 5. App Shell Layout
*   **Container Width:** Fluid width for the main content area with a minimum width of `1024px` to prevent table collapse. Background is `bg-app`.
*   **Left Sidebar (Navigation):**
    *   **Width:** Fixed 240px. Sticky height `h-screen`. `bg-surface` with right border `border-subtle`.
    *   **Sections & Items:**
        *   *Overview:* Dashboard, Compliance Calendar
        *   *Sales:* CRM (Clients), Quotes, Invoices, Credit Notes
        *   *Purchases:* Expenses, Supplier Bills
        *   *Accounting:* Bank & Cash (Reconciliation), VAT (BTW) Returns, General Ledger, Journal Entries
        *   *Team:* Timesheets, Payroll
        *   *Settings:* Account, Users, Integrations
*   **Top Bar (Context & Global):**
    *   **Height:** Fixed 56px. `bg-surface` with bottom border `border-subtle`.
    *   **Left:** Company Switcher (Dropdown showing current operating BV or Holding).
    *   **Center:** Global Search input (`Cmd + K`), 320px wide, searches ledgers, invoice numbers, and CRM.
    *   **Right:** HTMX loading indicator, Notification bell, User profile menu.

### 6. Component Specs
*   **Buttons (Height 32px / `h-8` for forms/tables; 36px / `h-9` for page actions):**
    *   *Primary:* `bg-brand-600 text-white hover:bg-brand-700`.
    *   *Secondary:* `bg-white text-neutral-700 border border-neutral-300 hover:bg-neutral-50`.
    *   *Ghost:* `bg-transparent text-neutral-600 hover:bg-neutral-100`.
    *   *Danger:* `bg-danger-bg text-danger-text hover:bg-red-100`.
*   **Inputs:** `h-9 px-3 py-1.5 bg-white border border-neutral-300 rounded-md text-sm`. Focus state requires `outline-none ring-2 ring-brand-500 border-brand-500`.
*   **Tables (Data Grids):**
    *   Header: `bg-neutral-50 text-neutral-500 text-xs font-medium uppercase tracking-wider sticky top-0`.
    *   Rows: `border-b border-neutral-100 hover:bg-neutral-50`. Height: 40px minimum.
    *   Money formatting: Right-aligned (`text-right`), `tabular-nums`. E.g., `€ 1.250,00` (Dutch formatting).
*   **Status Badges (`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium`):**
    *   *Draft:* `bg-neutral-100 text-neutral-600`
    *   *Sent:* `bg-info-bg text-info-text`
    *   *Paid:* `bg-success-bg text-success-text`
    *   *Overdue:* `bg-danger-bg text-danger-text`
    *   *Filed (BTW):* `bg-purple-100 text-purple-700`
    *   *Locked (Closed Period):* `bg-neutral-800 text-white`
*   **KPI Cards:** `bg-white border border-neutral-200 rounded-lg p-4 shadow-sm`.
    *   Label: `text-xs text-neutral-500 font-medium`.
    *   Value: `text-2xl text-neutral-900 font-semibold tabular-nums mt-1`.
    *   Trend: `text-sm mt-2` (Green `+5.4%` or Red `-1.2%`).
*   **Empty States:** Center-aligned inside a dashed border or plain card. 24px Neutral-400 Lucide icon, 14px Medium Neutral-900 title, 14px Regular Neutral-500 description. Primary button below.
*   **Flash Messages:** Absolute positioned top-center of the screen. `rounded-md p-4 shadow-md flex items-start w-96`. Map Django `messages.SUCCESS` to `bg-success-bg text-success-text border border-green-200`.
*   **Page Header:** `flex justify-between items-center py-4 px-6`.
    *   Left: `h1` `text-xl font-semibold text-neutral-900`.
    *   Right: `flex gap-2` (Primary/Secondary buttons).

### 7. Dashboard Layout (First screen after login)
**Header:** "Overview: [Company Name BV]" + Date range picker.
**Row 1: KPI Cards (Grid, 4 columns)**
1.  Bank Balance (Sum of all connected accounts)
2.  Accounts Receivable (Total + Subtext: €X overdue)
3.  Accounts Payable (Total + Subtext: €X awaiting payment)
4.  Estimated BTW (VAT) liability for current quarter.
**Row 2: 60/40 Split Layout**
*   **Left Column (60%) - Action Required:**
    *   *Card 1: Compliance Calendar.* List of upcoming deadlines (e.g., "Q2 BTW Return due in 12 days", "Payroll run due tomorrow").
    *   *Card 2: To-Do / Drafts.* Tabs for "Unsent Invoices (3)" and "Draft Expenses (5)".
*   **Right Column (40%) - Bank Reconciliation:**
    *   *Card: Unreconciled Transactions.* Dense list showing Date, Payee, Amount. Button linking to the full Bank Reconciliation matrix.

### 8. Login Screen Layout
*   **Background:** `bg-neutral-50`.
*   **Container:** Centered vertically and horizontally. `w-full max-w-sm`.
*   **Header:** "Ledgerax" logo (centered, 32px height). Subtitle: "Sign in to your account" (`text-sm text-neutral-500 text-center mt-2`).
*   **Card:** `bg-white p-6 rounded-lg shadow-sm border border-neutral-200 mt-6`.
*   **Form Structure (Django Standard):**
    *   Email Input (Label, Input, standard spacing `mb-4`).
    *   Password Input (Label, Input).
    *   Row: Checkbox "Remember me" (Left) & "Forgot password?" link (Right, `text-brand-600`).
    *   Submit Button: `w-full bg-brand-600` (Text: "Sign In").
*   **Footer:** Centered padlock icon + "Secure TLS connection". Single link to Exact/SBR compliance certification if applicable.