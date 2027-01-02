#!/bin/bash
set -euo pipefail

# Build raw macOS Unreal Shipping bundle locally on macOS, upload to this repo's
# prerelease `build-cache`, and write build-cache.json.
# Usage: ./scripts/build-raw.sh [--ue-root <dir>] [--godot-assets-dir <dir>] [--reimport] [--allow-dirty] [--no-upload]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
readonly REPO_ROOT

CLEANUP_COOK_BAK=""
CLEANUP_DEFAULT_GAME_INI=""
CLEANUP_WORK_DIR=""

cleanup() {
  if [[ -n "${CLEANUP_COOK_BAK}" && -f "${CLEANUP_COOK_BAK}" && -n "${CLEANUP_DEFAULT_GAME_INI}" ]]; then
    cp "${CLEANUP_COOK_BAK}" "${CLEANUP_DEFAULT_GAME_INI}"
    rm -f "${CLEANUP_COOK_BAK}"
  fi
  if [[ -n "${CLEANUP_WORK_DIR}" && -d "${CLEANUP_WORK_DIR}" ]]; then
    rm -rf "${CLEANUP_WORK_DIR}"
  fi
}

sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    printf 'error: neither shasum nor sha256sum found\n' >&2
    return 1
  fi
}

assert_universal_macho() {
  local bin_path="$1"
  local archs
  archs=" $(lipo -archs "${bin_path}") "
  if [[ "${archs}" != *" x86_64 "* || "${archs}" != *" arm64 "* ]]; then
    printf 'error: %s is not universal (x86_64 + arm64); got:%s\n' "${bin_path}" "${archs}" >&2
    exit 1
  fi
}

