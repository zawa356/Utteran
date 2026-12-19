# packaging/third_party

License originals that `packaging/gui.spec` copies into the PyInstaller GUI shell
(`THIRD_PARTY_LICENSES/` next to `utteran-gui.exe`) for the parts of the bundle whose
license text is **not** shipped inside a Python wheel's `*.dist-info`:

| Directory | Shipped when | Origin |
| --- | --- | --- |
| `microsoft-webview2/` | pywebview's WebView2 SDK DLLs are collected | `LICENSE.txt` / `NOTICE.txt` from the NuGet package `Microsoft.Web.WebView2` (version and digest in `manifest.json`) |
| `rust/` | the `utteran_native_fs` extension module is collected | crate `LICENSE-MIT` files from the crates.io sources pinned in `native/Cargo.lock`, and the Rust standard library `LICENSE-MIT` / `COPYRIGHT` of the pinned toolchain (statically linked). The std `COPYRIGHT-library.html` (third-party crates inside std) is copied at build time from the pinned toolchain's sysroot and checked against `sysroot_files` in `manifest.json`; it is not kept in git because it lists contributor e-mail addresses |
| `web-next/` | the UI-2 `web-next` bundle is collected | license files of the npm packages whose code ends up in the Vite bundle (versions pinned in `frontend/package-lock.json`; Vite core from its release tag, see `license_source`) |
| `python-fallback/` | a collected Python distribution ships no license file | unmodified upstream license originals found outside the distribution (with their source in `manifest.json`) plus a factual note on where they come from; never an invented license text |

Every file is an unmodified copy of its upstream original (except the factual
`python-fallback/<name>-<version>.txt` notes). `manifest.json` records the upstream URL, version, digest and the
SHA-256 of each copied file; `tests/test_third_party_licenses_h7.py` checks those digests and
the versions against the lock files. The builder is `tools/third_party_licenses.py`; Python
wheel license files and the CPython license are copied from the build environment itself.

Evidence and the 0.2.0 checklist: `docs/release/0.2.0-third-party-compliance.md`.
