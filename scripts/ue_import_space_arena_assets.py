"""Stage 2: Import prepared SpaceArena assets into UE 5.9 and build custom materials.

Executed inside headless UnrealEditor-Cmd:
    UnrealEditor-Cmd "<repo>/unreal/SpaceArena/SpaceArena.uproject" \
        -NullRHI -NoSplash -Unattended -NoSound \
        -ExecutePythonScript="<repo>/scripts/ue_import_space_arena_assets.py"
"""

from __future__ import annotations

import json
import pathlib
import sys
import traceback
from typing import Any

import unreal

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PREPARED_ROOT = REPO_ROOT / "Intermediate" / "PreparedAssets"
MANIFEST_OUT = REPO_ROOT / "Intermediate" / "imported_assets_manifest.json"

LOOPING_AUDIO_NAMES = {
    "SW_music_01",
    "SW_music_02",
    "SW_music_03",
    "SW_music_04",
    "SW_music_05",
    "SW_engine_hum_loop",
    "SW_engine_drive_loop",
    "SW_boost_loop",
}

BOUNDS_TOLERANCE_CM = 0.75
IMPORT_OFFSET_YAW_DEG = 90.0
# Carriers are authored Blender +X bow; Interchange already maps glTF to UE (x, z, y), so no yaw offset.
CARRIER_IMPORT_YAW_DEG = 0.0
EXPECTED_VANGUARD_SHIP_COUNT = 4
VANGUARD_MATERIAL_SLOTS: tuple[str, ...] = ("VanguardSkin", "VanguardMetal", "VanguardLight")


def log(msg: str) -> None:
    unreal.log(f"[SpaceArenaImport] {msg}")


def log_err(msg: str) -> None:
    unreal.log_error(f"[SpaceArenaImport] {msg}")


def clean_content_dirs() -> None:
    for path in ("/Game/Models", "/Game/Audio", "/Game/Materials"):
        if unreal.EditorAssetLibrary.does_directory_exist(path):
            log(f"Cleaning existing directory {path}")
            unreal.EditorAssetLibrary.delete_directory(path)


def make_interchange_pipeline(
    yaw_deg: float,
    allow_non_power_of_two_textures: bool = False,
) -> unreal.InterchangeGenericAssetsPipeline:
    pipeline = unreal.InterchangeGenericAssetsPipeline()
    rot = unreal.Rotator()
    rot.pitch = 0.0
    rot.yaw = yaw_deg
    rot.roll = 0.0
    pipeline.set_editor_property("import_offset_rotation", rot)

    material_pipeline = pipeline.get_editor_property("material_pipeline")
    if allow_non_power_of_two_textures:
        texture_pipeline = material_pipeline.get_editor_property("texture_pipeline")
        texture_pipeline.set_editor_property("allow_non_power_of_two", True)

    mesh_pipeline = pipeline.get_editor_property("mesh_pipeline")
    mesh_pipeline.set_editor_property("build_nanite", False)
    mesh_pipeline.set_editor_property(
        "combine_static_meshes_behavior",
        unreal.InterchangeCombineStaticMeshesBehavior.ALL,
    )
    return pipeline


def import_glb(
    glb_path: pathlib.Path,
    category: str,
    pipeline: unreal.InterchangeGenericAssetsPipeline,
) -> tuple[str, unreal.StaticMesh]:
    stem = glb_path.stem
    pkg_dir = f"/Game/Models/{category}/{stem}_Pkg"
    final_mesh_path = f"/Game/Models/{category}/SM_{stem}"

    im = unreal.InterchangeManager.get_interchange_manager_scripted()
    source_data = unreal.InterchangeManager.create_source_data(str(glb_path))
    params = unreal.ImportAssetParameters()
    params.is_automated = True
    params.replace_existing = True
    params.override_pipelines = [unreal.SoftObjectPath(pipeline.get_path_name())]

    ok = im.import_asset(pkg_dir, source_data, params)
    if not ok:
        raise RuntimeError(f"Interchange import_asset failed for {glb_path}")

    assets = unreal.EditorAssetLibrary.list_assets(pkg_dir, recursive=True, include_folder=False)
    static_meshes: list[tuple[str, unreal.StaticMesh]] = []
    for asset_path in assets:
        obj = unreal.EditorAssetLibrary.load_asset(asset_path)
        if isinstance(obj, unreal.StaticMesh):
            static_meshes.append((asset_path, obj))

    if len(static_meshes) != 1:
        raise RuntimeError(
            f"Expected 1 combined StaticMesh for {glb_path.name} in {pkg_dir}, "
            f"found {len(static_meshes)}: {[p for p, _ in static_meshes]}"
        )

    src_mesh_path, _ = static_meshes[0]
    if not unreal.EditorAssetLibrary.rename_asset(src_mesh_path, final_mesh_path):
        raise RuntimeError(f"Failed to move StaticMesh {src_mesh_path} -> {final_mesh_path}")

    mesh = unreal.EditorAssetLibrary.load_asset(final_mesh_path)
    if not isinstance(mesh, unreal.StaticMesh):
        raise RuntimeError(f"Loaded asset at {final_mesh_path} is not a StaticMesh")

    nanite_settings = mesh.get_editor_property("nanite_settings")
    if getattr(nanite_settings, "enabled", False):
        raise RuntimeError(f"Nanite remained enabled on imported StaticMesh {final_mesh_path}")

    # Save the moved mesh and its package assets.
    unreal.EditorAssetLibrary.save_loaded_asset(mesh, only_if_is_dirty=False)
    for asset_path in unreal.EditorAssetLibrary.list_assets(pkg_dir, recursive=True, include_folder=False):
        obj = unreal.EditorAssetLibrary.load_asset(asset_path)
        if obj is not None:
            unreal.EditorAssetLibrary.save_loaded_asset(obj, only_if_is_dirty=False)

    return final_mesh_path, mesh


def verify_mesh_bounds(
    name: str,
    mesh: unreal.StaticMesh,
    expected: dict[str, Any],
) -> dict[str, Any]:
    bounds = mesh.get_bounds()
    act_origin = [round(bounds.origin.x, 4), round(bounds.origin.y, 4), round(bounds.origin.z, 4)]
    act_extent = [round(bounds.box_extent.x, 4), round(bounds.box_extent.y, 4), round(bounds.box_extent.z, 4)]
    exp_origin = expected["ue_expected_origin"]
    exp_extent = expected["ue_expected_extent"]

    origin_err = [abs(act_origin[i] - exp_origin[i]) for i in range(3)]
    extent_err = [abs(act_extent[i] - exp_extent[i]) for i in range(3)]
    max_err = max(origin_err + extent_err)

    log(
        f"  {name:26s} origin={act_origin} (exp {exp_origin}) "
        f"extent={act_extent} (exp {exp_extent}) max_err={max_err:.3f}cm"
    )
    return {
        "origin": act_origin,
        "extent": act_extent,
        "expected_origin": exp_origin,
        "expected_extent": exp_extent,
        "max_error_cm": round(max_err, 4),
        "ok": max_err <= BOUNDS_TOLERANCE_CM,
    }


def verify_carrier_materials(
    name: str,
    mesh: unreal.StaticMesh,
    expected: dict[str, Any],
) -> dict[str, Any]:
    """Check the imported mesh kept its authored standard materials and embedded textures."""
    slots = list(mesh.get_editor_property("static_materials"))
    material_paths = []
    for slot in slots:
        mat = slot.get_editor_property("material_interface")
        material_paths.append(mat.get_path_name() if mat is not None else "")
    pkg_dir = f"/Game/Models/Arena/{name}_Pkg"
    textures = [
        obj
        for obj in (
            unreal.EditorAssetLibrary.load_asset(p)
            for p in unreal.EditorAssetLibrary.list_assets(pkg_dir, recursive=True, include_folder=False)
        )
        if isinstance(obj, unreal.Texture2D)
    ]
    for tex in textures:
        # Non-power-of-two imports default to no mips, which shimmers on 6144px maps viewed at distance.
        tex.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
        unreal.EditorAssetLibrary.save_loaded_asset(tex, only_if_is_dirty=False)
    texture_count = len(textures)
    texture_info = [
        {
            "path": t.get_path_name(),
            "size": [t.blueprint_get_size_x(), t.blueprint_get_size_y()],
            "mip_gen_settings": str(t.get_editor_property("mip_gen_settings")),
        }
        for t in textures
    ]
    problems = []
    if len(slots) != expected["material_count"]:
        problems.append(f"material slots {len(slots)} != {expected['material_count']}")
    bad_paths = [p for p in material_paths if not p or p.startswith("/Engine/")]
    if bad_paths:
        problems.append(f"null/engine default materials {bad_paths}")
    if texture_count != expected["image_count"]:
        problems.append(f"imported textures {texture_count} != embedded images {expected['image_count']}")
    ok = not problems
    log(f"  {name:26s} material_slots={len(slots)} (exp {expected['material_count']}) textures={texture_count} {material_paths}")
    return {
        "material_paths": material_paths,
        "texture_count": texture_count,
        "textures": texture_info,
        "problems": problems,
        "materials_ok": ok,
    }


def import_audio_dir(src_dir: pathlib.Path, dest_game_dir: str) -> list[dict[str, Any]]:
    wavs = sorted(src_dir.glob("*.wav"))
    if not wavs:
        raise RuntimeError(f"No WAV files found in {src_dir}")

    tasks: list[unreal.AssetImportTask] = []
    for wav in wavs:
        task = unreal.AssetImportTask()
        task.filename = str(wav)
        task.destination_path = dest_game_dir
        task.destination_name = wav.stem
        task.replace_existing = True
        task.automated = True
        task.save = True
        tasks.append(task)

    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)

    results: list[dict[str, Any]] = []
    for wav in wavs:
        asset_path = f"{dest_game_dir}/{wav.stem}"
        sw = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not isinstance(sw, unreal.SoundWave):
            raise RuntimeError(f"Failed to load imported SoundWave at {asset_path}")

        is_loop = wav.stem in LOOPING_AUDIO_NAMES
        if is_loop:
            sw.set_editor_property("looping", True)
            virt_cls = type(sw.get_editor_property("virtualization_mode"))
            sw.set_editor_property("virtualization_mode", virt_cls.PLAY_WHEN_SILENT)
            unreal.EditorAssetLibrary.save_loaded_asset(sw, only_if_is_dirty=False)

        results.append(
            {
                "name": wav.stem,
                "object_path": f"{asset_path}.{wav.stem}",
                "looping": bool(sw.get_editor_property("looping")),
                "duration_sec": round(float(sw.get_editor_property("duration")), 3),
            }
        )
    return results


