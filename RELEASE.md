# Releasing Skydive Mini

The trust anchor is `assets/release.pub`. Only the maintainer's Windows profile holds the Ed25519 key, under the generic Windows credential `SkydiveMini/Release/Ed25519`. Never put that key in this tree, package, shell arguments, workflow or logs. Keep a protected backup of the signing credential on the signing machine. Losing the key requires distributing a new trust anchor through a separately verified installation.

## Build on Windows x64

Use CPython 3.14 x64, Visual Studio C++ build tools with CMake for llama.cpp, PyInstaller 6.22.3 and Inno Setup 6.7.3. Work in an isolated Python environment. Update `updates.VERSION`, notes and changelog, then commit and push the reviewed source. The release must come from a clean checkout of that commit. In PowerShell with ISCC and GitHub CLI on PATH, run each command only if the last succeeded.

```powershell
python -m pip install -r requirements.txt pyinstaller==6.22.3
python selftest.py
python -m unittest -v test_setup
python -m PyInstaller --noconfirm skydive-mini.spec
$v = python -c "import updates; print(updates.VERSION)"
ISCC.exe "/DAppVersion=$v" installer.iss
python test_installer.py
python release.py package
python release.py sign
python release.py verify --commit (git rev-parse HEAD)
```

Run the installation test under a profile without an existing registered Skydive Mini install. It tests an isolated per-user install, the installed binary, same-version reinstall and removal. Verify the six screens and hardware separately. An installed copy stores settings outside the program folder. The portable ZIP contains no personal configuration.

## Publish

The signing machine must already have the matching Windows credential. The utility `release_key.py` refuses to generate a replacement if a public key is already pinned. Stage the exact five signed assets in a GitHub draft before creating the owner-authorized tag.

```powershell
$tag = "v$v"
$assets = python -c "import release; print('\n'.join('dist/'+p for p in release.ASSETS))"
gh release create $tag @assets --draft --target (git rev-parse HEAD) --title "Skydive Mini $tag" --notes-file RELEASE_NOTES.md
git tag -a $tag -m "Skydive Mini $tag"
git push origin "refs/tags/$tag"
```

GitHub Actions builds on Windows, tests and generates the packages again. To keep the private key offline it publishes only the signed draft after checking the pinned signature, exact tag, commit, file names, size and both binary hashes. The CI rebuild is an independent build check. Its bytes may differ because of compiler timestamps. If a job fails, review the failing step and leave the draft unpublished until the issue is resolved.

Download all five public assets into a fresh folder and run `python release.py verify --dist FOLDER --commit (git rev-parse HEAD)`. GitHub generates the tag source archives.

Signing covers the update manifest. Windows Authenticode is a separate mechanism and needs a publisher certificate. A first install should come from the project's GitHub Releases page.
