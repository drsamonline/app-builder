# Changelog

## Unreleased

- **`tools/sign_release.py` — artefacts are signed, and the signature is checked before it
  ships.** The caveats said the EXE is unsigned and SmartScreen may warn; that stays true,
  because Authenticode needs a paid certificate. What changed is the smaller question a user
  asks before running a stranger's binary. Every artefact is now minisign-signed, verified
  against the published public key in the same run, and shipped with `SHA256SUMS` and a
  `RELEASE-MANIFEST.json`. A signature that does not verify fails the build — a broken
  `.minisig` cannot be published. The secret key is read from the environment and its
  contents are never printed; only its path is.

## 1.0.0 — 2026-10-25

- **Licence: PolyForm Noncommercial 1.0.0.** Every repository now carries the canonical text
  from polyformproject.org with the Required Notice line, and the four places a repo states
  its licence agree: LICENSE, the SPDX headers, the README and package.json.
- **The public demo is the app.** A build now fails if `docs/play/index.html` is not the app,
  because a demo running older code is two code paths for one program.
