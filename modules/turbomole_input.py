"""TURBOMOLE input decks. Never run define, submit jobs or edit a source directory."""
from pathlib import Path
import math
import re
import shutil
import tkinter as tk
from modules import turbomole_dialogs as filedialog
from tkinter import ttk, messagebox
from modules.ui_kit import ScrolledText

from modules import ui_level
from modules.autochemy_viewer import AutoChemyViewer
from modules.turbomole_dashboard import BOHR

JOBS = ('Ground-state optimization', 'Vertical excitations', 'Excited-state optimization',
        'Ground-state NumForce', 'Excited-state NumForce', 'Natural transition orbitals',
        'Single point', 'Recover excited states')
ELEMENTS = ('H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr '
            'Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm '
            'Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No '
            'Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og').split()


def number(s):
    v = float(s.lower().replace('d', 'e'))
    if not math.isfinite(v):
        raise ValueError('Coordinates must be finite.')
    return v


def geometry(text):
    """Return atoms in bohr, preserving frozen atoms."""
    lines = text.strip().splitlines()
    if not lines:
        raise ValueError('Load or paste XYZ (Å) or a $coord block.')
    tm = lines[0].lower().split()[0] == '$coord'
    count = None
    scale = 1 / BOHR
    if tm:
        header = lines[0].lower()
        match = re.search(r'\bnatoms\s*=\s*(\d+)',header)
        if match:
            count = int(match[1])
            header = header[:match.start()]+header[match.end():]
        if ' '.join(header.split()) not in ('$coord', '$coord angs', '$coord bohr'):
            raise ValueError('Use Cartesian $coord in bohr or $coord angs.')
        if 'angs' not in lines[0].lower():
            scale = 1
        lines = lines[1:]
    elif lines[0].strip().isdigit():
        count, lines = int(lines[0]), lines[2:]
    rows = []
    for line in lines:
        s = line.split()
        if not s or s[0].startswith('#'):
            continue
        if tm and s[0].startswith('$'):
            break
        if len(s) != 4 and not (tm and len(s) == 5 and s[-1].lower() == 'f'):
            raise ValueError('Expected a single Cartesian structure. Check row ' + line[:60])
        el = s[3 if tm else 0].capitalize()
        if el not in ELEMENTS:
            raise ValueError('Unknown element ' + el)
        rows.append((el, *(number(x) * scale for x in (s[:3] if tm else s[1:])), len(s) == 5))
    if not rows or count is not None and count != len(rows):
        raise ValueError('Check atom count and XYZ comment line.')
    return rows


def coord(rows):
    return '$coord\n' + ''.join(f'{x:21.14f} {y:21.14f} {z:21.14f}  {el.lower()}'
                                + (' f' if frozen else '') + '\n'
                                for el, x, y, z, frozen in rows) + '$end\n'


def groups(text):
    return re.findall(r'(?ms)^\$.*?(?=^\$|\Z)', text)


def key(group):
    return group.split()[0].lower()


def template_control(text, settings):
    # Only carry static setup groups. A fresh calculation must not inherit optimizer history.
    keep = set(('$title $symmetry $coord $optimize $atoms $basis $scfmo $closed $scfdamp '
                '$scfdiis $scforbitalshift $energy $grad $freeze $cbas $rundimensions').split())
    base = [g for g in groups(text) if key(g) in keep]
    if not {'$closed', '$scfmo', '$cbas', '$basis', '$coord', '$atoms', '$freeze'} <= set(map(key, base)):
        raise ValueError('Reuse requires a prepared closed-shell CC2 control with frozen core.')
    for group in groups(text):
        if key(group) in ('$dft', '$uhf', '$ecp', '$cosmo', '$point_charges', '$redundant', '$intdef'):
            raise ValueError('Specialized template. Use a fresh setup and review in define.')
    for file in re.findall(r'file\s*=\s*(\S+)', ''.join(base)):
        if file not in ('basis', 'auxbasis', 'coord', 'mos', 'energy', 'gradient'):
            raise ValueError('Unsupported reference in template ' + file)
    return ''.join(base).rstrip() + '\n' + settings + '$end\n'


