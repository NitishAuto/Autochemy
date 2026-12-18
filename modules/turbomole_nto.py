"""Natural transition orbitals from TURBOMOLE proper, with offscreen rendering."""
from pathlib import Path
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
from queue import Queue, Empty
from modules import turbomole_dialogs as filedialog
from tkinter import ttk, messagebox
from modules import turbomole_fast as fast
from modules.turbomole_input import BOHR, ELEMENTS, geometry, groups, key
from modules.turbomole_results import parse, NTO


def cube(source, target, atoms):
    """TURBOMOLE gOpenMol PLT: z,y,x dimensions, Å bounds, x fastest."""
    import numpy as np
    with source.open('rb') as f:
        header = f.read(44)
        if len(header)!=44:
            raise ValueError('Incomplete PLT header')
        endian = '<' if header[:4]==b'\x03\0\0\0' else '>'
        rank,kind,*shape = np.frombuffer(header[:20],endian+'i4').tolist()
        bounds = np.frombuffer(header[20:],endian+'f4').astype(float).reshape(3,2)[::-1] / BOHR
        if rank!=3 or min(shape)<2 or math.prod(shape)*4!=source.stat().st_size-44:
            raise ValueError('Expected a 3D binary TURBOMOLE PLT grid.')
        if not np.isfinite(bounds).all() or np.any(bounds[:,1]<=bounds[:,0]):
            raise ValueError('Invalid PLT bounds')
        grid = np.fromfile(f,endian+'f4').reshape(shape).transpose(2,1,0)
    with target.open('w') as f:
        f.write('TURBOMOLE natural transition orbital\nSigned amplitude\n')
        f.write('%5d %14.8f %14.8f %14.8f\n'%(len(atoms),*bounds[:,0]))
        for i,n in enumerate(grid.shape):
            step = [0.,0.,0.]
            step[i] = (bounds[i,1]-bounds[i,0])/(n-1)
            f.write('%5d %14.8f %14.8f %14.8f\n'%(n,*step))
        for el,x,y,z,_ in atoms:
            a = ELEMENTS.index(el)+1
            f.write('%5d %12.6f %14.8f %14.8f %14.8f\n'%(a,a,x,y,z))
        for layer in grid:
            for row in layer:
                for i in range(0,len(row),6):
                    f.write(' '.join('%.7E'%v for v in row[i:i+6])+'\n')


def program(name):
    exe = shutil.which(name)
    if not exe and name=='proper' and os.environ.get('TURBODIR') and os.environ.get('TURBOMOLE_SYSNAME'):
        exe = Path(os.environ['TURBODIR'])/'bin'/os.environ['TURBOMOLE_SYSNAME']/'proper'
    if not exe and name=='proper':
        base = Path(os.environ.get('TURBODIR') or '/home/turbomole/TURBOMOLE-release')
        exe = next((p for p in (base/'bin').glob('*/proper') if '_' not in p.parent.name.split('gnu')[-1] and os.access(p,os.X_OK)),None)
    if not exe and name=='jmol' and Path('/usr/local/bin/jmol').exists():
        exe = '/usr/local/bin/jmol'
    if not exe or not os.access(exe,os.X_OK):
        raise ValueError('Could not find '+name+'. Start AutoChemy with that program on PATH.')
    return str(exe)


def image_bytes(path):
    # Jmol writes an invalid ancillary pHYs chunk and appends its session.
    # Retain PNG image chunks with original checksums, stopping at IEND.
    from io import BytesIO
    from PIL import Image
    raw = path.read_bytes()
    chunks = [raw[:8]]
    offset = 8
    while offset+12<=len(raw):
        end = offset+12+int.from_bytes(raw[offset:offset+4],'big')
        kind = raw[offset+4:offset+8]
        if kind in (b'IHDR',b'PLTE',b'tRNS',b'IDAT',b'IEND'):
            chunks.append(raw[offset:end])
        offset = end
        if kind==b'IEND':
            break
    data = b''.join(chunks)
    with Image.open(BytesIO(data)) as im:
        im.load()
    return data


