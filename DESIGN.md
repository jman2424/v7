# Design system

The visual rules for Vertex Seven's own surfaces. Product facts are in `PRODUCT.md`.
Values live in `dashboard/static/css/tokens.css`; this file explains how to use them.

## Status

| Surface | State |
|---|---|
| Public site (`dashboard/templates`, `site.css`, `home.css`) | On the tokens (November 2026). |
| Owner console (`frontend/`) | On the tokens (November 2026): `frontend/src/app.css` imports `tokens.css`, and component styles use token names for colour, type size and radius. Layout and component structure are unchanged. |
| Chat widget (`widget.css`) | Shared structure rebuilt (November 2026). Colours stay per business: the ten presets and their palettes are unchanged and are mirrored by the console previews in `frontend/src/lib/widgetAppearance.ts`. |

## Identity

- The approved Vertex Seven logo is used unchanged, always on a light surface.
- Dark green is the brand. It is used as a **field** that owns a whole region (hero,
  featured plan, closing panel), not as small accents on white.
- Amber (`--v7-signal`) appears only on a green field and only for the one thing to
  act on: the primary button.
- Pool mint (`--v7-mint`) is the highlight: links, markers and rules on green, tags and text selection. In the console it marks "you are here"
  and "this has focus": the current sidebar item is solid mint, the current tab and
  status notices use `--v7-mint-soft`, and field focus rings are mint. It is never a
  large field and never a button colour.
- Light surfaces use `--v7-accent` green for links and actions.

## Colour roles

| Token | Use |
|---|---|
| `--v7-brand`, `--v7-brand-deep`, `--v7-brand-line` | Green fields, their inset panels and their rules. |
| `--v7-on-brand`, `--v7-on-brand-muted` | Text on green. Never grey. |
| `--v7-signal`, `--v7-on-signal` | Primary action on green. |
| `--v7-mint`, `--v7-mint-soft`, `--v7-mint-line`, `--v7-on-mint` | Highlights, tag and quiet-panel backgrounds, text on mint. |
| `--v7-danger`, `--v7-danger-soft`, `--v7-danger-line` | Errors and destructive actions. |
| `--v7-accent`, `--v7-accent-hover` | Links and actions on light surfaces. |
| `--v7-ink`, `--v7-ink-soft`, `--v7-muted` | Headings, body, secondary text. |
| `--v7-surface`, `--v7-canvas`, `--v7-soft`, `--v7-tint` | White, band background, quiet panel, green tint. |
| `--v7-line`, `--v7-control-line` | Rules, and borders of controls. |
| `--v7-focus` | Keyboard focus ring on light; `--v7-signal` on green. |

## Type

- Headings: Bricolage Grotesque, weight 600, tight tracking, balanced wrapping.
- Text and controls: Hanken Grotesk.
- Both are self-hosted in `dashboard/static/fonts/` (SIL Open Font Licence). The
  Content-Security-Policy does not allow third-party font hosts.
- Use the scale tokens (`--v7-text-xs` to `--v7-text-display`). Do not add sizes.
- No uppercase tracked labels above headings.

## Layout

- Page width is `--v7-page`; spacing uses `--v7-space-1` to `--v7-space-9`.
- Sections are separated by a rule or a band of `--v7-canvas`, not by boxing content.
- Lists of related items are ruled rows. Cards are reserved for things that are
  genuinely separate objects (plans, the three customer questions).
- Numerals mark real sequences only (setup steps).
- Radii: `--v7-radius-control` for controls, `--v7-radius-panel` for panels,
  `--v7-radius-field` for green fields and plan cards.

## Components

- **Buttons:** `.button-dark` (primary), `.button-secondary`, `.text-link`. On a green
  field the primary becomes amber and the secondary becomes an outline.
- **Header:** logo, section links, sign-in. The public site is English only; there is
  no language menu. Below 1050px links move into the
  menu; below 720px sign-in is in the menu only.
- **Plans:** three cards; the recommended plan is a green field.
- **FAQ:** native `details`, ruled, with a plus that rotates to a cross.
- **Policy pages:** a single 46rem reading column, no card.
- **Sign-in and create account:** the form sits unboxed on white at the start edge;
  one inset green field (`--v7-radius-field`) at the end edge carries the statement,
  its second line in mint. The field is hidden below 900px. Providers that are not
  configured are not shown.
- **Console shell:** green sidebar with drawn icons only (no text glyphs); underline
  tabs under the page title; flat ruled panels without card shadows.
- **Public assistant:** the real floating customer widget (`/widget.js`) on every
  public page. The homepage question box opens it and asks the typed question there.
- **Homepage:** short on purpose. One device carries it, the shop price list: item and
  answer joined by a dotted leader (`.price-list`), for both customer questions and plans.
  No cards, tags, numbered badges or arrows. Detail belongs on `/pricing`, `/faqs` and the
  guides; a test caps the word count.

## Chat widget

The widget is not a Vertex Seven surface. It runs on each business's website in that
business's colours, so it does not load `tokens.css` or the brand fonts.

- Colour comes only from the `--w*` variables: a preset sets them, and `widget.js`
  overrides them from saved branding while enforcing readable contrast.
- Shape and rhythm are shared by every preset: `--wgap-*` spacing, 44px controls
  (`--wcontrol`), and `--wcontrol-radius` derived from the preset's `--wradius`.
- Below the composer, secondary controls are quiet text, not boxed buttons.
- A preset may change header layout, bubble shape and shadows.
- The console's Appearance tab previews the real widget page (`/chat_ui` with
  `embed=panel&preview=1`) and sends unsaved settings to it, so the preview cannot
  drift from what customers see. In preview mode the widget sends and stores nothing.
  Only the small preset tiles are drawn by the console.

## Motion

One authored moment: the homepage question box opens out on load. Other
motion is limited to short hover and press feedback on transform and colour. All of
it is disabled under `prefers-reduced-motion`.

## Rules for changes

1. Change a value in `tokens.css`, never in a page stylesheet.
2. Use logical properties (`inline`, `block`) so right-to-left layouts keep working.
3. Keep copy that carries a `data-i18n` attribute unchanged, or update the matching
   key in `dashboard/static/i18n/`.
4. No claims, customers or numbers that `PRODUCT.md` does not record.
