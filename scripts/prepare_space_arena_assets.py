#!/usr/bin/env python3
"""Stage 1: Prepare SpaceArena 3D (.glb) and audio (.wav) assets for UE 5.9 import.

Reads source assets from godot/addons/popgun/demo/, applies deterministic glTF
material/centering fixes and ffmpeg/procedural WAV generation, and writes staged
outputs + exact expected bounding boxes into:
    unreal/SpaceArena/Intermediate/PreparedAssets/
"""

from __future__ import annotations

import json
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import zipfile
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
GODOT_DEMO = pathlib.Path(os.environ.get("GODOT_ASSETS_DIR", str(REPO_ROOT / ".godot-assets")))
SOURCE_ASSETS_SHIPS = REPO_ROOT / "SourceAssets" / "Ships"
SOURCE_ASSETS_ENV = REPO_ROOT / "SourceAssets" / "Environment"
SOURCE_ASSETS_SFX = REPO_ROOT / "SourceAssets" / "Audio" / "SFX"
PREPARED_ROOT = REPO_ROOT / "Intermediate" / "PreparedAssets"
FFMPEG_BIN = shutil.which("ffmpeg") or (
    "/opt/homebrew/bin/ffmpeg" if pathlib.Path("/opt/homebrew/bin/ffmpeg").exists() else ""
)

EXPECTED_SFX_WAV_NAMES: frozenset[str] = frozenset((
    "SW_beacon_heal.wav",
    "SW_boost_loop.wav",
    "SW_capital_hull_hit.wav",
    "SW_capital_main_gun_fire.wav",
    "SW_capital_shield_deflect.wav",
    "SW_collision.wav",
    "SW_enemy_hull_hit.wav",
    "SW_enemy_shield_hit.wav",
    "SW_engine_drive_loop.wav",
    "SW_engine_hum_loop.wav",
    "SW_explosion_distant.wav",
    "SW_explosion_fighter_near.wav",
    "SW_flak_turret_fire.wav",
    "SW_gate_boost.wav",
    "SW_lock_acquired.wav",
    "SW_lock_beep.wav",
    "SW_lock_denied.wav",
    "SW_missile_launch.wav",
    "SW_player_flak_hit.wav",
    "SW_player_hull_hit.wav",
    "SW_player_laser_v1.wav",
    "SW_player_laser_v2.wav",
    "SW_player_laser_v3.wav",
    "SW_player_shield_hit.wav",
    "SW_remote_laser_heavy.wav",
    "SW_remote_laser_light.wav",
    "SW_torpedo_launch.wav",
))

VANGUARD_SHIP_STEMS: tuple[str, ...] = (
    "vanguard_viper",
    "vanguard_nova",
    "vanguard_wraith",
    "vanguard_bastion",
)
VANGUARD_SHIP_STEM_SET: frozenset[str] = frozenset(VANGUARD_SHIP_STEMS)
VANGUARD_MATERIAL_SLOTS: tuple[str, ...] = (
    "VanguardSkin",
    "VanguardMetal",
    "VanguardLight",
)
VANGUARD_PANELS_TEXTURE_NAME = "T_VanguardPanels.png"
COCKPIT_EYE_SOCKET = "SOCKET_Pilot_Eye"
COCKPIT_OPAQUE_CANOPY_MATERIAL = "MAT_VG07_CanopyGlass"

CARRIER_GLB_NAMES: tuple[str, ...] = ("aurora.glb", "bastion.glb")

# Carrier main-battery mount positions (UE local metres: ue_x=gltf_x, ue_y=gltf_z, ue_z=gltf_y)
# and enclosing AABBs for stripping baked static guns from aurora.glb / bastion.glb.
# Keep mount coordinates in sync with CarrierBatterySpecs in:
#   unreal/SpaceArena/Source/SpaceArena/Private/SpaceArenaCarrierBatteries.cpp
CARRIER_BATTERY_STRIP_BOXES: dict[str, tuple[tuple[str, tuple[float, float, float], tuple[float, float, float, float, float, float]], ...]] = {
    "aurora.glb": (
        # (label, mount_ue_m(x,y,z), aabb_ue_m(xmin,xmax,ymin,ymax,zmin,zmax))
        ("flank_fwd", (876.0, 271.6, -11.8), (838.0, 992.0, 234.0, 310.0, -13.0, 22.0)),
        ("deck_fwd", (500.0, 141.4, 48.8), (470.0, 594.0, 111.0, 172.0, 48.0, 76.0)),
        ("flank_aft", (-204.0, 285.2, -29.8), (-242.0, -88.0, 248.0, 323.0, -31.0, 4.0)),
        ("deck_aft", (-700.0, 107.5, 65.5), (-736.0, -588.0, 71.0, 144.0, 65.0, 95.0)),
    ),
    "bastion.glb": (
        ("flank_1", (-390.0, -155.1, 3.0), (-402.0, -378.0, -210.0, -153.5, -9.0, 15.0)),
        ("flank_2", (-335.0, -154.3, 3.0), (-347.0, -323.0, -210.0, -152.7, -9.0, 15.0)),
        ("flank_3", (-280.0, -153.4, 3.0), (-292.0, -268.0, -210.0, -151.8, -9.0, 15.0)),
    ),
}

ORBITAL_MESHES_ZIP_NAME = "orbital_meshes.zip"
ORBITAL_SURFACE_PNG_NAME = "orbital_surface.png"
ORBITAL_SURFACE_STAGED_NAME = "T_orbital_surface.png"
ORBITAL_PLANET_GLB = "orbital_planet.glb"
ORBITAL_ROCK_GLBS: tuple[str, ...] = (
    "meteor.glb",
    "meteor_detailed.glb",
    "rock_largeA.glb",
    "rock_crystalsLargeA.glb",
    "rock_crystalsLargeB.glb",
)
ORBITAL_MESH_ALLOWLIST: tuple[str, ...] = (ORBITAL_PLANET_GLB,) + ORBITAL_ROCK_GLBS
ORBITAL_ROCK_STEMS: frozenset[str] = frozenset(pathlib.Path(name).stem for name in ORBITAL_ROCK_GLBS)
ORBITAL_SURFACE_VALID_SIZES: frozenset[tuple[int, int]] = frozenset(((4096, 2048), (8192, 4096)))

ORBITAL_PLANET_TARGET_RADIUS_M = 0.50
ORBITAL_PLANET_RADIUS_TOL_M = 0.025
ORBITAL_PLANET_MAX_PIVOT_OFFSET_M = 0.02
ORBITAL_ROCK_TARGET_MAX_RADIUS_M = 0.42
ORBITAL_ROCK_MAX_RADIUS_CEIL_M = 0.44
ORBITAL_ROCK_MIN_RADIUS_FLOOR_M = 0.25
ORBITAL_ROCK_MAX_PIVOT_OFFSET_M = 0.08