def render(folder,files,engine,level,rx,ry,zoom,opacity=50):
    if not math.isfinite(level) or not 0<level<10:
        raise ValueError('Enter an isovalue between 0 and 10.')
    atoms = geometry((folder/'coord').read_text() if (folder/'coord').is_file() else (folder/'coord.xyz').read_text())
    with tempfile.TemporaryDirectory(prefix='autochemy_nto_') as tmp:
        d = Path(tmp)
        xyz = ''.join(f'{a} {x*BOHR:.10f} {y*BOHR:.10f} {z*BOHR:.10f}\n' for a,x,y,z,_ in atoms)
        (d/'mol.xyz').write_text(f'{len(atoms)}\nNTO\n'+xyz)
        names = ('hole','particle')
        if engine=='Jmol':
            script = ['load "mol.xyz"', 'background white','set frank off','spacefill 15%','wireframe 0.095',
                      f'rotate x {rx}',f'rotate y {ry}',f'zoom {zoom}']
            for name,src in zip(names,files):
                cube(src,d/(name+'.cube'),atoms)
                script += ['isosurface delete',f'isosurface ID orbital sign red blue cutoff {level} "{name}.cube"',
                           f'color isosurface translucent {1-opacity/100:.3f}',
                           f'write IMAGE 900 720 PNG "{name}.png"']
            (d/'view.spt').write_text(';\n'.join(script+['exit'])+';\n')
            args = [program('jmol'),'-n','-s','view.spt']
        else:
            script = ['open mol.xyz','set bgColor white','style ball','color byelement','color @H* lightgray','view','lighting soft']
            for i,(name,src) in enumerate(zip(names,files),2):
                shutil.copyfile(src,d/(name+'.plt'))
                script += [f'open {name}.plt',f'volume #{i} level -{level} level {level} color red color blue step 1',f'transparency #{i} {100-opacity} target s']
            script += [f'turn x {rx}',f'turn y {ry}','view',f'zoom {zoom/110}','hide #3 models',
                       'save hole.png width 900 height 720','hide #2 models','show #3 models',
                       'save particle.png width 900 height 720','exit']
            (d/'view.cxc').write_text('\n'.join(script)+'\n')
            args = [program('chimerax'),'--offscreen','--nostatus','--exit','view.cxc']
        result = subprocess.run(args,cwd=d,capture_output=True,text=True,errors='replace',timeout=120)
        log = result.stdout+result.stderr
        paths = [d/(name+'.png') for name in names]
        if result.returncode or not all(p.is_file() for p in paths) or 'script ERROR' in log:
            raise ValueError(engine+' could not render this pair.\n'+log[-600:])
        return tuple(image_bytes(p) for p in paths)


VECTOR = re.compile(r'CCRE[0-9-]+')
PAIR = re.compile(r'nto_occ(?:_(.+))?_(\d+)\.plt',re.I)


def vectors(folder):
    return sorted(p.name for p in folder.iterdir() if VECTOR.fullmatch(p.name) and p.is_file())


def discover(folder):
    """Include the selected folder and the two-level layout of the NTO batch script."""
    found = {}
    locations = [folder]
    for child in sorted(folder.iterdir()):
        if child.is_dir() and not child.is_symlink() and not child.name.startswith('.'):
            locations.append(child)
            if child.name.lower().startswith(('nto','autochemy_nto')):
                locations.extend(p for p in sorted(child.iterdir()) if p.is_dir() and not p.is_symlink())
    for sub in locations:
        for occ in sorted(sub.glob('nto_occ_*.plt')):
            m = PAIR.fullmatch(occ.name)
            vir = occ.with_name(occ.name.replace('nto_occ_', 'nto_vir_',1))
            if m and vir.is_file() and occ.is_file():
                label = str(sub.relative_to(folder)) if sub!=folder else folder.name
                if m[1] and m[1]!=sub.name:
                    label += ' / '+m[1]
                found.setdefault(label,{})[int(m[2])] = (occ,vir)
    return found


def contributions(folder,tag=''):
    choices = []
    for path in sorted(folder.glob('*.out')):
        if not re.search('nto|proper',path.name,re.I) or path.stat().st_size>16*1024**2:
            continue
        data = path.read_text(errors='replace')
        rows = parse(data).get(NTO,[])
        match = re.search(r'vector\s+(CCRE[\d-]+)',data)
        if rows:
            choices.append((path.stem,match[1] if match else '',{int(row[0]):row for _,row in rows}))
    if len(choices)>1:
        choices = [item for item in choices if tag and item[0].lower().endswith('_'+tag.lower())]
    return choices[0][1:] if len(choices)==1 else ('',{})