def build(v, rows, source=None):
    j = JOBS.index(v['job'])
    def positive(k):
        n = int(v[k])
        if n < 1:
            raise ValueError(k + ' must be positive.')
        return n
    basis = v['basis']
    if not re.fullmatch(r'[\w+().,*-]+', basis):
        raise ValueError('Enter one basis name.')
    charge = int(v['charge'])
    electrons = sum(ELEMENTS.index(row[0])+1 for row in rows) - charge
    if electrons <= 0 or electrons % 2:
        raise ValueError('These presets require a closed-shell reference. Check charge and geometry.')
    sym = v['sym']
    if j in (3, 4) and sym != 'c1':
        raise ValueError('Choose c1 for NumForce. Regenerate orbitals and confirm the state in C1.')
    cc = v['method'] == 'CC2'
    if not cc and j not in (0, 6):
        raise ValueError('Choose CC2 for this workflow.')
    settings = f"$scfiterlimit {positive('iterations')}\n$scfconv {positive('conv')}\n$denconv 1d-9\n$maxcor {positive('memory')} MiB per_core\n"
    root, n = positive('root'), positive('roots')
    ir = 'a' if sym == 'c1' else v['irrep']
    excited = j in (2, 4)
    if excited and root > n:
        raise ValueError('Target root exceeds the requested number of states.')
    if cc:
        settings += '$ricc2\n  cc2\n'
        if j in (0, 3) or excited:
            settings += '  geoopt model=cc2' + (f' state=({ir} {root})' if excited else '') + '\n'
        if j == 7:
            settings += '  restart off\n  hard_restart off\n'
    refs = []
    if j in (1, 2, 4, 7):
        settings += '$excitations\n'
        for label in (["a'", 'a"'] if j == 1 and sym == 'cs' else [ir]):
            settings += f"  irrep={label} multiplicity={v['multi']} nexc={n}"
            if j == 7 or excited:
                pre = max(n, positive('pre'))
                settings += f' npre={pre}'
                if v['start'] or j == 7:
                    settings += f' nstart={max(pre, positive("start") if v["start"] else 8)}'
            settings += '\n'
        if j in (1, 7) and v['multi'] == '1':
            settings += '  spectrum states=all operators=diplen\n'
        if excited and (v['home'] or j == 4):
            ref = v['ref']
            if not re.fullmatch(r'CCRE[\d-]+\.oao', ref):
                raise ValueError('Select the matching CCRE vector in .oao format.')
            if j == 4 and not v['copies'].strip():
                raise ValueError('Specify the matching C1 NumForce files under Vectors.')
            refs.append(ref)
            settings += f'  roothome on\n$roothome\n  1\n  {ref}\n'
            if j == 4:
                for name in v['copies'].split():
                    if not re.fullmatch(r'CCRE?[\d-]+', name):
                        raise ValueError('Check the NumForce vector filenames.')
                    refs.append(name)
                settings += ''.join('$copy file=' + name + '\n' for name in refs)
    if j in (0, 2) and v['limit']:
        a, b = number(v['radius']), number(v['maximum'])
        if not 0 < a <= b:
            raise ValueError('Require 0 < tradius ≤ radmax.')
        settings += f'$statpt\n  itrvec 0\n  tradius {a}\n  radmax {b}\n'
    files = {'coord': coord(rows)}
    required = ['coord','control','basis','mos'] + (['auxbasis'] if cc else [])
    if j == 5:
        vector = v['vector']
        if not re.fullmatch(r'CCRE[\d-]+', vector):
            raise ValueError('Check the CCRE vector name.')
        refs.append(vector)
        files['proper.in'] = f"mos\n  ntos\n    {vector}\nend\ngrid\n  nto 1-{positive('pairs')}\nend\nq\n"
        cmd = 'proper < proper.in > proper.out'
    elif j in (3, 4):
        cmd = 'ricc2 > ricc2.out\nNumForce -level cc2 -d 0.01 > NumForce.out'
    elif j in (0, 2):
        cmd = 'jobex ' + ('-level cc2 ' if cc else '') + f"-keep -c {positive('cycles')} > jobex.out"
    else:
        cmd = 'ricc2 > ricc2.out' if cc else ': # SCF result in dscf.out'
    if j != 5:
        cmd = 'dscf > dscf.out\n' + cmd
    notes = [v['job'], 'Closed-shell reference. Inspect charge, occupations, basis, symmetry and state identity before use.']
    if j == 4:
        notes.append('Root homing is always enabled for excited-state NumForce. Verify all C1 files under $copy.')
    if source:
        original = (source/'control').read_text()
        old = geometry((source/'coord').read_text())
        if not cc or [r[0] for r in old] != [r[0] for r in rows]:
            raise ValueError('Reuse requires CC2 and identical atom order.')
        if not re.search(r'(?im)^\$symmetry\s+'+sym+r'\s*$', original):
            raise ValueError('Symmetry changed. Start fresh with define.')
        bases = re.findall(r'(?im)\b(?:c?basis)\s*=\s*(\S+)', original)
        if not bases or any(b.lower()!=basis.lower() for b in bases):
            raise ValueError('Basis mismatch. Start fresh with define.')
        if occupation(original) != electrons:
            raise ValueError('Charge does not match the template occupations.')
        if j == 5 and any(abs(x-y)>1e-7 for a,b in zip(old,rows) for x,y in zip(a[1:4],b[1:4])):
            raise ValueError('NTOs require the original vector geometry.')
        files['control'] = template_control(original, settings)
        notes.append('Static CC2 setup from '+str(source)+'. Review the clean control preview. Old results are excluded.')
    else:
        setup = 'desy' if sym == 'cs' else 'sy c1'
        tail = f'cc\nfreeze\ndefcore\n*\ncbas\nb all {basis}\n*\nricc2\ncc2\n*\n*\n' if cc else ''
        if v['method'] == 'DFT':
            tail = 'dft\non\nfunc '+v['functional']+'\n*\n'
        files['define.in'] = f"\nAutoChemy\na coord\n{setup}\n*\nno\nb all {basis}\n*\neht\n\n{charge}\n\n{tail}*\n"
        files['control.groups'] = settings
        notes += ['Run define interactively using define.in as a prompt guide. Prompts vary by version.',
                  'Check the detected point group is '+sym+'. Replace matching groups in control with control.groups before $end.',
                  'Keep the basis, orbitals, frozen-core and occupation groups generated by define.']
    if j in (3,4):
        notes.append('Start from an optimized geometry. Rebuild C1 orbitals in define (sy c1, use ../control) and check occupations.')
    if refs:
        notes.append('Use matching vectors from a separate single point. Check the state character and symmetry. For .oao use ricctools -oao VECTOR.')
    if j == 5:
        notes.append('Use the exact original orbitals and geometry from the vector calculation.')
    required += refs
    notes += ['Required files before running: '+', '.join(required), 'Load TURBOMOLE, then review and run bash run.sh in the new directory.']
    script = '#!/bin/bash\n'
    if v['slurm']:
        script += f"#SBATCH --cpus-per-task={positive('cores')}\n#SBATCH --time={positive('hours')}:00:00\n#SBATCH --mem-per-cpu={positive('ram')}M\n"
    script += 'set -eu\n'
    if positive('cores') > 1:
        script += f"export PARA_ARCH=SMP\nexport PARNODES={positive('cores')}\n"
    script += 'for file in '+' '.join(required)+'; do\n  test -s "$file" || { echo "Missing $file"; exit 1; }\ndone\n'
    if not source:
        script += 'echo "Review define setup and merge control.groups first. Pass --reviewed after checking."\n[ "${1:-}" = --reviewed ] || exit 1\n'
        notes.append('After setup use bash run.sh --reviewed or sbatch run.sh --reviewed.')
    files['run.sh'] = script+cmd+'\n'
    return {'README.txt':'\n\n'.join(notes)+'\n', **files}, refs