GLTF_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

MUSIC_PREFIX_MAP = [
    ("01-", "SW_music_01"),
    ("02-", "SW_music_02"),
    ("03-", "SW_music_03"),
    ("04-", "SW_music_04"),
    ("05-", "SW_music_05"),
]


def mat4_identity() -> list[float]:
    return [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def mat4_mul(a: list[float], b: list[float]) -> list[float]:
    """Multiply two column-major 4x4 matrices (glTF convention)."""
    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = (
                a[0 * 4 + row] * b[col * 4 + 0]
                + a[1 * 4 + row] * b[col * 4 + 1]
                + a[2 * 4 + row] * b[col * 4 + 2]
                + a[3 * 4 + row] * b[col * 4 + 3]
            )
    return out


def mat4_from_trs(
    t: list[float], r: list[float], s: list[float]
) -> list[float]:
    """Build column-major 4x4 matrix from translation, quaternion [x,y,z,w], scale."""
    qx, qy, qz, qw = r
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz

    sx, sy, sz = s
    tx, ty, tz = t

    return [
        (1.0 - 2.0 * (yy + zz)) * sx,
        (2.0 * (xy + wz)) * sx,
        (2.0 * (xz - wy)) * sx,
        0.0,
        (2.0 * (xy - wz)) * sy,
        (1.0 - 2.0 * (xx + zz)) * sy,
        (2.0 * (yz + wx)) * sy,
        0.0,
        (2.0 * (xz + wy)) * sz,
        (2.0 * (yz - wx)) * sz,
        (1.0 - 2.0 * (xx + yy)) * sz,
        0.0,
        tx,
        ty,
        tz,
        1.0,
    ]


def mat4_transform_point(m: list[float], p: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = p
    return (
        m[0] * x + m[4] * y + m[8] * z + m[12],
        m[1] * x + m[5] * y + m[9] * z + m[13],
        m[2] * x + m[6] * y + m[10] * z + m[14],
    )


def parse_glb_bytes(data: bytes, label: str) -> tuple[dict[str, Any], bytes]:
    if len(data) < 20:
        raise ValueError(f"{label}: truncated GLB header ({len(data)} bytes)")
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != GLTF_MAGIC or version != 2:
        raise ValueError(f"{label}: unsupported GLB header magic={magic!r} version={version}")
    if total_len > len(data):
        raise ValueError(f"{label}: truncated GLB ({len(data)} < {total_len})")

    json_len, json_type = struct.unpack_from("<II", data, 12)
    if json_type != CHUNK_JSON:
        raise ValueError(f"{label}: expected JSON chunk first, got 0x{json_type:08x}")
    gltf = json.loads(data[20 : 20 + json_len].decode("utf-8"))

    bin_offset = 20 + json_len
    bin_chunk = b""
    if bin_offset < total_len:
        bin_len, bin_type = struct.unpack_from("<II", data, bin_offset)
        if bin_type != CHUNK_BIN:
            raise ValueError(f"{label}: expected BIN chunk second, got 0x{bin_type:08x}")
        bin_chunk = data[bin_offset + 8 : bin_offset + 8 + bin_len]

    return gltf, bin_chunk


def parse_glb(path: pathlib.Path) -> tuple[dict[str, Any], bytes]:
    return parse_glb_bytes(path.read_bytes(), str(path))


def write_glb(path: pathlib.Path, gltf: dict[str, Any], bin_chunk: bytes) -> None:
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    pad = (-len(json_bytes)) % 4
    if pad:
        json_bytes += b" " * pad

    bin_pad = (-len(bin_chunk)) % 4
    bin_padded = bin_chunk + (b"\x00" * bin_pad) if bin_chunk else b""

    total_len = 12 + 8 + len(json_bytes) + (8 + len(bin_padded) if bin_padded else 0)
    parts = [
        struct.pack("<4sII", GLTF_MAGIC, 2, total_len),
        struct.pack("<II", len(json_bytes), CHUNK_JSON),
        json_bytes,
    ]
    if bin_padded:
        parts.append(struct.pack("<II", len(bin_padded), CHUNK_BIN))
        parts.append(bin_padded)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(parts))


def ensure_extension_used(gltf: dict[str, Any], ext_name: str) -> None:
    used = gltf.setdefault("extensionsUsed", [])
    if ext_name not in used:
        used.append(ext_name)


def patch_arena_gltf(gltf: dict[str, Any]) -> None:
    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    nodes = gltf.get("nodes", [])
    if scenes and scene_idx < len(scenes):
        for root_idx in scenes[scene_idx].get("nodes", []):
            node = nodes[root_idx]
            if "translation" in node:
                node["translation"] = [0.0, 0.0, 0.0]

    for mat in gltf.get("materials", []):
        name = (mat.get("name") or "").lower()
        pbr = mat.setdefault("pbrMetallicRoughness", {})
        if "crystal" in name:
            pbr["metallicFactor"] = 0.1
            pbr["roughnessFactor"] = 0.25
            mat["emissiveFactor"] = [0.22, 0.72, 1.0]
            mat.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {
                "emissiveStrength": 3.5
            }
            ensure_extension_used(gltf, "KHR_materials_emissive_strength")
        elif any(tok in name for tok in ("rock", "stone", "meteor", "dirt")):
            pbr["metallicFactor"] = 0.05
            pbr["roughnessFactor"] = 0.85
        else:
            pbr["metallicFactor"] = 0.35
            pbr["roughnessFactor"] = 0.48
            if "glass" in name:
                pbr["roughnessFactor"] = 0.18
                mat["emissiveFactor"] = [0.08, 0.22, 0.32]


def patch_ship_gltf(gltf: dict[str, Any]) -> None:
    for mat in gltf.get("materials", []):
        emissive = mat.get("emissiveFactor")
        if emissive and any(float(c) > 0.0 for c in emissive):
            mat.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {
                "emissiveStrength": 4.5
            }
            ensure_extension_used(gltf, "KHR_materials_emissive_strength")


def wrap_scene_roots(
    gltf: dict[str, Any],
    name: str,
    *,
    translation: list[float] | None = None,
    scale: list[float] | None = None,
) -> None:
    """Wrap all active scene root nodes under one parent transform node."""
    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    if not scenes or scene_idx >= len(scenes):
        raise ValueError("GLB has no active scene to wrap")
    scene = scenes[scene_idx]
    old_roots = list(scene.get("nodes", []))
    nodes = gltf.setdefault("nodes", [])
    parent: dict[str, Any] = {"name": name, "children": old_roots}
    if translation is not None:
        parent["translation"] = [float(x) for x in translation]
    if scale is not None:
        parent["scale"] = [float(x) for x in scale]
    parent_idx = len(nodes)
    nodes.append(parent)
    scene["nodes"] = [parent_idx]


def find_node_world_position(gltf: dict[str, Any], target_name: str) -> tuple[float, float, float]:
    """Return the world-space glTF position of the named node in the active scene."""
    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    nodes = gltf.get("nodes", [])
    found: tuple[float, float, float] | None = None

    def visit(node_idx: int, parent_m: list[float]) -> None:
        nonlocal found
        if found is not None:
            return
        node = nodes[node_idx]
        if "matrix" in node:
            local_m = [float(x) for x in node["matrix"]]
        else:
            t = [float(x) for x in node.get("translation", [0.0, 0.0, 0.0])]
            r = [float(x) for x in node.get("rotation", [0.0, 0.0, 0.0, 1.0])]
            s = [float(x) for x in node.get("scale", [1.0, 1.0, 1.0])]
            local_m = mat4_from_trs(t, r, s)
        world_m = mat4_mul(parent_m, local_m)
        if node.get("name") == target_name:
            found = mat4_transform_point(world_m, (0.0, 0.0, 0.0))
            return
        for child_idx in node.get("children", []):
            visit(child_idx, world_m)

    for root_idx in scenes[scene_idx].get("nodes", []):
        visit(root_idx, mat4_identity())

    if found is None:
        raise RuntimeError(f"Expected node {target_name!r} not found in GLB scene")
    return found


def exclude_opaque_material_nodes(gltf: dict[str, Any], material_name: str) -> list[str]:
    """Detach mesh nodes using an opaque material of the given name from the scene hierarchy."""
    opaque_mat_idxs = {
        idx
        for idx, mat in enumerate(gltf.get("materials", []))
        if mat.get("name") == material_name and mat.get("alphaMode", "OPAQUE") == "OPAQUE"
    }
    if not opaque_mat_idxs:
        return []

    meshes = gltf.get("meshes", [])
    nodes = gltf.get("nodes", [])
    excluded_idxs: set[int] = set()
    excluded_names: list[str] = []
    for idx, node in enumerate(nodes):
        if "mesh" not in node:
            continue
        prims = meshes[node["mesh"]].get("primitives", [])
        if any(prim.get("material") in opaque_mat_idxs for prim in prims):
            excluded_idxs.add(idx)
            excluded_names.append(node.get("name") or f"node_{idx}")

    if not excluded_idxs:
        return []

    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    if scenes and scene_idx < len(scenes):
        scenes[scene_idx]["nodes"] = [
            idx for idx in scenes[scene_idx].get("nodes", []) if idx not in excluded_idxs
        ]
    for node in nodes:
        if "children" in node:
            node["children"] = [idx for idx in node["children"] if idx not in excluded_idxs]
    return excluded_names


def read_vec3_accessor(gltf: dict[str, Any], bin_chunk: bytes, accessor_idx: int) -> list[tuple[float, float, float]]:
    acc = gltf["accessors"][accessor_idx]
    if acc.get("type") != "VEC3" or acc.get("componentType") != 5126:
        raise ValueError(f"Unsupported POSITION accessor {accessor_idx}: {acc}")
    bv = gltf["bufferViews"][acc["bufferView"]]
    base_offset = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride", 12)
    count = acc["count"]
    verts: list[tuple[float, float, float]] = []
    for i in range(count):
        off = base_offset + i * stride
        verts.append(struct.unpack_from("<fff", bin_chunk, off))
    return verts


def compute_gltf_bounds(gltf: dict[str, Any], bin_chunk: bytes) -> tuple[list[float], list[float]]:
    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])

    min_v = [math.inf, math.inf, math.inf]
    max_v = [-math.inf, -math.inf, -math.inf]

    def visit(node_idx: int, parent_m: list[float]) -> None:
        node = nodes[node_idx]
        if "matrix" in node:
            local_m = [float(x) for x in node["matrix"]]
        else:
            t = [float(x) for x in node.get("translation", [0.0, 0.0, 0.0])]
            r = [float(x) for x in node.get("rotation", [0.0, 0.0, 0.0, 1.0])]
            s = [float(x) for x in node.get("scale", [1.0, 1.0, 1.0])]
            local_m = mat4_from_trs(t, r, s)
        world_m = mat4_mul(parent_m, local_m)

        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            for prim in mesh.get("primitives", []):
                pos_acc = prim.get("attributes", {}).get("POSITION")
                if pos_acc is None:
                    continue
                verts = read_vec3_accessor(gltf, bin_chunk, pos_acc)
                idx_acc = prim.get("indices")
                if idx_acc is not None:
                    indices, _ = _read_index_accessor(gltf, bin_chunk, idx_acc)
                    iter_verts = (verts[i] for i in set(indices))
                else:
                    iter_verts = verts
                for v in iter_verts:
                    wx, wy, wz = mat4_transform_point(world_m, v)
                    if wx < min_v[0]: min_v[0] = wx
                    if wy < min_v[1]: min_v[1] = wy
                    if wz < min_v[2]: min_v[2] = wz
                    if wx > max_v[0]: max_v[0] = wx
                    if wy > max_v[1]: max_v[1] = wy
                    if wz > max_v[2]: max_v[2] = wz

        for child_idx in node.get("children", []):
            visit(child_idx, world_m)

    for root_idx in scenes[scene_idx].get("nodes", []):
        visit(root_idx, mat4_identity())

    if any(math.isinf(x) for x in min_v + max_v):
        raise ValueError("No vertices found in GLB scene")
    return min_v, max_v


