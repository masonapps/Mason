# Mason

Public downloads for the Mason apps, Mason Launcher (desktop) and
PenFight. The per-app source repositories in this organization are
private; built files live here so anyone can download them.

- Website: https://masonapps.pages.dev
- Release `v1.0.0` holds every app package, `manifest.json`
  (the catalogue the website and Launcher read) and `SHA256SUMS.txt`.
- `data/release-copy-full.csv` lists each copied file with its
  SHA-256 and original source URL.
- Rebuild/refresh the release with the **Copy releases to
  masonapps/Mason** workflow (`.github/workflows/release-copy.yml`);
  it verifies every file's SHA-256 and is safe to re-run.
