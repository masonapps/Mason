#!/usr/bin/env python3
"""Copy Mason release assets into this (public) repo's v1.0.0 release.

Private per-app repos cannot host public downloads, so every built file
lives here in masonapps/Mason. Assets are handled one at a time
(download -> SHA-256 verify -> upload -> delete) so the runner disk
never holds the whole ~15 GB set. Re-running is idempotent: assets
already present with a matching GitHub digest are skipped.
"""
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "masonapps/Mason")
TAG = "v1.0.0"
BASE = f"https://github.com/{REPO}/releases/download/{TAG}/"
ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "data" / "release-copy-full.csv"
MANIFEST_SRC = ROOT / "data" / "manifest-source.json"
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() == "true"
INCLUDE_LAUNCHER_122 = os.environ.get("INCLUDE_LAUNCHER_122", "true").lower() == "true"
# Launcher is desktop-only (user decision 2026-12-30): never copy these.
EXCLUDE_SUFFIXES = ("-android.apk", "-ios.ipa")
DESKTOP_SUFFIXES = (".AppImage", ".deb", ".rpm", ".dmg", ".exe", ".zip", ".tar.gz")


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, text=True, **kw)


def gh_json(args):
    out = subprocess.run(["gh"] + args, check=True, text=True,
                         capture_output=True).stdout
    return json.loads(out) if out.strip() else None


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_rows():
    rows = list(csv.DictReader(open(CSV_PATH, newline="")))
    kept, skipped = [], []
    for r in rows:
        name = r["filename"]
        if name.endswith(EXCLUDE_SUFFIXES) or name.startswith(("Mason-Launcher-1.2.1", "Mason-Setup-1.2.1")):
            skipped.append((name, "launcher desktop-only"))
        elif name == "manifest.json":
            skipped.append((name, "regenerated with rewritten URLs"))
        else:
            kept.append(r)
    names = [r["filename"] for r in kept]
    assert len(names) == len(set(names)), "duplicate filenames in CSV"
    for r in kept:
        assert re.fullmatch(r"[0-9a-f]{64}", r["sha256"]), r
        assert r["source_url"].endswith("/" + r["filename"]), r
    print(f"CSV rows {len(rows)}: copy {len(kept)}, skip {len(skipped)} {skipped}")
    return kept


def rewrite_manifest():
    text = MANIFEST_SRC.read_text()
    # Any masonapps/<app> or old rofiqmpi/Mason-Releases download URL
    # becomes a masonapps/Mason v1.0.0 URL (same filename).
    text, n = re.subn(
        r"https://github\.com/(?:masonapps/[^/]+|rofiqmpi/Mason-Releases)"
        r"/releases/download/[^/]+/",
        BASE, text)
    data = json.loads(text)
    data["generatedAt"] = datetime.now(timezone.utc).isoformat()
    urls = re.findall(r"https://github\.com/[^\" ]+", text)
    bad = [u for u in urls if not u.startswith(BASE)]
    assert not bad, f"unrewritten GitHub URLs: {bad}"
    for app in data["apps"] + data.get("games", []):
        for plat, pkg in app["platforms"].items():
            assert pkg["sizeBytes"] > 0, (app["id"], plat)
            assert re.fullmatch(r"[0-9a-f]{64}", pkg["sha256"]), (app["id"], plat)
    print(f"manifest: {n} URLs rewritten to {BASE}, "
          f"{len(data['apps'])} apps, {len(data.get('games', []))} games, "
          f"{len(data.get('websites', []))} websites")
    return data


def ensure_release():
    try:
        rel = gh_json(["api", f"repos/{REPO}/releases/tags/{TAG}"])
        print(f"release {TAG} exists (draft={rel['draft']})")
        return rel
    except subprocess.CalledProcessError:
        run(["gh", "release", "create", TAG, "--repo", REPO, "--draft",
             "--title", "Mason v1.0.0",
             "--notes", "Mason apps v1.0.0, Mason Launcher (desktop) and "
                        "PenFight. Downloads for masonapps.pages.dev and "
                        "the Mason Launcher."])
        return gh_json(["api", f"repos/{REPO}/releases/tags/{TAG}"])


