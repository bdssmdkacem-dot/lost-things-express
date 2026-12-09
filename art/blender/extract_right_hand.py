import bpy, bmesh, json, sys
from pathlib import Path
from mathutils import Vector

def args_after_dash():
    return sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []

args=args_after_dash()
if len(args) != 2:
    raise RuntimeError("Usage: source.glb output_directory")
source=Path(args[0]); outdir=Path(args[1]); outdir.mkdir(parents=True,exist_ok=True)

HAND_NAMES=(
 "wrist.R",
 "finger1-1.R","finger1-2.R","finger1-3.R","metacarpal1.R",
 "finger2-1.R","finger2-2.R","finger2-3.R","metacarpal2.R",
 "finger3-1.R","finger3-2.R","finger3-3.R","metacarpal3.R",
 "finger4-1.R","finger4-2.R","finger4-3.R","metacarpal4.R",
 "finger5-1.R","finger5-2.R","finger5-3.R"
)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=str(source))
armatures=[o for o in bpy.context.scene.objects if o.type=="ARMATURE"]
if len(armatures)!=1:
    raise RuntimeError(f"Expected exactly one armature, found {len(armatures)}")
arm=armatures[0]
missing=[n for n in HAND_NAMES if n not in arm.data.bones]
if missing:
    raise RuntimeError("Missing required hand bones: "+", ".join(missing))

meshes=[o for o in bpy.context.scene.objects if o.type=="MESH"]
if not meshes:
    raise RuntimeError("No source mesh objects")

# Select the source mesh carrying the strongest complete hand rig influence.
ranked=[]
for obj in meshes:
    groups={g.name:g for g in obj.vertex_groups}
    if not all(n in groups for n in HAND_NAMES):
        continue
    totals={n:0.0 for n in HAND_NAMES}
    counts={n:0 for n in HAND_NAMES}
    for v in obj.data.vertices:
        for membership in v.groups:
            group_name=next((g.name for g in obj.vertex_groups if g.index==membership.group),None)
            if group_name in totals and membership.weight>0.05:
                totals[group_name]+=membership.weight
                counts[group_name]+=1
    complete=sum(1 for n in HAND_NAMES if counts[n]>0)
    ranked.append((complete,sum(totals.values()),obj,totals,counts))
if not ranked:
    raise RuntimeError("No source mesh contains all right-hand vertex groups")
ranked.sort(key=lambda item:(item[0],item[1]),reverse=True)
complete,total,mesh,weight_totals,weight_counts=ranked[0]
if complete != len(HAND_NAMES):
    raise RuntimeError(f"Hand rig coverage incomplete: {complete}/{len(HAND_NAMES)} groups")

# Express the wrist joint and its axis in the actual mesh-local coordinate frame.
wrist=arm.data.bones["wrist.R"]
arm_world=arm.matrix_world
mesh_world=mesh.matrix_world
mesh_inverse=mesh_world.inverted()
head_mesh=mesh_inverse @ (arm_world @ wrist.head_local)
tail_mesh=mesh_inverse @ (arm_world @ wrist.tail_local)
axis_mesh=(tail_mesh-head_mesh).normalized()
if axis_mesh.length < 0.99:
    raise RuntimeError("Invalid wrist axis")
# Keep a small proximal cuff of the forearm so the cut does not remove the wrist joint.
wrist_length=(tail_mesh-head_mesh).length
plane_point=head_mesh-axis_mesh*max(0.004,wrist_length*0.18)

# Measure the weighted hand centroid before cutting; it must lie on the retained side.
group_indices={g.name:g.index for g in mesh.vertex_groups if g.name in HAND_NAMES}
hand_weight_sum=0.0
weighted_centroid=Vector((0.0,0.0,0.0))
for v in mesh.data.vertices:
    w=sum(m.weight for m in v.groups if m.group in set(group_indices.values()))
    if w>0:
        weighted_centroid += v.co*w
        hand_weight_sum += w
if hand_weight_sum<=0:
    raise RuntimeError("No hand weights found on source mesh")
weighted_centroid /= hand_weight_sum
centroid_projection=(weighted_centroid-plane_point).dot(axis_mesh)
if centroid_projection <= 0:
    raise RuntimeError("Wrist cut plane orientation excludes the hand region")

bm=bmesh.new()
bm.from_mesh(mesh.data)
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()
bm.faces.ensure_lookup_table()

# Cut the untouched source surface with one plane, then retain only its hand-side region.
bmesh.ops.bisect_plane(
    bm, geom=list(bm.verts)+list(bm.edges)+list(bm.faces),
    dist=1e-6, plane_co=plane_point, plane_no=axis_mesh,
    clear_inner=False, clear_outer=False
)
remove_faces=[f for f in bm.faces if (f.calc_center_median()-plane_point).dot(axis_mesh)<-1e-6]
if remove_faces:
    bmesh.ops.delete(bm,geom=remove_faces,context="FACES")