def import_linear_mask_texture(
    png_path: pathlib.Path,
    dest_game_dir: str,
    asset_name: str,
) -> tuple[unreal.Texture2D, dict[str, Any]]:
    if not png_path.exists():
        raise RuntimeError(f"Missing linear mask texture: {png_path}")

    task = unreal.AssetImportTask()
    task.filename = str(png_path)
    task.destination_path = dest_game_dir
    task.destination_name = asset_name
    task.replace_existing = True
    task.automated = True
    task.save = False
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

    asset_path = f"{dest_game_dir}/{asset_name}"
    tex = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not isinstance(tex, unreal.Texture2D):
        raise RuntimeError(f"Failed to load imported Texture2D at {asset_path}")

    tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
    tex.set_editor_property("srgb", False)
    tex.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
    tex.set_editor_property("address_x", unreal.TextureAddress.TA_WRAP)
    tex.set_editor_property("address_y", unreal.TextureAddress.TA_CLAMP)
    if hasattr(tex, "post_edit_change"):
        tex.post_edit_change()
    unreal.EditorAssetLibrary.save_loaded_asset(tex, only_if_is_dirty=False)

    info = {
        "object_path": f"{asset_path}.{asset_name}",
        "compression_settings": "TC_MASKS",
        "srgb": bool(tex.get_editor_property("srgb")),
        "address_x": "TA_WRAP",
        "address_y": "TA_CLAMP",
    }
    return tex, info


def import_srgb_texture(
    png_path: pathlib.Path,
    dest_game_dir: str,
    asset_name: str,
) -> tuple[unreal.Texture2D, dict[str, Any]]:
    if not png_path.exists():
        raise RuntimeError(f"Missing sRGB texture: {png_path}")

    task = unreal.AssetImportTask()
    task.filename = str(png_path)
    task.destination_path = dest_game_dir
    task.destination_name = asset_name
    task.replace_existing = True
    task.automated = True
    task.save = False
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

    asset_path = f"{dest_game_dir}/{asset_name}"
    tex = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not isinstance(tex, unreal.Texture2D):
        raise RuntimeError(f"Failed to load imported Texture2D at {asset_path}")

    tex.set_editor_property("srgb", True)
    tex.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
    tex.set_editor_property("address_x", unreal.TextureAddress.TA_WRAP)
    tex.set_editor_property("address_y", unreal.TextureAddress.TA_WRAP)
    if hasattr(tex, "post_edit_change"):
        tex.post_edit_change()
    if not unreal.EditorAssetLibrary.save_loaded_asset(tex, only_if_is_dirty=False):
        raise RuntimeError(f"Failed to save imported Texture2D at {asset_path}")

    info = {
        "object_path": f"{asset_path}.{asset_name}",
        "srgb": bool(tex.get_editor_property("srgb")),
        "address_x": "TA_WRAP",
        "address_y": "TA_WRAP",
    }
    return tex, info


def make_constant(
    mat: unreal.Material,
    value: float,
    x: int,
    y: int,
) -> unreal.MaterialExpressionConstant:
    expr = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionConstant, x, y
    )
    expr.set_editor_property("r", value)
    return expr


def build_vanguard_materials(
    vanguard_panels_tex: unreal.Texture2D,
) -> tuple[dict[str, unreal.Material], dict[str, str]]:
    mel = unreal.MaterialEditingLibrary
    mats_by_slot: dict[str, unreal.Material] = {}
    paths_by_name: dict[str, str] = {}

    for slot_name, kind in (
        ("VanguardSkin", "skin"),
        ("VanguardMetal", "metal"),
        ("VanguardLight", "light"),
    ):
        mat_name = f"M_{slot_name}"
        m = create_material_asset(mat_name)
        m.set_editor_property("two_sided", True)
        links: list[bool] = []
        if kind == "light":
            m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
            vc = mel.create_material_expression(m, unreal.MaterialExpressionVertexColor, -600, 0)
            em_k = make_constant(m, 1.4, -600, 260)
            em = make_multiply(m, vc, em_k, -270, 0)
            links.append(mel.connect_material_property(em, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR))
        else:
            c: unreal.MaterialExpression = mel.create_material_expression(
                m, unreal.MaterialExpressionVertexColor, -1090, 0
            )
            if kind == "skin":
                tex_sample = mel.create_material_expression(
                    m, unreal.MaterialExpressionTextureSample, -1090, 300
                )
                tex_sample.set_editor_property("texture", vanguard_panels_tex)
                c = make_multiply(m, c, tex_sample, -750, 0)
            met = make_constant(m, 0.38 if kind == "skin" else 0.78, -225, 180)
            rgh = make_constant(m, 0.38 if kind == "skin" else 0.19, -225, 300)
            em_k = make_constant(m, 0.055, -720, 410)
            em = make_multiply(m, c, em_k, -235, 440)
            links += [
                mel.connect_material_property(c, "", unreal.MaterialProperty.MP_BASE_COLOR),
                mel.connect_material_property(met, "", unreal.MaterialProperty.MP_METALLIC),
                mel.connect_material_property(rgh, "", unreal.MaterialProperty.MP_ROUGHNESS),
                mel.connect_material_property(em, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR),
            ]
        if not all(links):
            raise RuntimeError(f"{mat_name}: {links.count(False)} material pin connection(s) failed")
        paths_by_name[mat_name] = finalize_material(m)
        mats_by_slot[slot_name] = m

    return mats_by_slot, paths_by_name


def assign_and_verify_vanguard_materials(
    name: str,
    mesh: unreal.StaticMesh,
    vanguard_materials: dict[str, unreal.Material],
) -> dict[str, Any]:
    """Assign exact VanguardSkin/VanguardMetal/VanguardLight slots, verify, and save."""
    slots = list(mesh.get_editor_property("static_materials"))
    slot_names = [str(s.get_editor_property("material_slot_name")) for s in slots]
    problems: list[str] = []

    expected_slot_set = set(VANGUARD_MATERIAL_SLOTS)
    if len(slots) != len(VANGUARD_MATERIAL_SLOTS) or set(slot_names) != expected_slot_set:
        problems.append(f"material slots {slot_names} != exact {list(VANGUARD_MATERIAL_SLOTS)}")
    else:
        for idx, slot_name in enumerate(slot_names):
            mesh.set_material(idx, vanguard_materials[slot_name])
        if not unreal.EditorAssetLibrary.save_loaded_asset(mesh, only_if_is_dirty=False):
            problems.append("failed to save StaticMesh after assigning Vanguard materials")

    verified_slots = list(mesh.get_editor_property("static_materials"))
    material_paths: list[str] = []
    for idx, slot in enumerate(verified_slots):
        slot_name = str(slot.get_editor_property("material_slot_name"))
        mat = slot.get_editor_property("material_interface")
        mat_path = mat.get_path_name() if mat is not None else ""
        material_paths.append(mat_path)
        expected_mat = vanguard_materials.get(slot_name)
        if expected_mat is not None and mat_path != expected_mat.get_path_name():
            problems.append(
                f"slot {idx} ({slot_name}) material {mat_path!r} != {expected_mat.get_path_name()!r}"
            )

    pkg_dir = f"/Game/Models/Ships/{name}_Pkg"
    stray_assets = (
        unreal.EditorAssetLibrary.list_assets(pkg_dir, recursive=True, include_folder=False)
        if unreal.EditorAssetLibrary.does_directory_exist(pkg_dir)
        else []
    )
    if stray_assets:
        problems.append(f"unexpected auto-imported assets in {pkg_dir}: {stray_assets}")

    log(f"  {name:26s} vanguard_slots={slot_names} materials={material_paths}")
    return {
        "material_slots": slot_names,
        "material_paths": material_paths,
        "problems": problems,
        "materials_ok": not problems,
    }


def create_material_asset(name: str) -> unreal.Material:
    asset_tools = unreal.AssetToolsHelpers.get_asset_tools()
    mat = asset_tools.create_asset(
        name, "/Game/Materials", unreal.Material, unreal.MaterialFactoryNew()
    )
    if not isinstance(mat, unreal.Material):
        raise RuntimeError(f"Failed to create Material /Game/Materials/{name}")
    return mat


def make_vec_param(
    mat: unreal.Material,
    param_name: str,
    rgba: tuple[float, float, float, float],
    x: int,
    y: int,
) -> unreal.MaterialExpressionVectorParameter:
    expr = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionVectorParameter, x, y
    )
    expr.set_editor_property("parameter_name", param_name)
    expr.set_editor_property("default_value", unreal.LinearColor(*rgba))
    return expr


def make_scalar_param(
    mat: unreal.Material,
    param_name: str,
    value: float,
    x: int,
    y: int,
) -> unreal.MaterialExpressionScalarParameter:
    expr = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionScalarParameter, x, y
    )
    expr.set_editor_property("parameter_name", param_name)
    expr.set_editor_property("default_value", value)
    return expr


def make_multiply(
    mat: unreal.Material,
    a: unreal.MaterialExpression,
    b: unreal.MaterialExpression,
    x: int,
    y: int,
) -> unreal.MaterialExpressionMultiply:
    mul = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionMultiply, x, y
    )
    unreal.MaterialEditingLibrary.connect_material_expressions(a, "", mul, "A")
    unreal.MaterialEditingLibrary.connect_material_expressions(b, "", mul, "B")
    return mul


def make_custom_node(
    mat: unreal.Material,
    code: str,
    output_type: unreal.CustomMaterialOutputType,
    input_names: list[str],
    x: int,
    y: int,
) -> unreal.MaterialExpressionCustom:
    custom = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionCustom, x, y
    )
    custom.set_editor_property("code", code)
    custom.set_editor_property("output_type", output_type)
    custom_inputs = []
    for inp_name in input_names:
        ci = unreal.CustomInput()
        ci.set_editor_property("input_name", inp_name)
        custom_inputs.append(ci)
    custom.set_editor_property("inputs", custom_inputs)
    return custom