def occupation(text):
    g = next((g for g in groups(text) if key(g)=='$closed'), '')
    electrons = 0
    for line in g.splitlines()[1:]:
        m = re.fullmatch(r'\s*\S+\s+(\d+)(?:-(\d+))?\s+\(\s*2\s*\)\s*',line)
        if not m:
            return None
        electrons += 2*(int(m[2] or m[1])-int(m[1])+1)
    return electrons


class Creator(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=6)
        self.source = self.assets = None
        self.v = {}
        self.edits = {}
        self.files = {}
        bar = ttk.Frame(self)
        bar.pack(fill='x')
        for label, fn in [('Open XYZ / coord…',self.open), ('Reuse CC2 folder…',self.reuse),
                          ('Fresh setup',self.fresh), ('Vectors…',self.vectors)]:
            ttk.Button(bar,text=label,command=fn).pack(side='left',padx=2)
        ttk.Button(bar,text='Save new folder…',command=self.save).pack(side='right')
        self.status = ttk.Label(self, text='Load a structure or paste Cartesian coordinates below.')
        self.status.pack(fill='x',pady=5)
        self.status.bind('<Configure>',lambda e:self.status.configure(wraplength=max(180,e.width-10)))
        split = ttk.Panedwindow(self,orient='horizontal')
        split.pack(fill='both',expand=True)
        left = ttk.Frame(split)
        right = ttk.Frame(split)
        split.add(left,weight=4)
        split.add(right,weight=5)
        tabs = ttk.Notebook(left)
        tabs.pack(fill='x')
        for title, fields in [
            ('Theory',[('job','Calculation',JOBS),('method','Method',('CC2','HF','DFT')),
                       ('functional','DFT functional',('b-p','b3-lyp','pbe0','pbe')),
                       ('basis','Basis / cbas','def2-TZVPP'),('charge','Charge','0'),('sym','Point group',('cs','c1'))]),
            ('States',[('irrep','Cs symmetry',("a'",'a"')),('multi','Multiplicity',('1','3')),
                       ('roots','States per irrep','4'),('root','Target root','1'),('pre','npre','6'),('start','nstart','8'),
                       ('home','Root homing',False),('ref','Reference','')]),
            ('Parameters',[('conv','SCF convergence','8'),('iterations','SCF iterations','100'),
                           ('cycles','Jobex cycles','100'),('limit','Limit trust radius',False),
                           ('radius','tradius','0.005'),('maximum','radmax','0.010')]),
            ('Vectors',[('vector','NTO vector','CCRE0-1--1---2'),('pairs','NTO pairs','2'),
                        ('copies','ES NumForce copies','')]),
            ('Script',[('slurm','SLURM',False),('cores','CPU cores','1'),('hours','Hours','24'),
                       ('ram','MB per CPU','4000'),('memory','maxcor MiB/core','2500')])]:
            page = ttk.Frame(tabs,padding=6)
            tabs.add(page,text=title)
            page.columnconfigure(1,weight=1)
            for i,(k,label,default) in enumerate(fields):
                ttk.Label(page,text=label).grid(row=i,column=0,sticky='w',padx=3,pady=2)
                if isinstance(default,bool):
                    self.v[k] = tk.BooleanVar(self,default)
                    w = ttk.Checkbutton(page,variable=self.v[k])
                else:
                    choices = isinstance(default,tuple)
                    self.v[k] = tk.StringVar(self,default[0] if choices else default)
                    w = (ttk.Combobox(page,values=default,textvariable=self.v[k],state='readonly',width=19)
                         if choices else ttk.Entry(page,textvariable=self.v[k],width=18))
                w.grid(row=i,column=1,sticky='ew')
        ui_level.advanced_by_text(bar, 'Reuse CC2 folder…', 'Vectors…')
        ui_level.advanced(*(tabs.nametowidget(t) for t in tabs.tabs()[2:4]))
        self.mode = ttk.Label(left,text='Fresh setup  ·  closed shell')
        self.mode.pack(fill='x',pady=3)
        self.geo = ScrolledText(left,width=32,height=5,wrap='none',undo=True)
        self.geo.pack(fill='both',expand=True)
        ttk.Button(left,text='Update structure and files',command=self.preview).pack(fill='x',pady=3)
        pane = ttk.Panedwindow(right,orient='vertical')
        pane.pack(fill='both',expand=True)
        host = ttk.Frame(pane)
        box = ttk.Frame(pane)
        pane.add(host,weight=2)
        pane.add(box,weight=3)
        self.viewer = AutoChemyViewer(host,[],max_selection=4)
        self.viewer.canvas.configure(width=140,height=100)
        self.viewer.btn_frame.place_configure(rely=1.0,anchor='se',y=-5)
        line = ttk.Frame(box)
        line.pack(fill='x',pady=4)
        self.pick = ttk.Combobox(line,state='readonly',width=17)
        self.pick.pack(side='left',fill='x',expand=True)
        self.pick.bind('<<ComboboxSelected>>',lambda _:self.show())
        ttk.Button(line,text='Edit…',command=self.edit).pack(side='right')
        ttk.Button(line,text='Copy',command=self.copy).pack(side='right')
        self.text = ScrolledText(box,width=35,height=7,wrap='word',state='disabled')
        self.text.pack(fill='both',expand=True)
        self.pending = None
        for var in self.v.values():
            var.trace_add('write',self.schedule)
        self.geo.bind('<<Modified>>',self.changed)
        self.geo.edit_modified(False)
        self.v['job'].trace_add('write',self.preset)

    def changed(self,*args):
        if self.geo.edit_modified():
            self.geo.edit_modified(False)
            self.schedule()

    def preset(self,*args):
        j = JOBS.index(self.v['job'].get())
        if j not in (0,6):
            self.v['method'].set('CC2')
        if j in (3,4):
            self.v['sym'].set('c1')
        if j == 4:
            self.v['home'].set(True)

    def schedule(self,*args):
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(350,self.preview)

    def fresh(self):
        self.source = self.assets = None
        self.edits.clear()
        self.mode.configure(text='Fresh setup  ·  closed shell')
        self.preview()

    def vectors(self):
        name = filedialog.askopenfilename(parent=self,title='Choose a CCRE vector or .oao reference')
        if name:
            self.assets = Path(name).parent
            self.v['ref' if name.endswith('.oao') else 'vector'].set(Path(name).name)
            self.preview()

    def open(self):
        name = filedialog.askopenfilename(parent=self,title='Open XYZ or coord')
        if name:
            try:
                self.set_geometry(Path(name).read_text())
            except (OSError,ValueError) as e:
                messagebox.showerror('Geometry',str(e),parent=self)

    def set_geometry(self,text):
        geometry(text)
        self.fresh()
        self.geo.delete('1.0','end')
        self.geo.insert('1.0',text)
        self.preview()

    def reuse(self):
        name = filedialog.askdirectory(parent=self,mustexist=True)
        if name:
            try:
                self.load_source(Path(name))
            except (ValueError,OSError) as e:
                messagebox.showerror('CC2 template',str(e),parent=self)

    def load_source(self,folder):
        data = (folder/'control').read_text()
        text = (folder/'coord').read_text()
        rows = geometry(text)
        occ = occupation(data)
        if not occ or '$ricc2' not in data:
            raise ValueError('Select a prepared closed-shell CC2 folder.')
        def find(pattern,default):
            match = re.search(pattern,data,re.M|re.I)
            return match[1] if match else default
        sym = find(r'^\$symmetry\s+(\S+)','')
        if sym not in ('cs','c1'):
            raise ValueError('Choose a Cs or C1 calculation.')
        self.set_geometry(text)
        self.source = self.assets = folder
        self.mode.configure(text='CC2 template  ·  '+folder.name)
        job = 2 if 'state=(' in data else 1 if '$excitations' in data else 0 if 'geoopt' in data else 6
        values = dict(sym=sym,method='CC2',job=JOBS[job],home='$roothome' in data,
                      charge=sum(ELEMENTS.index(r[0])+1 for r in rows)-occ,limit='tradius' in data)
        for k,pattern,default in [('basis',r'\bbasis\s*=\s*(\S+)','def2-TZVPP'),
                ('root',r'state=\(\S+\s+(\d+)','1'),('roots',r'nexc=\s*(\d+)','4'),
                ('multi',r'multiplicity=\s*(\d+)','1'),('pre',r'npre=\s*(\d+)','6'),
                ('start',r'nstart=\s*(\d+)',''),('ref',r'(CCRE[\d-]+\.oao)',''),
                ('radius',r'\btradius\s+(\S+)','0.005'),('maximum',r'\bradmax\s+(\S+)','0.010'),
                ('conv',r'^\$scfconv\s+(\d+)','8'),('iterations',r'^\$scfiterlimit\s+(\d+)','100'),
                ('memory',r'^\$maxcor\s+(\d+)','2500')]:
            values[k] = find(pattern,default)
        values['irrep'] = find(r'state=\((\S+)',"a'") if sym=='cs' else "a'"
        for k,value in values.items():
            self.v[k].set(value)
        self.preview()

    def preview(self):
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None
        self.files = {}
        self.attach = {}
        self.viewer.set_selected_indices([])
        try:
            rows = geometry(self.geo.get('1.0','end'))
            self.viewer.rows = [(el,x*BOHR,y*BOHR,z*BOHR) for el,x,y,z,_ in rows]
            self.viewer._prepare_geometry()
            self.viewer.request_draw(force=True)
            self.files, refs = build({k:v.get().strip() if isinstance(v.get(),str) else v.get()
                                      for k,v in self.v.items()},rows,self.source)
            if self.source:
                self.attach.update({n:self.source/n for n in ('basis','auxbasis','mos')})
            for name in refs:
                if self.assets:
                    self.attach[name] = self.assets/name
            self.missing = [n for n in set(refs)|set(self.attach) if n not in self.attach or not self.attach[n].is_file()]
            status = f'{len(rows)} atoms  ·  '+('CC2 template' if self.source else 'Draft  ·  complete setup in define')
            if self.missing:
                status += '  ·  Missing '+', '.join(sorted(self.missing))
            if self.v['job'].get()==JOBS[4]:
                status += '  ·  C1 root homing required'
            self.status.configure(text=status)
            self.files['README.txt'] += '\nFiles to copy:\n'+''.join(str(p)+'\n' for p in self.attach.values() if p.is_file())
            for name,(original,edited) in list(self.edits.items()):
                if self.files.get(name)==original:
                    self.files[name] = edited
                else:
                    del self.edits[name]
            if self.edits:
                self.status.configure(text=status+'  ·  Edited '+', '.join(self.edits))
        except (OSError,ValueError,OverflowError) as e:
            self.viewer.rows = []
            self.viewer._prepare_geometry()
            self.viewer.request_draw(force=True)
            self.status.configure(text=str(e))
        self.pick.configure(values=list(self.files))
        if self.pick.get() not in self.files:
            self.pick.set(next(iter(self.files),''))
        self.show()
        return bool(self.files)

    def show(self):
        self.text.configure(state='normal')
        self.text.delete('1.0','end')
        self.text.insert('1.0',self.files.get(self.pick.get(),''))
        self.text.configure(state='disabled')

    def edit(self):
        if not self.preview():
            return
        name = self.pick.get()
        if name=='coord':
            self.geo.focus_set()
            messagebox.showinfo('Geometry','Edit the coordinate box on the left.',parent=self)
            return
        window = tk.Toplevel(self)
        window.title('Review '+name)
        window.transient(self.winfo_toplevel())
        window.grab_set()
        ttk.Label(window,text='Changing settings that regenerate this file resets manual edits.').pack(pady=5)
        editor = ScrolledText(window,width=78,height=25,undo=True)
        editor.pack(fill='both',expand=True)
        editor.insert('1.0',self.files[name])
        def apply():
            original = self.edits.get(name,(self.files[name],))[0]
            self.edits[name] = original,editor.get('1.0','end-1c')
            window.destroy()
            self.preview()
        ttk.Button(window,text='Apply edits',command=apply).pack(pady=5)

    def copy(self):
        if self.preview():
            self.clipboard_clear()
            self.clipboard_append(self.files[self.pick.get()])

    def write(self,dest):
        if not self.preview():
            raise ValueError(self.status.cget('text'))
        if self.source and self.missing:
            raise ValueError('Missing files: '+', '.join(self.missing))
        dest.mkdir(exist_ok=False)
        for name,src in self.attach.items():
            if src.is_file():
                shutil.copyfile(src,dest/name)
        for name,text in self.files.items():
            (dest/name).write_text(text,encoding='utf-8')

    def save(self):
        if not self.preview():
            return
        name = filedialog.asksaveasfilename(parent=self,title='Name a NEW calculation folder',initialfile='tm_job')
        if name:
            try:
                self.write(Path(name))
                messagebox.showinfo('Saved','Review README.txt in '+name,parent=self)
            except (OSError,ValueError) as e:
                messagebox.showerror('Save calculation',str(e),parent=self)
