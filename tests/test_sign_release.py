"""sign_release: the signing step must refuse, verify, and never leak the key.

A signing tool that signs without verifying produces `.minisig` files nothing can check.
These tests pin the three behaviours that matter: it refuses without a key, it verifies
what it just signed, and it never prints the secret.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "sign_release.py"


def fake_minisign(dirpath: Path, verify_ok: bool = True) -> Path:
    """A stand-in for minisign: -S writes a signature, -V passes or fails on demand."""
    exe = dirpath / "minisign"
    exe.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "a = sys.argv[1:]\n"
        "if '-S' in a:\n"
        "    m = a[a.index('-m') + 1]\n"
        "    open(m + '.minisig2', 'w').write('untrusted comment: test\\nSIGNATURE\\n')\n"
        "    print('signed'); sys.exit(0)\n"
        "if '-V' in a:\n"
        "    sys.exit(0 if %r else 1)\n"
        "sys.exit(0)\n" % verify_ok
    )
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def run(args, env_path: str | None = None, **kw):
    env = dict(os.environ)
    if env_path:
        env["PATH"] = env_path + os.pathsep + env["PATH"]
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, env=env, **kw)


@pytest.fixture
def work(tmp_path):
    d = tmp_path / "dist"
    d.mkdir()
    (d / "app-portable.exe").write_bytes(b"PK\x03\x04 fake exe")
    (d / "app.apk").write_bytes(b"PK\x03\x04 fake apk")
    key = d / "release.sec"
    pub = d / "release.pub"
    key.write_text("SECRET-KEY-BYTES-THAT-MUST-NOT-BE-PRINTED\n")
    pub.write_text("untrusted comment: public key\nRWQfake\n")
    fake_minisign(tmp_path)
    return d, key, pub, str(tmp_path)


def test_refuses_without_a_secret_key(work):
    d, _key, pub, path = work
    r = run([str(d / "app-portable.exe"), "--pubkey", str(pub)], env_path=path)
    assert r.returncode == 2
    assert "MINISIGN_SECRET_KEY" in r.stderr
    assert "minisign -G" in r.stderr


def test_refuses_without_a_public_key_because_it_cannot_verify(work):
    d, key, _pub, path = work
    r = run([str(d / "app-portable.exe"), "--key", str(key)], env_path=path)
    assert r.returncode == 2
    assert "verified against it" in r.stderr


def test_missing_artefact_is_a_usage_error_not_a_silent_skip(work):
    d, key, pub, path = work
    r = run([str(d / "nope.exe"), "--key", str(key), "--pubkey", str(pub)], env_path=path)
    assert r.returncode == 2
    assert "not found" in r.stderr


def test_signs_verifies_and_writes_the_manifest(work):
    d, key, pub, path = work
    r = run([str(d / "app-portable.exe"), str(d / "app.apk"),
             "--key", str(key), "--pubkey", str(pub)], env_path=path)
    assert r.returncode == 0, r.stderr
    assert (d / "app-portable.exe.minisig2").exists()
    manifest = json.loads((d / "RELEASE-MANIFEST.json").read_text())
    assert len(manifest["artefacts"]) == 2
    assert all(a["verified"] for a in manifest["artefacts"])
    assert "NOT Authenticode" in manifest["note"], "the manifest must not overclaim"
    sums = (d / "SHA256SUMS").read_text()
    assert "app.apk" in sums and "app-portable.exe" in sums


def test_a_signature_that_does_not_verify_stops_the_build(work, tmp_path):
    d, key, pub, _path = work
    fake_minisign(tmp_path, verify_ok=False)
    r = run([str(d / "app.apk"), "--key", str(key), "--pubkey", str(pub)], env_path=str(tmp_path))
    assert r.returncode != 0
    assert "did not verify" in r.stderr
    assert "refusing to publish" in r.stderr


def test_the_secret_never_reaches_stdout_or_stderr(work):
    d, key, pub, path = work
    r = run([str(d / "app.apk"), "--key", str(key), "--pubkey", str(pub)], env_path=path)
    assert r.returncode == 0
    combined = r.stdout + r.stderr
    assert "SECRET-KEY-BYTES" not in combined
    assert str(key) in combined, "the path is logged, the contents are not"
