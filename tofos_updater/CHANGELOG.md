## V1.42
- Keep catalogue sync valid when an approved release has no attested HA versions. On manual selection show the existing orange compatibility warning; automatic eligibility still requires an attested version. Malformed metadata and exact-file safeguards are unchanged.

## V1.41
- Distinguish a provider's own dependency and runtime checks from compatibility impact on installed consumers. A healthy Core can show green even when older consumers declare its previous version.
- Review lists affected consumers separately and orange, clearing that warning when exact compatible consumer updates are selected. No installation behavior changes.

## V1.40
- Green, orange and red update and plan backgrounds; missing requirements and explicit runtime failures are major advisory issues.
- Review computes the proposed environment from fresh inventory and runtime observations, retains exact selections, and puts a single affected-CC warning and copy button next to confirm. No transaction policy changes.

## V1.39
- Restore prominent Update available indicators and current per-release compatibility/health prechecks even before selection. Green ready, orange advisory issue, red genuine technical failure. No dependency veto.
- Exact selected compatible versions can cover an identified version requirement and turn the planned update green. Keep original requirement text, separate covered status, and any unrelated runtime or integrity warning. Deselecting or selecting an incompatible version restores orange. Optional explicit named group preview; no unsolicited additions.
- Avoid repeated local inventory scans at sync completion. Reuse a read-only service-registration snapshot for the card health checks. Installation and post-install decisions remain V1.38 behavior.

## V1.38
- Operator selects exact releases. Nothing selected means no dependency or runtime warnings. No automatically added, dropped or substituted components; Select all latest updates only checks the displayed latest selectable updates.
- Preview warns about current installed dependency versions and health, missing dependencies, mismatched selected versions, and current subscribers that expect another version. Keep warnings even when a selected update covers them. Only the operator confirms or cancels. Green ready, orange reviewable issues, red actual failures, neutral unselected rows.
- The restart checkbox remains the operator's choice. Healthy Core and exact installed files/backups after the restart request allow completion with explicit runtime/restart warnings rather than a lock. Technical source/file/backup integrity, an actual failed configuration check, and unavailable Core remain real failure conditions.

## V1.37
- Select latest eligible ordinary releases together; automatically include compatible installed consumers as well as required providers. A single selected component can resolve to the entire reviewed batch. Older releases remain available for deliberate review.
- Unresolved declared dependency conflicts are amber warnings on an explicitly selected plan, not a refusal. Configuration check, pinned file/backup verification, source approval and explicit confirmation remain mandatory. Automatic bulk selection uses compatible plans only.
- Accepted restart plus healthy Core and exact verified files completes with runtime warnings if a CC does not verify. For an interrupted/ambiguous restart, Review & unlock offers an exact-file/configuration-verified warning acceptance without another restart; it does not claim the target ran.

## V1.36
- Distinguish exact running version/registration from functional health. Known NOT_READY versions can be updated with amber review warnings; current tests may be interrupted by restart. No operational function is declared healthy.
- When Core returns and exact fresh target versions are verified, functional warnings do not lock future selection. If a restart acknowledgement is lost, distinct fresh target versions can independently establish activation. Keep file hashes, rollback backups, configuration checks and real dependency constraints mandatory.

## V1.35
- Show exact reviewed component names and version changes immediately before confirmation. Checks mean preview only; warnings remain prominent. Retain the pinned bottom progress dock.

## V1.34
- All routine job/status output now in one persistent bottom dock with consistent running, waiting, complete and error colours. Expand details/copy errors without scrolling. No installer behavior change.

## V1.33
- Evidence-bound recovery for exact first-time Daikin .02 files-only transaction after disconnected setup and uncertain restart; no restart or config-entry removal.
- Shed upgrade refusal identifies active isolated Canary TEST rather than reporting misleading production OFF.

