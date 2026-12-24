"""The wallpapers of the Phone screen page (host/syncpad/webui/walls), made with Blender:\n   blender -b --factory-startup -P wallpapers.py -- sand|water|cloth|snow|copper OUT.png   (cloth is silk.webp)"""
import bpy,sys,math,numpy as np
kind=sys.argv[sys.argv.index("--")+1]; out=sys.argv[sys.argv.index("--")+2]
bpy.ops.wm.read_factory_settings(use_empty=True); sc=bpy.context.scene
name=kind; kind={"snow":"sand","copper":"cloth"}.get(kind,kind); K={"snow":40,"copper":70}.get(name,0)
rng=np.random.default_rng(4)
def noise(x,y,f,seed):
    r=np.random.default_rng(seed+K); v=0*x
    for _ in range(14):
        a=r.uniform(0,6.283); k=f*r.uniform(.6,1.4); v=v+np.sin(k*(x*np.cos(a)+y*np.sin(a))+r.uniform(0,6.283))
    return v/14**.5
W,L=8.,14.; nx,ny=900,1500
x,y=np.meshgrid(np.linspace(-W/2,W/2,nx),np.linspace(-L/2,L/2,ny))
def saw(p,s):                                   # a gentle windward side and a steep lee side
    p=(p/(2*np.pi))%1; return np.where(p<s,.5-.5*np.cos(np.pi*p/s),.5+.5*np.cos(np.pi*(p-s)/(1-s)))
if kind=="sand":
    warp=.9*noise(x,y,.55,1)
    p=1.05*(y*.8+x*.75)+warp*1.6
    big=saw(p,.74); z=1.25*big*(.75+.25*noise(x,y,.4,2))
    rp=44*(y*.35-x*.9)+3.2*noise(x,y,1.1,3)+4*big; z=z+.0075*saw(rp,.62)*(.35+.65*np.clip(1.2-big,0,1))
    col,rough=(.105,.098,.072),.95
elif kind=="cloth":
    u=x*.92+y*.38+.55*noise(x,y,.6,5)+.22*noise(x,y,1.3,6)
    z=.42*np.sin(1.9*u)+.2*np.sin(3.7*u+1.3*noise(x,y,.5,7))+.07*np.sin(8*u+2*noise(x,y,.8,8))+.25*noise(x,y,.5,9)
    col,rough=(.03,.045,.028),.5
else:                                           # water
    z=.10*noise(x,y,2.2,11)+.045*noise(x+.1*noise(x,y,2,1),y*1.5,5.5,12)+.016*noise(x,y*1.6,12,13)
    col,rough=(.004,.012,.012),.06
v=np.stack([x,y,z],-1).reshape(-1,3); i=np.arange(nx*ny).reshape(ny,nx)
f=np.stack([i[:-1,:-1],i[:-1,1:],i[1:,1:],i[1:,:-1]],-1).reshape(-1,4)
if name=="snow": col=(.5,.55,.62)
if name=="copper": col,rough=(.12,.035,.014),.42
m=bpy.data.meshes.new("m"); m.vertices.add(len(v)); m.vertices.foreach_set("co",v.ravel()); m.loops.add(f.size); m.loops.foreach_set("vertex_index",f.ravel())
m.polygons.add(len(f)); m.polygons.foreach_set("loop_start",np.arange(0,f.size,4)); m.update(calc_edges=True); m.shade_smooth()
o=bpy.data.objects.new("o",m); sc.collection.objects.link(o)
mat=bpy.data.materials.new("a"); mat.use_nodes=True; n=mat.node_tree; b=n.nodes["Principled BSDF"]; b.inputs["Base Color"].default_value=(*col,1); b.inputs["Roughness"].default_value=rough
if kind=="cloth": b.inputs["Sheen"].default_value=.6; b.inputs["Anisotropic"].default_value=.6
if kind=="sand":
    t=n.nodes.new("ShaderNodeTexNoise"); t.inputs["Scale"].default_value=260; bu=n.nodes.new("ShaderNodeBump"); bu.inputs["Strength"].default_value=.22; bu.inputs["Distance"].default_value=.02
    g=n.nodes.new("ShaderNodeTexCoord"); n.links.new(g.outputs["Object"],t.inputs["Vector"]); n.links.new(t.outputs[0],bu.inputs["Height"]); n.links.new(bu.outputs[0],b.inputs["Normal"])
m.materials.append(mat)
def light(t,e,c,rot,loc=(0,0,5),size=1):
    d=bpy.data.lights.new("l",t); d.energy=e; d.color=c
    if t=="SUN": d.angle=math.radians(size)
    else: d.size=size
    q=bpy.data.objects.new("l",d); q.rotation_euler=[math.radians(a) for a in rot]; q.location=loc; sc.collection.objects.link(q)
if name=="snow": SUN=(2.0,(.62,.78,1))
else: SUN=(9,(1,.86,.62))
w=bpy.data.worlds.new("w"); sc.world=w; w.use_nodes=True; bg=w.node_tree.nodes["Background"]
if kind=="sand": light("SUN",SUN[0],SUN[1],(0,76,28),size=1.2); bg.inputs[0].default_value=(.10,.15,.22,1); bg.inputs[1].default_value=.12 if name=="snow" else .55
elif kind=="cloth": light("SUN",4,(1,.95,.82),(0,68,20),size=9); light("SUN",.5,(.5,.75,1),(0,-60,0),size=20); bg.inputs[0].default_value=(.1,.13,.12,1); bg.inputs[1].default_value=.35
else:
    tc=w.node_tree.nodes.new("ShaderNodeTexCoord"); s=w.node_tree.nodes.new("ShaderNodeSeparateXYZ"); r=w.node_tree.nodes.new("ShaderNodeValToRGB"); l=w.node_tree.links
    l.new(tc.outputs["Generated"],s.inputs[0]); l.new(s.outputs["Z"],r.inputs[0]); l.new(r.outputs[0],bg.inputs[0])
    e=r.color_ramp.elements; e[0].position=0; e[0].color=(1,.52,.2,1); e[1].position=.75; e[1].color=(.02,.06,.1,1); q=e.new(.16); q.color=(.75,.42,.28,1); q=e.new(.38); q.color=(.12,.18,.24,1); bg.inputs[1].default_value=1.1
c=bpy.data.cameras.new("c"); co=bpy.data.objects.new("c",c); sc.collection.objects.link(co); sc.camera=co; c.sensor_fit="VERTICAL"
if kind=="water": co.location=(0,-6.5,2.3); co.rotation_euler=(math.radians(47),0,0); c.angle=math.radians(52)
elif kind=="sand": co.location=(0,-4.2,6.2); co.rotation_euler=(math.radians(33),0,0); c.angle=math.radians(52)
else: co.location=(0,0,9); c.angle=math.radians(50)
r=sc.render; r.engine="CYCLES"; r.resolution_x=720; r.resolution_y=1584; sc.cycles.samples=128; sc.cycles.use_denoising=True; sc.view_settings.view_transform="Filmic"; sc.view_settings.look="Medium High Contrast"
try:
    p=bpy.context.preferences.addons["cycles"].preferences
    for t in ("OPTIX","CUDA","HIP","ONEAPI"):
        try: p.compute_device_type=t
        except TypeError: continue
        p.get_devices()
        if any(d.type==t for d in p.devices):
            for d in p.devices: d.use=d.type==t
            sc.cycles.device="GPU"; print("GPU",t); break
except Exception as e: print(e)
r.filepath=out; r.image_settings.file_format="PNG"; bpy.ops.render.render(write_still=True)