main() {
  local ue_root="${UE_ROOT:-/Users/Shared/Epic Games/UE_5.9}"
  local godot_assets_dir=""
  local reimport=0
  local allow_dirty=0
  local no_upload=0
  local cache_repo="${POPGUN_GAME_REPO:-Open-Makers/popgun-space-arena-unreal}"

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --ue-root) ue_root="${2:-}"; shift 2 ;;
      --godot-assets-dir) godot_assets_dir="${2:-}"; shift 2 ;;
      --reimport) reimport=1; shift ;;
      --allow-dirty) allow_dirty=1; shift ;;
      --no-upload) no_upload=1; shift ;;
      -h|--help)
        printf 'Usage: %s [--ue-root <dir>] [--godot-assets-dir <dir>] [--reimport] [--allow-dirty] [--no-upload]\n' "${0##*/}" >&2
        exit 0
        ;;
      *)
        printf 'error: unknown argument: %s\n' "$1" >&2
        exit 2
        ;;
    esac
  done

  if [[ "$(uname -s)" != "Darwin" ]]; then
    printf 'error: build-raw.sh must run on macOS\n' >&2
    exit 1
  fi
  if [[ "${no_upload}" -eq 0 && "${allow_dirty}" -eq 1 ]]; then
    printf 'error: --allow-dirty requires --no-upload\n' >&2
    exit 1
  fi

  local cmd
  for cmd in ditto python3 shasum stat lipo git; do
    command -v "${cmd}" >/dev/null 2>&1 || { printf 'error: required command not found: %s\n' "${cmd}" >&2; exit 1; }
  done
  if [[ "${no_upload}" -eq 0 ]]; then
    command -v gh >/dev/null 2>&1 || { printf 'error: required command not found: gh\n' >&2; exit 1; }
  fi

  local source_tree_sha256
  if [[ "${allow_dirty}" -eq 0 ]]; then
    source_tree_sha256="$("${SCRIPT_DIR}/source-tree-sha.sh" --check-clean)"
  else
    source_tree_sha256="$("${SCRIPT_DIR}/source-tree-sha.sh")"
  fi
  local short_hash="${source_tree_sha256:0:16}"
  printf 'SpaceArena source_tree_sha256: %s\n' "${source_tree_sha256}"

  local run_uat="${ue_root}/Engine/Build/BatchFiles/RunUAT.sh"
  local ue_build_sh="${ue_root}/Engine/Build/BatchFiles/Mac/Build.sh"
  local unreal_editor_cmd="${ue_root}/Engine/Binaries/Mac/UnrealEditor-Cmd"
  local unreal_pak="${ue_root}/Engine/Binaries/Mac/UnrealPak"
  local req_bin
  for req_bin in "${run_uat}" "${ue_build_sh}" "${unreal_editor_cmd}" "${unreal_pak}"; do
    [[ -x "${req_bin}" ]] || { printf 'error: Unreal tool not executable: %s\n' "${req_bin}" >&2; exit 1; }
  done

  local work_dir
  work_dir="$(mktemp -d)"
  CLEANUP_WORK_DIR="${work_dir}"
  trap cleanup EXIT

  "${SCRIPT_DIR}/install-sdk.sh"
  local ffi_src="${REPO_ROOT}/Plugins/PopgunSDK/Source/ThirdParty/popgun_ffi/lib/Mac/libpopgun_ffi.dylib"
  [[ -s "${ffi_src}" ]] || { printf 'error: missing %s\n' "${ffi_src}" >&2; exit 1; }
  assert_universal_macho "${ffi_src}"

  if [[ -z "${godot_assets_dir}" ]]; then
    local godot_sha
    godot_sha="$(tr -d '[:space:]' < "${REPO_ROOT}/.popgun-godot-assets-sha")"
    [[ "${godot_sha}" =~ ^[0-9a-f]{40}$ ]] || { printf 'error: invalid .popgun-godot-assets-sha: %s\n' "${godot_sha}" >&2; exit 1; }
    godot_assets_dir="${work_dir}/godot-assets"
    git clone --filter=blob:none --no-checkout "https://github.com/Open-Makers/popgun-space-arena-godot.git" "${godot_assets_dir}"
    git -C "${godot_assets_dir}" checkout --detach "${godot_sha}"
  fi

  local uproject="${REPO_ROOT}/SpaceArena.uproject"
  local default_game_ini="${REPO_ROOT}/Config/DefaultGame.ini"
  local cook_bak="${work_dir}/DefaultGame.ini.cookbak"
  cp "${default_game_ini}" "${cook_bak}"
  CLEANUP_COOK_BAK="${cook_bak}"
  CLEANUP_DEFAULT_GAME_INI="${default_game_ini}"

  local -a sentinels=(
    "${REPO_ROOT}/Content/Models/Ships/SM_vanguard_viper.uasset"
    "${REPO_ROOT}/Content/Models/Ships/SM_vanguard_viper_cockpit.uasset"
    "${REPO_ROOT}/Content/Models/Arena/SM_aurora.uasset"
    "${REPO_ROOT}/Content/Models/Arena/SM_bastion.uasset"
    "${REPO_ROOT}/Content/Audio/Music/SW_music_01.uasset"
    "${REPO_ROOT}/Content/Audio/SFX/SW_player_laser_v1.uasset"
    "${REPO_ROOT}/Content/Audio/SFX/SW_engine_hum_loop.uasset"
    "${REPO_ROOT}/Content/Materials/M_GasGiant.uasset"
    "${REPO_ROOT}/Content/Materials/M_SpaceSky.uasset"
    "${REPO_ROOT}/Content/Materials/M_FireVolume.uasset"
    "${REPO_ROOT}/Content/Materials/M_ShieldOverlay.uasset"
  )
  local needs_import="${reimport}"
  local s
  for s in "${sentinels[@]}"; do
    [[ -f "${s}" ]] || { needs_import=1; break; }
  done
  local stamp_file="${REPO_ROOT}/Content/.popgun-assets-import-sha"
  if [[ "${needs_import}" -eq 0 ]]; then
    if [[ ! -f "${stamp_file}" ]] || [[ "$(cat "${stamp_file}")" != "${source_tree_sha256}" ]]; then
      needs_import=1
    fi
  fi

  if [[ "${needs_import}" -eq 1 ]]; then
    printf '==> Building SpaceArenaEditor (Mac Development)...\n'
    "${ue_build_sh}" SpaceArenaEditor Mac Development "${uproject}" -WaitMutex
    printf '==> Preparing & importing SpaceArena assets...\n'
    GODOT_ASSETS_DIR="${godot_assets_dir}" python3 "${SCRIPT_DIR}/prepare_space_arena_assets.py"
    local import_manifest="${REPO_ROOT}/Intermediate/imported_assets_manifest.json"
    rm -f "${import_manifest}"
    "${unreal_editor_cmd}" "${uproject}" -NullRHI -NoSplash -Unattended -NoSound \
      -LogCmds="LogInterchangeEngine Off" \
      "-ExecutePythonScript=${SCRIPT_DIR}/ue_import_space_arena_assets.py"
    [[ -s "${import_manifest}" ]] || { printf 'error: asset import failed (no manifest)\n' >&2; exit 1; }
    for s in "${sentinels[@]}"; do
      [[ -f "${s}" ]] || { printf 'error: missing asset sentinel: %s\n' "${s}" >&2; exit 1; }
    done
    printf '%s\n' "${source_tree_sha256}" > "${stamp_file}"
  fi

  mkdir -p "${REPO_ROOT}/Content/Maps"
  cp -f "${REPO_ROOT}/maps/carriers.toml" "${REPO_ROOT}/Content/Maps/carriers.toml"

  cat >> "${default_game_ini}" <<'EOF'

