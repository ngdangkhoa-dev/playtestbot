extends Node3D
## Spin Cube — the smallest possible PlaytestBot demo game.
##
## A 3D cube spins and counts its rotations. PlaytestBot drives it:
## - ui_accept (key action) makes the cube pulse,
## - holding W (key code) tilts the cube,
## - boost() (call action) triples the spin speed for 3 seconds.
## The whole scene is built in code so the project stays tiny.

var _cube: MeshInstance3D
var _label: Label3D
var _angle := 0.0
var _base_speed := 1.2
var _boost_left := 0.0
var _pulse := 0.0
var _rotations := 0


func _ready() -> void:
	var world_env := WorldEnvironment.new()
	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.07, 0.09, 0.13)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.55, 0.6, 0.7)
	env.ambient_light_energy = 0.7
	world_env.environment = env
	add_child(world_env)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-50, -35, 0)
	sun.light_energy = 1.3
	add_child(sun)

	var camera := Camera3D.new()
	camera.position = Vector3(0, 1.7, 4.4)
	camera.rotation_degrees = Vector3(-18, 0, 0)
	add_child(camera)

	var floor_mesh := MeshInstance3D.new()
	var plane := PlaneMesh.new()
	plane.size = Vector2(12, 12)
	floor_mesh.mesh = plane
	floor_mesh.position = Vector3(0, -0.9, 0)
	var floor_mat := StandardMaterial3D.new()
	floor_mat.albedo_color = Color(0.16, 0.18, 0.22)
	floor_mesh.material_override = floor_mat
	add_child(floor_mesh)

	_cube = MeshInstance3D.new()
	var box := BoxMesh.new()
	box.size = Vector3(1.3, 1.3, 1.3)
	_cube.mesh = box
	var cube_mat := StandardMaterial3D.new()
	cube_mat.albedo_color = Color(0.92, 0.38, 0.14)
	_cube.material_override = cube_mat
	add_child(_cube)

	_label = Label3D.new()
	_label.position = Vector3(0, 1.9, 0)
	_label.pixel_size = 0.008
	_label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	_label.text = "rotations: 0"
	add_child(_label)
	print("SPIN-CUBE ready")


func _input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_accept"):
		_pulse = 1.0
		print("SPIN-CUBE pulse")


func boost() -> void:
	_boost_left = 3.0
	print("SPIN-CUBE boost!")


func _process(delta: float) -> void:
	if _boost_left > 0.0:
		_boost_left -= delta
	if _pulse > 0.0:
		_pulse = maxf(0.0, _pulse - delta * 2.0)
	var speed := _base_speed
	if _boost_left > 0.0:
		speed *= 3.0
	_angle += speed * delta
	if _angle >= TAU:
		_angle -= TAU
		_rotations += 1
		_label.text = "rotations: %d" % _rotations
	_cube.rotation.y = _angle
	var target_tilt := 0.0
	if Input.is_key_pressed(KEY_W):
		target_tilt = -0.6
	_cube.rotation.x = lerpf(_cube.rotation.x, target_tilt, 0.2)
	var s := 1.0 + 0.3 * _pulse
	_cube.scale = Vector3(s, s, s)