def finalize_material(mat: unreal.Material) -> str:
    unreal.MaterialEditingLibrary.set_base_material_usage(
        mat, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES, True
    )
    unreal.MaterialEditingLibrary.layout_material_expressions(mat)
    try:
        unreal.MaterialEditingLibrary.recompile_material(mat)
    except RuntimeError as exc:
        if "no renderer" in str(exc).lower():
            log(f"  Skipping shader recompile under -NullRHI for {mat.get_name()} (graph saved)")
        else:
            raise
    unreal.EditorAssetLibrary.save_loaded_asset(mat, only_if_is_dirty=False)
    return mat.get_path_name()


def build_materials(orbital_surface_tex: unreal.Texture2D) -> dict[str, str]:
    mel = unreal.MaterialEditingLibrary
    created: dict[str, str] = {}

    # 1. M_UnlitEmissive
    m1 = create_material_asset("M_UnlitEmissive")
    m1.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m1.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)
    c1 = make_vec_param(m1, "Color", (1.0, 1.0, 1.0, 1.0), -400, -100)
    g1 = make_scalar_param(m1, "Glow", 4.0, -400, 100)
    em1 = make_multiply(m1, c1, g1, -180, 0)
    mel.connect_material_property(em1, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_UnlitEmissive"] = finalize_material(m1)

    # 2. M_AdditiveGlow
    m2 = create_material_asset("M_AdditiveGlow")
    m2.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m2.set_editor_property("blend_mode", unreal.BlendMode.BLEND_ADDITIVE)
    m2.set_editor_property("two_sided", True)
    c2 = make_vec_param(m2, "Color", (1.0, 1.0, 1.0, 1.0), -450, -120)
    i2 = make_scalar_param(m2, "Intensity", 2.0, -450, 40)
    vn2 = mel.create_material_expression(m2, unreal.MaterialExpressionVertexNormalWS, -700, 140)
    cv2 = mel.create_material_expression(m2, unreal.MaterialExpressionCameraVectorWS, -700, 260)
    soft2 = make_custom_node(
        m2,
        "return pow(saturate(abs(dot(normalize(WorldNormal), normalize(CameraVec)))), 2.0);",
        unreal.CustomMaterialOutputType.CMOT_FLOAT1,
        ["WorldNormal", "CameraVec"],
        -450,
        180,
    )
    mel.connect_material_expressions(vn2, "", soft2, "WorldNormal")
    mel.connect_material_expressions(cv2, "", soft2, "CameraVec")
    ci2 = make_multiply(m2, c2, i2, -240, -40)
    em2 = make_multiply(m2, ci2, soft2, -90, 40)
    mel.connect_material_property(em2, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_AdditiveGlow"] = finalize_material(m2)

    # 3. M_HollowRing
    m3 = create_material_asset("M_HollowRing")
    m3.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m3.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    m3.set_editor_property("two_sided", True)

    uv3 = mel.create_material_expression(m3, unreal.MaterialExpressionTextureCoordinate, -700, -250)
    p_inner = make_scalar_param(m3, "InnerRadius", 0.52, -700, -150)
    p_outer = make_scalar_param(m3, "OuterRadius", 0.98, -700, -50)
    p_gap_c = make_scalar_param(m3, "GapCenter", 0.76, -700, 50)
    p_gap_hw = make_scalar_param(m3, "GapHalfWidth", 0.0, -700, 150)
    p_soft = make_scalar_param(m3, "EdgeSoftness", 0.035, -700, 250)

    ring_hlsl = """
float2 p = (UV - 0.5) * 2.0;
float r = length(p);
float ring = smoothstep(InnerRadius - EdgeSoftness, InnerRadius + EdgeSoftness, r)
           * (1.0 - smoothstep(OuterRadius - EdgeSoftness, OuterRadius + EdgeSoftness, r));
if (GapHalfWidth > 0.0001) {
    float gap = smoothstep(GapCenter - GapHalfWidth - 0.015, GapCenter - GapHalfWidth, r)
              * (1.0 - smoothstep(GapCenter + GapHalfWidth, GapCenter + GapHalfWidth + 0.015, r));
    ring *= (1.0 - gap * 0.88);
}
float bands = 0.82 + 0.18 * sin(r * 42.0);
return saturate(ring * bands);
""".strip()

    ring_custom = make_custom_node(
        m3,
        ring_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT1,
        ["UV", "InnerRadius", "OuterRadius", "GapCenter", "GapHalfWidth", "EdgeSoftness"],
        -420,
        0,
    )
    mel.connect_material_expressions(uv3, "", ring_custom, "UV")
    mel.connect_material_expressions(p_inner, "", ring_custom, "InnerRadius")
    mel.connect_material_expressions(p_outer, "", ring_custom, "OuterRadius")
    mel.connect_material_expressions(p_gap_c, "", ring_custom, "GapCenter")
    mel.connect_material_expressions(p_gap_hw, "", ring_custom, "GapHalfWidth")
    mel.connect_material_expressions(p_soft, "", ring_custom, "EdgeSoftness")

    c3 = make_vec_param(m3, "Color", (0.25, 0.9, 1.0, 1.0), -420, -240)
    g3 = make_scalar_param(m3, "Glow", 3.5, -420, -120)
    o3 = make_scalar_param(m3, "Opacity", 0.85, -420, 220)

    cg3 = make_multiply(m3, c3, g3, -240, -180)
    em3 = make_multiply(m3, ring_custom, cg3, -100, -100)
    op3 = make_multiply(m3, ring_custom, o3, -100, 120)

    mel.connect_material_property(em3, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    mel.connect_material_property(op3, "", unreal.MaterialProperty.MP_OPACITY)
    created["M_HollowRing"] = finalize_material(m3)

    # 4. M_GasGiant
    m4 = create_material_asset("M_GasGiant")
    m4.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m4.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)

    vn4 = mel.create_material_expression(m4, unreal.MaterialExpressionVertexNormalWS, -700, -250)
    cv4 = mel.create_material_expression(m4, unreal.MaterialExpressionCameraVectorWS, -700, -150)
    sun4 = make_vec_param(m4, "SunDir", (0.888, 0.433, 0.156, 1.0), -700, -50)
    ca4 = make_vec_param(m4, "ColorA", (0.86, 0.64, 0.40, 1.0), -700, 70)
    cb4 = make_vec_param(m4, "ColorB", (0.52, 0.31, 0.19, 1.0), -700, 190)
    rim4 = make_vec_param(m4, "RimColor", (0.42, 0.68, 0.95, 1.0), -700, 310)

    gas_hlsl = """
#define GG_H31(P_V) frac((((frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).x+(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).y)*(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).z))
#define GG_NOISE3(OUT_N, P_IN) { \\
    float3 _gi = floor(P_IN); \\
    float3 _gf = frac(P_IN); \\
    _gf = _gf * _gf * (3.0 - 2.0 * _gf); \\
    float _n000 = GG_H31(_gi); \\
    float _n100 = GG_H31(_gi + float3(1.0, 0.0, 0.0)); \\
    float _n010 = GG_H31(_gi + float3(0.0, 1.0, 0.0)); \\
    float _n110 = GG_H31(_gi + float3(1.0, 1.0, 0.0)); \\
    float _n001 = GG_H31(_gi + float3(0.0, 0.0, 1.0)); \\
    float _n101 = GG_H31(_gi + float3(1.0, 0.0, 1.0)); \\
    float _n011 = GG_H31(_gi + float3(0.0, 1.0, 1.0)); \\
    float _n111 = GG_H31(_gi + float3(1.0, 1.0, 1.0)); \\
    OUT_N = lerp(lerp(lerp(_n000, _n100, _gf.x), lerp(_n010, _n110, _gf.x), _gf.y), \\
                 lerp(lerp(_n001, _n101, _gf.x), lerp(_n011, _n111, _gf.x), _gf.y), _gf.z); \\
}
float3 n = normalize(WorldNormal);
float3 v = normalize(CameraVec);
float3 s = normalize(SunDir.xyz);
float w1 = 0.0; float a1 = 0.5; float3 qp1 = n * float3(2.5, 2.5, 6.0);
for (int i = 0; i < 4; ++i) { float nv; GG_NOISE3(nv, qp1); w1 += a1 * nv; qp1 = qp1 * 2.1 + float3(5.3, 1.9, 8.7); a1 *= 0.5; }
float w2 = 0.0; float a2 = 0.5; float3 qp2 = n * float3(6.5, 6.5, 14.0) + w1 * 1.4;
for (int j = 0; j < 4; ++j) { float nv; GG_NOISE3(nv, qp2); w2 += a2 * nv; qp2 = qp2 * 2.1 + float3(5.3, 1.9, 8.7); a2 *= 0.5; }
#undef GG_NOISE3
#undef GG_H31
float lat = n.z + (w1 - 0.5) * 0.16 + (w2 - 0.5) * 0.05;
float b1 = 0.5 + 0.5 * sin(lat * 20.0 + w1 * 2.2);
float b2 = 0.5 + 0.5 * sin(lat * 42.0 - w2 * 3.0);
float3 midCol = lerp(ColorB.rgb, ColorA.rgb, 0.48) * float3(1.12, 0.94, 0.90);
float3 ochreCol = lerp(midCol, ColorA.rgb, 0.55) * float3(1.08, 0.92, 0.84);
float3 albedo = lerp(ColorB.rgb, midCol, smoothstep(0.15, 0.65, b1));
albedo = lerp(albedo, ochreCol, smoothstep(0.45, 0.85, b2));
albedo = lerp(albedo, ColorA.rgb, smoothstep(0.72, 0.96, b1 * 0.6 + b2 * 0.4));
float2 stormUv = float2(atan2(n.y, n.x) + 0.35, n.z + 0.18);
float stormD = length(float2(stormUv.x * 2.4, stormUv.y * 5.2));
float storm = 1.0 - smoothstep(0.08, 0.42, stormD);
float swirl = 0.5 + 0.5 * sin(stormD * 18.0 + w2 * 4.0);
albedo = lerp(albedo, lerp(ochreCol * float3(1.18, 0.82, 0.72), ColorA.rgb * 1.06, swirl), storm * 0.80);
float ndl = dot(n, s);
float lit = smoothstep(-0.18, 0.38, ndl);
float3 night = float3(0.030, 0.042, 0.095) + albedo * 0.07;
float3 color = lerp(night, albedo * float3(1.06, 1.0, 0.92), lit);
float fresnel = pow(1.0 - saturate(dot(n, v)), 3.4);
float sunRim = smoothstep(-0.25, 0.55, ndl);
color += lerp(RimColor.rgb, float3(1.0, 0.95, 0.84), sunRim) * fresnel * (0.22 + 0.95 * sunRim);
return color;
""".strip()

    gas_custom = make_custom_node(
        m4,
        gas_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["WorldNormal", "CameraVec", "SunDir", "ColorA", "ColorB", "RimColor"],
        -350,
        0,
    )
    mel.connect_material_expressions(vn4, "", gas_custom, "WorldNormal")
    mel.connect_material_expressions(cv4, "", gas_custom, "CameraVec")
    mel.connect_material_expressions(sun4, "", gas_custom, "SunDir")
    mel.connect_material_expressions(ca4, "", gas_custom, "ColorA")
    mel.connect_material_expressions(cb4, "", gas_custom, "ColorB")
    mel.connect_material_expressions(rim4, "", gas_custom, "RimColor")
    mel.connect_material_property(gas_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_GasGiant"] = finalize_material(m4)

    # 5. M_SpaceSky (1:1 port of Godot SKY_SHADER_CODE from space_backdrop.gd)
    m5 = create_material_asset("M_SpaceSky")
    m5.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m5.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)
    m5.set_editor_property("two_sided", True)

    cv5 = mel.create_material_expression(m5, unreal.MaterialExpressionCameraVectorWS, -700, -180)
    tm5 = mel.create_material_expression(m5, unreal.MaterialExpressionTime, -700, -60)
    sun5 = make_vec_param(m5, "SunDir", (0.620, 0.340, -0.707, 1.0), -700, 80)

    sky_hlsl = """
#define SK_H31(P_V) frac((((frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).x+(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).y)*(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).z))
#define SK_NOISE3(OUT_N, P_IN) { \\
    float3 _si = floor(P_IN); \\
    float3 _sf = frac(P_IN); \\
    _sf = _sf * _sf * (3.0 - 2.0 * _sf); \\
    float _s000 = SK_H31(_si); \\
    float _s100 = SK_H31(_si + float3(1.0, 0.0, 0.0)); \\
    float _s010 = SK_H31(_si + float3(0.0, 1.0, 0.0)); \\
    float _s110 = SK_H31(_si + float3(1.0, 1.0, 0.0)); \\
    float _s001 = SK_H31(_si + float3(0.0, 0.0, 1.0)); \\
    float _s101 = SK_H31(_si + float3(1.0, 0.0, 1.0)); \\
    float _s011 = SK_H31(_si + float3(0.0, 1.0, 1.0)); \\
    float _s111 = SK_H31(_si + float3(1.0, 1.0, 1.0)); \\
    OUT_N = lerp(lerp(lerp(_s000, _s100, _sf.x), lerp(_s010, _s110, _sf.x), _sf.y), \\
                 lerp(lerp(_s001, _s101, _sf.x), lerp(_s011, _s111, _sf.x), _sf.y), _sf.z); \\
}
#define SK_FBM(OUT_F, P_START) { \\
    float _fv = 0.0; float _fa = 0.52; float3 _fp = (P_START); \\
    for (int _fi = 0; _fi < 5; ++_fi) { \\
        float _fn; SK_NOISE3(_fn, _fp); \\
        _fv += _fa * _fn; \\
        _fp = _fp * 2.07 + float3(13.7, 7.3, 19.1); \\
        _fa *= 0.48; \\
    } \\
    OUT_F = _fv; \\
}
float3 ueRay = normalize(-CameraVec);
float3 dir = normalize(float3(ueRay.y, ueRay.z, -ueRay.x));
float3 sdir = normalize(SunDir.xyz);

// Deep orbital void with restrained galactic dust plane (no loud magenta nebula wallpaper)
float3 col = lerp(float3(0.0012, 0.0022, 0.0052), float3(0.0032, 0.0054, 0.0108), 0.5 + 0.5 * dir.y);
float bandDot = dot(dir, normalize(float3(-0.32, 0.78, 0.54)));
float bandMask = exp(-bandDot * bandDot * 14.0);

float wx, wy, wz, dustA, dustB;
SK_FBM(wx, dir * 2.8 + 3.1);
SK_FBM(wy, dir * 2.8 + 9.4);
SK_FBM(wz, dir * 2.8 + 15.7);
float3 warp = float3(wx, wy, wz);
SK_FBM(dustA, dir * 2.6 + warp * 0.75);
SK_FBM(dustB, dir * 4.2 - warp * 0.65 + float3(5.2, 2.8, 7.6));

float darkRift = 1.0 - 0.55 * smoothstep(0.46, 0.76, dustB) * exp(-bandDot * bandDot * 42.0);
float dustGlow = smoothstep(0.38, 0.84, dustA) * bandMask * darkRift;
float centerCalm = 1.0 - 0.45 * smoothstep(0.90, 0.995, max(0.0, -dir.z));
col += lerp(float3(0.010, 0.016, 0.030), float3(0.032, 0.044, 0.068), smoothstep(0.45, 0.86, dustA)) * dustGlow * 0.52 * centerCalm;
col += float3(0.018, 0.014, 0.012) * smoothstep(0.58, 0.90, dustB) * bandMask * 0.22 * centerCalm;

// Crisp multi-layer pinpoint stars
float scales[3] = { 115.0, 215.0, 360.0 };
float thresholds[3] = { 0.985, 0.974, 0.964 };
float brights[3] = { 2.0, 1.05, 0.45 };
for (int sl = 0; sl < 3; ++sl) {
    float sc = scales[sl];
    float3 cell = floor(dir * sc);
    float3 localP = frac(dir * sc) - 0.5;
    float h = SK_H31(cell);
    if (h >= thresholds[sl]) {
        float3 jitter = float3(SK_H31(cell + 11.3), SK_H31(cell + 27.9), SK_H31(cell + 43.1)) - 0.5;
        float d = length(localP - jitter * 0.58);
        float core = 1.0 - smoothstep(0.0, 0.19, d);
        float twinkle = 0.90 + 0.10 * sin(TimeSec * (1.1 + frac(h * 17.3) * 2.1) + h * 62.8);
        float temp = frac(h * 91.7);
        float3 scol = lerp(float3(0.68, 0.80, 1.0), float3(0.92, 0.96, 1.0), smoothstep(0.0, 0.52, temp));
        scol = lerp(scol, float3(1.0, 0.88, 0.70), smoothstep(0.56, 1.0, temp));
        col += scol * pow(max(core, 0.0), 3.1) * brights[sl] * twinkle;
    }
}
#undef SK_FBM
#undef SK_NOISE3
#undef SK_H31

// Restrained orbital sun disc, compact corona, and subtle anamorphic glare
float sd = max(0.0, dot(dir, sdir));
float angle = acos(clamp(sd, -1.0, 1.0));
float disc = 1.0 - smoothstep(0.008, 0.015, angle);
float innerCorona = exp(-angle * 36.0) * 0.92;
float outerCorona = exp(-angle * 10.5) * 0.10;
float3 sunCol = float3(1.0, 0.98, 0.92) * disc * 4.4
              + float3(1.0, 0.84, 0.60) * innerCorona
              + float3(0.82, 0.54, 0.30) * outerCorona;

float3 sunRight = normalize(cross(float3(0.0, 1.0, 0.0), sdir));
float3 sunUp = cross(sdir, sunRight);
float sx = dot(dir - sdir * sd, sunRight);
float sy = dot(dir - sdir * sd, sunUp);
float flare = exp(-abs(sy) * 160.0) * exp(-abs(sx) * 12.0) * smoothstep(0.86, 0.99, sd);
sunCol += float3(1.0, 0.90, 0.74) * flare * 0.24;

return col + sunCol;
""".strip()

    sky_custom = make_custom_node(
        m5,
        sky_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["CameraVec", "TimeSec", "SunDir"],
        -350,
        0,
    )
    mel.connect_material_expressions(cv5, "", sky_custom, "CameraVec")
    mel.connect_material_expressions(tm5, "", sky_custom, "TimeSec")
    mel.connect_material_expressions(sun5, "", sky_custom, "SunDir")
    mel.connect_material_property(sky_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_SpaceSky"] = finalize_material(m5)

    # 6. M_ViperPlasmaGlow (isolated additive unlit radial plasma aperture light for Viper recessed nozzles)
    m6 = create_material_asset("M_ViperPlasmaGlow")
    m6.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m6.set_editor_property("blend_mode", unreal.BlendMode.BLEND_ADDITIVE)
    m6.set_editor_property("two_sided", True)

    uv6 = mel.create_material_expression(m6, unreal.MaterialExpressionTextureCoordinate, -720, -220)
    tm6 = mel.create_material_expression(m6, unreal.MaterialExpressionTime, -720, -100)
    core6 = make_vec_param(m6, "CoreColor", (0.88, 0.98, 1.0, 1.0), -720, 20)
    halo6 = make_vec_param(m6, "HaloColor", (0.08, 0.36, 1.0, 1.0), -720, 160)
    int6 = make_scalar_param(m6, "Intensity", 1.2, -720, 300)

    plasma_hlsl = """
float2 p = UV * 2.0 - 1.0;
float r = length(p);
float outerMask = pow(saturate(1.0 - smoothstep(0.18, 0.96, r)), 1.65);
float core = exp(-r * r * 7.5);
float mid = exp(-r * r * 2.6);
float rimHalo = smoothstep(0.96, 0.42, r) * smoothstep(0.12, 0.52, r) * 0.42;
float shimmer = 0.95 + 0.05 * sin(TimeSec * 18.0 + r * 9.0);
float3 col = CoreColor.rgb * (core * 1.15)
           + lerp(CoreColor.rgb, HaloColor.rgb, smoothstep(0.15, 0.65, r)) * (mid * 0.65)
           + HaloColor.rgb * rimHalo;
return col * Intensity * outerMask * shimmer;
""".strip()

    plasma_custom = make_custom_node(
        m6,
        plasma_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["UV", "TimeSec", "CoreColor", "HaloColor", "Intensity"],
        -320,
        40,
    )
    mel.connect_material_expressions(uv6, "", plasma_custom, "UV")
    mel.connect_material_expressions(tm6, "", plasma_custom, "TimeSec")
    mel.connect_material_expressions(core6, "", plasma_custom, "CoreColor")
    mel.connect_material_expressions(halo6, "", plasma_custom, "HaloColor")
    mel.connect_material_expressions(int6, "", plasma_custom, "Intensity")
    mel.connect_material_property(plasma_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_ViperPlasmaGlow"] = finalize_material(m6)

    # 7. M_OrbitalPlanet (unlit terrestrial/cloud-deck orbital planet with layered clouds, terminator, blue limb)
    m7 = create_material_asset("M_OrbitalPlanet")
    m7.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m7.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)

    wn7 = mel.create_material_expression(m7, unreal.MaterialExpressionVertexNormalWS, -760, -340)
    cv7 = mel.create_material_expression(m7, unreal.MaterialExpressionCameraVectorWS, -760, -220)
    uv7 = mel.create_material_expression(m7, unreal.MaterialExpressionTextureCoordinate, -980, -100)
    uv7.set_editor_property("coordinate_index", 0)
    tex7 = mel.create_material_expression(m7, unreal.MaterialExpressionTextureSample, -760, -100)
    tex7.set_editor_property("texture", orbital_surface_tex)
    tex7.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_MASKS)
    mel.connect_material_expressions(uv7, "", tex7, "UVs")
    sun7 = make_vec_param(m7, "SunDir", (0.707, 0.620, 0.340, 1.0), -760, 80)
    ocean7 = make_vec_param(m7, "OceanColor", (0.035, 0.115, 0.245, 1.0), -760, 220)
    land7 = make_vec_param(m7, "LandColor", (0.30, 0.28, 0.24, 1.0), -760, 360)
    cloud7 = make_vec_param(m7, "CloudColor", (0.86, 0.89, 0.94, 1.0), -760, 500)
    atmo7 = make_vec_param(m7, "AtmosphereColor", (0.24, 0.60, 0.98, 1.0), -760, 640)

    planet_hlsl = """
float3 n = normalize(WorldNormal);
float3 v = normalize(CameraVec);
float3 s = normalize(SunDir.xyz);

// Linear mask contract from T_orbital_surface (UV0 equirectangular, wrap U / clamp V):
//   R = terrain scalar (sea level 0.50, <0.50 ocean, >=0.50 coasts/highlands)
//   G = detailed cloud opacity (0 clear .. 1 opaque cyclonic wisps)
//   B = baked local relief shading (0.50 neutral)
float elev = saturate(SurfaceMask.r);
float cloud = saturate(SurfaceMask.g);
float relief = saturate(SurfaceMask.b);

float landMask = smoothstep(0.494, 0.508, elev);
float shallowMask = smoothstep(0.425, 0.498, elev) * (1.0 - landMask);
float abyssGrad = smoothstep(0.06, 0.44, elev);

float3 deepOcean = OceanColor.rgb * lerp(0.48, 1.0, abyssGrad);
float3 shallowOcean = OceanColor.rgb * float3(1.18, 2.05, 1.88);
float3 oceanCol = lerp(deepOcean, shallowOcean, shallowMask * 0.68);

float alt = saturate((elev - 0.50) * 2.0);
float3 coastalGreen = LandColor.rgb * float3(0.62, 0.86, 0.56);
float3 aridMidland = LandColor.rgb * float3(1.06, 0.94, 0.78);
float3 rockyHighland = LandColor.rgb * float3(0.80, 0.75, 0.70);
float3 alpineSnow = float3(0.74, 0.78, 0.82);

float3 landCol = lerp(coastalGreen, aridMidland, smoothstep(0.06, 0.44, alt));
landCol = lerp(landCol, rockyHighland, smoothstep(0.42, 0.76, alt));
landCol = lerp(landCol, alpineSnow, smoothstep(0.76, 0.95, alt));

// Baked local relief shading (0.50 neutral -> 1.0 multiplier)
float reliefShade = clamp(0.54 + relief * 0.92, 0.54, 1.36);
landCol *= reliefShade;

float3 groundCol = lerp(oceanCol, landCol, landMask);

// Subtle cloud shadowing + structured non-clipped clouds
float cloudVis = saturate(cloud * 0.90);
float cloudSelfShade = lerp(0.80, 1.0, smoothstep(0.12, 0.82, cloud)) * lerp(0.90, 1.06, relief);
float3 cloudCol = CloudColor.rgb * 0.76 * cloudSelfShade;
float3 shadowedGround = groundCol * (1.0 - cloudVis * 0.22);

// Restrained ocean sun glint
float3 hVec = normalize(s + v);
float oceanSpec = pow(saturate(dot(n, hVec)), 52.0) * (1.0 - landMask) * (1.0 - cloudVis) * 0.20;
float3 surfaceCol = lerp(shadowedGround + float3(0.55, 0.70, 0.88) * oceanSpec, cloudCol, cloudVis);

// Crisp sunlit detail, dark terminator, subtle warm twilight band
float ndl = dot(n, s);
float dayRamp = saturate((ndl + 0.04) / 1.04);
float diffuse = pow(dayRamp, 0.78) * smoothstep(-0.08, 0.14, ndl);
float twilight = exp(-pow((ndl - 0.01) * 11.5, 2.0));
float3 sunTint = lerp(float3(1.0, 0.98, 0.94), float3(1.0, 0.54, 0.28), twilight * 0.42);

float3 dayCol = surfaceCol * sunTint * (0.025 + 0.95 * diffuse);
float3 nightCol = surfaceCol * float3(0.004, 0.008, 0.018);
float3 col = lerp(nightCol, dayCol, smoothstep(-0.12, 0.10, ndl));

// Restrained thin atmospheric limb falloff (no clipped white or wide glowing band)
float ndv = saturate(dot(n, v));
float limbScatter = pow(1.0 - ndv, 4.4) * 0.38 + pow(1.0 - ndv, 9.8) * 0.52;
float sunLimb = smoothstep(-0.18, 0.30, ndl);
float3 atmoCol = AtmosphereColor.rgb * limbScatter * (0.025 + 0.975 * sunLimb) * 0.58;
atmoCol += float3(0.95, 0.46, 0.22) * pow(1.0 - ndv, 6.5) * twilight * 0.20;

return col + atmoCol;
""".strip()

    planet_custom = make_custom_node(
        m7,
        planet_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        [
            "WorldNormal",
            "CameraVec",
            "SurfaceMask",
            "SunDir",
            "OceanColor",
            "LandColor",
            "CloudColor",
            "AtmosphereColor",
        ],
        -320,
        80,
    )
    mel.connect_material_expressions(wn7, "", planet_custom, "WorldNormal")
    mel.connect_material_expressions(cv7, "", planet_custom, "CameraVec")
    mel.connect_material_expressions(tex7, "RGB", planet_custom, "SurfaceMask")
    mel.connect_material_expressions(sun7, "", planet_custom, "SunDir")
    mel.connect_material_expressions(ocean7, "", planet_custom, "OceanColor")
    mel.connect_material_expressions(land7, "", planet_custom, "LandColor")
    mel.connect_material_expressions(cloud7, "", planet_custom, "CloudColor")
    mel.connect_material_expressions(atmo7, "", planet_custom, "AtmosphereColor")
    mel.connect_material_property(planet_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_OrbitalPlanet"] = finalize_material(m7)

    # 8. M_PlanetAtmosphere (restrained thin additive outer atmospheric limb on orbital_planet mesh)
    m8 = create_material_asset("M_PlanetAtmosphere")
    m8.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m8.set_editor_property("blend_mode", unreal.BlendMode.BLEND_ADDITIVE)
    m8.set_editor_property("two_sided", True)

    wn8 = mel.create_material_expression(m8, unreal.MaterialExpressionVertexNormalWS, -720, -180)
    cv8 = mel.create_material_expression(m8, unreal.MaterialExpressionCameraVectorWS, -720, -60)
    sun8 = make_vec_param(m8, "SunDir", (0.707, 0.620, 0.340, 1.0), -720, 80)
    atmo8 = make_vec_param(m8, "AtmosphereColor", (0.26, 0.62, 0.98, 1.0), -720, 220)
    int8 = make_scalar_param(m8, "Intensity", 0.85, -720, 360)

    atmo_hlsl = """
float3 n = normalize(WorldNormal);
float3 v = normalize(CameraVec);
float3 s = normalize(SunDir.xyz);
float ndv = abs(dot(n, v));
float ndl = dot(n, s);
float rim = pow(saturate(1.0 - ndv), 7.6) * smoothstep(0.0, 0.16, ndv);
float sunSide = smoothstep(-0.16, 0.34, ndl);
return AtmosphereColor.rgb * rim * (0.02 + 0.98 * sunSide) * Intensity * 0.55;
""".strip()

    atmo_custom = make_custom_node(
        m8,
        atmo_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["WorldNormal", "CameraVec", "SunDir", "AtmosphereColor", "Intensity"],
        -320,
        60,
    )
    mel.connect_material_expressions(wn8, "", atmo_custom, "WorldNormal")
    mel.connect_material_expressions(cv8, "", atmo_custom, "CameraVec")
    mel.connect_material_expressions(sun8, "", atmo_custom, "SunDir")
    mel.connect_material_expressions(atmo8, "", atmo_custom, "AtmosphereColor")
    mel.connect_material_expressions(int8, "", atmo_custom, "Intensity")
    mel.connect_material_property(atmo_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_PlanetAtmosphere"] = finalize_material(m8)

    # 9. M_RockyMoon (unlit cratered regolith secondary body with crisp airless terminator)
    m9 = create_material_asset("M_RockyMoon")
    m9.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m9.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)

    wn9 = mel.create_material_expression(m9, unreal.MaterialExpressionVertexNormalWS, -740, -220)
    cv9 = mel.create_material_expression(m9, unreal.MaterialExpressionCameraVectorWS, -740, -100)
    sun9 = make_vec_param(m9, "SunDir", (0.707, 0.620, 0.340, 1.0), -740, 40)
    hi9 = make_vec_param(m9, "HighlandColor", (0.56, 0.58, 0.62, 1.0), -740, 180)
    ma9 = make_vec_param(m9, "MareColor", (0.22, 0.24, 0.28, 1.0), -740, 320)

    moon_hlsl = """
#define MN_H31(P_V) frac((((frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).x+(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).y)*(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).z))
#define MN_N3(OUT_N, P_IN) { \\
    float3 _mi = floor(P_IN); float3 _mf = frac(P_IN); \\
    _mf = _mf * _mf * (3.0 - 2.0 * _mf); \\
    float _n000 = MN_H31(_mi); \\
    float _n100 = MN_H31(_mi + float3(1,0,0)); \\
    float _n010 = MN_H31(_mi + float3(0,1,0)); \\
    float _n110 = MN_H31(_mi + float3(1,1,0)); \\
    float _n001 = MN_H31(_mi + float3(0,0,1)); \\
    float _n101 = MN_H31(_mi + float3(1,0,1)); \\
    float _n011 = MN_H31(_mi + float3(0,1,1)); \\
    float _n111 = MN_H31(_mi + float3(1,1,1)); \\
    OUT_N = lerp(lerp(lerp(_n000,_n100,_mf.x),lerp(_n010,_n110,_mf.x),_mf.y), \\
                 lerp(lerp(_n001,_n101,_mf.x),lerp(_n011,_n111,_mf.x),_mf.y),_mf.z); \\
}
float3 n = normalize(WorldNormal);
float3 s = normalize(SunDir.xyz);

float mare = 0.0; float amp = 0.5; float3 mp = n * 2.6 + float3(3.1, 8.7, 5.4);
for (int i = 0; i < 4; ++i) { float fn; MN_N3(fn, mp); mare += amp * fn; mp = mp * 2.1 + 7.3; amp *= 0.5; }
float regolith = 0.0; amp = 0.5; mp = n * 16.0 + float3(11.2, 2.9, 6.8);
for (int j = 0; j < 3; ++j) { float fn; MN_N3(fn, mp); regolith += amp * fn; mp = mp * 2.15 + 4.1; amp *= 0.5; }

// Cellular impact crater basins + bright ejecta rims
float3 cp = n * 7.5;
float3 ci = floor(cp);
float3 cf = frac(cp);
float minDist = 1.5;
for (int dx = -1; dx <= 1; ++dx) {
    for (int dy = -1; dy <= 1; ++dy) {
        for (int dz = -1; dz <= 1; ++dz) {
            float3 g = float3(dx, dy, dz);
            float3 cell = ci + g;
            float3 rnd = float3(MN_H31(cell + 1.7), MN_H31(cell + 5.3), MN_H31(cell + 9.1));
            float d = length(g + rnd - cf);
            minDist = min(minDist, d);
        }
    }
}
float craterFloor = smoothstep(0.18, 0.42, minDist);
float craterRim = exp(-pow((minDist - 0.44) * 11.0, 2.0)) * 0.24;

float3 albedo = lerp(MareColor.rgb, HighlandColor.rgb, smoothstep(0.36, 0.66, mare));
albedo *= (0.76 + 0.34 * regolith) * (0.74 + 0.26 * craterFloor);
albedo += HighlandColor.rgb * craterRim;

float ndl = dot(n, s);
float sunLight = smoothstep(-0.04, 0.14, ndl) * (0.15 + 0.85 * saturate(ndl));
float planetShine = saturate(dot(n, normalize(float3(0.15, -0.30, -0.94)))) * 0.045;
#undef MN_N3
#undef MN_H31
return albedo * (sunLight * float3(1.0, 0.97, 0.92) + planetShine * float3(0.32, 0.58, 0.95) + 0.006);
""".strip()

    moon_custom = make_custom_node(
        m9,
        moon_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["WorldNormal", "CameraVec", "SunDir", "HighlandColor", "MareColor"],
        -320,
        60,
    )
    mel.connect_material_expressions(wn9, "", moon_custom, "WorldNormal")
    mel.connect_material_expressions(cv9, "", moon_custom, "CameraVec")
    mel.connect_material_expressions(sun9, "", moon_custom, "SunDir")
    mel.connect_material_expressions(hi9, "", moon_custom, "HighlandColor")
    mel.connect_material_expressions(ma9, "", moon_custom, "MareColor")
    mel.connect_material_property(moon_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    created["M_RockyMoon"] = finalize_material(m9)

    # 10. M_AsteroidRock (lit PBR craggy rock material for gameplay asteroids and distant instanced belts)
    m10 = create_material_asset("M_AsteroidRock")
    m10.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_DEFAULT_LIT)
    m10.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)
    m10.set_editor_property("tangent_space_normal", False)

    local_pos_cls = getattr(unreal, "MaterialExpressionLocalPosition", None)
    pos10 = mel.create_material_expression(
        m10,
        local_pos_cls if local_pos_cls is not None else unreal.MaterialExpressionWorldPosition,
        -820,
        -260,
    )
    wn10 = mel.create_material_expression(m10, unreal.MaterialExpressionVertexNormalWS, -820, -140)
    obj10 = mel.create_material_expression(m10, unreal.MaterialExpressionObjectPositionWS, -820, -20)
    irand10 = mel.create_material_expression(m10, unreal.MaterialExpressionPerInstanceRandom, -820, 100)
    base10 = make_vec_param(m10, "BaseTint", (0.30, 0.28, 0.26, 1.0), -820, 220)
    crev10 = make_vec_param(m10, "CreviceTint", (0.075, 0.072, 0.070, 1.0), -820, 360)
    scale10 = make_scalar_param(m10, "DetailScale", 0.055, -820, 500)
    nstr10 = make_scalar_param(m10, "NormalStrength", 0.42, -820, 620)

    rock_color_hlsl = """
#define RK_H31(P_V) frac((((frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).x+(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).y)*(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).z))
#define RK_N3(OUT_N, P_IN) { \\
    float3 _ri = floor(P_IN); float3 _rf = frac(P_IN); \\
    _rf = _rf * _rf * (3.0 - 2.0 * _rf); \\
    float _n000 = RK_H31(_ri); \\
    float _n100 = RK_H31(_ri + float3(1,0,0)); \\
    float _n010 = RK_H31(_ri + float3(0,1,0)); \\
    float _n110 = RK_H31(_ri + float3(1,1,0)); \\
    float _n001 = RK_H31(_ri + float3(0,0,1)); \\
    float _n101 = RK_H31(_ri + float3(1,0,1)); \\
    float _n011 = RK_H31(_ri + float3(0,1,1)); \\
    float _n111 = RK_H31(_ri + float3(1,1,1)); \\
    OUT_N = lerp(lerp(lerp(_n000,_n100,_rf.x),lerp(_n010,_n110,_rf.x),_rf.y), \\
                 lerp(lerp(_n001,_n101,_rf.x),lerp(_n011,_n111,_rf.x),_rf.y),_rf.z); \\
}
float seed = InstRand > 0.0001 ? InstRand : RK_H31(floor(ObjPos * 0.002));
float safeScale = clamp(DetailScale, 0.015, 0.14);
float3 p = SamplePos * safeScale + float3(seed * 19.3, seed * 37.1, seed * 53.7);

// Smooth layered mineral strata without high-frequency TV speckle
float strata = 0.0; float amp = 0.56; float3 fp = p;
for (int i = 0; i < 3; ++i) { float fn; RK_N3(fn, fp); strata += amp * fn; fp = fp * 1.95 + float3(7.1, 13.3, 5.9); amp *= 0.45; }
float patchNoise = 0.0; RK_N3(patchNoise, p * 0.65 + float3(14.2, 3.7, 9.5));

// Grounded mesh-local radial cavity occlusion for centered ~42cm eroded rock meshes
float localDist = length(SamplePos);
float radialAO = (localDist < 120.0) ? smoothstep(23.0, 40.5, localDist) : 0.72;
float cavity = saturate(radialAO * 0.68 + smoothstep(0.24, 0.78, strata) * 0.42);
float ridge = smoothstep(0.58, 0.92, radialAO) * smoothstep(0.45, 0.85, strata);

// Convincing per-asteroid mineral variation (carbonaceous chondrite -> iron slate -> silicate ochre)
float3 darkChondrite = BaseTint.rgb * float3(0.58, 0.60, 0.65);
float3 ironSlate = BaseTint.rgb * float3(0.92, 0.95, 1.02);
float3 silicateOchre = BaseTint.rgb * float3(1.18, 0.98, 0.82);
float3 mineralBase = lerp(darkChondrite, ironSlate, smoothstep(0.0, 0.52, seed));
mineralBase = lerp(mineralBase, silicateOchre, smoothstep(0.48, 1.0, seed));
mineralBase *= lerp(0.84, 1.14, patchNoise);

float3 col = lerp(CreviceTint.rgb, mineralBase, cavity);
col += mineralBase * ridge * 0.16;
#undef RK_N3
#undef RK_H31
return col;
""".strip()

    rock_norm_hlsl = """
#define RN_H31(P_V) frac((((frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).x+(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).y)*(frac((P_V)*0.1031)+dot(frac((P_V)*0.1031),frac((P_V)*0.1031).yzx+33.33)).z))
#define RN_N3(OUT_N, P_IN) { \\
    float3 _ri = floor(P_IN); float3 _rf = frac(P_IN); \\
    _rf = _rf * _rf * (3.0 - 2.0 * _rf); \\
    float _n000 = RN_H31(_ri); \\
    float _n100 = RN_H31(_ri + float3(1,0,0)); \\
    float _n010 = RN_H31(_ri + float3(0,1,0)); \\
    float _n110 = RN_H31(_ri + float3(1,1,0)); \\
    float _n001 = RN_H31(_ri + float3(0,0,1)); \\
    float _n101 = RN_H31(_ri + float3(1,0,1)); \\
    float _n011 = RN_H31(_ri + float3(0,1,1)); \\
    float _n111 = RN_H31(_ri + float3(1,1,1)); \\
    OUT_N = lerp(lerp(lerp(_n000,_n100,_rf.x),lerp(_n010,_n110,_rf.x),_rf.y), \\
                 lerp(lerp(_n001,_n101,_rf.x),lerp(_n011,_n111,_rf.x),_rf.y),_rf.z); \\
}
#define RN_H(OUT_H, P_Q) { \\
    float _a, _b; \\
    RN_N3(_a, (P_Q)); \\
    RN_N3(_b, (P_Q) * 1.95 + float3(5.3, 11.7, 3.1)); \\
    OUT_H = _a * 0.72 + _b * 0.28; \\
}
float seed = InstRand > 0.0001 ? InstRand : RN_H31(floor(ObjPos * 0.002));
float safeScale = clamp(DetailScale, 0.015, 0.14);
float3 p = SamplePos * safeScale * 1.25 + float3(seed * 19.3, seed * 37.1, seed * 53.7);
float eps = 0.14;
float h0, hx, hy, hz;
RN_H(h0, p);
RN_H(hx, p + float3(eps, 0.0, 0.0));
RN_H(hy, p + float3(0.0, eps, 0.0));
RN_H(hz, p + float3(0.0, 0.0, eps));
float3 grad = float3(hx - h0, hy - h0, hz - h0) / eps;
float3 wn = normalize(WorldNormal);
float3 tangGrad = grad - wn * dot(grad, wn);
#undef RN_H
#undef RN_N3
#undef RN_H31
return normalize(wn - tangGrad * clamp(NormalStrength, 0.0, 0.75));
""".strip()

    rock_color_node = make_custom_node(
        m10,
        rock_color_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["SamplePos", "ObjPos", "InstRand", "BaseTint", "CreviceTint", "DetailScale"],
        -340,
        -80,
    )
    mel.connect_material_expressions(pos10, "", rock_color_node, "SamplePos")
    mel.connect_material_expressions(obj10, "", rock_color_node, "ObjPos")
    mel.connect_material_expressions(irand10, "", rock_color_node, "InstRand")
    mel.connect_material_expressions(base10, "", rock_color_node, "BaseTint")
    mel.connect_material_expressions(crev10, "", rock_color_node, "CreviceTint")
    mel.connect_material_expressions(scale10, "", rock_color_node, "DetailScale")
    mel.connect_material_property(rock_color_node, "", unreal.MaterialProperty.MP_BASE_COLOR)

    rock_norm_node = make_custom_node(
        m10,
        rock_norm_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        ["SamplePos", "WorldNormal", "ObjPos", "InstRand", "DetailScale", "NormalStrength"],
        -340,
        180,
    )
    mel.connect_material_expressions(pos10, "", rock_norm_node, "SamplePos")
    mel.connect_material_expressions(wn10, "", rock_norm_node, "WorldNormal")
    mel.connect_material_expressions(obj10, "", rock_norm_node, "ObjPos")
    mel.connect_material_expressions(irand10, "", rock_norm_node, "InstRand")
    mel.connect_material_expressions(scale10, "", rock_norm_node, "DetailScale")
    mel.connect_material_expressions(nstr10, "", rock_norm_node, "NormalStrength")
    mel.connect_material_property(rock_norm_node, "", unreal.MaterialProperty.MP_NORMAL)

    rough10 = mel.create_material_expression(m10, unreal.MaterialExpressionConstant, -340, 400)
    rough10.set_editor_property("r", 0.91)
    mel.connect_material_property(rough10, "", unreal.MaterialProperty.MP_ROUGHNESS)

    spec10 = mel.create_material_expression(m10, unreal.MaterialExpressionConstant, -340, 490)
    spec10.set_editor_property("r", 0.16)
    mel.connect_material_property(spec10, "", unreal.MaterialProperty.MP_SPECULAR)

    created["M_AsteroidRock"] = finalize_material(m10)

    # 11. M_FireVolume (translucent noise fireball / smoke puff on a sphere; Heat 1 = white-hot core, 0 = cold smoke)
    m11 = create_material_asset("M_FireVolume")
    m11.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m11.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)

    pos11 = mel.create_material_expression(m11, unreal.MaterialExpressionLocalPosition, -820, -300)
    wn11 = mel.create_material_expression(m11, unreal.MaterialExpressionVertexNormalWS, -820, -200)
    cv11 = mel.create_material_expression(m11, unreal.MaterialExpressionCameraVectorWS, -820, -100)
    tm11 = mel.create_material_expression(m11, unreal.MaterialExpressionTime, -820, 0)
    heat11 = make_scalar_param(m11, "Heat", 1.0, -820, 100)
    op11 = make_scalar_param(m11, "Opacity", 1.0, -820, 200)
    seed11 = make_scalar_param(m11, "Seed", 0.0, -820, 300)
    glow11 = make_scalar_param(m11, "Glow", 6.0, -820, 400)

    fire_hlsl = """
float3 d = normalize(LocalPos + 1e-4);
float facing = saturate(dot(normalize(WorldNormal), normalize(CameraVec)));
float3 p = d * 2.4 + Seed * 7.1 + float3(0.0, 0.0, -TimeSec * 0.6);
float n = 0.0;
float amp = 0.5;
for (int o = 0; o < 4; o++)
{
    float3 i = floor(p);
    float3 f = frac(p);
    float3 u = f * f * (3.0 - 2.0 * f);
    float c[8];
    for (int k = 0; k < 8; k++)
    {
        float3 q = frac((i + float3(float(k & 1), float((k >> 1) & 1), float((k >> 2) & 1))) * 0.1031);
        q += dot(q, q.zyx + 31.32);
        c[k] = frac((q.x + q.y) * q.z);
    }
    float x0 = lerp(lerp(c[0], c[1], u.x), lerp(c[2], c[3], u.x), u.y);
    float x1 = lerp(lerp(c[4], c[5], u.x), lerp(c[6], c[7], u.x), u.y);
    n += amp * lerp(x0, x1, u.z);
    p = p * 2.03 + float3(1.7, 9.2, 3.1);
    amp *= 0.5;
}
n /= 0.9375;
float dens = saturate(facing * 1.25 + (n - 0.5) * 1.3 - 0.25);
dens = dens * dens * (3.0 - 2.0 * dens);
float t = Heat * (0.45 + 0.75 * facing) + (n - 0.5) * 0.7 * Heat;
float3 ramp = float3(0.05, 0.01, 0.0);
ramp = lerp(ramp, float3(0.55, 0.07, 0.01), smoothstep(0.15, 0.35, t));
ramp = lerp(ramp, float3(1.0, 0.36, 0.04), smoothstep(0.35, 0.55, t));
ramp = lerp(ramp, float3(1.0, 0.75, 0.35), smoothstep(0.55, 0.78, t));
ramp = lerp(ramp, float3(1.0, 0.96, 0.88), smoothstep(0.80, 1.0, t));
float3 smoke = float3(0.13, 0.12, 0.115) * (0.55 + 0.45 * n) + float3(0.5, 0.18, 0.04) * Heat * 0.6;
float3 col = lerp(smoke, ramp * Glow, smoothstep(0.22, 0.5, t));
return float4(col, dens * FvOpacity);
""".strip()

    fire_custom = make_custom_node(
        m11,
        fire_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT4,
        ["LocalPos", "WorldNormal", "CameraVec", "TimeSec", "Heat", "FvOpacity", "Seed", "Glow"],
        -520,
        0,
    )
    fire_links = [
        mel.connect_material_expressions(src, "", fire_custom, pin)
        for src, pin in (
            (pos11, "LocalPos"), (wn11, "WorldNormal"), (cv11, "CameraVec"), (tm11, "TimeSec"),
            (heat11, "Heat"), (op11, "FvOpacity"), (seed11, "Seed"), (glow11, "Glow"),
        )
    ]

    def fire_mask(rgb: bool, x: int, y: int) -> unreal.MaterialExpressionComponentMask:
        mask = mel.create_material_expression(m11, unreal.MaterialExpressionComponentMask, x, y)
        mask.set_editor_property("r", rgb)
        mask.set_editor_property("g", rgb)
        mask.set_editor_property("b", rgb)
        mask.set_editor_property("a", not rgb)
        mel.connect_material_expressions(fire_custom, "", mask, "")
        return mask

    rgb11 = fire_mask(True, -260, -60)
    alpha11 = fire_mask(False, -260, 80)
    # Soft intersection with the hull instead of a hard circular seam
    fade11 = mel.create_material_expression(m11, unreal.MaterialExpressionDepthFade, -100, 80)
    fade11.set_editor_property("fade_distance_default", 400.0)
    fire_links += [
        mel.connect_material_expressions(alpha11, "", fade11, "Opacity"),
        mel.connect_material_property(rgb11, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR),
        mel.connect_material_property(fade11, "", unreal.MaterialProperty.MP_OPACITY),
    ]
    if not all(fire_links):
        log_err(f"M_FireVolume: {fire_links.count(False)} material pin connection(s) failed")
    created["M_FireVolume"] = finalize_material(m11)

    # 12. M_ShieldOverlay (additive unlit fresnel energy field + localized radial hit flash, offset outward along VertexNormalWS to eliminate hull z-fighting)
    m12 = create_material_asset("M_ShieldOverlay")
    m12.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    m12.set_editor_property("blend_mode", unreal.BlendMode.BLEND_ADDITIVE)
    m12.set_editor_property("two_sided", False)

    # Pure vertex-stage WPO path: VertexNormalWS * 60 cm (no pixel-only nodes)
    wpo_wn12 = mel.create_material_expression(m12, unreal.MaterialExpressionVertexNormalWS, -620, 420)
    wpo_off12 = mel.create_material_expression(m12, unreal.MaterialExpressionConstant, -620, 500)
    wpo_off12.set_editor_property("r", 60.0)
    wpo_mul12 = mel.create_material_expression(m12, unreal.MaterialExpressionMultiply, -400, 450)

    pos12 = mel.create_material_expression(m12, unreal.MaterialExpressionLocalPosition, -820, -280)
    wn12 = mel.create_material_expression(m12, unreal.MaterialExpressionVertexNormalWS, -820, -180)
    cv12 = mel.create_material_expression(m12, unreal.MaterialExpressionCameraVectorWS, -820, -80)
    tm12 = mel.create_material_expression(m12, unreal.MaterialExpressionTime, -820, 20)
    col12 = make_vec_param(m12, "ShieldColor", (0.25, 0.75, 1.0, 1.0), -820, 120)
    int12 = make_scalar_param(m12, "Intensity", 0.75, -820, 220)
    hit_pos12 = make_vec_param(m12, "HitPosLocal", (0.0, 0.0, 0.0, 0.0), -820, 320)
    hit_pulse12 = make_scalar_param(m12, "HitPulse", 0.0, -820, 420)

    shield_hlsl = """
float ndotv = saturate(dot(normalize(WorldNormal), normalize(CameraVec)));
float rim = pow(1.0 - ndotv, 5.0);
float3 p = LocalPos * 0.00018;
float w1 = sin(p.x * 2.1 + TimeSec * 1.15) * cos(p.y * 2.7 - TimeSec * 0.85);
float w2 = sin((p.x + p.z) * 3.7 - TimeSec * 1.6);
float shimmer = 0.78 + 0.22 * (0.5 + 0.5 * (w1 * 0.65 + w2 * 0.35));
float baseRim = rim * 0.18 * shimmer;
float hitDist = length(LocalPos - HitPosLocal.xyz);
float hitMask = pow(saturate(1.0 - hitDist / 7500.0), 2.0);
float hitGlow = hitMask * saturate(HitPulse) * (0.55 + 0.45 * rim) * (0.85 + 0.15 * shimmer);
float energy = (baseRim + hitGlow) * saturate(Intensity);
return ShieldColor.rgb * energy;
""".strip()

    shield_custom = make_custom_node(
        m12,
        shield_hlsl,
        unreal.CustomMaterialOutputType.CMOT_FLOAT3,
        [
            "LocalPos",
            "WorldNormal",
            "CameraVec",
            "TimeSec",
            "ShieldColor",
            "Intensity",
            "HitPosLocal",
            "HitPulse",
        ],
        -460,
        40,
    )
    shield_links = [
        mel.connect_material_expressions(src, "", shield_custom, pin)
        for src, pin in (
            (pos12, "LocalPos"),
            (wn12, "WorldNormal"),
            (cv12, "CameraVec"),
            (tm12, "TimeSec"),
            (col12, "ShieldColor"),
            (int12, "Intensity"),
            (hit_pos12, "HitPosLocal"),
            (hit_pulse12, "HitPulse"),
        )
    ]
    shield_links += [
        mel.connect_material_expressions(wpo_wn12, "", wpo_mul12, "A"),
        mel.connect_material_expressions(wpo_off12, "", wpo_mul12, "B"),
        mel.connect_material_property(shield_custom, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR),
        mel.connect_material_property(wpo_mul12, "", unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET),
    ]
    if not all(shield_links):
        log_err(f"M_ShieldOverlay: {shield_links.count(False)} material pin connection(s) failed")
    created["M_ShieldOverlay"] = finalize_material(m12)

    # 13. M_TurretPbr (lit PBR metallic material for procedural carrier main-battery turrets + heated bore emissive)
    m13 = create_material_asset("M_TurretPbr")
    m13.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_DEFAULT_LIT)
    m13.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)
    m13.set_editor_property("two_sided", False)

    bc13 = make_vec_param(m13, "BaseColor", (0.36, 0.38, 0.42, 1.0), -520, -180)
    met13 = make_scalar_param(m13, "Metallic", 0.78, -520, -80)
    rgh13 = make_scalar_param(m13, "Roughness", 0.42, -520, 20)
    ec13 = make_vec_param(m13, "EmissiveColor", (1.0, 0.32, 0.09, 1.0), -520, 140)
    es13 = make_scalar_param(m13, "EmissiveStrength", 0.0, -520, 240)
    em_mul13 = mel.create_material_expression(m13, unreal.MaterialExpressionMultiply, -260, 180)

    turret_links = [
        mel.connect_material_property(bc13, "", unreal.MaterialProperty.MP_BASE_COLOR),
        mel.connect_material_property(met13, "", unreal.MaterialProperty.MP_METALLIC),
        mel.connect_material_property(rgh13, "", unreal.MaterialProperty.MP_ROUGHNESS),
        mel.connect_material_expressions(ec13, "", em_mul13, "A"),
        mel.connect_material_expressions(es13, "", em_mul13, "B"),
        mel.connect_material_property(em_mul13, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR),
    ]
    if not all(turret_links):
        log_err(f"M_TurretPbr: {turret_links.count(False)} material pin connection(s) failed")
    created["M_TurretPbr"] = finalize_material(m13)

    return created