def compute_gltf_max_radius(gltf: dict[str, Any], bin_chunk: bytes) -> float:
    scene_idx = gltf.get("scene", 0)
    scenes = gltf.get("scenes", [])
    nodes = gltf.get("nodes", [])
    meshes = gltf.get("meshes", [])

    max_r_sq = -1.0

    def visit(node_idx: int, parent_m: list[float]) -> None:
        nonlocal max_r_sq
        node = nodes[node_idx]
        if "matrix" in node:
            local_m = [float(x) for x in node["matrix"]]
        else:
            t = [float(x) for x in node.get("translation", [0.0, 0.0, 0.0])]
            r = [float(x) for x in node.get("rotation", [0.0, 0.0, 0.0, 1.0])]
            s = [float(x) for x in node.get("scale", [1.0, 1.0, 1.0])]
            local_m = mat4_from_trs(t, r, s)
        world_m = mat4_mul(parent_m, local_m)

        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            for prim in mesh.get("primitives", []):
                pos_acc = prim.get("attributes", {}).get("POSITION")
                if pos_acc is None:
                    continue
                for v in read_vec3_accessor(gltf, bin_chunk, pos_acc):
                    wx, wy, wz = mat4_transform_point(world_m, v)
                    r_sq = wx * wx + wy * wy + wz * wz
                    if r_sq > max_r_sq:
                        max_r_sq = r_sq

        for child_idx in node.get("children", []):
            visit(child_idx, world_m)

    for root_idx in scenes[scene_idx].get("nodes", []):
        visit(root_idx, mat4_identity())

    if max_r_sq < 0.0:
        raise ValueError("No vertices found in GLB scene")
    return math.sqrt(max_r_sq)


