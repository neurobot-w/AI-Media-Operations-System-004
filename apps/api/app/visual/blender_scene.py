# ruff: noqa
"""Procedural 3D scenes, run inside Blender: ``blender -b -P blender_scene.py -- job.json``.

This file is executed by Blender's own Python (it imports ``bpy``); the application
never imports it. Every scene is built from primitives; materials are procedural or dressed with CC0
texture sets (Poly Haven, ambientCG) passed in ``params.textures``, so no model files are downloaded and nothing depicts a real person.
"""

import json
import math
import random
import sys

import bpy  # type: ignore[import-not-found]
from mathutils import Vector, noise  # type: ignore[import-not-found]

job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
rng = random.Random(int(job.get("seed", 0)))
FRAMES = int(job["frames"])
ACCENT = [c / 255 for c in job.get("accent", [255, 200, 44])]
params = job.get("params") or {}
tune = job.get("tune") or {}

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, FRAMES
scene.render.fps = int(job.get("fps", 30))
scene.render.resolution_x = int(job["width"])
scene.render.resolution_y = int(job["height"])
scene.render.resolution_percentage = 100
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = int(job.get("samples", 16))
scene.cycles.max_bounces = 3
scene.cycles.use_adaptive_sampling = True
try:
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
except Exception:  # denoiser not built in: render without it
    scene.cycles.use_denoising = False
scene.render.film_transparent = bool(job.get("transparent"))
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA" if job.get("transparent") else "RGB"
scene.view_settings.view_transform = "Filmic"
scene.view_settings.look = "Medium High Contrast"
scene.view_settings.exposure = float(tune.get("exposure", 0.0))

world = bpy.data.worlds.new("world")
scene.world = world
world.use_nodes = True
background = world.node_tree.nodes["Background"]
background.inputs[0].default_value = (0.012, 0.016, 0.028, 1.0)
background.inputs[1].default_value = 1.0


TEXTURES = params.get("textures") or {}


def _textured(mat, shader, color, surface, scale):
    """Dress a material with a downloaded CC0 texture set (colour, normal, roughness).

    Projected in world space from three sides, so stretched boxes keep square texels,
    and tinted by the scene colour so the shot keeps its grade.
    """
    maps = TEXTURES.get(surface) or {}
    if not maps.get("color"):
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    position = nodes.new("ShaderNodeNewGeometry")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (scale, scale, scale)
    links.new(position.outputs["Position"], mapping.inputs["Vector"])

    def image(path, data):
        node = nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(path, check_existing=True)
        if data:
            node.image.colorspace_settings.name = "Non-Color"
        node.projection = "BOX"
        node.projection_blend = 0.25
        links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        return node

    albedo = image(maps["color"], False)
    tint = nodes.new("ShaderNodeMixRGB")
    tint.blend_type = "MULTIPLY"
    tint.inputs["Fac"].default_value = 1.0
    # A texture's albedo averages about 0.4; scale so the result keeps the scene colour.
    tint.inputs["Color2"].default_value = (*[min(c / 0.4, 2.0) for c in color], 1.0)
    links.new(albedo.outputs["Color"], tint.inputs["Color1"])
    links.new(tint.outputs["Color"], shader.inputs["Base Color"])
    if maps.get("roughness"):
        links.new(image(maps["roughness"], True).outputs["Color"], shader.inputs["Roughness"])
    if maps.get("normal"):
        bump = nodes.new("ShaderNodeNormalMap")
        bump.inputs["Strength"].default_value = 0.9
        links.new(image(maps["normal"], True).outputs["Color"], bump.inputs["Color"])
        links.new(bump.outputs["Normal"], shader.inputs["Normal"])