def run() -> None:
    bounds_path = PREPARED_ROOT / "expected_bounds.json"
    if not bounds_path.exists():
        raise RuntimeError(f"Missing {bounds_path} — run scripts/prepare_space_arena_assets.py first")

    expected_bounds = json.loads(bounds_path.read_text(encoding="utf-8"))
    clean_content_dirs()

    pipeline = make_interchange_pipeline(IMPORT_OFFSET_YAW_DEG)

    manifest: dict[str, Any] = {
        "import_offset_yaw_deg": IMPORT_OFFSET_YAW_DEG,
        "ships": {},
        "arena": {},
        "carriers": {},
        "textures": {},
        "audio": {"music": [], "sfx": []},
        "materials": {},
    }

    failures: list[str] = []

    log("=== Importing Vanguard Panels Texture & Materials ===")
    vanguard_panels_tex, vanguard_tex_info = import_srgb_texture(
        PREPARED_ROOT / "T_VanguardPanels.png",
        "/Game/Materials",
        "T_VanguardPanels",
    )
    manifest["textures"]["T_VanguardPanels"] = vanguard_tex_info
    vanguard_materials, vanguard_material_paths = build_vanguard_materials(vanguard_panels_tex)

    log("=== Importing Ship StaticMeshes ===")
    vanguard_pipeline = make_interchange_pipeline(IMPORT_OFFSET_YAW_DEG)
    vanguard_pipeline.material_pipeline.import_materials = False
    vanguard_pipeline.material_pipeline.texture_pipeline.import_textures = False
    vanguard_pipeline.mesh_pipeline.collision = False
    vanguard_pipeline.mesh_pipeline.generate_lightmap_u_vs = False
    vanguard_ships_imported: list[str] = []
    for glb in sorted((PREPARED_ROOT / "Ships").glob("*.glb")):
        ship_expected = expected_bounds["ships"][glb.stem]
        is_vanguard = bool(ship_expected.get("vanguard"))
        obj_path, mesh = import_glb(glb, "Ships", vanguard_pipeline if is_vanguard else pipeline)
        check = verify_mesh_bounds(glb.stem, mesh, ship_expected)
        ship_entry: dict[str, Any] = {
            "object_path": f"{obj_path}.SM_{glb.stem}",
            **check,
        }
        if is_vanguard:
            vanguard_ships_imported.append(glb.stem)
            mat_check = assign_and_verify_vanguard_materials(glb.stem, mesh, vanguard_materials)
            ship_entry["vanguard"] = True
            ship_entry.update(mat_check)
            if not mat_check["materials_ok"]:
                failures.append(
                    f"Vanguard ship materials mismatch: {glb.stem}: {'; '.join(mat_check['problems'])}"
                )
        manifest["ships"][glb.stem] = ship_entry
        if not check["ok"]:
            failures.append(f"Ship bounds mismatch: {glb.stem} (max_err={check['max_error_cm']}cm)")
    if len(vanguard_ships_imported) != EXPECTED_VANGUARD_SHIP_COUNT:
        failures.append(
            f"Expected {EXPECTED_VANGUARD_SHIP_COUNT} Vanguard ships imported, "
            f"got {len(vanguard_ships_imported)}: {vanguard_ships_imported}"
        )

    log("=== Importing Arena StaticMeshes ===")
    for glb in sorted((PREPARED_ROOT / "Arena").glob("*.glb")):
        obj_path, mesh = import_glb(glb, "Arena", pipeline)
        check = verify_mesh_bounds(glb.stem, mesh, expected_bounds["arena"][glb.stem])
        manifest["arena"][glb.stem] = {
            "object_path": f"{obj_path}.SM_{glb.stem}",
            **check,
        }
        if not check["ok"]:
            failures.append(f"Arena bounds mismatch: {glb.stem} (max_err={check['max_error_cm']}cm)")

    log("=== Importing Carrier StaticMeshes ===")
    carrier_pipeline = make_interchange_pipeline(CARRIER_IMPORT_YAW_DEG, allow_non_power_of_two_textures=True)
    carrier_glbs = sorted((PREPARED_ROOT / "Carriers").glob("*.glb"))
    expected_carriers = sorted(expected_bounds.get("carriers", {}))
    if [g.stem for g in carrier_glbs] != expected_carriers or not expected_carriers:
        raise RuntimeError(f"Carrier GLB set {[g.stem for g in carrier_glbs]} != expected {expected_carriers}")
    for glb in carrier_glbs:
        expected = expected_bounds["carriers"][glb.stem]
        obj_path, mesh = import_glb(glb, "Arena", carrier_pipeline)
        check = verify_mesh_bounds(glb.stem, mesh, expected)
        materials = verify_carrier_materials(glb.stem, mesh, expected)
        manifest["carriers"][glb.stem] = {
            "object_path": f"{obj_path}.SM_{glb.stem}",
            **check,
            **materials,
        }
        if not check["ok"]:
            failures.append(f"Carrier bounds mismatch: {glb.stem} (max_err={check['max_error_cm']}cm)")
        if not materials["materials_ok"]:
            failures.append(f"Carrier materials mismatch: {glb.stem}: {'; '.join(materials['problems'])}")

    log("=== Importing Orbital Surface Linear Mask Texture ===")
    orbital_surface_tex, tex_info = import_linear_mask_texture(
        PREPARED_ROOT / "Arena" / "T_orbital_surface.png",
        "/Game/Models/Arena",
        "T_orbital_surface",
    )
    manifest["textures"]["T_orbital_surface"] = tex_info

    log("=== Importing Music & SFX SoundWaves ===")
    manifest["audio"]["music"] = import_audio_dir(PREPARED_ROOT / "Music", "/Game/Audio/Music")
    manifest["audio"]["sfx"] = import_audio_dir(PREPARED_ROOT / "SFX", "/Game/Audio/SFX")

    log("=== Creating Custom Materials ===")
    manifest["materials"] = {
        **build_materials(orbital_surface_tex),
        **vanguard_material_paths,
    }

    if failures:
        for f in failures:
            log_err(f)
        raise RuntimeError(f"Import verification failed for {len(failures)} issue(s): {failures}")

    # Written only after every gate passes: the build script treats its presence as the success signal.
    MANIFEST_OUT.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_OUT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    log(f"Wrote manifest -> {MANIFEST_OUT}")

    log(
        f"SUCCESS: Imported {len(manifest['ships'])} ships, {len(manifest['arena'])} arena props, "
        f"{len(manifest['carriers'])} carriers, "
        f"{len(manifest['audio']['music'])} music + {len(manifest['audio']['sfx'])} SFX, "
        f"{len(manifest['materials'])} materials."
    )


if __name__ == "__main__":
    try:
        run()
    except Exception:
        log_err(traceback.format_exc())
        sys.exit(1)
