extends SceneTree

var capture_viewport: Viewport
var output_dir := "res://build/replacement_hand"
var hand: Node3D
var skeleton: Skeleton3D
var camera: Camera3D
var view_center := Vector3.ZERO
var view_radius := 1.0
var neutral_bone_rotations: Array[Quaternion] = []

func _initialize() -> void:
	call_deferred("_run")

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() < 2:
		push_error("REPLACEMENT_HAND_TEST_FAILED: expected asset path and output directory")
		quit(2)
		return
	var asset_path := args[0]
	output_dir = args[1]
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(output_dir))
	root.size = Vector2i(1280, 720)
	root.get_viewport().set_size(Vector2i(1280, 720))
	capture_viewport = root.get_viewport()

	var packed := load(asset_path) as PackedScene
	if packed == null:
		_fail("Godot could not import GLB as PackedScene: " + asset_path)
		return
	var stage := Node3D.new()
	stage.name = "ReplacementHandStage"
	root.add_child(stage)
	var world := WorldEnvironment.new()
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.075, 0.09, 0.12)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.72, 0.76, 0.84)
	env.ambient_light_energy = 0.85
	world.environment = env
	stage.add_child(world)
	var light := DirectionalLight3D.new()
	light.rotation_degrees = Vector3(-32.0, -28.0, 0.0)
	light.light_energy = 2.0
	stage.add_child(light)
	camera = Camera3D.new()
	camera.fov = 42.0
	stage.add_child(camera)

	hand = packed.instantiate() as Node3D
	if hand == null:
		_fail("Imported GLB root is not Node3D")
		return
	stage.add_child(hand)
	await process_frame
	await process_frame
	var meshes := hand.find_children("*", "MeshInstance3D", true, false)
	var skeletons := hand.find_children("*", "Skeleton3D", true, false)
	if meshes.is_empty():
		_fail("No MeshInstance3D was imported")
		return
	if skeletons.size() != 1:
		_fail("Expected one Skeleton3D, got %d" % skeletons.size())
		return
	skeleton = skeletons[0] as Skeleton3D
	var bounds := _mesh_bounds()
	if bounds.size.length() < 0.001:
		_fail("Imported mesh has empty bounds")
		return
	var center := bounds.get_center()
	view_center = center
	hand.position -= center
	await process_frame
	bounds = _mesh_bounds()
	center = bounds.get_center()
	view_center = center
	var distance := maxf(maxf(bounds.size.x, bounds.size.y) * 2.2, bounds.size.z * 2.2)
	view_radius = distance
	camera.near = 0.01
	camera.far = 100.0
	camera.position = center + Vector3(0.0, 0.0, distance)
	camera.look_at(center, Vector3.UP)
	camera.make_current()

	var surface_count := 0
	var material_count := 0
	var skin_count := 0
	for node in meshes:
		var mi := node as MeshInstance3D
		surface_count += mi.mesh.get_surface_count() if mi.mesh != null else 0
		if mi.mesh != null:
			for surface in range(mi.mesh.get_surface_count()):
				if mi.mesh.surface_get_material(surface) != null:
					material_count += 1
		if mi.skin != null:
			skin_count += 1
	print("REPLACEMENT_HAND_IMPORT: asset=%s meshes=%d skeleton_bones=%d surfaces=%d material_surfaces=%d skinned_meshes=%d bounds=%s" % [
		asset_path, meshes.size(), skeleton.get_bone_count(), surface_count, material_count, skin_count, str(bounds.size)
	])
	if skin_count != meshes.size():
		_fail("Not every imported mesh has a Skin resource")
		return
	if material_count == 0:
		_fail("No imported material found")
		return

	await process_frame
	await RenderingServer.frame_post_draw
	var neutral := capture_viewport.get_texture().get_image()
	if not await _save("yaw_000.png"):
		return
	for angle in [90, 180, 270]:
		# Orbit the camera around the fixed rig instead of rotating the imported
		# armature root; this avoids changing skin-space transforms during inspection.
		var radians := deg_to_rad(float(angle))
		camera.position = view_center + Vector3(sin(radians) * view_radius, 0.0, cos(radians) * view_radius)
		camera.look_at(view_center, Vector3.UP)
		await process_frame
		await RenderingServer.frame_post_draw
		if not await _save("yaw_%03d.png" % angle):
			return
	camera.position = view_center + Vector3(0.0, 0.0, view_radius)
	camera.look_at(view_center, Vector3.UP)
	await process_frame
	await RenderingServer.frame_post_draw
	neutral = capture_viewport.get_texture().get_image()

	var finger_names := ["finger1", "finger2", "finger3", "finger4", "finger5"]
	neutral_bone_rotations.clear()
	for bone_index in range(skeleton.get_bone_count()):
		neutral_bone_rotations.append(skeleton.get_bone_pose_rotation(bone_index))
	for finger in range(5):
		_restore_neutral_pose()
		var found := 0
		var pose_index := 0
		var base_name: String = finger_names[finger]
		var metacarpal := skeleton.find_bone("metacarpal%d.R" % (finger + 1))
		if metacarpal >= 0:
			skeleton.set_bone_pose_rotation(metacarpal, neutral_bone_rotations[metacarpal] * Quaternion(Vector3.RIGHT, deg_to_rad(8.0)))
			found += 1
		for joint in range(1, 4):
			var bone := skeleton.find_bone("%s-%d.R" % [base_name, joint])
			if bone >= 0:
				skeleton.set_bone_pose_rotation(bone, neutral_bone_rotations[bone] * Quaternion(Vector3.RIGHT, deg_to_rad(8.0 * joint)))
				found += 1
				pose_index = bone
		if found < 3:
			_fail("Missing articulated bones for %s (found %d)" % [base_name, found])
			return
		await process_frame
		await RenderingServer.frame_post_draw
		var posed := capture_viewport.get_texture().get_image()
		var changed := _count_different_pixels(neutral, posed)
		print("REPLACEMENT_HAND_FINGER_TEST: finger=%s joints_found=%d changed_samples=%d" % [base_name, found, changed])
		if changed < 8:
			_fail("Independent finger deformation not visible for " + base_name)
			return
		if not await _save("finger_%d_bent.png" % (finger + 1)):
			return
		_restore_neutral_pose()
		await process_frame
		await RenderingServer.frame_post_draw

	print("REPLACEMENT_HAND_GODOT_VISUAL_TEST_PASS: four orientations and five independent finger poses captured")
	quit(0)

