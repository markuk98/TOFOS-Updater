# Configuration

Use a separate fine-grained GitHub token: [create token](https://github.com/settings/personal-access-tokens/new) · [manage tokens](https://github.com/settings/personal-access-tokens). Select only your private repository and read-only Contents/Metadata permissions. Enter the token directly into this App's Configuration password field. Never put it in a repository, chat, log or support screenshot.

- **Primary release repository:** owner/name for your private GitHub repository. The example must be replaced.
- **Release catalogue branch and file path:** the location of your privately maintained, versioned release catalogue.
- **Trust primary source for approved installs:** leave off until the release source is verified and deliberately trusted.
- **Enable production updates:** leave off for initial inventory. Turning this on does not bypass per-release approval, dependency, compatibility, runtime identity, file identity or explicit plan checks.
- **Additional sources:** separate private repositories, each with its own dedicated read-only token and source trust.

## One-time move from a local App to the App Store version

The App Store version has a different Supervisor identity and private data directory. It does not automatically inherit the local App's credentials, current transaction or backups.

1. Resolve all pending, running, degraded or ambiguous transactions in the local App. Do not migrate while a CC update or rollback is in progress.
2. Create a Home Assistant backup including the local Updater App. Note its non-secret repository, branch, catalogue path and managed component selection. Keep the old App's backup and transaction journal intact.
3. Stop the local App and disable its start-on-boot and watchdog options. Do not uninstall it. Do not run both Updaters concurrently.
4. Add the repository in the App Store and install the repository App. Enter the existing private release source and read-only token using its Configuration tab. Keep Apply and source trust off initially. Start this App only.
5. Sync, review versions and file comparisons, then select the intended managed CCs. Verify inventory matches the local App. Enable approved source trust and Apply only once the new App is accepted.
6. Retain the stopped local App and existing backup for its earlier rollback history. For a historical rollback, stop the new App first and inspect the old journal and all actual current files; do not replay an old transaction blindly. Never run both Apps at once.

Future Updater version updates are available through the normal HA App Store/Updates interface. Refresh the App Store manually if needed. Stop active Updater jobs before updating the App. Its normal upgrades preserve its own private data. A Core restart is not required for an App-only upgrade.

## CC update workflow

Sync reads the private catalogue and compares installed files with the matching original version. Details show actual/expected sizes/hashes and source commits. **Verify release files** only downloads and checks the exact pinned release, without replacing installed files. Individually approved updates or new file-only installs use explicit previews; combine independently eligible selected releases in a single reviewed batch. Update All excludes controlled, unapproved, unknown, unconfigured and drifted releases.

For multiple releases, tick Select for batch on each card, then choose Preview selected at the top. Review the single exact plan. The final confirmation checkbox defaults unchecked; if checked, the updater requests one normal Core restart after all files pass configuration checks. If unchecked, review pending status and explicitly confirm Restart HA when ready. Controlled first installs and local-drift updates require an explicit restart. After the restart, inspect runtime verification and transaction completion. File-only installs still require separate integration setup and acceptance. If startup or health verification fails, follow the transaction's recovery instructions; do not force or repeat restarts.

## Recovery

Keep an independent HA backup. Private App data holds the active journal and verified backups; the host configuration mount holds original and quarantined CC directories under `.tofos_updater`. Do not delete these during troubleshooting. If ingress is down, use the App logs and normal HA Supervisor/console recovery tools. Do not overwrite SQL, history, HA configuration entries or MQTT data. No hardware control, arbitrary service execution or HA Core/OS upgrade is in scope.

The App's test suite uses offline Supervisor and catalogue mocks. A real App Store migration, live Supervisor update and rollback are separate acceptance checks.

## Runtime review after restart

If a transaction is DEGRADED, select **Review installed version** beneath the affected component. The updater verifies the exact files, backup, accepted restart, running Core and fresh component version/action registration. Confirm **Keep installed files** to retain that release without another restart. Any functional NOT_READY result stays recorded in the journal and visible until subsequent transactions; it does not mean the component is healthy. An ambiguous restart, missing runtime, stale version, changed files or failed configuration check still requires investigation.

### Automatic post-restart recheck (V1.32)
Core is given at least ten minutes to start (up to the configured 900 seconds). An ordinary unresolved post-restart transaction gets up to 20 read-only verification attempts, roughly 30 seconds apart, independent of the browser. This does not repeat a restart or modify component files. Only exact current approval/dependency, intact backup, target files, fresh verified runtime versions and successful configuration check permit automatic completion. A lost restart response remains recorded as uncertain. A specific structural failure or exhausted check remains locked for explicit review. A functional issue is never silently dismissed.

### Verified post-setup recovery (V1.33)
For the exact Daikin commissioning release only, Review & unlock can retain a disconnected read-only entry that was added before files-only transaction verification resolved. Exact source and file identity, current approval/dependencies, original absence, fresh linked runtime, one entry with polling disabled and full successful configuration check are required. No forced acceptance, restart, device command or removal. Other unverified files-only installations remain locked for separate review.

### Bottom status bar (V1.34)
All routine jobs report here, regardless of page scroll. Amber means running or waiting, green means complete, red means action is required, neutral means ready/cancelled. Open Details to see the full result and copy the exact error. The transaction selection lock and the journal remain available separately. The progress indicator is indeterminate, not a fabricated percentage.

### Compact confirmation summary (V1.35)
The confirmation shows every version change in the exact plan, including any required companion release. A green check means plan checked, not installed; amber indicates individual review. Technical details are expandable and remain open for controlled plans; non-cache file removals are called out before the details. The fixed bottom job/status dock remains visible.


### Installation readiness versus functional health (V1.36)
Functional warnings from an exact loaded and registered runtime no longer prevent an ordinary upgrade. They appear in amber at review and are recorded in the transaction. The installed source and target dependency version plan are checked as one batch, so requirements satisfied by a selected companion are not conflicts. Unmet actual dependencies, wrong or missing runtime identity, corrupt/incomplete files, backup integrity, migration and failed configuration are still distinct technical blockers; these cannot be waived merely by accepting a functional warning. A restarted synthetic trial is incomplete; rerun it after the upgrade. This App does not restore or exercise load shedding outputs.
After a normal Core start, exact verified files and fresh matching runtime versions with functional warnings complete the installation in amber, without an update lock. If the restart acknowledgement was lost, distinct fresh target versions and exclusion of the original versions can verify activation independently; the lost acknowledgement is still recorded. Where runtime identity or file integrity cannot be established, review remains required; no repeated restart or fabricated success. For legacy fixed service-only checks, identity and health cannot always be separated; those checks remain strict.


### Dependency warnings and unblock after restart (V1.37)
Select all eligible uses the newest reviewed ordinary version of each component and includes reviewed compatible consumer upgrades automatically as well as providers. The exact preview lists every component. Older versions remain selectable explicitly. Where an existing consumer or selected dependency still declares a different version, an explicit selection can continue with a prominent warning; the affected integration may not load or operate correctly. No hidden downgrade. Automatic bulk selection still uses only compatible groups. Exact byte identity, source approval, backups and configuration-check failure remain technical stops. Changed dependency evidence after a plan is approved requires review rather than silently changing the plan.
After an accepted normal restart and healthy Core, exact installed files and backups can complete even if a component has not verified its runtime. The journal records each unverified runtime separately from genuine functional warnings. If restart confirmation is ambiguous or the Core timed out and has since recovered, Review & unlock can keep exact installed files with warning after confirming normal Core, intact backup, the exact original journal and successful configuration check. No repeated restart, no claim of running target identity, no hardware operation. A files-only first installation and actual rollback/partial/corrupt installation remain distinct guarded cases.


### Exact selection and warning-only review (V1.38)
The V1.38 interface does not run dependency planning before the operator selects releases. Unselected cards are neutral and display factual catalogue/source/version information. Select all latest updates checks the displayed latest ordinary updates, excluding new files-only/first-install releases which can be selected separately. Preview includes exactly the checked component releases, not additional provider/consumer updates. It presents current installed dependency issues, selected version differences and runtime warnings even when the chosen updates should resolve the issue. A green plan is ready, amber identifies warning(s) the operator can accept, and red identifies actual failures. Confirmation remains explicit. No separate "corrective" selection is made. Dependency descriptions and runtime health are not permission gates on the operator's plan.
The final restart checkbox is the operator's choice; first-install setup remains a separate step and local copies are backed up. A normal Core after the requested restart, with exact verified files and backups, can complete with runtime or restart acknowledgement warnings (no claim that all new runtimes loaded). If the installer cannot verify the selected source/files, copy/backup/restore files, check the HA configuration successfully or reach healthy Core, it reports a real failure rather than silently saying success. Existing unresolved journals retain explicit review/unlock and rollback routes. This installer never issues hardware control actions.


### Visible precheck and selection coverage (V1.39)
Every selectable update has an Update available badge and current compatibility and health prechecks before selection. Green ready, orange advisory issues, red actual file/operation failures. The displayed current requirement remains present when selecting an exact compatible companion; a separate "Covered by selection" badge indicates that the chosen target versions satisfy the declared requirement. The update card can become green if every version issue is covered and other current health/integrity checks report no issues. This never claims the new versions are already running. A mismatched selection or deselection restores orange; health warnings cannot be cleared by selecting a version. Optional named group preview selects exactly its listed releases only when the operator chooses it. Final preview and confirm still use the exact V1.38 chosen release plan. Post-install/journal behavior is unchanged. Sync avoids duplicate inventory scans and caches read-only card status for up to 60 seconds.

### Compact compatibility review (V1.40)
Sync colours available updates against installed packages. Red means a missing requirement or major observed issue; orange means a reviewable compatibility or current health issue. Both can be selected. Review recomputes colours using the exact proposed selected versions and fresh actual runtime observations. If issues remain, one affected-component warning and Copy warnings control sit alongside confirmation. Green is projected compatibility, not proof of a running target.

### Provider versus consumer compatibility (V1.41)
A CC card reports its own incoming requirements and current health only. Reverse dependencies are reported against affected installed consumers on review rather than colouring the provider. A Core-only plan can show a green Core row and orange affected consumer rows, with one confirmation warning naming the affected consumers. Compatible selected consumer releases clear the predicted impact; unrelated current health warnings remain.

### Compatibility attestation (V1.42)
Release approval and HA version attestation are separate. An empty verified_versions list does not invalidate the catalogue. The affected release remains selectable for explicit operator review if all non-compatibility file and release requirements are met; it displays the HA compatibility warning before selection and on review. Automatic eligibility still needs an exact attested HA version. Malformed metadata remains invalid.