loose_edges=[e for e in bm.edges if not e.link_faces]
if loose_edges:
    bmesh.ops.delete(bm,geom=loose_edges,context="EDGES")
loose_verts=[v for v in bm.verts if not v.link_edges]
if loose_verts:
    bmesh.ops.delete(bm,geom=loose_verts,context="VERTS")

# Close every resulting boundary loop as actual mesh faces; no hidden cap object/material.
boundary=[e for e in bm.edges if e.is_boundary]
if not boundary:
    raise RuntimeError("Expected a wrist cut boundary, but none was generated")
bmesh.ops.holes_fill(bm,edges=boundary,sides=0)
bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
bm.verts.ensure_lookup_table()
bm.edges.ensure_lookup_table()
bm.faces.ensure_lookup_table()

# Reject any result with open edges or disconnected surface islands.
open_edges=sum(1 for e in bm.edges if e.is_boundary)
remaining=set(bm.faces)
components=[]
while remaining:
    seed=remaining.pop()
    stack=[seed]
    count=0
    while stack:
        face=stack.pop(); count+=1
        for edge in face.edges:
            for linked in edge.link_faces:
                if linked in remaining:
                    remaining.remove(linked); stack.append(linked)
    components.append(count)
components.sort(reverse=True)
if open_edges != 0:
    raise RuntimeError(f"New hand surface still has {open_edges} open boundary edges")
if len(components) != 1:
    raise RuntimeError(f"New hand surface is disconnected: {len(components)} face components")

bm.to_mesh(mesh.data)
bm.free()
mesh.data.update()

# Verify all five finger chains remain weighted after the geometric cut.
finger_chains={
 "thumb":["finger1-1.R","finger1-2.R","finger1-3.R","metacarpal1.R"],
 "index":["finger2-1.R","finger2-2.R","finger2-3.R","metacarpal2.R"],
 "middle":["finger3-1.R","finger3-2.R","finger3-3.R","metacarpal3.R"],
 "ring":["finger4-1.R","finger4-2.R","finger4-3.R","metacarpal4.R"],
 "little":["finger5-1.R","finger5-2.R","finger5-3.R"]
}
coverage={}
for chain,names in finger_chains.items():
    chain_counts={}
    for name in names:
        group=mesh.vertex_groups.get(name)
        if group is None:
            chain_counts[name]=0
        else:
            chain_counts[name]=sum(
                1 for v in mesh.data.vertices
                if any(m.group==group.index and m.weight>0.05 for m in v.groups)
            )
    coverage[chain]=chain_counts
    if not any(chain_counts.values()):
        raise RuntimeError(f"No retained skin weights for {chain}")

# Preserve the source armature, complete skinning groups and source material assignments.
for modifier in list(mesh.modifiers):
    if modifier.type!="ARMATURE":
        mesh.modifiers.remove(modifier)
mesh.name="RightHand_ConnectedSource"
for obj in list(bpy.context.scene.objects):
    if obj not in (arm,mesh):
        bpy.data.objects.remove(obj,do_unlink=True)
bpy.ops.object.select_all(action="DESELECT")
arm.select_set(True); mesh.select_set(True)
bpy.context.view_layer.objects.active=arm

target=outdir/(source.stem+"-right-hand-connected.glb")
bpy.ops.export_scene.gltf(
    filepath=str(target),export_format="GLB",use_selection=True,
    export_skins=True,export_animations=False,export_apply=False
)
report={
 "source":source.name,"output":target.name,
 "method":"source_surface_wrist_plane_bisect_and_real_boundary_fill",
 "mesh":mesh.name,"vertices":len(mesh.data.vertices),"faces":len(mesh.data.polygons),
 "open_boundary_edges":open_edges,"connected_face_components":len(components),
 "component_face_counts":components[:10],
 "wrist":{
  "parent":wrist.parent.name if wrist.parent else None,
  "head_mesh_local":[round(x,6) for x in head_mesh],
  "tail_mesh_local":[round(x,6) for x in tail_mesh],
  "axis_mesh_local":[round(x,6) for x in axis_mesh],
  "cut_plane_point_mesh_local":[round(x,6) for x in plane_point],
  "hand_centroid_mesh_local":[round(x,6) for x in weighted_centroid],
  "centroid_projection_from_cut":[round(centroid_projection,6)]
 },
 "finger_weight_coverage":coverage,
 "materials":[m.name if m else None for m in mesh.data.materials]
}
(outdir/"connected-hand-report.json").write_text(json.dumps(report,indent=2))
print("CONNECTED_SOURCE_HAND_REPORT",json.dumps(report))
print("CONNECTED_SOURCE_HAND_EXPORT_PASS")