def validate_orbital_environment_mesh(
    filename: str,
    gltf: dict[str, Any],
    bin_chunk: bytes,
) -> tuple[list[float], list[float], float, float]:
    """Validate artist-authored orbital planet / rock GLB against the fixed runtime contract."""
    for buf in gltf.get("buffers", []):
        if buf.get("uri"):
            raise ValueError(f"{filename}: external buffer URI not allowed ({buf['uri']!r})")
    for img in gltf.get("images", []):
        if img.get("uri"):
            raise ValueError(f"{filename}: external image URI not allowed ({img['uri']!r})")

    meshes = gltf.get("meshes", [])
    if len(meshes) != 1:
        raise ValueError(f"{filename}: expected single-mesh GLB, found {len(meshes)} meshes")
    prims = meshes[0].get("primitives", [])
    if not prims:
        raise ValueError(f"{filename}: mesh has no primitives")
    for prim_idx, prim in enumerate(prims):
        attrs = prim.get("attributes", {})
        for req in ("POSITION", "NORMAL", "TEXCOORD_0"):
            if req not in attrs:
                raise ValueError(f"{filename}: primitive {prim_idx} missing required attribute {req}")

    min_v, max_v = compute_gltf_bounds(gltf, bin_chunk)
    max_radius_m = compute_gltf_max_radius(gltf, bin_chunk)
    center_m = [(min_v[i] + max_v[i]) * 0.5 for i in range(3)]
    pivot_offset_m = math.sqrt(sum(c * c for c in center_m))

    if filename == ORBITAL_PLANET_GLB:
        if pivot_offset_m > ORBITAL_PLANET_MAX_PIVOT_OFFSET_M:
            raise ValueError(
                f"{filename}: planet pivot offset {pivot_offset_m:.4f}m exceeds "
                f"{ORBITAL_PLANET_MAX_PIVOT_OFFSET_M:.3f}m"
            )
        if abs(max_radius_m - ORBITAL_PLANET_TARGET_RADIUS_M) > ORBITAL_PLANET_RADIUS_TOL_M:
            raise ValueError(
                f"{filename}: planet max radius {max_radius_m:.4f}m outside "
                f"{ORBITAL_PLANET_TARGET_RADIUS_M:.2f} +/- {ORBITAL_PLANET_RADIUS_TOL_M:.3f}m"
            )
        for axis_idx, axis_name in enumerate(("X", "Y", "Z")):
            half_ext = (max_v[axis_idx] - min_v[axis_idx]) * 0.5
            if abs(half_ext - ORBITAL_PLANET_TARGET_RADIUS_M) > ORBITAL_PLANET_RADIUS_TOL_M:
                raise ValueError(
                    f"{filename}: planet {axis_name} half-extent {half_ext:.4f}m outside "
                    f"{ORBITAL_PLANET_TARGET_RADIUS_M:.2f} +/- {ORBITAL_PLANET_RADIUS_TOL_M:.3f}m"
                )
    else:
        # Rocks scale in UE by Def.RadiusM / 0.42f, so pivot must stay centered and max radius <= 0.42m (+tol)
        if pivot_offset_m > ORBITAL_ROCK_MAX_PIVOT_OFFSET_M:
            raise ValueError(
                f"{filename}: rock pivot offset {pivot_offset_m:.4f}m exceeds "
                f"{ORBITAL_ROCK_MAX_PIVOT_OFFSET_M:.3f}m (misaligned with collision sphere)"
            )
        if max_radius_m > ORBITAL_ROCK_MAX_RADIUS_CEIL_M:
            raise ValueError(
                f"{filename}: rock max radius {max_radius_m:.4f}m exceeds collision-aligned cap "
                f"{ORBITAL_ROCK_MAX_RADIUS_CEIL_M:.3f}m (target {ORBITAL_ROCK_TARGET_MAX_RADIUS_M:.2f}m)"
            )
        if max_radius_m < ORBITAL_ROCK_MIN_RADIUS_FLOOR_M:
            raise ValueError(
                f"{filename}: rock max radius {max_radius_m:.4f}m below minimum "
                f"{ORBITAL_ROCK_MIN_RADIUS_FLOOR_M:.3f}m"
            )

    return min_v, max_v, max_radius_m, pivot_offset_m


def validate_orbital_surface_png(png_path: pathlib.Path) -> dict[str, int]:
    """Validate orbital_surface.png header dimensions (4096x2048 or 8192x4096) and RGB/RGBA format."""
    if not png_path.exists():
        raise RuntimeError(f"Missing orbital surface texture: {png_path}")
    header = png_path.read_bytes()[:33]
    if len(header) < 33 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{png_path}: invalid PNG signature")
    ihdr_len, ihdr_type = struct.unpack_from(">I4s", header, 8)
    if ihdr_type != b"IHDR" or ihdr_len != 13:
        raise ValueError(f"{png_path}: expected 13-byte IHDR chunk first")
    width, height, bit_depth, color_type = struct.unpack_from(">IIBB", header, 16)
    if (width, height) not in ORBITAL_SURFACE_VALID_SIZES:
        raise ValueError(
            f"{png_path}: dimensions {width}x{height} not in allowed sizes "
            f"{sorted(ORBITAL_SURFACE_VALID_SIZES)}"
        )
    if color_type not in (2, 6):
        raise ValueError(
            f"{png_path}: PNG color_type={color_type} must be RGB (2) or RGBA (6) linear mask"
        )
    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
    }