def generate(source,vector,count,dest):
    """Work only on clean copies. Input, logs and grids remain in the new directory."""
    if not VECTOR.fullmatch(vector) or not 1<=count<=50:
        raise ValueError('Choose a CCRE vector and 1–50 pairs.')
    proper = program('proper')
    required = ('control','coord','basis','auxbasis','mos',vector)
    for name in required:
        if not (source/name).is_file() or not (source/name).stat().st_size:
            raise ValueError('Missing '+name+' in the original CC2 calculation.')
    text = (source/'control').read_text()
    clean = ''.join(g for g in groups(text) if key(g) not in
                    ('$tmpdir','$ntos_occ','$ntos_vir','$actual','$last','$end','$copy','$roothome'))
    if '$ricc2' not in clean or '$scfmo' not in clean:
        raise ValueError('Select the original closed-shell ricc2 folder with its MO files.')
    for file in re.findall(r'\bfile\s*=\s*(\S+)',clean):
        if not re.fullmatch(r'[\w.-]+',file) or file in ('.','..'):
            raise ValueError('External file reference in control. Prepare a self-contained CC2 folder.')
    dest.mkdir(exist_ok=False)
    for name in (*required[1:],'energy','gradient','exstates','syminfo'):
        if (source/name).is_file():
            shutil.copyfile(source/name,dest/name)
    (dest/'control').write_text(clean.rstrip()+'\n$end\n')
    commands = f'mos\n  ntos\n    {vector}\nend\ngrid\n  nto 1-{count}\nend\nq\n'
    (dest/'proper.in').write_text(commands)
    with (dest/'proper.out').open('w') as log:
        proc = subprocess.run([proper],cwd=dest,input=commands,stdout=log,stderr=subprocess.STDOUT,
                              text=True,timeout=600,env={**os.environ,'TURBODIR':os.environ.get('TURBODIR') or str(Path(proper).parents[2]),'OMP_NUM_THREADS':'1','PARNODES':'1'})
    pairs = discover(dest)
    if proc.returncode or not pairs:
        raise ValueError('No complete NTO pair generated. Check '+str(dest/'proper.out'))
    return dest


