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
