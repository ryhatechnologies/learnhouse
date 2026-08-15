# Modification Notice

This software is a modified version of **LearnHouse**
(<https://github.com/learnhouse/learnhouse>), licensed under the
**GNU Affero General Public License, version 3 (AGPL-3.0)**.

The original copyright remains with the LearnHouse authors. The full licence
text is unchanged in [`LICENSE`](./LICENSE).

This file exists to satisfy AGPL-3.0 §5(b), which requires modified versions to
carry prominent notices stating that they were changed, and the date of each
change.

---

## Upstream baseline

| | |
|---|---|
| Upstream project | LearnHouse |
| Upstream commit | `c28889d` |
| Upstream web version | 1.3.4 |
| Licence | AGPL-3.0 |

---

## Changes

### 2026-08-14 — Rebranding of user-visible strings

Replaced the user-visible product name `LearnHouse` with the placeholder
`[Brand Name]` across 189 files (841 occurrences), covering application UI
strings, all 22 locale bundles, transactional email templates, nudge email
templates, and CLI output.

Deliberately **not** renamed, because they are functional identifiers rather
than branding, and changing them would break configuration and imports:

- `LEARNHOUSE_*` environment variables (109 distinct names)
- `@learnhouse/*` workspace package names
- `learnhouse` npm package names
- Upstream URLs and Docker image references

Rebranding a fork is expressly permitted by AGPL-3.0. This notice, the original
copyright headers, and `LICENSE` are retained precisely because concealing the
software's origin is **not** permitted.

### 2026-08-14 — Default-enabled features for this self-hosted deployment

In `apps/api/src/db/organization_config.py`, the default value of `enabled` was
changed from `False` to `True` for four feature groups:

| Feature | Upstream default | This deployment |
|---|---|---|
| `AssignmentOrgConfig` | `False` | `True` |
| `PodcastsOrgConfig` | `False` | `True` |
| `BoardsOrgConfig` | `False` | `True` |
| `PlaygroundsOrgConfig` | `False` | `True` |

These are shipped-but-opt-in features with complete implementations upstream.
This change only affects the default for newly created organisations; existing
rows in `organization_config` are unaffected and must be updated directly if
required.

`PaymentOrgConfig.enabled` was left at `False` — see below.

### 2026-08-15 — Replacement of upstream brand imagery

The brand imagery itself was still upstream's. This is a trademark matter,
distinct from the AGPL copyright licence: attribution in this file permits reuse
of the *code*, but it does not license another party's marks to identify this
platform. Replaced with original artwork:

| Asset | Was | Now |
|---|---|---|
| `lrn.svg`, `lrn-dash.svg` | upstream logo mark (opposed quarter-circle arcs) | original geometry: three ascending bars in a rounded square |
| `lrn-text.svg` | upstream wordmark | deleted (no remaining references) |
| `black_logo.png` | upstream wordmark, raster | mark-only lockup at the same dimensions |
| `learnhouse_ai_black_logo.png` | upstream AI wordmark | mark-only lockup with an amber spark |
| `learnhouse_bigicon.png`, `learnhouse_bigicon_1.png` | upstream app icon | original mark |
| `learnhouse_ai_simple.png`, `..._simple_colored.png`, `lrnai_icon.png` | upstream AI icons | original mark with an amber spark |
| `UNI_LOGO.png`, `theclassroom.png` | logos of upstream's own demo deployments | deleted (0 references) |

Two notes on method:

- Assets were replaced **in place**, preserving each original's exact pixel and
  viewBox dimensions, so all 40+ referencing components lay out unchanged. This
  was chosen over editing every import: fewer edits, and no risk of a missed call
  site continuing to render the old mark.
- The vector wordmarks stored the product name as **paths, not text**, so no
  string search for the brand name located them. They were found only by opening
  each asset. Anyone repeating this exercise on another fork should inspect image
  assets visually rather than trusting a text grep.

No product name is drawn into the new artwork. The consumer brand name is not yet
legally cleared, so a placeholder baked into a raster would have to be redone;
the mark alone is correct today and stays correct after clearance.

### 2026-08-15 — Removal of upstream-pointing links, assets and contact details

The earlier rebrand replaced visible product-name *strings*, but a number of
links, assets and contact addresses still pointed at the upstream project's own
infrastructure. Those were not cosmetic leftovers — each one sent this
deployment's users, email, or sales enquiries to a different organisation.
Corrected:

| Location | Was | Now |
|---|---|---|
| `apps/api/config/config.yaml` | `contact_email: hello@learnhouse.app` | configured address |
| `apps/api/src/routers/admin.py` | hardcoded upstream `mailto:` on the magic-link error page | reads `contact_email` from config |
| `components/Footers/LegalFooters.tsx` | terms/privacy fell back to upstream's legal pages | local `/legal/*` routes |
| `components/Emails/LearnHouseEmail.tsx` | hotlinked upstream's logo from their server | configurable URL, brand-name text fallback |
| `components/Objects/Watermark.tsx` | "made with" badge linking to upstream, drawing their wordmark | brand name text, links to our own home |
| `Dashboard/Menus/*`, `Objects/Menus/OrgMenu.tsx` | docs / website / Discord links to upstream | `lib/brand.ts` helpers |
| `Dashboard/Onboarding/OnboardingBar.tsx` | showcased upstream's own demo instances | removed |
| `(hub)/**/Pricing*.tsx` | "contact sales" → upstream's sales page | configured contact URL |
| `app/orgs/**/layout.tsx`, `Auth/AuthBrandingPanel.tsx` | logo linked off-site to upstream | links to our own home |

Two of these were more than branding:

- The **legal footer** asserted "you agree to [Brand Name]'s Terms of Service"
  while linking to the upstream project's terms — a contract this operator is not
  party to. New placeholder `/legal/terms` and `/legal/privacy` routes now back
  that claim. They are explicitly marked non-final and `noindex`, and state that
  paid enrolment is closed; binding terms and a DPDP-compliant privacy policy
  require legal counsel, so drafting them here would have been worse than an
  honest placeholder.
- The **email wordmark** was hotlinked from the upstream server, so their logo
  appeared in mail sent under this deployment's name, every open reported this
  deployment's send volume to their infrastructure, and any change on their side
  would retroactively break already-delivered mail.

Note on `lrn-text.svg`: the wordmark it renders is vector paths, not text, so no
string search for the product name finds it. Continuing to display another
party's wordmark to represent this platform would be trademark infringement,
which is a separate issue from the copyright licence — hence the replacement.

New `apps/web/lib/brand.ts` centralises outbound brand links. Every value falls
back to a **local** route rather than an external site, so an unconfigured
deployment keeps users on-platform instead of promoting an unrelated product.

Attribution for the underlying code is unchanged and remains where the licence
requires it: `LICENSE` and this file. A promotional in-app badge is not a
copyright notice.

### 2026-08-14 — Brand design tokens

In `apps/web/styles/globals.css`, the `:root` and `.dark` HSL token blocks were
rebased from the upstream neutral greyscale onto a deep-teal brand palette
(`#0F5A55` / `#0B3B3C`) with an amber accent (`#F4B942`). Dark mode uses a mint
primary on near-black teal. Chart colours were moved onto the brand ramp.

Tailwind 4 resolves every colour utility through these tokens, so this single
change restyles the whole application rather than individual screens. No
per-screen styling was modified.

Contrast was verified across all 14 foreground/background token pairs in both
themes: all meet WCAG 2.2 AA, 9 of 14 reach AAA.

---

## Features that could not be enabled

The following are gated by `EE_ONLY_FEATURES` in
`apps/api/src/core/deployment_mode.py` and are **not** unlockable by
configuration, because the implementing code is a separate proprietary
Enterprise Edition module that is absent from this repository
(`apps/api/ee/hooks.py` does not exist; `apps/api/src/core/ee_hooks.py` loads it
dynamically and returns `None` when missing):

- `payments` — no checkout, subscription, or enrolment-purchase router exists in
  this codebase. The Stripe routes under `apps/web/app/api/` call API endpoints
  that ship only with the Enterprise Edition.
- `sso` — frontend client only (`apps/web/services/auth/sso.ts`); no
  corresponding backend routes.
- `audit_logs`
- `analytics_advanced`
- `scorm` — partial frontend present under `apps/web/ee/`.

Removing the `EE_ONLY_FEATURES` gate would replace HTTP 403 responses with
routing errors, not working functionality. Enabling these requires either the
Enterprise Edition licence from the upstream authors or an independent
implementation.

Note also that multi-organisation support is gated behind
`ee_hooks.is_multi_org_allowed()`, so this deployment is effectively
single-organisation.

---

## Network use and source availability

AGPL-3.0 §13 requires that users who interact with a modified version **over a
network** be offered access to its complete corresponding source code.

This modified version is currently run **locally, for private use**, which does
not trigger that obligation. If it is later deployed so that other users reach
it over a network, the complete corresponding source — including the
modifications recorded above — must be made available to those users under
AGPL-3.0.