## V1.32
- Longer Core startup grace and bounded automatic, journal-only verification after a delayed or uncertain restart. Exact ready runtime, files, backup, current dependency graph and configuration proof are mandatory; no repeated restart.
- Show the reason and retry progress rather than asking the operator to dismiss a generic warning.

# V1.31 — staged

Quarantine well-formed future runtime probe releases instead of blocking Sync. Review and unlock evidence-backed target or already restored originals, with no blind reset or extra Core restart.

# V1.30 — staged

Exact Shed beta 4.0.5 read-only proof, retaining earlier versions and all recovery safeguards.

# V1.29 — staged

Explicit evidence-based recovery of ambiguous restart acknowledgement; no repeat restart and no safety bypass.

# V1.28 — staged

Admit only exact Shed beta 4.0.4 to the existing strict read-only runtime probe. Do not broaden service access or permit active updates.

# V1.27 — staged

Strict fixed read-only Shed beta .02/.03 probe checks fresh versioned diagnostics and isolated TEST OFF. Never qualifies active operation or arbitrary service calls.

# V1.26 — staged

Copy each complete validated local file comparison including domain, installed version, pinned source and exact filenames, sizes and hashes. Existing reviewed error copy, selection, scroll and restart behavior unchanged.

# V1.25 — staged

Preserve safe checkbox selection and originating viewport after refusal or cancel; inline refusal near Review selected. Changed source, local files, management, Sync or unselectable controls invalidate the saved selection. No automatic preview or apply. Exact compatible catalogued-group preview offers the full named eligible group without requiring individual checkbox navigation.

# V1.24 — staged

Copy reviewed error summaries on desktop/mobile. Clipboard failure provides an honest selectable-text fallback; no logs, tokens or arbitrary exception strings are copied. Blocked/manual-review cards show informational requirement states with exact blocker codes; no bypass. A top-level transaction lock notice explains DEGRADED/pending/recovery and provides existing review actions. Cancel restores the pre-preview card or batch viewport.

# V1.23 — staged

Explain actual observed readiness/version and specific dependency and drift review requirements. No new runtime endpoints or changes to restart rules.

# V1.22 — staged

- Accessible eligible/review/blocked/up-to-date cards, compatible updates first; explicit reasons and earlier compatible releases remain visible.
- Select all eligible selects only the explicit, jointly compatible ordinary review group. Preview Update All uses the same safe group; no automatic apply or restart.

# V1.21 — staged

- Freeze reviewed dependency graphs and exact external dependency/known reverse consumer identities; revalidate before restart and external activation completion. Unproven legacy pending dependency graphs require cancellation/review; no extra restart.
- Reconcile external target activation after final dependency sync and before automatic restart; unknown/failed review holds manual recovery instead of blind restore.

# V1.20 — staged

- Verify exact prefixed TOFOS runtime sensor IDs and narrowly typed Solar/Settled legacy baseline readiness with strict fail-closed checks.
- Preserve probe kind in journal for exact rollback; no arbitrary service execution.

# V1.19 — 29 December 2026

- Restart choice appears only on the final reviewed plan. First/files-only and local drift plans clearly require manual restart; no qualification changes.
- Restart pending has a prominent top-of-page Restart HA button using the existing confirmation and transaction.
- Function-specific TOFOS farmhouse App icon and logo.

# V1.18 — 29 December 2026

- Select multiple eligible CCs directly on their cards, then review selected at the top. One reviewed transaction and restart.
- Automatic restart checkbox is submitted on final confirmation; unchanged exact plan and rollback safeguards.

# V1.17 — 28 December 2026

- Review a degraded transaction after an accepted restart: verify exact installed files, backups, fresh runtime versions, configuration and service registration. Keep installed files explicitly without restarting; functional status remains distinct and visible.
- No change to rollback or release authorization gates.

# V1.16 — 28 December 2026

- Standalone Home Assistant App Store distribution. Private catalogue source remains configured at runtime. No house-specific repository default, token or catalogue is bundled. Existing transaction and file verification features unchanged. One-time local App migration is documented.