def stage_orbital_environment_assets(
    env_dir: pathlib.Path,
    arena_out_dir: pathlib.Path,
    bounds_manifest: dict[str, Any],
) -> dict[str, Any]:
    """Stage the 6 allowlisted orbital/rock GLBs from orbital_meshes.zip and orbital_surface.png."""
    zip_path = env_dir / ORBITAL_MESHES_ZIP_NAME
    if not zip_path.exists():
        raise RuntimeError(f"Missing orbital meshes archive: {zip_path}")

    allowlist_set = set(ORBITAL_MESH_ALLOWLIST)
    staged_bytes: dict[str, bytes] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename
            if raw_name.startswith("/") or raw_name.startswith("\\") or ".." in pathlib.PurePosixPath(raw_name).parts:
                raise RuntimeError(f"{zip_path}: unsafe zip member path {raw_name!r}")
            if "/" in raw_name or "\\" in raw_name:
                base_name = pathlib.PurePosixPath(raw_name.replace("\\", "/")).name
                if base_name in allowlist_set:
                    raise RuntimeError(
                        f"{zip_path}: allowlisted member {base_name!r} must be at archive root, "
                        f"found nested at {raw_name!r}"
                    )
                continue
            if raw_name not in allowlist_set:
                continue
            if raw_name in staged_bytes:
                raise RuntimeError(f"{zip_path}: duplicate allowlist member {raw_name!r}")
            staged_bytes[raw_name] = zf.read(info)

    missing = [name for name in ORBITAL_MESH_ALLOWLIST if name not in staged_bytes]
    if missing:
        raise RuntimeError(f"{zip_path}: missing required orbital mesh(es): {missing}")

    arena_out_dir.mkdir(parents=True, exist_ok=True)
    for name in ORBITAL_MESH_ALLOWLIST:
        raw_glb = staged_bytes[name]
        gltf, bin_chunk = parse_glb_bytes(raw_glb, f"{zip_path}:{name}")
        min_v, max_v, max_radius_m, pivot_offset_m = validate_orbital_environment_mesh(name, gltf, bin_chunk)
        entry = make_bounds_entry(min_v, max_v)
        entry["max_radius_m"] = round(max_radius_m, 6)
        entry["pivot_offset_m"] = round(pivot_offset_m, 6)
        bounds_manifest["arena"][pathlib.Path(name).stem] = entry
        (arena_out_dir / name).write_bytes(raw_glb)

    png_path = env_dir / ORBITAL_SURFACE_PNG_NAME
    png_meta = validate_orbital_surface_png(png_path)
    shutil.copy2(png_path, arena_out_dir / ORBITAL_SURFACE_STAGED_NAME)
    bounds_manifest.setdefault("environment_textures", {})["T_orbital_surface"] = png_meta
    return png_meta


def make_bounds_entry(
    min_v: list[float], max_v: list[float], *, blender_axes: bool = False
) -> dict[str, Any]:
    if blender_axes:
        # Carriers are imported with yaw 0 (Interchange glTF -> UE = (x, z, y) * 100), which equals
        # UE local (Blender x, -Blender y, Blender z) for glTF (x, y, z) = (Blender x, z, -y):
        #   UE +X = +glTF X * 100 (bow), UE +Y = +glTF Z * 100, UE +Z = +glTF Y * 100
        ue_min = [min_v[0] * 100.0, min_v[2] * 100.0, min_v[1] * 100.0]
        ue_max = [max_v[0] * 100.0, max_v[2] * 100.0, max_v[1] * 100.0]
    else:
        # Target UE coordinate mapping (import yaw 90):
        #   UE +X = -glTF Z * 100
        #   UE +Y = +glTF X * 100
        #   UE +Z = +glTF Y * 100
        ue_min = [-max_v[2] * 100.0, min_v[0] * 100.0, min_v[1] * 100.0]
        ue_max = [-min_v[2] * 100.0, max_v[0] * 100.0, max_v[1] * 100.0]
    ue_origin = [(ue_min[i] + ue_max[i]) * 0.5 for i in range(3)]
    ue_extent = [(ue_max[i] - ue_min[i]) * 0.5 for i in range(3)]
    return {
        "gltf_min": [round(x, 6) for x in min_v],
        "gltf_max": [round(x, 6) for x in max_v],
        "ue_expected_min": [round(x, 4) for x in ue_min],
        "ue_expected_max": [round(x, 4) for x in ue_max],
        "ue_expected_origin": [round(x, 4) for x in ue_origin],
        "ue_expected_extent": [round(x, 4) for x in ue_extent],
    }


def validate_and_extract_vanguard_ship(
    filename: str, gltf: dict[str, Any], bin_chunk: bytes
) -> tuple[list[float], list[float], bytes]:
    """Validate an authored Vanguard ship GLB and extract its embedded VanguardSkin PNG."""
    for buf in gltf.get("buffers", []):
        if buf.get("uri"):
            raise ValueError(f"{filename}: external buffer URI not allowed ({buf['uri']!r})")
    images = gltf.get("images", [])
    for img in images:
        if img.get("uri") or "bufferView" not in img:
            raise ValueError(f"{filename}: images must be embedded in the GLB BIN chunk")

    materials = gltf.get("materials", [])
    mat_names = [mat.get("name") for mat in materials]
    if mat_names != list(VANGUARD_MATERIAL_SLOTS):
        raise ValueError(
            f"{filename}: expected exact material slots {list(VANGUARD_MATERIAL_SLOTS)}, got {mat_names}"
        )

    meshes = gltf.get("meshes", [])
    if not meshes:
        raise ValueError(f"{filename}: GLB has no meshes")
    used_materials: set[int] = set()
    for mesh_idx, mesh in enumerate(meshes):
        prims = mesh.get("primitives", [])
        if not prims:
            raise ValueError(f"{filename}: mesh {mesh_idx} has no primitives")
        for prim_idx, prim in enumerate(prims):
            attrs = prim.get("attributes", {})
            for req in ("POSITION", "COLOR_0"):
                if req not in attrs:
                    raise ValueError(
                        f"{filename}: mesh {mesh_idx} primitive {prim_idx} missing required attribute {req}"
                    )
            mat_idx = prim.get("material")
            if not isinstance(mat_idx, int) or mat_idx < 0 or mat_idx >= len(materials):
                raise ValueError(
                    f"{filename}: mesh {mesh_idx} primitive {prim_idx} has invalid material index {mat_idx!r}"
                )
            used_materials.add(mat_idx)
            if materials[mat_idx].get("name") == "VanguardSkin" and "TEXCOORD_0" not in attrs:
                raise ValueError(
                    f"{filename}: mesh {mesh_idx} primitive {prim_idx} (VanguardSkin) missing TEXCOORD_0"
                )

    if used_materials != set(range(len(VANGUARD_MATERIAL_SLOTS))):
        raise ValueError(
            f"{filename}: not all material slots are referenced by primitives "
            f"(used={sorted(used_materials)}, expected={list(range(len(VANGUARD_MATERIAL_SLOTS)))})"
        )

    base_tex = materials[0].get("pbrMetallicRoughness", {}).get("baseColorTexture")
    if not isinstance(base_tex, dict) or "index" not in base_tex:
        raise ValueError(f"{filename}: VanguardSkin material missing pbrMetallicRoughness.baseColorTexture")
    textures = gltf.get("textures", [])
    tex_idx = base_tex["index"]
    if not isinstance(tex_idx, int) or tex_idx < 0 or tex_idx >= len(textures):
        raise ValueError(f"{filename}: invalid baseColorTexture index {tex_idx!r}")
    img_idx = textures[tex_idx].get("source")
    if not isinstance(img_idx, int) or img_idx < 0 or img_idx >= len(images):
        raise ValueError(f"{filename}: invalid texture image source index {img_idx!r}")
    img = images[img_idx]
    if img.get("mimeType") != "image/png":
        raise ValueError(f"{filename}: expected embedded image/png, got {img.get('mimeType')!r}")

    bv = gltf["bufferViews"][img["bufferView"]]
    byte_offset = bv.get("byteOffset", 0)
    byte_length = bv["byteLength"]
    png_bytes = bin_chunk[byte_offset : byte_offset + byte_length]
    if len(png_bytes) != byte_length or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{filename}: invalid or truncated embedded PNG payload")

    min_v, max_v = compute_gltf_bounds(gltf, bin_chunk)
    extents = [max_v[i] - min_v[i] for i in range(3)]
    if min(extents) <= 0.0:
        raise ValueError(f"{filename}: degenerate bounds {extents}")
    return min_v, max_v, png_bytes


