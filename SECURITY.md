# Security Policy

## Supply Chain & CI Hardening
- All CI workflows in this repository run exclusively on GitHub-hosted runners with zero secrets and read-only `GITHUB_TOKEN` permissions.
- Every GitHub Action is pinned to a full 40-character commit SHA.
- The PopGun Unreal SDK (`.popgun-sdk-version`) is verified against a pinned SHA-256 digest before extraction.
- Official prebuilt engine packages are built on trusted release infrastructure from tagged revisions and published to GitHub Releases with `SHA256SUMS.txt`.

## Reporting a Vulnerability
Please report security issues privately to security@popgunservers.com.