def material(name, color, rough=0.7, emit=0.0, metal=0.0, surface=None, scale=0.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (*color, 1.0)
    shader.inputs["Roughness"].default_value = rough
    shader.inputs["Metallic"].default_value = metal
    if emit:
        shader.inputs["Emission Color"].default_value = (*color, 1.0)
        shader.inputs["Emission Strength"].default_value = emit
    elif surface:
        _textured(mat, shader, color, surface, scale)
    return mat


def add(obj_op, mat=None, **kwargs):
    obj_op(**kwargs)
    obj = bpy.context.active_object
    if mat is not None:
        obj.data.materials.append(mat)
    return obj


def light(kind, location, energy, color=(1, 1, 1), size=4.0, rotation=(0, 0, 0)):
    data = bpy.data.lights.new(kind.lower(), kind)
    data.energy = energy
    data.color = color
    if kind == "AREA":
        data.size = size
    obj = bpy.data.objects.new(kind.lower(), data)
    obj.location = location
    obj.rotation_euler = rotation
    scene.collection.objects.link(obj)
    return obj


def camera(path, target, lens=35.0):
    """A camera that moves along ``path`` (list of xyz) and keeps looking at ``target``."""
    data = bpy.data.cameras.new("camera")
    data.lens = lens
    cam = bpy.data.objects.new("camera", data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    aim = bpy.data.objects.new("aim", None)
    aim.location = target
    scene.collection.objects.link(aim)
    track = cam.constraints.new("TRACK_TO")
    track.target = aim
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"
    scale = float(tune.get("camera_distance", 1.0))
    for number, point in enumerate(path):
        offset = Vector(point) - Vector(target)
        cam.location = Vector(target) + offset * scale
        frame = 1 + round(number * (FRAMES - 1) / max(len(path) - 1, 1))
        cam.keyframe_insert("location", frame=frame)
    if cam.animation_data and cam.animation_data.action:
        for curve in cam.animation_data.action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = "BEZIER"
                key.easing = "EASE_IN_OUT"
    return cam


def globe():
    tex = bpy.data.images.load(params["texture"])
    mat = bpy.data.materials.new("earth")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    image = nodes.new("ShaderNodeTexImage")
    image.image = tex
    shader = nodes["Principled BSDF"]
    links.new(image.outputs["Color"], shader.inputs["Base Color"])
    shader.inputs["Roughness"].default_value = 0.85
    earth = add(bpy.ops.mesh.primitive_uv_sphere_add, mat, segments=96, ring_count=48, radius=1.0)
    bpy.ops.object.shade_smooth()
    pin = material("pin", ACCENT, emit=6.0)
    places = params.get("places") or []
    centre = Vector((0, 0, 0))
    for place in places:
        lat, lon = math.radians(float(place["lat"])), math.radians(float(place["lon"]))
        point = Vector((math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)))
        add(bpy.ops.mesh.primitive_uv_sphere_add, pin, radius=0.03, location=point * 1.005)
        centre += point
    if places:
        centre.normalize()
    else:
        centre = Vector((1, 0, 0.3)).normalized()
    side = centre.cross(Vector((0, 0, 1))).normalized()
    far = centre * 6.4 + side * 3.0 + Vector((0, 0, 1.2))
    near = centre * 4.1 + side * 0.4 + Vector((0, 0, 0.35))
    mid = (far + near) / 2 + side * 0.4
    camera([far, mid, near], (0, 0, 0), lens=50)
    light("SUN", (0, 0, 0), 3.2, rotation=(centre + side * 0.8 + Vector((0, 0, 0.5))).to_track_quat("Z", "Y").to_euler())
    light("AREA", tuple(centre * 5), 300, color=(0.6, 0.75, 1.0), size=6,
          rotation=centre.to_track_quat("Z", "Y").to_euler())
    earth.rotation_euler = (0, 0, 0)


def terrain():
    size, cells = 24.0, 150
    mesh = bpy.data.meshes.new("land")
    verts, faces = [], []
    offset = Vector((rng.uniform(0, 50), rng.uniform(0, 50), 0))
    relief = float(params.get("relief", 1.0))
    for iy in range(cells + 1):
        for ix in range(cells + 1):
            x, y = (ix / cells - 0.5) * size, (iy / cells - 0.5) * size
            p = Vector((x * 0.16, y * 0.16, 0)) + offset
            h = noise.fractal(p, 1.0, 2.0, 6) * 2.4 * relief
            ridge = max(0.0, 1.0 - abs(x) / 5.0)  # a valley down the middle for the camera
            verts.append((x, y, h * (1.0 - 0.75 * ridge)))
    for iy in range(cells):
        for ix in range(cells):
            a = iy * (cells + 1) + ix
            faces.append((a, a + 1, a + cells + 2, a + cells + 1))
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    land = bpy.data.objects.new("land", mesh)
    scene.collection.objects.link(land)
    for poly in mesh.polygons:
        poly.use_smooth = True
    mat = bpy.data.materials.new("ground")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    geo = nodes.new("ShaderNodeNewGeometry")
    split = nodes.new("ShaderNodeSeparateXYZ")
    ramp = nodes.new("ShaderNodeValToRGB")
    scale = nodes.new("ShaderNodeMapRange")
    scale.inputs[1].default_value, scale.inputs[2].default_value = -2.0, 2.6
    stops = ramp.color_ramp.elements
    stops[0].position, stops[0].color = 0.0, (0.05, 0.09, 0.07, 1)
    stops[1].position, stops[1].color = 1.0, (0.85, 0.85, 0.82, 1)
    middle = stops.new(0.45)
    middle.color = (0.28, 0.24, 0.17, 1)
    links.new(geo.outputs["Position"], split.inputs[0])
    links.new(split.outputs["Z"], scale.inputs[0])
    links.new(scale.outputs[0], ramp.inputs[0])
    links.new(ramp.outputs[0], nodes["Principled BSDF"].inputs["Base Color"])
    nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.95
    mesh.materials.append(mat)
    marker = material("marker", ACCENT, emit=8.0)
    add(bpy.ops.mesh.primitive_cylinder_add, marker, radius=0.05, depth=2.2, location=(0, 3.5, 0.9))
    camera([(0.6, -11, 3.4), (-0.5, -6, 2.6), (0.3, -1.5, 2.2)], (0, 3.5, 0.4), lens=28)
    light("SUN", (0, 0, 10), 4.0, color=(1.0, 0.9, 0.78), rotation=(math.radians(62), 0, math.radians(35)))
    background.inputs[0].default_value = (0.05, 0.07, 0.11, 1.0)


def _ground(color=(0.05, 0.055, 0.065), size=120, surface=None):
    return add(bpy.ops.mesh.primitive_plane_add, material("ground", color, rough=0.9, surface=surface, scale=0.25), size=size)


def city():
    _ground(surface="asphalt")
    tones = [material(f"block{i}", (0.16 + i * 0.05,) * 3, rough=0.6, surface="concrete") for i in range(4)]
    glow = material("glow", ACCENT, emit=4.0)
    span = int(params.get("blocks", 9))
    for ix in range(-span, span + 1):
        for iy in range(-span, span + 1):
            if ix % 4 == 0 or iy % 5 == 0:
                continue  # streets
            dist = math.hypot(ix, iy)
            height = max(0.5, rng.uniform(0.6, 2.2) + max(0.0, 7.0 - dist) * rng.uniform(0.3, 1.1))
            block = add(bpy.ops.mesh.primitive_cube_add, rng.choice(tones), size=1,
                        location=(ix * 1.25, iy * 1.25, height / 2))
            block.scale = (0.95, 0.95, height)
    tower = add(bpy.ops.mesh.primitive_cube_add, glow, size=1, location=(0.6, 0.6, 5.2))
    tower.scale = (0.7, 0.7, 10.4)
    camera([(17, -19, 11), (12, -15, 7.5), (7.5, -10.5, 5.2)], (0.6, 0.6, 4.2), lens=32)
    light("SUN", (0, 0, 10), 3.0, color=(1.0, 0.86, 0.7), rotation=(math.radians(66), 0, math.radians(-40)))
    light("AREA", (0, 0, 30), 2500, color=(0.5, 0.6, 1.0), size=40)


def factory():
    _ground((0.07, 0.065, 0.06), surface="asphalt")
    wall = material("wall", (0.32, 0.2, 0.15), rough=0.85, surface="brick")
    roof = material("roof", (0.12, 0.13, 0.15), rough=0.5, metal=0.4, surface="corrugated")
    stack = material("stack", (0.4, 0.22, 0.16), rough=0.9, surface="brick", scale=0.8)
    lit = material("lit", ACCENT, emit=5.0)
    for row in range(3):
        y = row * 7.0
        hall = add(bpy.ops.mesh.primitive_cube_add, wall, size=1, location=(0, y, 1.6))
        hall.scale = (16, 5, 3.2)
        for bay in range(-3, 4):
            ridge = add(bpy.ops.mesh.primitive_cone_add, roof, vertices=4, radius1=1.7, depth=1.3,
                        location=(bay * 2.2, y, 3.85), rotation=(0, 0, math.radians(45)))
            ridge.scale = (1, 2.1, 1)
            window = add(bpy.ops.mesh.primitive_cube_add, lit, size=1, location=(bay * 2.2, y - 2.52, 1.7))
            window.scale = (0.9, 0.05, 1.1)
    for x, y, h in ((-9.5, 3, 11), (9.5, 10, 13), (-9.5, 15, 9)):
        add(bpy.ops.mesh.primitive_cone_add, stack, vertices=24, radius1=0.9, radius2=0.55, depth=h,
            location=(x, y, h / 2))
        for puff in range(5):
            smoke = material(f"smoke{x}{puff}", (0.5, 0.5, 0.52), rough=1.0)
            ball = add(bpy.ops.mesh.primitive_ico_sphere_add, smoke, subdivisions=2,
                       radius=0.7 + puff * 0.35, location=(x + puff * 0.9, y, h + 0.8 + puff * 1.1))
            ball.keyframe_insert("location", frame=1)
            ball.location = (x + puff * 0.9 + 1.6, y, h + 2.0 + puff * 1.3)
            ball.keyframe_insert("location", frame=FRAMES)
    camera([(-24, -20, 4.0), (-19, -17, 6.5), (-13, -14, 9.5)], (0, 6, 3.0), lens=30)
    light("SUN", (0, 0, 10), 3.4, color=(1.0, 0.8, 0.62), rotation=(math.radians(70), 0, math.radians(-55)))
    light("AREA", (0, 0, 30), 1800, color=(0.5, 0.6, 0.9), size=50)
    background.inputs[0].default_value = (0.06, 0.05, 0.05, 1.0)


def crowd():
    _ground((0.04, 0.04, 0.045), surface="concrete")
    dark = material("figure", (0.012, 0.012, 0.014), rough=1.0)
    count = int(params.get("count", 160))
    cols = 20
    for index in range(count):
        row, col = divmod(index, cols)
        x = (col - cols / 2) * 0.62 + rng.uniform(-0.14, 0.14)
        y = row * 0.7 + rng.uniform(-0.12, 0.12)
        tall = rng.uniform(1.5, 1.85)
        body = add(bpy.ops.mesh.primitive_cone_add, dark, vertices=10, radius1=0.2, radius2=0.13,
                   depth=tall - 0.28, location=(x, y, (tall - 0.28) / 2))
        body.scale = (1.15, 0.7, 1)
        add(bpy.ops.mesh.primitive_uv_sphere_add, dark, segments=10, ring_count=6, radius=0.115,
            location=(x, y, tall - 0.1))
    wall = add(bpy.ops.mesh.primitive_plane_add, material("backdrop", ACCENT, emit=2.2), size=60,
               location=(0, count / cols * 0.7 + 9, 8), rotation=(math.radians(90), 0, 0))
    wall.scale = (1, 0.4, 1)
    camera([(-6.5, -6.5, 1.7), (-2, -6.2, 1.9), (3.5, -5.5, 2.3)], (0, 3, 1.3), lens=40)
    light("AREA", (0, -8, 9), 500, color=(0.55, 0.65, 1.0), size=12, rotation=(math.radians(50), 0, 0))
    background.inputs[0].default_value = (0.02, 0.02, 0.03, 1.0)


def colonnade():
    _ground((0.3, 0.27, 0.22), size=160, surface="rock")
    stone = material("stone", (0.62, 0.57, 0.48), rough=0.9, surface="stone")
    pairs = int(params.get("columns", 9))
    for side in (-1, 1):
        for index in range(pairs):
            y = index * 3.2
            add(bpy.ops.mesh.primitive_cube_add, stone, size=1, location=(side * 3.4, y, 0.2)).scale = (1.3, 1.3, 0.4)
            add(bpy.ops.mesh.primitive_cylinder_add, stone, vertices=20, radius=0.48, depth=6.2,
                location=(side * 3.4, y, 3.5))
            add(bpy.ops.mesh.primitive_cube_add, stone, size=1, location=(side * 3.4, y, 6.75)).scale = (1.25, 1.25, 0.32)
        beam = add(bpy.ops.mesh.primitive_cube_add, stone, size=1,
                   location=(side * 3.4, (pairs - 1) * 1.6, 7.3))
        beam.scale = (1.4, pairs * 3.2 + 1, 0.8)
    add(bpy.ops.mesh.primitive_cube_add, material("door", ACCENT, emit=3.0), size=1,
        location=(0, pairs * 3.2 + 2, 2.6)).scale = (2.4, 0.2, 5.2)
    camera([(0.9, -9, 1.7), (0.3, -4, 1.8), (-0.4, 2.5, 2.0)], (0, pairs * 3.2, 2.6), lens=28)
    light("SUN", (0, 0, 10), 4.5, color=(1.0, 0.85, 0.65), rotation=(math.radians(58), 0, math.radians(72)))
    background.inputs[0].default_value = (0.09, 0.08, 0.07, 1.0)


def institution():
    """A civic building: steps, a row of columns, a pediment, one lit doorway."""
    _ground((0.09, 0.09, 0.1), size=160, surface="asphalt")
    stone = material("stone", (0.5, 0.5, 0.52), rough=0.85, surface="plaster")
    dark = material("dark", (0.05, 0.05, 0.06), rough=0.9, surface="concrete")
    lit = material("lit", ACCENT, emit=4.0)
    for step in range(6):
        slab = add(bpy.ops.mesh.primitive_cube_add, stone, size=1, location=(0, -step * 0.55, 0.15 + (5 - step) * 0.3))
        slab.scale = (22 + step * 0.6, 6 + step * 1.1, 0.3)
    top = 1.95
    hall = add(bpy.ops.mesh.primitive_cube_add, dark, size=1, location=(0, 3.2, top + 4))
    hall.scale = (20, 5, 8)
    columns = int(params.get("columns", 8))
    for index in range(columns):
        x = (index - (columns - 1) / 2) * 2.5
        add(bpy.ops.mesh.primitive_cylinder_add, stone, vertices=24, radius=0.5, depth=7.2,
            location=(x, 0.2, top + 3.6))
        add(bpy.ops.mesh.primitive_cube_add, stone, size=1, location=(x, 0.2, top + 7.35)).scale = (1.3, 1.3, 0.3)
    beam = add(bpy.ops.mesh.primitive_cube_add, stone, size=1, location=(0, 0.4, top + 8.1))
    beam.scale = (21.5, 2.2, 1.2)
    pediment = add(bpy.ops.mesh.primitive_cylinder_add, stone, vertices=3, radius=1, depth=1,
                   location=(0, 0.4, top + 10.0), rotation=(math.radians(90), 0, 0))
    pediment.scale = (12.4, 2.6, 2.2)
    add(bpy.ops.mesh.primitive_cube_add, lit, size=1, location=(0, 0.72, top + 2.4)).scale = (1.9, 0.1, 4.8)
    camera([(-20, -46, 2.4), (-13, -40, 3.4), (-6, -33, 5.0)], (0, 0.5, top + 4.6), lens=30)
    light("SUN", (0, 0, 10), 0.9, color=(0.8, 0.86, 1.0), rotation=(math.radians(62), 0, math.radians(38)))
    light("AREA", (0, -6, 6), 260, color=(1.0, 0.9, 0.75), size=10, rotation=(math.radians(75), 0, 0))
    background.inputs[0].default_value = (0.02, 0.025, 0.04, 1.0)


def archive():
    """A records room: two walls of drawers down a corridor, one drawer lit and open."""
    _ground((0.05, 0.05, 0.055), surface="concrete")
    steel = material("steel", (0.2, 0.21, 0.22), rough=0.45, metal=0.7, surface="rusty_metal")
    face = material("face", (0.28, 0.29, 0.3), rough=0.5, metal=0.5, surface="metal", scale=1.2)
    lit = material("lit", ACCENT, emit=2.5)
    depth = int(params.get("bays", 14))
    chosen = (1, depth // 3, 2)
    for side in (-1, 1):
        for bay in range(depth):
            y = bay * 1.3
            cabinet = add(bpy.ops.mesh.primitive_cube_add, steel, size=1, location=(side * 2.1, y, 2.0))
            cabinet.scale = (1.0, 1.24, 4.0)
            for level in range(5):
                here = (side, bay, level) == chosen
                drawer = add(bpy.ops.mesh.primitive_cube_add, lit if here else face, size=1,
                             location=(side * 1.56, y, 0.45 + level * 0.78))
                drawer.scale = (0.08 if not here else 0.5, 1.1, 0.66)
                if here:
                    drawer.keyframe_insert("location", frame=1)
                    drawer.location.x = side * 1.2
                    drawer.keyframe_insert("location", frame=max(FRAMES // 2, 2))
    for lamp in range(0, depth, 4):
        light("AREA", (0, lamp * 1.3, 4.6), 160, color=(0.8, 0.9, 1.0), size=1.2)
    camera([(0.15, -7.5, 1.65), (0.05, -4.2, 1.7), (-0.2, -1.2, 1.75)],
           (chosen[0] * 1.3, chosen[1] * 1.3, 0.45 + chosen[2] * 0.78), lens=26)
    background.inputs[0].default_value = (0.008, 0.01, 0.014, 1.0)


def network():
    """Linked nodes in space: one lit in the accent, the links drawn as rods."""
    count = max(4, min(int(params.get("nodes", 7)), 12))
    plain = material("node", (0.75, 0.76, 0.78), rough=0.35, metal=0.2)
    lead = material("lead", ACCENT, emit=5.0)
    rod = material("rod", (0.4, 0.42, 0.46), rough=0.6)
    points = [Vector((0, 0, 0))]
    for index in range(1, count):
        angle = index * 2.39996
        radius = 2.6 + 0.55 * index
        points.append(Vector((math.cos(angle) * radius, math.sin(angle) * radius * 0.6,
                              math.sin(angle * 1.7) * radius * 0.75)))
    for index, point in enumerate(points):
        add(bpy.ops.mesh.primitive_uv_sphere_add, lead if index == 0 else plain, segments=24,
            ring_count=12, radius=0.62 if index == 0 else rng.uniform(0.3, 0.46), location=point)
    links = [(0, i) for i in range(1, count)] + [(i, i + 2) for i in range(1, count - 2, 3)]
    for a, b in links:
        span = points[b] - points[a]
        link = add(bpy.ops.mesh.primitive_cylinder_add, rod, vertices=8, radius=0.035, depth=span.length,
                   location=(points[a] + points[b]) / 2)
        link.rotation_euler = span.to_track_quat("Z", "Y").to_euler()
    camera([(9, -19, 4.5), (4, -20, 3.2), (-2, -20, 2.0)], (0, 0, 0), lens=34)
    light("AREA", (6, -8, 9), 1800, color=(0.75, 0.85, 1.0), size=8, rotation=(math.radians(40), 0, math.radians(30)))
    light("AREA", (-8, 4, -3), 500, color=(1.0, 0.85, 0.7), size=6)
    background.inputs[0].default_value = (0.006, 0.008, 0.014, 1.0)


TEMPLATES = {
    "institution": institution,
    "archive": archive,
    "network": network,
    "globe": globe,
    "terrain": terrain,
    "city": city,
    "factory": factory,
    "crowd": crowd,
    "historical_environment": colonnade,
}
TEMPLATES[job["template"]]()

stills = job.get("stills")
if stills:
    for frame in stills:
        scene.frame_set(int(frame))
        scene.render.filepath = f"{job['out_dir']}/frame_{int(frame):04d}.png"
        bpy.ops.render.render(write_still=True)
else:
    step = max(int(job.get("step", 1)), 1)
    for frame in range(1, FRAMES + 1, step):
        scene.frame_set(frame)
        scene.render.filepath = f"{job['out_dir']}/frame_{frame:04d}.png"
        bpy.ops.render.render(write_still=True)
print("NEURO_BLENDER_DONE")
