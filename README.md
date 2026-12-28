# TOFOS Updater

A Home Assistant App for operator-approved, hash-verified updates of TOFOS custom components from a private GitHub catalogue.

Add this repository to **Settings → Apps → App Store → Repositories**:

    https://github.com/markuk98/TOFOS-Updater

Install TOFOS Updater, set your private release source in its Configuration tab, and start the App. It runs separately from Home Assistant Core. Future App releases appear as normal Supervisor updates after the store refreshes. The App does not need to install or rewrite itself.

The repository contains the App, not a private release catalogue, private CC sources, tokens, Home Assistant configuration, journals or backups.

The App has write access to Home Assistant's configuration for expressly authorised CC updates. Apply and source trust default to disabled; use a read-only GitHub token. Verify an HA backup and the App's recovery procedure before enabling Apply.

See [configuration and migration documentation](tofos_updater/DOCS.md).
