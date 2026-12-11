#!/usr/bin/env python3
"""Sign the artefacts we ship, and prove the signature verifies.

    python tools/sign_release.py dist/*.exe dist/*.apk
    python tools/sign_release.py dist/*.exe --key release.sec --pubkey release.pub

WHY THIS EXISTS, AND WHAT IT IS NOT. README's caveats say it plainly: the EXE is unsigned,
so Windows SmartScreen warns on first run. Authenticode needs a paid certificate and stays
out of scope for this kit. What is in scope is the smaller question a user actually asks
before running a stranger's binary: *did this file arrive intact, and did it come from the
person who published the key?*

minisign answers that. One signature per artefact, one public key published in the README,
and `minisign -V` on the user's machine. It does **not** remove the SmartScreen warning and
this script never claims it does — a signature that pretends to be Authenticode is worse
than no signature, because it teaches a user to click through warnings.

WHY IT VERIFIES ITS OWN OUTPUT. A signing step that only signs is a signing step that can
produce a `.minisig` nothing can check: wrong key, wrong file, truncated write. Every
artefact is signed and then immediately verified against the public key. A signature that
does not verify fails the build, which is the only moment anybody can fix it.

WHY THE KEY IS NEVER PRINTED. The secret key arrives by environment (`MINISIGN_SECRET_KEY`)
or `--key`, and the script logs the path and the key id, never the bytes. A build log is a
public artefact on a public repository.

Exit codes: 0 all signed and verified · 1 a failure · 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_COMMENT = "drsamonline release artefact"


def minisign() -> str:
    exe = shutil.which("minisign") or shutil.which("minisign.exe")
    if not exe:
        raise SystemExit(
            "minisign is not on PATH. It is one static binary: "
            "github.com/jedisct1/minisign/releases — put it on PATH and re-run.\n"
            "Exit 2 is for usage; this is a missing dependency.")
    return exe


def run(args, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, check=False, **kw)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def signature_for(artefact: Path) -> Path | None:
    """minisign writes .minisig or .minisig2 depending on version and flags."""
    for suffix in (".minisig", ".minisig2"):
        p = Path(str(artefact) + suffix)
        if p.exists():
            return p
    return None


def sign_one(exe: str, artefact: Path, key: str, comment: str, pubkey: str) -> dict:
    before = set(artefact.parent.glob(artefact.name + ".minisig*"))
    proc = run([exe, "-S", "-s", key, "-c", comment, "-m", str(artefact)])
    after = set(artefact.parent.glob(artefact.name + ".minisig*"))
    created = sorted(after - before) or ([signature_for(artefact)] if signature_for(artefact) else [])
    sig = created[0] if created else signature_for(artefact)
    if proc.returncode != 0 or not sig:
        raise SystemExit("signing failed for %s: %s" % (artefact, (proc.stderr or proc.stdout).strip()))

    verify = run([exe, "-V", "-p", pubkey, "-m", str(artefact), "-x", str(sig)])
    if verify.returncode != 0:
        raise SystemExit(
            "signature did not verify for %s — refusing to publish it.\n%s"
            % (artefact, (verify.stderr or verify.stdout).strip()))
    return {
        "artefact": artefact.name,
        "bytes": artefact.stat().st_size,
        "sha256": sha256(artefact),
        "signature": sig.name,
        "verified": True,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sign release artefacts with minisign and verify them.")
    ap.add_argument("artefacts", nargs="+", help="files to sign")
    ap.add_argument("--key", default=os.environ.get("MINISIGN_SECRET_KEY", ""),
                    help="secret key path (or set MINISIGN_SECRET_KEY)")
    ap.add_argument("--pubkey", default=os.environ.get("MINISIGN_PUBLIC_KEY", ""),
                    help="public key path (or set MINISIGN_PUBLIC_KEY)")
    ap.add_argument("--comment", default=DEFAULT_COMMENT)
    ap.add_argument("--manifest", default="", help="manifest path (default: next to the first artefact)")
    a = ap.parse_args(argv)

    if not a.key:
        print("No secret key. Set MINISIGN_SECRET_KEY or pass --key.\n"
              "Generate one once, offline, and keep the .sec file out of the repository:\n"
              "  minisign -G -p release.pub -s release.sec", file=sys.stderr)
        return 2
    if not a.pubkey:
        print("No public key. Set MINISIGN_PUBLIC_KEY or pass --pubkey — the signature is\n"
              "verified against it before anything is published.", file=sys.stderr)
        return 2
    if not Path(a.key).exists():
        print("Secret key not found: %s" % a.key, file=sys.stderr)
        return 2
    if not Path(a.pubkey).exists():
        print("Public key not found: %s" % a.pubkey, file=sys.stderr)
        return 2

    exe = minisign()
    paths = [Path(p) for p in a.artefacts]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        print("not found: %s" % ", ".join(missing), file=sys.stderr)
        return 2

    print("minisign: %s" % exe)
    print("secret key: %s (contents never read or printed)" % a.key)
    print("public key: %s" % a.pubkey)
    records = []
    for p in paths:
        rec = sign_one(exe, p, a.key, a.comment, a.pubkey)
        records.append(rec)
        print("  signed + verified  %-40s %10d B  %s" % (rec["artefact"], rec["bytes"], rec["sha256"][:16]))

    manifest_path = Path(a.manifest) if a.manifest else paths[0].parent / "RELEASE-MANIFEST.json"
    manifest = {
        "tool": "minisign",
        "comment": a.comment,
        "artefacts": records,
        "note": ("minisign signature: integrity and provenance. It is NOT Authenticode and "
                 "does not remove the Windows SmartScreen warning."),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

    sums = manifest_path.parent / "SHA256SUMS"
    sums.write_text("".join("%s  %s\n" % (r["sha256"], r["artefact"]) for r in records))

    print("\nwrote %s and %s" % (manifest_path, sums))
    print("publish the public key in the README; a user verifies with:")
    print("  minisign -V -p release.pub -m <artefact>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