def validate_carrier_glb(
    filename: str, gltf: dict[str, Any], bin_chunk: bytes
) -> tuple[list[float], list[float], int, int]:
    """Validate an authored carrier GLB: self-contained, one identity mesh, PBR materials, bow on +X.

    Returns (min_v, max_v, primitive_count, material_count) in raw glTF metres (no rescale, no recentre).
    """
    if gltf.get("asset", {}).get("version") != "2.0":
        raise ValueError(f"{filename}: glTF asset.version must be 2.0")
    if gltf.get("extensionsRequired"):
        raise ValueError(f"{filename}: required extensions unsupported: {gltf['extensionsRequired']}")
    for buf in gltf.get("buffers", []):
        if buf.get("uri"):
            raise ValueError(f"{filename}: external buffer URI not allowed ({buf['uri']!r})")
    images = gltf.get("images", [])
    if not images:
        raise ValueError(f"{filename}: expected embedded PBR textures, found no images")
    for img in images:
        if img.get("uri") or "bufferView" not in img:
            raise ValueError(f"{filename}: images must be embedded in the GLB BIN chunk")

    meshes = gltf.get("meshes", [])
    if len(meshes) != 1:
        raise ValueError(f"{filename}: expected exactly 1 mesh, found {len(meshes)}")
    prims = meshes[0].get("primitives", [])
    if len(prims) < 2:
        raise ValueError(f"{filename}: expected multiple primitives, found {len(prims)}")
    materials = gltf.get("materials", [])
    used_materials: set[int] = set()
    for idx, prim in enumerate(prims):
        attrs = prim.get("attributes", {})
        for req in ("POSITION", "NORMAL", "TEXCOORD_0"):
            if req not in attrs:
                raise ValueError(f"{filename}: primitive {idx} missing required attribute {req}")
        mat_idx = prim.get("material")
        if mat_idx is None or "pbrMetallicRoughness" not in materials[mat_idx]:
            raise ValueError(f"{filename}: primitive {idx} needs a pbrMetallicRoughness material")
        used_materials.add(mat_idx)

    nodes = gltf.get("nodes", [])
    mesh_nodes = [n for n in nodes if "mesh" in n]
    if len(mesh_nodes) != 1:
        raise ValueError(f"{filename}: expected exactly 1 mesh node, found {len(mesh_nodes)}")
    for node in nodes:
        identity = (
            "matrix" not in node
            and all(abs(float(c)) == 0.0 for c in node.get("translation", [0, 0, 0]))
            and [float(c) for c in node.get("rotation", [0, 0, 0, 1])] == [0.0, 0.0, 0.0, 1.0]
            and [float(c) for c in node.get("scale", [1, 1, 1])] == [1.0, 1.0, 1.0]
        )
        if not identity:
            raise ValueError(f"{filename}: node {node.get('name')!r} must have identity transform")

    min_v, max_v = compute_gltf_bounds(gltf, bin_chunk)
    extents = [max_v[i] - min_v[i] for i in range(3)]
    if min(extents) <= 0.0:
        raise ValueError(f"{filename}: degenerate bounds {extents}")
    # glTF X == Blender X: the bow axis must be the carrier's length.
    if extents[0] <= max(extents[1], extents[2]):
        raise ValueError(f"{filename}: Blender X (bow axis) must be the longest dimension, got {extents}")
    return min_v, max_v, len(prims), len(used_materials)


def _read_index_accessor(
    gltf: dict[str, Any], bin_chunk: bytes | bytearray, accessor_idx: int
) -> tuple[list[int], int]:
    acc = gltf["accessors"][accessor_idx]
    ctype = acc["componentType"]
    fmt = {5121: "B", 5123: "H", 5125: "I"}.get(ctype)
    if fmt is None:
        raise ValueError(f"Unsupported index componentType {ctype} on accessor {accessor_idx}")
    bv = gltf["bufferViews"][acc["bufferView"]]
    offset = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    count = acc["count"]
    return list(struct.unpack_from(f"<{count}{fmt}", bin_chunk, offset)), ctype


def _referenced_x_extent(
    gltf: dict[str, Any], bin_chunk: bytes | bytearray
) -> tuple[float, float]:
    min_x, max_x = math.inf, -math.inf
    for prim in gltf["meshes"][0].get("primitives", []):
        pos_acc = prim.get("attributes", {}).get("POSITION")
        idx_acc = prim.get("indices")
        if pos_acc is None or idx_acc is None:
            continue
        verts = read_vec3_accessor(gltf, bytes(bin_chunk), pos_acc)
        indices, _ = _read_index_accessor(gltf, bin_chunk, idx_acc)
        for vi in set(indices):
            x = verts[vi][0]
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
    return min_x, max_x