func _restore_neutral_pose() -> void:
	for bone_index in range(mini(skeleton.get_bone_count(), neutral_bone_rotations.size())):
		skeleton.set_bone_pose_rotation(bone_index, neutral_bone_rotations[bone_index])

func _mesh_bounds() -> AABB:
	var found := false
	var combined := AABB()
	for node in hand.find_children("*", "MeshInstance3D", true, false):
		var mi := node as MeshInstance3D
		if mi.mesh == null:
			continue
		var box := mi.global_transform * mi.get_aabb()
		combined = box if not found else combined.merge(box)
		found = true
	return combined

func _count_different_pixels(a: Image, b: Image) -> int:
	if a == null or b == null or a.get_size() != b.get_size():
		return 0
	var changed := 0
	for y in range(0, a.get_height(), 4):
		for x in range(0, a.get_width(), 4):
			if a.get_pixel(x, y).is_equal_approx(b.get_pixel(x, y)) == false:
				changed += 1
	return changed

func _save(filename: String) -> bool:
	await process_frame
	await RenderingServer.frame_post_draw
	var image := capture_viewport.get_texture().get_image()
	if image == null or image.is_empty():
		_fail("Empty viewport image: " + filename)
		return false
	var background := Color(0.075, 0.09, 0.12)
	var foreground := 0
	var colors := {}
	for y in range(0, image.get_height(), 4):
		for x in range(0, image.get_width(), 4):
			var px := image.get_pixel(x, y)
			colors[px.to_rgba32()] = true
			if Vector3(px.r, px.g, px.b).distance_to(Vector3(background.r, background.g, background.b)) > 0.06:
				foreground += 1
	var path := ProjectSettings.globalize_path(output_dir.path_join(filename))
	if image.save_png(path) != OK:
		_fail("Could not save " + path)
		return false
	print("REPLACEMENT_HAND_CAPTURE: file=%s colors=%d foreground_samples=%d" % [path, colors.size(), foreground])
	if colors.size() < 20 or foreground < 100:
		_fail("Blank or near-blank image: " + filename)
		return false
	return true

func _fail(message: String) -> void:
	push_error("REPLACEMENT_HAND_GODOT_TEST_FAILED: " + message)
	quit(1)