class NTOView(ttk.Frame):
    def __init__(self,parent):
        super().__init__(parent,padding=7)
        self.source = None
        self.sets = {}
        self.cache = {}
        self.busy = False
        self.images = []
        self.photos = []
        self.rx,self.ry,self.zoom = 22,0,90
        self.controls = []
        self.scene = self.scene_key = self.frame_id = None
        self.resize_id = None
        def row():
            f = ttk.Frame(self)
            f.pack(fill='x',pady=2)
            return f
        def button(f,label,fn):
            w = ttk.Button(f,text=label,command=fn)
            w.pack(side='left',padx=2)
            self.controls.append(w)
        def combo(f,label,width,fn=None):
            ttk.Label(f,text=label).pack(side='left',padx=(4,3))
            w = ttk.Combobox(f,state='readonly',width=width)
            w.pack(side='left',fill='x',expand=True,padx=2)
            if fn:
                w.bind('<<ComboboxSelected>>',lambda _:fn())
            self.controls.append(w)
            return w
        top = row()
        button(top,'Open CC2 / NTO folder…',self.open)
        self.location = ttk.Label(top,text='Select a calculation with CCRE vectors or existing PLT pairs.')
        self.location.pack(side='left',fill='x',expand=True,padx=6)
        self.location.bind('<Configure>',lambda e:self.location.configure(wraplength=max(180,e.width-10)))
        line = row()
        self.vector = combo(line,'Vector',18,self.vector_changed)
        ttk.Label(line,text='Pairs').pack(side='left',padx=4)
        self.count = ttk.Spinbox(line,from_=1,to=50,width=4)
        self.count.set('2')
        self.count.pack(side='left')
        self.controls.append(self.count)
        button(line,'Generate NTOs…',self.generate)
        line = row()
        self.state = combo(line,'State',22,self.state_changed)
        self.pair = combo(line,'Pair',5,self.display)
        self.engine = combo(line,'Render with',10,self.display)
        self.engine.configure(values=(('Live',) if fast.lib else ())+('Jmol','ChimeraX'))
        self.engine.set('Live' if fast.lib else 'Jmol' if shutil.which('jmol') else 'ChimeraX')
        line = row()
        ttk.Label(line,text='Isovalue ±').pack(side='left',padx=4)
        self.level = ttk.Entry(line,width=7)
        self.level.insert(0,'0.04')
        self.level.pack(side='left')
        self.level.bind('<Return>',lambda _:self.display())
        self.controls.append(self.level)
        button(line,'Apply',self.display)
        ttk.Label(line,text='Opacity %').pack(side='left',padx=(8,3))
        self.opacity = tk.IntVar(self,50)
        alpha = ttk.Combobox(line,values=(10,25,40,50,60,75,90,100),textvariable=self.opacity,width=4,state='readonly')
        alpha.pack(side='left')
        alpha.bind('<<ComboboxSelected>>',lambda _:self.display())
        self.controls.append(alpha)
        line = row()
        button(line,'Top',lambda:self.pose(0,0))
        button(line,'Side',lambda:self.pose(90,0))
        button(line,'Tilt',lambda:self.pose(22,0))
        button(line,'−',lambda:self.magnify(-15))
        button(line,'+',lambda:self.magnify(15))
        button(line,'Save PNG…',self.save)
        self.info = ttk.Label(self,anchor='center',font=('TkDefaultFont',11,'bold'))
        self.info.pack(fill='x',pady=5)
        self.status = ttk.Label(self,text='Drag either image and release to rotate both. Red and blue show opposite orbital phases.')
        self.status.pack(side='bottom',fill='x',pady=3)
        self.status.bind('<Configure>',lambda e:self.status.configure(wraplength=max(200,e.width-8)))
        panel = ttk.Frame(self)
        panel.pack(fill='both',expand=True)
        panel.rowconfigure(1,weight=1)
        self.canvases = []
        for i,label in enumerate(('Occupied  ·  hole','Virtual  ·  particle')):
            panel.columnconfigure(i,weight=1,uniform='orbital')
            ttk.Label(panel,text=label,anchor='center').grid(row=0,column=i,sticky='ew',pady=4)
            c = tk.Canvas(panel,bg='white',highlightthickness=0,width=120,height=95,cursor='fleur')
            c.grid(row=1,column=i,sticky='nsew',padx=2)
            c.bind('<Configure>',self.resize)
            c.bind('<ButtonPress-1>',self.press)
            c.bind('<B1-Motion>',self.motion)
            c.bind('<Button-4>',lambda _:self.magnify(10) if not self.busy and self.engine.get()=='Live' else None)
            c.bind('<Button-5>',lambda _:self.magnify(-10) if not self.busy and self.engine.get()=='Live' else None)
            c.bind('<ButtonRelease-1>',self.release)
            self.canvases.append(c)
        self.clear('Open a folder to view NTOs')

    def clear(self,label):
        self.images = []
        self.photos = []
        self.placeholder = label
        self.redraw()

    def resize(self,event):
        if self.resize_id:
            self.after_cancel(self.resize_id)
        self.resize_id = self.after(80,self.redraw)

    def redraw(self):
        from PIL import Image,ImageTk
        self.resize_id = None
        self.photos = []
        for i,c in enumerate(self.canvases):
            w,h = max(1,c.winfo_width()),max(1,c.winfo_height())
            c.delete('all')
            if self.images:
                im = self.images[i].copy()
                factor = min(w/im.width,h/im.height)
                im = im.resize((max(1,int(im.width*factor)),max(1,int(im.height*factor))),
                               Image.Resampling.BILINEAR if im.width==450 else Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(im,master=c)
                self.photos.append(photo)
                c.create_image(w/2,h/2,image=photo)
            else:
                c.create_text(w/2,h/2,text=self.placeholder,fill='#526377',width=max(80,w-16),justify='center')

    def press(self,e):
        self.origin = e.x,e.y,self.rx,self.ry

    def motion(self,e):
        if self.busy or not self.images or self.engine.get()!='Live' or not getattr(self,'origin',None):
            return
        x,y,a,b = self.origin
        self.rx,self.ry = (a-round((e.y-y)*.6))%360,(b+round((e.x-x)*.6))%360
        if not self.frame_id:
            self.frame_id = self.after(4,self.fast_frame)

    def fast_frame(self):
        self.frame_id = None
        if self.scene is not None and self.images and self.engine.get()=='Live':
            self.images = self.scene.draw(self.rx,self.ry,self.zoom,self.opacity.get(),True)
            self.redraw()

    def release(self,e):
        if not self.busy and self.images and getattr(self,'origin',None):
            x,y,a,b = self.origin
            self.origin = None
            if self.frame_id:
                self.after_cancel(self.frame_id)
                self.frame_id = None
            if abs(e.x-x)+abs(e.y-y)>2 or self.engine.get()=='Live':
                self.pose(a-round((e.y-y)*.6),b+round((e.x-x)*.6))

    def pose(self,x,y):
        self.rx,self.ry = x%360,y%360
        self.display()

    def magnify(self,delta):
        self.zoom = min(240,max(30,self.zoom+delta))
        self.display()

    def open(self):
        folder = filedialog.askdirectory(parent=self,mustexist=True,title='Select the original ricc2 folder or a folder of NTO grids')
        if folder:
            self.load(Path(folder))

    def load(self,folder,preferred='',pair=1):
        if self.busy:
            return
        try:
            found = discover(folder)
            vecs = vectors(folder)
            if not found and not vecs:
                raise ValueError('No matching nto_occ / nto_vir PLT pairs or CCRE vectors here.')
            self.cache.clear()
            self.scene = self.scene_key = None
            self.source = folder
            self.location.configure(text=str(folder))
            self.sets = found
            self.state.configure(values=list(found))
            self.vector.configure(values=vecs)
            self.vector.set(preferred if preferred in vecs else (vecs[0] if vecs and not preferred else ''))
            if preferred:
                self.vector_changed(pair)
            elif found:
                self.state.current(0)
                self.state_changed(pair)
            else:
                self.unmatched()
        except (OSError,ValueError) as e:
            messagebox.showerror('NTO folder',str(e),parent=self)

    def unmatched(self):
        self.state.set('')
        self.pair.configure(values=[])
        self.pair.set('')
        self.info.configure(text='Select a CCRE vector, then Generate NTOs')
        self.clear('No matched pair')
        self.status.configure(text='Generation uses a new folder. Your CC2 results stay unchanged.')

    def vector_changed(self,pair=1):
        for label,pairs in self.sets.items():
            occ = next(iter(pairs.values()))[0]
            vector,_ = contributions(occ.parent,PAIR.fullmatch(occ.name)[1])
            if vector and vector==self.vector.get():
                self.state.set(label)
                if pair not in pairs:
                    self.unmatched()
                    self.status.configure(text=f'Pair {pair} has no grids yet. Generate at least {pair} pairs.')
                    self.count.set(str(pair))
                    return
                self.state_changed(pair)
                return
        self.unmatched()

    def state_changed(self,pair=1):
        pairs = self.sets[self.state.get()]
        self.pair.configure(values=sorted(pairs))
        self.pair.set(str(pair if pair in pairs else min(pairs)))
        occ = next(iter(pairs.values()))[0]
        self.active_vector,self.weights = contributions(occ.parent,PAIR.fullmatch(occ.name)[1])
        self.vector.set(self.active_vector if self.active_vector in self.vector.cget('values') else '')
        self.display()

    def task(self,worker,done,label):
        if self.busy:
            return
        self.busy = True
        self.status.configure(text=label)
        for w in self.controls:
            w.state(['disabled'])
        q = Queue()
        def run():
            try:
                q.put((True,worker()))
            except Exception as exc:
                q.put((False,str(exc)))
        def poll():
            try:
                ok,value = q.get_nowait()
            except Empty:
                self.after(90,poll)
                return
            self.busy = False
            for w in self.controls:
                w.state(['!disabled'])
            if ok:
                done(value)
            else:
                if not self.images:
                    self.clear('No image available')
                self.status.configure(text='Operation failed. Check the files or try another renderer.')
                messagebox.showerror('Natural transition orbitals',value,parent=self)
        threading.Thread(target=run,daemon=True).start()
        self.after(90,poll)

    def generate(self):
        try:
            n = int(self.count.get())
            vector = self.vector.get()
            if not self.source or not vector or not 1<=n<=50:
                raise ValueError('Select a CC2 vector and 1–50 pairs.')
            if not (self.source/'mos').is_file():
                raise ValueError('Open the original ricc2 calculation folder with mos and CCRE vectors.')
        except ValueError as e:
            messagebox.showerror('Generate NTOs',str(e),parent=self)
            return
        parent = filedialog.askdirectory(update=False,parent=self,mustexist=True,initialdir=self.source,
                    title='Choose where to create a new NTO folder for '+vector)
        if not parent:
            return
        from uuid import uuid4
        dest = Path(parent)/('NTO_'+vector+'_'+uuid4().hex[:6])
        source = self.source
        def finished(folder):
            label = folder.name
            self.sets.update(discover(folder))
            self.state.configure(values=list(self.sets))
            self.state.set(label)
            self.state_changed()
        self.task(lambda:generate(source,vector,n,dest),finished,'Running proper in '+str(dest))

    def display(self):
        if self.busy or not self.state.get() or not self.pair.get():
            return
        pair = int(self.pair.get())
        files = self.sets[self.state.get()][pair]
        folder = files[0].parent
        self.clear('Rendering…')
        if not any((folder/f).is_file() for f in ('coord','coord.xyz')):
            if self.source==folder or not (self.source/'coord').is_file():
                self.clear('No matching geometry')
                self.status.configure(text='Open the containing CC2 folder, or supply coord next to the grids.')
                self.info.configure(text='')
                return
            folder = self.source
        row = self.weights.get(pair)
        weight = f'{row[2]:.3f}%   ·   σ = {row[1]:.5g}   ·   {row[3]} → {row[4]}' if row else 'Weight unavailable'
        self.info.configure(text=f'{self.active_vector}    Pair {pair}    {weight}')
        try:
            iso = float(self.level.get())
        except ValueError:
            self.clear('Check isovalue')
            return
        opacity = self.opacity.get()
        self.rendered_opacity = opacity
        if self.engine.get()=='Live':
            key = folder,files,iso
            try:
                if key!=self.scene_key:
                    self.scene = fast.Scene(folder,files,iso)
                    self.scene_key = key
                self.rendered_level = iso
                self.images = self.scene.draw(self.rx,self.ry,self.zoom,opacity)
                self.redraw()
                self.status.configure(text=f'Drag to rotate both  ·  Scroll to zoom  ·  ±{iso:g}  ·  {opacity}% opacity  ·  Red and blue show opposite phases.'
                                      + ('  Using parent coord.' if folder!=files[0].parent else ''))
            except (OSError,ValueError,MemoryError) as exc:
                self.clear('Unable to build surface')
                self.status.configure(text=str(exc))
            return
        args = (folder,files,self.engine.get(),iso,self.rx,self.ry,self.zoom,opacity)
        def ready(images):
            from io import BytesIO
            from PIL import Image
            self.rendered_level = iso
            self.images = [Image.open(BytesIO(raw)).convert('RGB') for raw in images]
            self.cache[args] = images
            if len(self.cache)>16:
                self.cache.pop(next(iter(self.cache)))
            self.redraw()
            self.status.configure(text=f'{files[0].parent}  ·  ±{iso:g}  ·  Drag and release to rotate both. Red / blue = opposite phases.'
                                  + ('  Using parent coord.' if folder!=files[0].parent else ''))
        if args in self.cache:
            ready(self.cache[args])
        else:
            self.task(lambda:render(*args),ready,'Rendering both orbitals with '+self.engine.get()+'…')

    def save(self):
        if not self.images:
            return
        name = filedialog.asksaveasfilename(parent=self,defaultextension='.png',initialfile='NTO_pair_'+self.pair.get()+'.png',
                                          filetypes=[('PNG image','*.png')])
        if name:
            from PIL import Image,ImageDraw,ImageFont
            im = Image.new('RGB',(1800,840),'white')
            draw = ImageDraw.Draw(im)
            try:
                font = ImageFont.truetype('DejaVuSans.ttf',26)
            except OSError:
                font = ImageFont.load_default()
            draw.text((900,30),self.info.cget('text')+'   |   '+self.engine.get()+'   ±'+str(self.rendered_level)+'   '+str(self.rendered_opacity)+'%',
                      anchor='mm',font=font,fill='#253851')
            for i,title in enumerate(('Occupied  /  hole','Virtual  /  particle')):
                draw.text((450+900*i,87),title,anchor='mm',font=font,fill='#253851')
                im.paste(self.images[i],(900*i,120))
            try:
                with open(name,'xb') as f:
                    im.save(f,format='PNG')
            except OSError as e:
                messagebox.showerror('NTO image',str(e),parent=self)