def strip_carrier_baked_guns(
    filename: str, gltf: dict[str, Any], bin_chunk: bytes
) -> tuple[dict[str, Any], bytes]:
    """Remove baked static gun components inside battery AABBs before validation/staging.

    Removes only connected triangle components whose vertices are ALL inside a battery
    AABB, rebuilds the index bufferView/accessor with 4-byte padding and updated min/max,
    and asserts that the carrier's bow-axis (X) extent is unchanged.
    """
    batteries = CARRIER_BATTERY_STRIP_BOXES.get(filename)
    if not batteries:
        return gltf, bin_chunk

    before_min_x, before_max_x = _referenced_x_extent(gltf, bin_chunk)
    bin_buf = bytearray(bin_chunk)
    materials = gltf.get("materials", [])
    removed_tris_per_bat = {label: 0 for label, _, _ in batteries}
    removed_comps_per_bat = {label: 0 for label, _, _ in batteries}

    for prim_idx, prim in enumerate(gltf["meshes"][0].get("primitives", [])):
        mat_idx = prim.get("material")
        mat_name = materials[mat_idx].get("name", "") if mat_idx is not None else ""
        # Baked turrets live exclusively on the hull primitive; skip emissive window/bay strips.
        if not mat_name.endswith("_hull"):
            continue
        pos_acc = prim.get("attributes", {}).get("POSITION")
        idx_acc_idx = prim.get("indices")
        if pos_acc is None or idx_acc_idx is None:
            continue

        verts = read_vec3_accessor(gltf, bytes(bin_buf), pos_acc)
        indices, ctype = _read_index_accessor(gltf, bin_buf, idx_acc_idx)
        if len(indices) % 3 != 0:
            raise ValueError(f"{filename}: primitive {prim_idx} index count {len(indices)} not divisible by 3")

        # UE local metres: ue_x = gltf_x, ue_y = gltf_z, ue_z = gltf_y
        ue_verts = [(v[0], v[2], v[1]) for v in verts]
        parent = list(range(len(ue_verts)))

        def find(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        # Weld coincident vertices (1 cm) so split-normal faces of one turret piece stay connected.
        pos_map: dict[tuple[float, float, float], int] = {}
        for i, (vx, vy, vz) in enumerate(ue_verts):
            key = (round(vx, 2), round(vy, 2), round(vz, 2))
            prev = pos_map.get(key)
            if prev is not None:
                union(i, prev)
            else:
                pos_map[key] = i
        for t in range(0, len(indices), 3):
            union(indices[t], indices[t + 1])
            union(indices[t + 1], indices[t + 2])

        comp_tris: dict[int, list[int]] = {}
        for t in range(0, len(indices), 3):
            comp_tris.setdefault(find(indices[t]), []).append(t)

        drop_roots: set[int] = set()
        for root, tri_starts in comp_tris.items():
            comp_verts = {indices[t + k] for t in tri_starts for k in range(3)}
            for label, _, (x0, x1, y0, y1, z0, z1) in batteries:
                if all(
                    x0 <= ue_verts[vi][0] <= x1
                    and y0 <= ue_verts[vi][1] <= y1
                    and z0 <= ue_verts[vi][2] <= z1
                    for vi in comp_verts
                ):
                    drop_roots.add(root)
                    removed_tris_per_bat[label] += len(tri_starts)
                    removed_comps_per_bat[label] += 1
                    break

        if not drop_roots:
            continue

        kept_indices: list[int] = []
        for t in range(0, len(indices), 3):
            if find(indices[t]) not in drop_roots:
                kept_indices.extend((indices[t], indices[t + 1], indices[t + 2]))

        if not kept_indices:
            raise ValueError(f"{filename}: stripping baked guns left primitive {prim_idx} with 0 indices")

        fmt = {5121: "B", 5123: "H", 5125: "I"}[ctype]
        packed = struct.pack(f"<{len(kept_indices)}{fmt}", *kept_indices)

        pad_before = (-len(bin_buf)) % 4
        if pad_before:
            bin_buf.extend(b"\x00" * pad_before)
        new_byte_offset = len(bin_buf)
        bin_buf.extend(packed)
        pad_after = (-len(bin_buf)) % 4
        if pad_after:
            bin_buf.extend(b"\x00" * pad_after)

        new_bv_idx = len(gltf["bufferViews"])
        gltf["bufferViews"].append(
            {
                "buffer": 0,
                "byteOffset": new_byte_offset,
                "byteLength": len(packed),
                "target": 34963,
            }
        )
        acc = gltf["accessors"][idx_acc_idx]
        acc["bufferView"] = new_bv_idx
        acc["byteOffset"] = 0
        acc["count"] = len(kept_indices)
        acc["min"] = [min(kept_indices)]
        acc["max"] = [max(kept_indices)]

    gltf["buffers"][0]["byteLength"] = len(bin_buf)

    after_min_x, after_max_x = _referenced_x_extent(gltf, bin_buf)
    if abs(after_min_x - before_min_x) > 1e-4 or abs(after_max_x - before_max_x) > 1e-4:
        raise ValueError(
            f"{filename}: bow-axis X extent changed after gun strip: "
            f"({before_min_x:.3f}, {before_max_x:.3f}) -> ({after_min_x:.3f}, {after_max_x:.3f})"
        )

    for label, _, _ in batteries:
        print(
            f"  [strip_guns] {filename} {label}: "
            f"removed {removed_comps_per_bat[label]} components ({removed_tris_per_bat[label]} tris)"
        )
    return gltf, bytes(bin_buf)


def stage_carrier_assets(
    ships_dir: pathlib.Path,
    out_dir: pathlib.Path,
    bounds_manifest: dict[str, Any],
) -> None:
    """Stage authored carrier GLBs with baked main guns stripped; pivot and bow extent stay unchanged."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in CARRIER_GLB_NAMES:
        src = ships_dir / name
        if not src.is_file():
            raise RuntimeError(f"Missing carrier source asset: {src}")
        raw = src.read_bytes()
        gltf, bin_chunk = parse_glb_bytes(raw, str(src))
        gltf, bin_chunk = strip_carrier_baked_guns(name, gltf, bin_chunk)
        min_v, max_v, prim_count, material_count = validate_carrier_glb(name, gltf, bin_chunk)
        entry = make_bounds_entry(min_v, max_v, blender_axes=True)
        entry["primitive_count"] = prim_count
        entry["material_count"] = material_count
        entry["image_count"] = len(gltf["images"])
        bounds_manifest["carriers"][src.stem] = entry
        write_glb(out_dir / name, gltf, bin_chunk)


def convert_audio(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        FFMPEG_BIN,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-acodec",
        "pcm_s16le",
        "-ar",
        "44100",
        str(dst),
    ]
    subprocess.run(cmd, check=True)


def stage_sfx_assets(sfx_dir: pathlib.Path, out_dir: pathlib.Path) -> int:
    """Stage the exact 27 approved SFX WAVs from SourceAssets/Audio/SFX (hard-fail on missing or extra)."""
    if not sfx_dir.is_dir():
        raise RuntimeError(f"Missing SFX source directory: {sfx_dir}")
    found_files = sorted(sfx_dir.glob("*.wav"))
    found_names = {p.name for p in found_files}
    if found_names != EXPECTED_SFX_WAV_NAMES:
        missing = sorted(EXPECTED_SFX_WAV_NAMES - found_names)
        extra = sorted(found_names - EXPECTED_SFX_WAV_NAMES)
        raise RuntimeError(
            f"SFX source set mismatch in {sfx_dir}: missing={missing}, extra={extra}"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    for src in found_files:
        shutil.copy2(src, out_dir / src.name)
    return len(found_files)


def main() -> int:
    if not FFMPEG_BIN or not pathlib.Path(FFMPEG_BIN).exists():
        print("ERROR: ffmpeg not found on PATH", file=sys.stderr)
        return 1

    if PREPARED_ROOT.exists():
        shutil.rmtree(PREPARED_ROOT)
    for sub in ("Ships", "Arena", "Carriers", "Music", "SFX"):
        (PREPARED_ROOT / sub).mkdir(parents=True, exist_ok=True)

    bounds_manifest: dict[str, dict[str, Any]] = {"ships": {}, "arena": {}, "carriers": {}}

    # 1. Ship GLBs (retain 9-source validation; override 4 Vanguard ships from SourceAssets unchanged at scale 1)
    ship_glbs = sorted((GODOT_DEMO / "models").glob("*.glb"))
    if len(ship_glbs) != 9:
        raise RuntimeError(f"Expected 9 ship GLBs, found {len(ship_glbs)}")
    vanguard_panels_png: bytes | None = None
    vanguard_panels_source: str | None = None
    seen_vanguard: set[str] = set()
    for src in ship_glbs:
        if src.stem in VANGUARD_SHIP_STEM_SET:
            vanguard_src = SOURCE_ASSETS_SHIPS / f"{src.stem}.glb"
            if not vanguard_src.exists():
                raise RuntimeError(f"Missing Vanguard source asset: {vanguard_src}")
            raw_bytes = vanguard_src.read_bytes()
            gltf, bin_chunk = parse_glb_bytes(raw_bytes, str(vanguard_src))
            min_v, max_v, png_bytes = validate_and_extract_vanguard_ship(
                vanguard_src.name, gltf, bin_chunk
            )
            if vanguard_panels_png is None:
                vanguard_panels_png = png_bytes
                vanguard_panels_source = vanguard_src.name
            elif png_bytes != vanguard_panels_png:
                raise RuntimeError(
                    f"Embedded Vanguard panels PNG mismatch between "
                    f"{vanguard_panels_source} and {vanguard_src.name}"
                )
            entry = make_bounds_entry(min_v, max_v)
            entry["vanguard"] = True
            bounds_manifest["ships"][src.stem] = entry
            (PREPARED_ROOT / "Ships" / f"{src.stem}.glb").write_bytes(raw_bytes)
            seen_vanguard.add(src.stem)
            continue

        gltf, bin_chunk = parse_glb(src)
        patch_ship_gltf(gltf)
        min_v, max_v = compute_gltf_bounds(gltf, bin_chunk)
        bounds_manifest["ships"][src.stem] = make_bounds_entry(min_v, max_v)
        write_glb(PREPARED_ROOT / "Ships" / src.name, gltf, bin_chunk)

    if seen_vanguard != VANGUARD_SHIP_STEM_SET or vanguard_panels_png is None:
        missing_vanguard = sorted(VANGUARD_SHIP_STEM_SET - seen_vanguard)
        raise RuntimeError(f"Missing expected Vanguard ship(s) in ship list: {missing_vanguard}")
    (PREPARED_ROOT / VANGUARD_PANELS_TEXTURE_NAME).write_bytes(vanguard_panels_png)

    # 1b. Viper 3D Cockpit GLB (1:1 around SOCKET_Pilot_Eye, opaque canopy bubble excluded)
    cockpit_src = SOURCE_ASSETS_SHIPS / "vanguard_viper_cockpit.glb"
    if not cockpit_src.exists():
        raise RuntimeError(f"Missing Viper cockpit source asset: {cockpit_src}")
    cockpit_gltf, cockpit_bin = parse_glb(cockpit_src)
    eye_pos = find_node_world_position(cockpit_gltf, COCKPIT_EYE_SOCKET)
    exclude_opaque_material_nodes(cockpit_gltf, COCKPIT_OPAQUE_CANOPY_MATERIAL)
    wrap_scene_roots(
        cockpit_gltf,
        "PopgunCockpitImportRoot",
        translation=[-eye_pos[0], -eye_pos[1], -eye_pos[2]],
    )
    cockpit_min, cockpit_max = compute_gltf_bounds(cockpit_gltf, cockpit_bin)
    bounds_manifest["ships"]["vanguard_viper_cockpit"] = make_bounds_entry(cockpit_min, cockpit_max)
    write_glb(PREPARED_ROOT / "Ships" / "vanguard_viper_cockpit.glb", cockpit_gltf, cockpit_bin)

    # 2. Arena GLBs (preserve non-rock Godot props; replace Unreal arena rocks + add orbital_planet from SourceAssets)
    arena_glbs = sorted((GODOT_DEMO / "models" / "arena").glob("*.glb"))
    if not arena_glbs:
        raise RuntimeError("No arena GLBs found")
    for src in arena_glbs:
        if src.stem in ORBITAL_ROCK_STEMS:
            continue
        gltf, bin_chunk = parse_glb(src)
        patch_arena_gltf(gltf)
        min_v, max_v = compute_gltf_bounds(gltf, bin_chunk)
        bounds_manifest["arena"][src.stem] = make_bounds_entry(min_v, max_v)
        write_glb(PREPARED_ROOT / "Arena" / src.name, gltf, bin_chunk)

    stage_orbital_environment_assets(SOURCE_ASSETS_ENV, PREPARED_ROOT / "Arena", bounds_manifest)

    stage_carrier_assets(SOURCE_ASSETS_SHIPS, PREPARED_ROOT / "Carriers", bounds_manifest)

    bounds_path = PREPARED_ROOT / "expected_bounds.json"
    bounds_path.write_text(json.dumps(bounds_manifest, indent=2) + "\n", encoding="utf-8")

    # 3. Music MP3 -> WAV
    audio_dir = GODOT_DEMO / "audio"
    music_count = 0
    for prefix, target_stem in MUSIC_PREFIX_MAP:
        matches = sorted(audio_dir.glob(f"{prefix}*.mp3"))
        if len(matches) != 1:
            raise RuntimeError(f"Expected 1 music mp3 matching {prefix}*, found {matches}")
        convert_audio(matches[0], PREPARED_ROOT / "Music" / f"{target_stem}.wav")
        music_count += 1

    # 4. SFX WAVs from SourceAssets/Audio/SFX (exact 27-file set)
    sfx_count = stage_sfx_assets(SOURCE_ASSETS_SFX, PREPARED_ROOT / "SFX")

    print(
        f"Prepared {len(bounds_manifest['ships'])} ship/cockpit meshes, {len(arena_glbs)} arena props, "
        f"{len(CARRIER_GLB_NAMES)} carriers, {music_count} music tracks, {sfx_count} SFX -> {PREPARED_ROOT}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
