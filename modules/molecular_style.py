"""Shared molecular materials for AutoChemy, Live NTOs, PES and the ASE canvas."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageTk, ImageColor

COLORS = {'H':'#f8fafc','C':'#a1a7ad','N':'#315efb','O':'#ff343a','S':'#ffdc2f',
          'P':'#ff912b','F':'#85e957','CL':'#39d851','BR':'#be4937','I':'#a24ade',
          'B':'#ffb3af','SI':'#eab485','FE':'#ee854e','CU':'#db934b','AU':'#ffcd25',
          'ZN':'#929cda','MG':'#73e667','NA':'#ae84fa','CA':'#74de62','K':'#9965e9'}
from modules.native_engine import _platform_info, load_or_build_cpp_library

_plat, _arch, _ext, _abi = _platform_info()
_prebuilt = (f"turbomole_surface_{_plat}_{_arch}{_ext}",) + (("turbomole_surface.so",) if _plat == "linux" else ())

def _bind_molecule(native_lib):
    fn = native_lib.molecule
    P,I = ct.c_void_p,ct.c_int
    fn.argtypes = [P,I,P,I,ct.c_float,I,I,P,P]
    fn.restype = I
    return fn

_draw = load_or_build_cpp_library(
    "turbomole_surface",
    "turbomole_surface.cpp",
    prebuilt_names=_prebuilt,
    bind_fn=_bind_molecule,
)


@lru_cache(maxsize=256)
def rgb(color):
    return ImageColor.getrgb(color)[:3]


@lru_cache(maxsize=128)
def sphere(color,size):
    """Reusable shaded sprite for ASE and the portable renderer."""
    y,x = np.ogrid[:size,:size]
    x = (x+.5)*2/size-1
    y = 1-(y+.5)*2/size
    r2 = x*x+y*y
    z = np.sqrt(np.maximum(0,1-r2))
    key = np.maximum(0,-.42*x+.52*y+.74*z)
    fill = np.maximum(0,.76*x-.35*y+.48*z)
    gloss = np.maximum(0,-.255*x+.31*y+.916*z)**32
    light = (.56+.55*key+.18*fill)*(1-.36*(1-z)**2)
    a = np.empty((size,size,4),dtype='u1')
    a[:,:,:3] = np.clip(light[:,:,None]*color+108*gloss[:,:,None],0,255)
    a[:,:,3] = np.clip((1-np.sqrt(r2))*size/2+.5,0,1)*255
    return Image.fromarray(a)


def ase_ball(canvas,cache,color,selected,bbox):
    x,y,x2,y2 = bbox
    size = int(round(x2-x))
    if not 4<=size<=384 or abs((y2-y)-size)>2:
        return False
    key = (color,size)
    if key not in cache:
        col = tuple(q//257 for q in canvas.winfo_rgb(color))
        if col in ((128,128,128),(144,144,144)):
            col = rgb(COLORS['C'])
        cache[key] = ImageTk.PhotoImage(sphere(col,size),master=canvas)
    canvas.create_image((x+x2)/2,(y+y2)/2,image=cache[key])
    if selected:
        canvas.create_oval(x-1,y-1,x2+1,y2+1,outline='#00bca9',width=3)
    return True


def molecule(canvas,atoms,bonds,bond_radius,quick=False):
    """Projected x,y,z and sphere radii are all in screen pixels."""
    w,h = max(1,canvas.winfo_width()),max(1,canvas.winfo_height())
    ss = 1 if quick or w*h>1100000 else 2
    bg = tuple(q//257 for q in canvas.winfo_rgb(canvas['bg']))
    if _draw is not None and w*h*ss*ss<=12000000:
        data = np.asarray(atoms,dtype='f4').reshape(-1,7).copy()
        data[:,:4] *= ss
        edges = np.ascontiguousarray(bonds,dtype='i4').reshape(-1,3)
        dest = np.empty((h*ss,w*ss,3),dtype='u1')
        background = np.array(bg,dtype='u1')
        if _draw(data.ctypes.data,len(data),edges.ctypes.data,len(edges),bond_radius*ss,
                 w*ss,h*ss,background.ctypes.data,dest.ctypes.data):
            image = Image.fromarray(dest)
            return image.resize((w,h),Image.Resampling.LANCZOS) if ss>1 else image
    image = Image.new('RGB',(w,h),bg)
    draw = ImageDraw.Draw(image)
    for i,j,order in bonds:
        a,b = atoms[i],atoms[j]
        mid = ((a[0]+b[0])/2,(a[1]+b[1])/2)
        for end in (a,b):
            draw.line([end[:2],mid],fill=tuple(end[4:]),width=max(1,round(bond_radius*2)))
    for x,y,z,r,*color in sorted(atoms,key=lambda a:a[2]):
        size = min(384,max(3,round(2*r)))
        ball = sphere(tuple(color),size)
        image.paste(ball,(round(x-size/2),round(y-size/2)),ball)
    return image
