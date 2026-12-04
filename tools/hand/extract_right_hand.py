import bpy
import bmesh
import json
import math
import os
import sys
from pathlib import Path

def arg_after_double_dash():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []

args = arg_after_double_dash()
if len(args) != 3:
    raise SystemExit("usage: blender --background --python extract_right_hand.py -- input.glb output_dir label")
source, out_dir, label = args
out = Path(out_dir)
out.mkdir(parents=True, exist_ok=True)

# Import as a fresh scene; do not touch any project hand asset.
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=source)

armatures = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
if not armatures or not meshes:
    raise SystemExit(f"{label}: no skinned mesh/armature imported")

arm = armatures[0]
right_names = []
for bone in arm.data.bones:
    n = bone.name.lower()
    if n.endswith(".r") and (n.startswith("wrist") or n.startswith("finger") or n.startswith("metacarpal")):
        right_names.append(bone.name)
if not any(n.lower().startswith("wrist") for n in right_names):
    raise SystemExit(f"{label}: right wrist joint missing")
groups = set(right_names)
thresholds = [0.04, 0.10, 0.20, 0.35]
report = {"source": source, "label": label, "armature": arm.name, "right_hand_groups": right_names, "candidates": []}

for threshold in thresholds:
    # Duplicate the imported source for each independent threshold candidate.
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.duplicate()
    duplicates = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    # Duplicate the rig too, then rebind modifiers to it.
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.duplicate()
    dup_arm = bpy.context.view_layer.objects.active
    dup_arm.name = f"RightHandRig_{label}_{threshold:.2f}"
    for obj in duplicates:
        for mod in obj.modifiers:
            if mod.type == "ARMATURE":
                mod.object = dup_arm

    retained_faces = 0
    retained_vertices = 0
    per_mesh = []
    for obj in duplicates:
        group_index = {g.name: g.index for g in obj.vertex_groups if g.name in groups}
        if not group_index:
            bpy.data.objects.remove(obj, do_unlink=True)
            continue
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        deform = bm.verts.layers.deform.active
        if deform is None:
            bm.free()
            bpy.data.objects.remove(obj, do_unlink=True)
            continue
        def hand_weight(v):
            weights = v[deform]
            return sum(weights.get(idx, 0.0) for idx in group_index.values())
        # Retain faces whose average right-hand influence clears the tested threshold.
        faces_to_keep = [f for f in bm.faces if sum(hand_weight(v) for v in f.verts) / len(f.verts) >= threshold]
        keep_ids = {v for f in faces_to_keep for v in f.verts}
        for face in list(bm.faces):
            if face not in faces_to_keep:
                bm.faces.remove(face)
        for edge in list(bm.edges):
            if not edge.link_faces:
                bm.edges.remove(edge)
        for vert in list(bm.verts):
            if vert not in keep_ids:
                bm.verts.remove(vert)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
        if len(obj.data.polygons) == 0:
            bpy.data.objects.remove(obj, do_unlink=True)
            continue
        retained_faces += len(obj.data.polygons)
        retained_vertices += len(obj.data.vertices)
        per_mesh.append({"mesh": obj.name, "vertices": len(obj.data.vertices), "faces": len(obj.data.polygons)})
        # Keep only hand-related vertex groups. Preserve their original weights.
        for vg in list(obj.vertex_groups):
            if vg.name not in groups:
                obj.vertex_groups.remove(vg)

    if not duplicates or retained_faces == 0:
        raise SystemExit(f"{label} threshold {threshold}: extraction produced no faces")
    # Remove duplicate rig bones unrelated to the hand, retaining the wrist/hand chain.
    bpy.ops.object.select_all(action="DESELECT")
    dup_arm.select_set(True)
    bpy.context.view_layer.objects.active = dup_arm
    bpy.ops.object.mode_set(mode="EDIT")
    for bone in list(dup_arm.data.edit_bones):
        if bone.name not in groups and not any(n in bone.name for n in right_names):
            dup_arm.data.edit_bones.remove(bone)
    bpy.ops.object.mode_set(mode="OBJECT")
    # Reparent to duplicated rig and preserve source transforms.
    for obj in duplicates:
        if obj.name in bpy.context.scene.objects:
            obj.parent = dup_arm
    candidate = out / f"{label.lower()}-right-hand-{threshold:.2f}.glb"
    bpy.ops.object.select_all(action="DESELECT")
    for obj in duplicates:
        if obj.name in bpy.context.scene.objects:
            obj.select_set(True)
    dup_arm.select_set(True)
    bpy.context.view_layer.objects.active = dup_arm
    bpy.ops.export_scene.gltf(filepath=str(candidate), export_format="GLB", use_selection=True, export_apply=False)
    report["candidates"].append({"threshold": threshold, "file": candidate.name, "vertices": retained_vertices, "faces": retained_faces, "meshes": per_mesh})
    # Clean duplicated objects before next threshold.
    bpy.ops.object.select_all(action="DESELECT")
    for obj in list(bpy.context.scene.objects):
        if obj.name.startswith(("RightHandRig_", "base", "high-poly")) and obj not in meshes and obj not in armatures:
            if obj.type in {"MESH", "ARMATURE"}:
                bpy.data.objects.remove(obj, do_unlink=True)

(out / f"{label.lower()}-extraction-report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
