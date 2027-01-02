# PopGun Space Arena (Unreal Engine 5)

Standalone **Unreal Engine 5.9+** pure-C++ multiplayer demo game powered by the [PopGun Unreal SDK](https://github.com/Open-Makers/popgun-unreal-sdk).

Connect to a hosted PopGun server from your PopGun Server Panel (`<YOUR_SERVER_HOST>:<PORT>`). This repository contains only the game client.

## Quick Start

1. Install the pinned PopGun Unreal SDK into `Plugins/PopgunSDK/`:
   ```bash
   ./scripts/install-sdk.sh
   ```
2. Open `SpaceArena.uproject` in **Unreal Engine 5.9+** and build.

## Releases

Prebuilt packages for macOS, Windows, and Linux are published on [GitHub Releases](https://github.com/Open-Makers/popgun-space-arena-unreal/releases) with `SHA256SUMS.txt` and build provenance attestations.

### Release Runbook (Maintainers)

1. Build the raw macOS Shipping bundle locally on macOS (requires UE 5.9 and authenticated `gh` CLI), upload it to `build-cache`, and update `build-cache.json`:
   ```bash
   ./scripts/build-raw.sh
   git add build-cache.json && git commit -m "chore: update build-cache.json" && git push origin main
   ```
2. Trigger the release workflow:
   - macOS-only tag release (GitHub-hosted):
     ```bash
     git tag vX.Y.Z && git push origin vX.Y.Z
     ```
   - Full macOS + Linux + Windows release (uses `popgun-games` self-hosted UE 5.9 runners when `vars.UNREAL_LINUX_WIN_ENABLED == 'true'`):
     ```bash
     gh workflow run release.yml --ref main -f tag=vX.Y.Z
     ```
3. After `Release` succeeds, bump the Homebrew cask:
   ```bash
   gh workflow run bump.yml -R Open-Makers/homebrew-popgun-games -f game=popgun-arena-unreal -f tag=vX.Y.Z
   ```

## License

Source code is licensed under the **MIT License** (see [`LICENSE`](LICENSE)). Third-party assets follow [`CREDITS.txt`](CREDITS.txt).
