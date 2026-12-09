import bpy, bmesh, json, math, sys
from pathlib import Path
from mathutils import Vector

def args_after_dash():
    return sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []

args=args_after_dash()
source=Path(args[0]); outdir=Path(args[1]); outdir.mkdir(parents=True,exist_ok=True)
thresholds=[0.15,0.30,0.45]
HAND_NAMES=("wrist.R","finger1-1.R","finger1-2.R","finger1-3.R","metacarpal1.R",
"finger2-1.R","finger2-2.R","finger2-3.R","metacarpal2.R",
"finger3-1.R","finger3-2.R","finger3-3.R","metacarpal3.R",
"finger4-1.R","finger4-2.R","finger4-3.R","metacarpal4.R",
"finger5-1.R","finger5-2.R","finger5-3.R")
report={"source":source.name,"thresholds":{},"bone_names":HAND_NAMES,"mesh_objects":[]}
for threshold in thresholds:
    # Reimport into a clean scene for every threshold so each candidate has
    # exactly one source armature and no stale mesh/armature references.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    armatures=[o for o in bpy.context.scene.objects if o.type=="ARMATURE"]
    if len(armatures)!=1: raise RuntimeError(f"Expected one armature, found {len(armatures)}")
    arm=armatures[0]
    available={b.name for b in arm.data.bones}
    missing=[n for n in HAND_NAMES if n not in available]
    if missing: raise RuntimeError("Missing right-hand bones: "+", ".join(missing))
    meshes=[o for o in bpy.context.scene.objects if o.type=="MESH"]
    if not meshes: raise RuntimeError("No source mesh objects")
    variant_objects=[]
    variant_stats=[]
    for src in meshes:
        group_indices={g.index for g in src.vertex_groups if g.name in HAND_NAMES}
        if not group_indices: continue
        weight_map={}
        for vertex in src.data.vertices:
            weight_map[vertex.index]=sum(m.weight for m in vertex.groups if m.group in group_indices)
        bm=bmesh.new(); bm.from_mesh(src.data)
        bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        def hand_weight(v):
            return weight_map.get(v.index,0.0)
        keep=[]
        for face in bm.faces:
            weights=[hand_weight(v) for v in face.verts]
            # Preserve the continuous source surface around the hand-weight
            # transition. The previous mean-weight rule discarded transition
            # triangles one by one, creating thousands of tiny open boundaries.
            # Keep a face when it has a meaningful hand-weighted vertex and
            # enough aggregate influence; the wrist boundary is evaluated
            # separately in the report instead of fragmenting the palm/fingers.
            if max(weights, default=0.0) >= threshold and sum(weights)/len(weights) >= threshold*0.20:
                keep.append(face)
        keep_set=set(keep)
        removed=[f for f in bm.faces if f not in keep_set]
        if removed: bmesh.ops.delete(bm,geom=removed,context="FACES")
        loose=[v for v in bm.verts if not v.link_faces]
        if loose: bmesh.ops.delete(bm,geom=loose,context="VERTS")
        bm.to_mesh(src.data); bm.free(); src.data.update()
        verts=len(src.data.vertices); faces=len(src.data.polygons)
        if verts < 100 or faces < 100:
            bpy.data.objects.remove(src,do_unlink=True)
            continue
        # Keep the source skinning groups and armature modifier; discard unrelated
        # non-hand modifiers to avoid changing the imported deformation stack.
        for mod in list(src.modifiers):
            if mod.type!="ARMATURE": src.modifiers.remove(mod)
        src.name="RightHand_"+src.name
        variant_objects.append(src)
        # Count open boundary edges after extraction; this exposes the cut quality.
        bm_check=bmesh.new()
        bm_check.from_mesh(src.data)
        boundary_edges=sum(1 for edge in bm_check.edges if len(edge.link_faces)==1)
        # Diagnose connected face islands. A high island count indicates that
        # the weight mask is fragmenting the hand, even if Godot can render it.
        remaining=set(bm_check.faces)
        component_sizes=[]
        while remaining:
            seed=remaining.pop()
            stack=[seed]
            size=0
            while stack:
                face=stack.pop()
                size+=1
                for edge in face.edges:
                    for linked in edge.link_faces:
                        if linked in remaining:
                            remaining.remove(linked)
                            stack.append(linked)
            component_sizes.append(size)
        component_sizes.sort(reverse=True)
        bm_check.free()
        wrist=arm.data.bones["wrist.R"]
        # Report the complete wrist relationship and hand-weight centroid in
        # mesh-local coordinates. This determines a geometric cut plane without
        # guessing the wrist direction or relying on another weight threshold.
        wrist_head_mesh = src.matrix_world.inverted() @ (arm.matrix_world @ wrist.head_local)
        wrist_tail_mesh = src.matrix_world.inverted() @ (arm.matrix_world @ wrist.tail_local)
        wrist_axis_mesh = (wrist_tail_mesh - wrist_head_mesh).normalized()
        weighted_sum = Vector((0.0, 0.0, 0.0))
        weight_total = 0.0
        for vertex in src.data.vertices:
            w = weight_map.get(vertex.index, 0.0)
            if w > 0.0:
                weighted_sum += vertex.co * w
                weight_total += w
        hand_centroid = weighted_sum / weight_total if weight_total else Vector((0.0, 0.0, 0.0))
        wrist_info={
            "head_local":[round(v,6) for v in wrist.head_local],
            "tail_local":[round(v,6) for v in wrist.tail_local],
            "vector_local":[round(v,6) for v in (wrist.tail_local-wrist.head_local)],
            "parent_name": wrist.parent.name if wrist.parent else None,
            "parent_head_local":[round(v,6) for v in wrist.parent.head_local] if wrist.parent else None,
            "parent_tail_local":[round(v,6) for v in wrist.parent.tail_local] if wrist.parent else None,
            "children":[b.name for b in arm.data.bones if b.parent == wrist],
            "head_mesh_local":[round(v,6) for v in wrist_head_mesh],
            "tail_mesh_local":[round(v,6) for v in wrist_tail_mesh],
            "axis_mesh_local":[round(v,6) for v in wrist_axis_mesh],
            "weighted_hand_centroid_mesh_local":[round(v,6) for v in hand_centroid],
            "centroid_projection_from_head":[round(v,6) for v in ((hand_centroid-wrist_head_mesh).dot(wrist_axis_mesh),)],
        }
        bone_weight_coverage={}
        for bone_name in HAND_NAMES:
            group=src.vertex_groups.get(bone_name)
            if group is None: continue
            idx=group.index
            weighted=sum(1 for vertex in src.data.vertices if any(m.group==idx and m.weight>0.05 for m in vertex.groups))
            bone_weight_coverage[bone_name]=weighted
        variant_stats.append({
            "object":src.name,"vertices":verts,"faces":faces,
            "boundary_edges":boundary_edges,"materials":len(src.data.materials),
            "connected_face_components":len(component_sizes),
            "largest_component_faces":component_sizes[:10],
            "wrist_bone":wrist_info,
            "bone_weight_coverage":bone_weight_coverage
        })
    if not variant_objects: raise RuntimeError(f"No hand geometry extracted at threshold {threshold}")
    # Retain only one armature and all its joints for now. The export is isolated
    # geometrically; bone pruning is deferred until the imported result is proven.
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True); bpy.context.view_layer.objects.active=arm
    for obj in variant_objects: obj.select_set(True)
    name=f"{source.stem}-right-hand-w{int(threshold*100):02d}.glb"
    target=outdir/name
    bpy.ops.export_scene.gltf(filepath=str(target),export_format="GLB",use_selection=True,
        export_skins=True,export_animations=False,export_apply=False)
    report["thresholds"][str(threshold)]={"file":name,"objects":variant_stats}
    print(f"HAND_EXTRACT_VARIANT: threshold={threshold} file={name} objects={variant_stats}")
Path(outdir/"extraction-report.json").write_text(json.dumps(report,indent=2))
print("HAND_EXTRACTION_COMPLETE")
