# TOFOS Updater V1.24 — copy error

Base e7543ab532443ada08e90c76856a493d5bf701d0. UI only: no changes to installer, runtime verification, catalogue, approvals, transaction logic or HA actions.

* Explicit Copy error buttons near reviewed actionable V1.23 errors, duplicated status panel output and affected CC. Copy only the bounded sanitized review explanation with exact technical code already displayed, never raw exception/payload/headers, credentials, journal or entire log. Known fixed transaction failure summary can copy phase, validated UTC timestamp and exact reviewed fixed reason; unknown journal detail must not be copied.
* Clipboard API on explicit click; if unavailable/refused, select text in a visible readonly text area and tell user to use system Copy/long-press. No false copied claim; merely selecting text is not a successful clipboard write. Buttons type=button, mobile accessible target/feedback, no form submission, POST, reload or intentional scroll change. Repeated copy is idempotent.
* Escape the copied text as HTML, no innerHTML or eval. CSP hash for the fixed script; no new network permission.
* Tests: actual ingress rendered content/CSP, Node DOM fixture for success/failure/unavailable repeated copy, exact text, mobile fallback and no submit/scroll; XSS escaping and journal/exception secret exclusion; full prior regressions. Physical iOS device acceptance remains manual.
