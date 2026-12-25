"""A picture of what a .blend holds, for the Catalog.

    blender --background --factory-startup --python blend_thumb.py -- '{"blend": path, "out": png}'

Prints THUMB|ok, or THUMB_ERR|why. The file is opened with its scripts off and is never saved.
"""
import json
import sys

import bpy
from mathutils import Vector

a = json.loads(sys.argv[sys.argv.index("--") + 1])
bpy.ops.wm.open_mainfile(filepath=a["blend"], load_ui=False, use_scripts=False)
scene = bpy.context.scene
bpy.context.view_layer.update()
pts = [o.matrix_world @ Vector(c) for o in scene.objects
       if o.type == "MESH" and not o.hide_render and o.visible_get() for c in o.bound_box]
if not pts:
    print("THUMB_ERR|no visible mesh")
    sys.exit(0)
mn = Vector(min(p[i] for p in pts) for i in range(3))
mx = Vector(max(p[i] for p in pts) for i in range(3))
mid, size = (mn + mx) / 2, max((mx - mn).length, 1e-4)
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE"
scene.view_settings.view_transform = "Standard"
scene.use_nodes = False
scene.render.use_sequencer = False
scene.render.film_transparent = True
scene.render.resolution_x = scene.render.resolution_y = 512
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
for o in scene.objects:
    if o.type != "MESH":
        o.hide_render = True
cam = bpy.data.objects.new("thumb", bpy.data.cameras.new("thumb"))
scene.collection.objects.link(cam)
cam.data.type = "ORTHO"
cam.data.ortho_scale = size
cam.data.clip_start, cam.data.clip_end = size * 0.01, size * 10
view = Vector((0.55, -1.0, 0.35)).normalized()
cam.location = mid + view * size * 3
cam.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
scene.camera = cam
scene.render.filepath = a["out"]
bpy.ops.render.render(write_still=True)
print("THUMB|ok")
