"""In-process, linked NTO surfaces. Only the mesh changes with isovalue."""
import ctypes as ct
from pathlib import Path
import math
import weakref
import numpy as np
from PIL import Image
from modules.turbomole_input import geometry, BOHR

P,I,F = ct.c_void_p,ct.c_int,ct.c_float
from modules.native_engine import _platform_info, load_or_build_cpp_library

_plat, _arch, _ext, _abi = _platform_info()
_prebuilt = (f"turbomole_surface_{_plat}_{_arch}{_ext}",) + (("turbomole_surface.so",) if _plat == "linux" else ())

def _bind_turbomole_fast(native_lib):
    native_lib.surface.argtypes = [P,I,I,I,P,F]
    native_lib.surface.restype = P
    native_lib.drop_surface.argtypes = [P]
    native_lib.drop_surface.restype = None
    native_lib.paint.argtypes = [P,P,I,P,I,P,P,F,I,I,F,P]
    native_lib.paint.restype = I
    return native_lib

lib = load_or_build_cpp_library(
    "turbomole_surface",
    "turbomole_surface.cpp",
    prebuilt_names=_prebuilt,
    bind_fn=_bind_turbomole_fast,
)


def grid_mesh(path,level):
    with path.open('rb') as f:
        header = f.read(44)
        little = header[:4]==b'\x03\0\0\0'
        dtype = '<' if little else '>'
        rank,kind,nz,ny,nx = np.frombuffer(header[:20],dtype+'i4').tolist()
        bounds = np.frombuffer(header[20:],dtype+'f4').reshape(3,2)[::-1].astype('f4',order='C')
        size = nx*ny*nz
        if rank!=3 or min(nx,ny,nz)<2 or size>64000000 or size*4+44!=path.stat().st_size:
            raise ValueError('Expected a binary TURBOMOLE grid of up to 64 million samples.')
        g = np.fromfile(f,dtype+'f4',count=size).astype('f4',copy=False)
    if g.size!=size or not np.isfinite(g).all() or not np.isfinite(bounds).all() or np.any(np.diff(bounds)<=0):
        raise ValueError('Invalid grid dimensions or samples.')
    mesh = lib.surface(g.ctypes.data,nx,ny,nz,bounds.ctypes.data,level)
    if not mesh:
        raise ValueError('Surface empty or too complex. Adjust the isovalue or use Jmol.')
    return mesh


class Scene:
    def __init__(self,folder,files,level):
        if not math.isfinite(level) or not 0<level<10:
            raise ValueError('Choose an isovalue between 0 and 10.')
        rows = geometry((folder/'coord').read_text() if (folder/'coord').is_file() else (folder/'coord.xyz').read_text())
        xyz = np.array([r[1:4] for r in rows],dtype='f4')*BOHR
        if not np.isfinite(xyz).all() or np.max(np.abs(xyz))>1.e6 or len(rows)>5000:
            raise ValueError('Unsupported geometry size.')
        from modules.molecular_style import COLORS, rgb
        radii = {'C':.76,'N':.71,'O':.66,'H':.31,'F':.57,'S':1.05,'Cl':1.02,'Br':1.2}
        self.atoms = np.array([(*p,.187 if r[0]=='H' else .284,*rgb(COLORS.get(r[0].upper(),'#ba95de')))
                               for p,r in zip(xyz,rows)],dtype='f4')
        self.center = (xyz.min(0)+xyz.max(0))*.5
        self.span = 2*(np.linalg.norm(xyz-self.center,axis=1).max()+1.1)
        rad = np.array([radii.get(r[0],1.15) for r in rows])
        bonds = []
        for i,p in enumerate(xyz):
            dist = np.linalg.norm(xyz[:i]-p,axis=1)
            bonds.extend((i,j) for j in np.flatnonzero((dist>.25)&(dist<1.21*(rad[i]+rad[:i]))))
        self.bonds = np.array(bonds,dtype='i4')
        self.meshes = []
        for path in files:
            mesh = grid_mesh(path,level)
            weakref.finalize(self,lib.drop_surface,mesh)
            self.meshes.append(mesh)

    def draw(self,x,y,zoom,opacity,quick=False):
        x,y = math.radians(x),math.radians(y)
        a,b,c,d = math.cos(x),math.sin(x),math.cos(y),math.sin(y)
        rotation = np.array([[c,d*b,d*a],[0,a,-b],[-d,c*b,c*a]],dtype='f4')
        width,height = (450,360) if quick else (1350,1080)
        scale = height/self.span*zoom/90
        pictures = []
        for mesh in self.meshes:
            buf = np.empty((height,width,3),dtype='u1')
            if not lib.paint(mesh,self.atoms.ctypes.data,len(self.atoms),self.bonds.ctypes.data,len(self.bonds),
                             rotation.ctypes.data,self.center.ctypes.data,scale,width,height,opacity/100,buf.ctypes.data):
                raise ValueError('Could not render grid.')
            image = Image.fromarray(buf)
            if not quick:
                image = image.resize((900,720),Image.Resampling.LANCZOS)
            pictures.append(image)
        return pictures
