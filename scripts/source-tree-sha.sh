#!/bin/bash
set -euo pipefail

# Content hash of Unreal SpaceArena inputs that affect the macOS raw Shipping build.
# Excludes build-cache.json and Config/DefaultGame.ini's ProjectVersion= line so
# version bumps or cache metadata updates do not invalidate cached raw builds.

usage() {
  printf 'Usage: %s [--check-clean]\n' "${0##*/}" >&2
}

sha256_stdin() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | awk '{print $1}'
  else
    printf 'error: neither sha256sum nor shasum found\n' >&2
    return 1
  fi
}

main() {
  local check_clean=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --check-clean) check_clean=1; shift ;;
      -h|--help) usage; exit 0 ;;
      *) usage; exit 2 ;;
    esac
  done

  local root_dir
  root_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  readonly root_dir

  local -a paths=(
    "SpaceArena.uproject"
    "CREDITS.txt"
    ".popgun-sdk-version"
    ".popgun-godot-assets-sha"
    "maps/carriers.toml"
    "Config"
    "Source"
    "SourceAssets"
    "Content/UI"
    "scripts/prepare_space_arena_assets.py"
    "scripts/ue_import_space_arena_assets.py"
  )

  local p
  for p in "${paths[@]}"; do
    if [[ ! -e "${root_dir}/${p}" ]]; then
      printf 'error: expected path not found: %s/%s\n' "${root_dir}" "${p}" >&2
      exit 1
    fi
  done

  if [[ "${check_clean}" -eq 1 ]]; then
    local dirty
    dirty="$(git -C "${root_dir}" status --porcelain -- "${paths[@]}")"
    if [[ -n "${dirty}" ]]; then
      printf 'error: SpaceArena source paths have uncommitted changes:\n%s\n' "${dirty}" >&2
      exit 1
    fi
  fi

  {
    git -C "${root_dir}" ls-tree -r HEAD -- "${paths[@]}" \
      | grep -v $'\tConfig/DefaultGame.ini$'
    # Hash Config/DefaultGame.ini with ProjectVersion= stripped so version-only changes keep cache valid.
    printf 'normalized\tConfig/DefaultGame.ini\t'
    git -C "${root_dir}" show HEAD:Config/DefaultGame.ini \
      | grep -v '^ProjectVersion=' \
      | sha256_stdin
  } | LC_ALL=C sort | sha256_stdin
}

main "$@"