def existing_assets(release_id):
    assets, page = {}, 1
    while True:
        batch = gh_json(["api", f"repos/{REPO}/releases/{release_id}/assets"
                                f"?per_page=100&page={page}"])
        if not batch:
            return assets
        for a in batch:
            assets[a["name"]] = a
        page += 1


def copy_one(name, url, expected_sha, existing, tmpdir):
    cur = existing.get(name)
    if cur and (cur.get("digest") or "") == f"sha256:{expected_sha}":
        print(f"skip (already uploaded, digest match): {name}")
        return
    dest = Path(tmpdir) / name
    run(["curl", "-fL", "--retry", "5", "--retry-delay", "10",
         "-o", str(dest), url])
    got = sha256_of(dest)
    if got != expected_sha:
        dest.unlink(missing_ok=True)
        sys.exit(f"SHA-256 mismatch for {name}: expected {expected_sha}, got {got}")
    print(f"verified {name} ({dest.stat().st_size} bytes)")
    run(["gh", "release", "upload", TAG, str(dest),
         "--repo", REPO, "--clobber"])
    dest.unlink()


def launcher_122_rows():
    """Desktop assets of launcher-v1.2.2 from rofiqmpi/Mason (public).

    Not in the CSV (its launcher rows are the 1.2.1 files), so the
    expected SHA comes from the GitHub API digest when available.
    """
    rel = gh_json(["api", "repos/rofiqmpi/Mason/releases/tags/launcher-v1.2.2"])
    rows = []
    for a in rel["assets"]:
        name = a["name"]
        if name.endswith(EXCLUDE_SUFFIXES) or not name.endswith(DESKTOP_SUFFIXES):
            print(f"skip non-desktop launcher asset: {name}")
            continue
        digest = (a.get("digest") or "").removeprefix("sha256:")
        rows.append({"filename": name, "sha256": digest,
                     "source_url": a["browser_download_url"]})
    print(f"launcher-v1.2.2 desktop assets: {[r['filename'] for r in rows]}")
    return rows


def main():
    rows = load_rows()
    manifest = rewrite_manifest()
    if DRY_RUN:
        print("DRY RUN: no download/upload. First/last rows:")
        for r in rows[:3] + rows[-3:]:
            print(" ", r["filename"], r["source_url"])
        return

    rel = ensure_release()
    existing = existing_assets(rel["id"])
    print(f"existing assets in {TAG}: {len(existing)}")

    sums = {}
    with tempfile.TemporaryDirectory() as tmp:
        todo = list(rows)
        if INCLUDE_LAUNCHER_122:
            todo += launcher_122_rows()
        for i, r in enumerate(todo, 1):
            print(f"[{i}/{len(todo)}] {r['filename']}", flush=True)
            if r["sha256"]:
                copy_one(r["filename"], r["source_url"], r["sha256"],
                         existing, tmp)
                sums[r["filename"]] = r["sha256"]
            else:
                # No API digest: download, hash, upload, record the hash.
                dest = Path(tmp) / r["filename"]
                run(["curl", "-fL", "--retry", "5", "-o", str(dest),
                     r["source_url"]])
                sums[r["filename"]] = sha256_of(dest)
                run(["gh", "release", "upload", TAG, str(dest),
                     "--repo", REPO, "--clobber"])
                dest.unlink()

        manifest_path = Path(tmp) / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2,
                                            ensure_ascii=False) + "\n")
        sums["manifest.json"] = sha256_of(manifest_path)
        sums_path = Path(tmp) / "SHA256SUMS.txt"
        sums_path.write_text("".join(f"{sums[n]}  {n}\n"
                                     for n in sorted(sums)))
        run(["gh", "release", "upload", TAG, str(manifest_path),
             str(sums_path), "--repo", REPO, "--clobber"])

    final = existing_assets(rel["id"])
    expected = set(sums) | {"SHA256SUMS.txt"}
    missing = expected - set(final)
    if missing:
        sys.exit(f"missing assets after upload: {sorted(missing)}")
    print(f"release {TAG}: {len(final)} assets, all {len(expected)} expected present")
    if rel["draft"]:
        run(["gh", "release", "edit", TAG, "--repo", REPO, "--draft=false"])
        print("release published")


if __name__ == "__main__":
    main()