[/Script/UnrealEd.ProjectPackagingSettings]
+DirectoriesToAlwaysCook=(Path="/Game/Models")
+DirectoriesToAlwaysCook=(Path="/Game/Audio")
+DirectoriesToAlwaysCook=(Path="/Game/Materials")
EOF

  printf '==> Cooking, building & staging SpaceArena Shipping (Mac)...\n'
  "${run_uat}" BuildCookRun \
    -project="${uproject}" \
    -noP4 \
    -targetplatform=Mac \
    -platform=Mac \
    -clientconfig=Shipping \
    -cook \
    -allmaps \
    -build \
    -stage \
    -pak \
    -utf8output

  local src_staged_app
  src_staged_app="$(find "${REPO_ROOT}/Saved/StagedBuilds/Mac" -maxdepth 1 -name '*.app' -type d | head -n 1)"
  [[ -n "${src_staged_app}" && -d "${src_staged_app}" ]] || { printf 'error: staged .app not found\n' >&2; exit 1; }

  local staged_app="${work_dir}/PopGun Arena Unreal.app"
  ditto "${src_staged_app}" "${staged_app}"

  local paks_dir="${staged_app}/Contents/UE/SpaceArena/Content/Paks"
  local pak_file
  pak_file="$(find "${paks_dir}" -maxdepth 1 -name '*.pak' -type f | head -n 1)"
  [[ -f "${pak_file}" ]] || { printf 'error: cooked .pak not found\n' >&2; exit 1; }
  local inspect_container="${pak_file}"
  local size_file="${pak_file}"
  if [[ -f "${pak_file%.pak}.utoc" && -f "${pak_file%.pak}.ucas" ]]; then
    inspect_container="${pak_file%.pak}.utoc"
    size_file="${pak_file%.pak}.ucas"
  fi
  local payload_bytes
  payload_bytes="$(stat -f%z "${size_file}")"
  (( payload_bytes > 30000000 )) || { printf 'error: cooked payload too small (%s bytes)\n' "${payload_bytes}" >&2; exit 1; }
  local pak_listing
  pak_listing="$("${unreal_pak}" "${inspect_container}" -List)"
  local asset_name
  for asset_name in SM_vanguard_{viper,nova,wraith,bastion,viper_cockpit} M_Vanguard{Skin,Metal,Light} T_VanguardPanels \
    SM_aurora SM_bastion SW_music_01 SW_player_laser_v1 SW_engine_hum_loop M_GasGiant M_SpaceSky M_FireVolume M_ShieldOverlay; do
    grep -Eq "(^|/)${asset_name}\\.uasset([^[:alnum:]_]|$)" <<< "${pak_listing}" \
      || { printf 'error: cooked asset missing: %s\n' "${asset_name}" >&2; exit 1; }
  done

  local dylib_dst
  local dylib_count=0
  while IFS= read -r -d '' dylib_dst; do
    cp -f "${ffi_src}" "${dylib_dst}"
    chmod 0755 "${dylib_dst}"
    dylib_count=$((dylib_count + 1))
  done < <(find "${staged_app}/Contents" -name 'libpopgun_ffi.dylib' -type f -print0)
  if [[ "${dylib_count}" -eq 0 ]]; then
    mkdir -p "${staged_app}/Contents/MacOS"
    cp -f "${ffi_src}" "${staged_app}/Contents/MacOS/libpopgun_ffi.dylib"
    chmod 0755 "${staged_app}/Contents/MacOS/libpopgun_ffi.dylib"
  fi

  mkdir -p "${staged_app}/Contents/Resources"
  printf '%s\n' "${source_tree_sha256}" > "${staged_app}/Contents/Resources/.popgun-source-tree-sha"
  cp -f "${REPO_ROOT}/CREDITS.txt" "${staged_app}/Contents/Resources/CREDITS.txt"

  local macos_asset="popgun-arena-unreal-macos-raw-${short_hash}.zip"
  local raw_zip="${work_dir}/${macos_asset}"
  ditto -c -k --sequesterRsrc --keepParent "${staged_app}" "${raw_zip}"
  local macos_sha
  macos_sha="$(sha256_file "${raw_zip}")"
  printf 'Built %s (sha256: %s)\n' "${macos_asset}" "${macos_sha}"

  if [[ "${no_upload}" -eq 1 ]]; then
    printf 'Skipping upload (--no-upload).\n'
    return 0
  fi

  local cache_tag="build-cache"
  if ! git -C "${REPO_ROOT}" ls-remote --tags origin "refs/tags/${cache_tag}" | grep -q "refs/tags/${cache_tag}$"; then
    local empty_tree orphan_commit
    empty_tree="$(git -C "${REPO_ROOT}" hash-object -t tree /dev/null)"
    orphan_commit="$(printf 'PopGun Space Arena Unreal raw build cache anchor\n' | git -C "${REPO_ROOT}" commit-tree "${empty_tree}")"
    git -C "${REPO_ROOT}" push origin "${orphan_commit}:refs/tags/${cache_tag}"
  fi

  if ! gh release view "${cache_tag}" --repo "${cache_repo}" >/dev/null 2>&1; then
    gh release create "${cache_tag}" \
      --repo "${cache_repo}" \
      --prerelease \
      --title "Raw Build Cache (Internal CI)" \
      --notes "Content-addressed raw Unreal macOS Shipping bundles for GitHub-hosted CI packaging."
  fi

  local existing
  existing="$(gh api "repos/${cache_repo}/releases/tags/${cache_tag}" --jq ".assets[] | select(.name == \"${macos_asset}\") | .id" || true)"
  if [[ -n "${existing}" ]]; then
    printf 'Reusing existing immutable cache asset %s; verifying stored SHA-256...\n' "${macos_asset}"
    local remote_digest
    remote_digest="$(gh api "repos/${cache_repo}/releases/tags/${cache_tag}" --jq ".assets[] | select(.name == \"${macos_asset}\") | .digest // empty" || true)"
    if [[ "${remote_digest}" =~ ^sha256:([0-9a-fA-F]{64})$ ]]; then
      macos_sha="$(printf '%s' "${BASH_REMATCH[1]}" | tr '[:upper:]' '[:lower:]')"
    else
      local verify_dir="${work_dir}/verify"
      mkdir -p "${verify_dir}"
      gh release download "${cache_tag}" --repo "${cache_repo}" --pattern "${macos_asset}" --dir "${verify_dir}"
      macos_sha="$(sha256_file "${verify_dir}/${macos_asset}")"
    fi
  else
    gh release upload "${cache_tag}" "${raw_zip}" --repo "${cache_repo}"
  fi

  python3 - "${REPO_ROOT}/build-cache.json" "${source_tree_sha256}" "${cache_tag}" "${macos_asset}" "${macos_sha}" <<'PY'
import json, pathlib, sys
out, tree_sha, tag, asset, sha = sys.argv[1:6]
data = {
    "schema_version": 1,
    "source_tree_sha256": tree_sha,
    "cache_release_tag": tag,
    "assets": {
        "macos": {"name": asset, "sha256": sha},
    },
}
pathlib.Path(out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY

  printf 'Updated build-cache.json. Commit and push it before tagging a release.\n'
}

main "$@"