# V1.15 — 28 December 2026

- Explicit selected batches of first-time, local-baseline and unconfigured releases; exact dependency version alternatives; one restart and whole batch rollback. Update All excludes unqualified releases.

# V1.14 — 28 December 2026

- Individual file-only install of absent/unconfigured CCs; exact original absence or local backup rollback. Status restart shortcut, pending cards near top, second explicit HA restart dialog.

# V1.13 — 28 December 2026

- Report actual/expected local hashes and sizes for the same registered installed version in App logs, per-component details and Live output. Read-only Sync; unchanged update/rollback gates.

# V1.12 — 28 December 2026

- Permit individual updates from uniquely identified manually installed versions, with visible file differences, fresh runtime verification, and exact actual local folder backup/rollback. Unverified drift never enters Update All.

# V1.11 — 28 December 2026

- Explicitly authorized individual first installations through ordinary update controls; no batch selection, exact Core and rollback-safe no-config-entry check.

# V1.10 — 28 December 2026

- Responsive width-based layout: full-width CC cards, version info before actions, touch-friendly controls, compact collapsible status and output on mobile, existing sticky right column on desktop.

# V1.09 — 28 December 2026

- Allow deselection after completed, aborted or rolled-back transactions; retain journal and backups. Reselect affected components before any rollback. Active recovery remains locked. Friendly stale selection and transaction status messages.

# V1.08 — 28 December 2026

- Contextual plan review and one exact confirmation under affected CC; restart replaces update after files installed.
- Shared multi-component review/actions at batch level, no duplicate restart. Sticky side panel remains read-only status and output.
- Human-readable update eligibility blockers; stable component scroll anchors and expanded details across refresh.
- Same transaction engine, catalogue and release approvals.

# V1.07 — 28 December 2026

- Remove dedicated canary UI and configuration option; ordinary eligibility for all components, including Canary.
- Individual Preview update per eligible managed CC; shared exact confirmation and unchanged optional restart.
- One separately prepared approved inert Canary 1.0.2 release; all others remain staging. Legacy unresolved trial requires previous App recovery.

# V1.06 — 28 December 2026

- Four mutually exclusive inventory sections, sticky HA-style transaction/output panel and affected-component details.
- Clear Verify release files action; scroll preservation on action and refresh.
- Opt-in automatic restart; durable pending state, exact restart confirmation, safe cancellation and external activation reconciliation.
- Production approval rules unchanged; dedicated safe canary remains exact-pinned.

# V1.05 — 28 December 2026
- Green update arrow and newer releases first; show uncatalogued TOFOS CCs in main list.
- Managed component checkboxes below release list.
- Friendly setup descriptions, token links in Documentation, configurable private release sources.
- Preserve separate source trust, approval and exact canary gates.

# V1.04 — 28 December 2026
- Dedicated explicit canary-only update/rollback mode, hard-pinned inert source pair.
- Production Apply must remain disabled during trial. No staging catalogue promotion.

# V1.03 — 28 December 2026
- Discover all local component manifests; select catalogue domains using saved checkboxes.
- Display one latest-catalogue row per domain, older releases under details, normalized version labels, and exact-file-match status.
- Preserve prior rollback domains and known unchecked consumer dependencies. No apply permission changes.

# V1.02 — 28 December 2026
- Accept HA brand icon@2x.png filenames without weakening traversal or identity checks.
- Regression against the actual seven-entry catalogue.
- Create/manage GitHub token links open in a separate tab.

# V1.01 — 28 December 2026
- Distinguish private repository access, catalogue branch access and catalogue file access; no credentials in diagnostics.
- Trim accidental token edge whitespace, reject embedded whitespace.
- Corrected TOFOS farmhouse emblem (not IHD), added Battery Monitor to initial allowlist.
- No changes to update/backup/restart logic; Apply remains disabled by default.

# V1.00
Initial private release catalogue, verified download, approved-only update/rollback staging.
