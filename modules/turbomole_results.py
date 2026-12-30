"""Inspect standalone TURBOMOLE output with source-line navigation."""
import csv
from pathlib import Path
import re
import tkinter as tk
from modules import turbomole_dialogs as filedialog
from tkinter import ttk, messagebox
from modules.ui_kit import ScrolledText

from modules.turbomole_frontier import Frontier
from modules import turbomole_dashboard as dashboard
from modules.turbomole_input import geometry, number, BOHR, AutoChemyViewer

UV = 'UV-Vis'
IR = 'Frequencies & IR'
NTO = 'NTO pairs'
SCF = 'SCF iterations'
MO = 'Orbitals'
INFO = 'Overview'
DIAG = 'Diagnostics'
ENERGY = 'Energy records'
GRAD = 'Gradients'
COLUMNS = {ENERGY:('Cycle','SCF / Eh','Kinetic / Eh','Potential / Eh','Extra columns'),
           GRAD:('Cycle','Energy / Eh','RMS / Eh bohr⁻¹','Max / Eh bohr⁻¹','Norm / Eh bohr⁻¹'),
           UV:('State','Spin mult.','eV','nm','f (length)'), IR:('Mode','Symmetry','cm⁻¹','km/mol','IR','Raman'),
           NTO:('Pair','Singular value','Weight %','Occupied','Virtual'),
           SCF:('Iteration','Energy / Eh','RMS density','Tolerance'),
           MO:('Orbital','Symmetry','Eh','eV'), INFO:('Property','Reported value'),
           DIAG:('Line','Message'), 'Configurations':('State','Occupied','Virtual','Coefficient','Weight %'),
           'Charges':('Atom','Element','Charge / e'), 'Thermochemistry':('Line','Reported value')}


def parse(text):
    tables = {}
    def add(category,*row):
        tables.setdefault(category,[]).append((i,row))
    mode = ''
    state = None
    config = None
    solved = False
    solved_rows = []
    if text.lstrip().startswith('$grad'):
        lines = text.splitlines()
        starts = [i for i,line in enumerate(lines,1) if dashboard.HEADER.match(line)]
        for idx,i in enumerate(starts):
            end = starts[idx+1]-1 if idx+1<len(starts) else len(lines)
            notes = []
            for f in dashboard.gradients('\n'.join(lines[i-1:end]),notes):
                add(GRAD,f['record'],f['E'],f['gr'],f['gm'],f['gn'])
            for note in notes:
                add(DIAG,i,note)
        return tables
    for i,line in enumerate(text.splitlines(),1):
        s = line.strip()
        low = s.lower()
        cols = s.split()
        if not s:
            continue
        if 'number, symmetry, multiplicity:' in low:
            parts = s.split(':')[-1].split()
            state = parts[:3] if len(parts)>=3 else None
        m = re.match(r'\|\s*(\S+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*[-.\d]+\s*\|\s*([-.\d]+)\s*\|\s*[-.\d]+\s*\|',s)
        if m and solved and number(m[4])>0:
            # The table of the solver lists every state. Moments and strengths exist only for some of them.
            solved_rows.append((i,(m[1]+' '+m[3],m[2],number(m[4]),round(1239.841984/number(m[4]),3),'')))
        elif 'excitation energies' in low and s.startswith('|'):
            solved = 'cc2 excitation' in low or 'adc(2) excitation' in low or 'cis(d) excitation' in low
        if state and 'frequency' in low:
            m = re.search(r'a\.u\.\s+([-+.\dEe]+)\s+e\.?v',s,re.I)
            if m and number(m[1])>0:
                e = number(m[1])
                add(UV,state[1]+' '+state[0],state[2],e,round(1239.841984/e,3),'')
                state = None
                mode = 'strength'
        if mode=='strength' and 'oscillator strength (length gauge)' in low:
            loc,row = tables[UV][-1]
            tables[UV][-1] = loc, (*row[:-1],number(cols[-1]))
            mode = ''
        if 'type: RE0' in s:
            m = re.search(r'symmetry:\s*(\S+)\s+state:\s*(\d+)',s)
            config = ' '.join(m.groups()) if m else None
        elif config and s.startswith('|'):
            fields = [p.split() for p in s.strip('|').split('|')]
            if len(fields)==3 and all(len(f)>=2 for f in fields) and fields[0][0].isdigit() and fields[1][0].isdigit():
                add('Configurations',config,''.join(fields[0][:2]),''.join(fields[1][:2]),*fields[2][-2:])
        elif not s.startswith('+'):
            config = None
        if low.startswith('$energy') and 'scf' in low:
            mode = ENERGY
        elif low.startswith('$vibrational spectrum'):
            mode = IR
        elif low.startswith('$'):
            mode = ''
        elif 'singular value' in low and 'contrib' in low:
            mode = NTO
        elif low.startswith('iteration') and 'energy' in low:
            mode = SCF
        elif re.search(r'atom\s+charge\s+',low):
            mode = 'Charges'
        elif cols[0].isdigit():
            if mode==ENERGY and len(cols)>=4:
                add(ENERGY,cols[0],*(number(x) for x in cols[1:4]),' '.join(cols[4:]))
            elif mode==IR and len(cols) in (5,6):
                a = cols[-4]
                freq = -abs(number(a.strip('i'))) if 'i' in a else number(a)
                add(IR,cols[0],cols[1] if len(cols)==6 else '—',freq,number(cols[-3]),*cols[-2:])
            elif mode==NTO and len(cols)==5 and re.fullmatch(r'[-+.\dEeDd]+',cols[1]):
                add(NTO,cols[0],number(cols[1]),number(cols[2]),*cols[-2:])
            elif mode==SCF and len(cols)>=6 and re.fullmatch(r'[-+.\dEeDd]+',cols[1]):
                add(SCF,cols[0],number(cols[1]),number(cols[4]),cols[5])
                mode = ''
            elif mode=='Charges' and len(cols)>=3 and cols[1].isalpha() and re.fullmatch(r'[-+.\d]+',cols[2]):
                add('Charges',*cols[:3])
        m = re.match(r'(\d+)\s+(\S+)\s+eigenvalue=\s*(\S+)',s,re.I)
        if m:
            e = number(m[3])
            add(MO,m[1],m[2],e,round(e*27.211386,6))
        if re.search(r'zero.point (energy|vibrational)|entropy|enthalpy|gibbs|free energy|heat capacity|chemical potential',low):
            add('Thermochemistry',i,s)
        if re.search(r'warning|failed|not converged|abnormal|fatal|did not converge|error termination',low):
            add(DIAG,i,s)
        m = re.search(r'(final (?:cc2|mp2) energy|total energy|HOMO(?:-LUMO gap)?|LUMO|total wall-time|total cpu-time)\s*[:=]\s*(.+)',s,re.I)
        if m:
            add(INFO,m[1],m[2].strip(' |*'))
        elif re.search(r'convergence criteria satisfied|all done|computing NTOs for vector|dipole moment \| =|ended normally|abnormal termination',s,re.I):
            add(INFO,'Record',s.strip('* '))
        elif low.startswith(('$symmetry ','$scfconv ','$maxcor ','$scfiterlimit ','$denconv ','geoopt ','irrep=','basis =','functional ')):
            add(INFO,'Control',s)
    listed = {row[:2] for _,row in tables.get(UV,[])}
    for i,row in solved_rows:
        if row[:2] not in listed:
            listed.add(row[:2])
            add(UV,*row)
    if UV in tables:
        tables[UV].sort(key=lambda item:item[1][2])
    return {k:tables[k] for k in COLUMNS if k in tables}


class Results(ttk.Frame):
    def __init__(self,parent,transfer):
        super().__init__(parent,padding=5)
        self.transfer = transfer
        self.data = {}
        self.path = None
        bar = ttk.Frame(self)
        bar.pack(fill='x')
        for label,fn in [('Open file…',self.open),('Folder…',self.folder),('Reload',lambda:self.load(self.path))]:
            ttk.Button(bar,text=label,command=fn).pack(side='left')
        self.file = ttk.Combobox(bar,state='readonly',width=15)
        self.file.pack(side='left',fill='x',expand=True,padx=4)
        self.file.bind('<<ComboboxSelected>>',lambda _:self.load(self.path.parent/self.file.get()))
        ttk.Button(bar,text='Use coord as input',command=self.send).pack(side='right')
        self.summary = ttk.Label(self,text='Choose ricc2.out, dscf.out, proper output, vibspectrum, mos, control or a job log.')
        self.summary.pack(fill='x',pady=4)
        self.summary.bind('<Configure>',lambda e:self.summary.configure(wraplength=max(200,e.width-10)))
        self.pages = ttk.Notebook(self)
        self.pages.pack(fill='both',expand=True)
        self.report = ttk.Frame(self.pages)
        self.frontier = Frontier(self.pages,parse)
        self.raw = ttk.Frame(self.pages)
        self.structure = ttk.Frame(self.pages)
        for page,title in [(self.report,'Results'),(self.frontier,'HOMO / LUMO + CC2'),(self.structure,'Geometry'),(self.raw,'Raw output')]:
            self.pages.add(page,text=title)
        self.viewer = AutoChemyViewer(self.structure,[],max_selection=4)
        self.viewer.canvas.configure(width=120,height=100)
        self.viewer.btn_frame.place_configure(rely=1.0,anchor='se',y=-5)
        tools = ttk.Frame(self.report)
        tools.pack(fill='x',pady=4)
        self.category = ttk.Combobox(tools,state='readonly',width=20)
        self.category.pack(side='left')
        self.category.bind('<<ComboboxSelected>>',lambda _:self.display())
        ttk.Button(tools,text='CSV…',command=self.export).pack(side='right')
        ttk.Button(tools,text='Show source line',command=self.locate).pack(side='right')
        self.stat = ttk.Label(self.report)
        self.stat.pack(fill='x')
        self.chart = tk.Canvas(self.report,height=145,highlightthickness=0)
        self.chart.bind('<Configure>',lambda _:self.draw())
        self.chart.bind('<Button-1>',self.click)
        self.box = box = ttk.Frame(self.report)
        box.pack(fill='both',expand=True)
        box.columnconfigure(0,weight=1)
        box.rowconfigure(0,weight=1)
        self.tree = ttk.Treeview(box,show='headings',selectmode='browse',height=5)
        self.tree.grid(row=0,column=0,sticky='nsew')
        for axis in ('x','y'):
            scroll = ttk.Scrollbar(box,orient='horizontal' if axis=='x' else 'vertical',command=getattr(self.tree,axis+'view'))
            scroll.grid(row=int(axis=='x'),column=int(axis=='y'),sticky='ew' if axis=='x' else 'ns')
            self.tree.configure(**{axis+'scrollcommand':scroll.set})
        self.tree.bind('<Double-1>',self.locate)
        self.tree.bind('<<TreeviewSelect>>',lambda _:self.draw())
        find = ttk.Frame(self.raw)
        find.pack(fill='x')
        self.query = ttk.Entry(find)
        self.query.pack(side='left',fill='x',expand=True)
        self.query.bind('<Return>',self.search)
        ttk.Button(find,text='Find next',command=self.search).pack(side='right')
        self.text = ScrolledText(self.raw,width=48,height=10,wrap='none',state='disabled')
        xscroll = ttk.Scrollbar(self.raw,orient='horizontal',command=self.text.xview)
        xscroll.pack(side='bottom',fill='x')
        self.text.configure(xscrollcommand=xscroll.set)
        self.text.pack(fill='both',expand=True)
        self.text.tag_configure('hit',background='#ffdc82',foreground='#142033')

    def open(self):
        name = filedialog.askopenfilename(parent=self,title='Open a TURBOMOLE output or control file')
        if name:
            self.load(Path(name))

    def folder(self):
        name = filedialog.askdirectory(parent=self,mustexist=True)
        if name:
            self.load(Path(name))

    @staticmethod
    def candidates(folder):
        order = ['ricc2.out','vibspectrum','dscf.out','ridft.out','jobex.out','control','mos','coord','energy','gradient','alpha','beta']
        return [n for n in order if (folder/n).is_file()]+sorted(
            p.name for p in folder.iterdir() if p.name not in order and p.is_file()
            and (p.suffix.lower() in ('.out','.log') or re.fullmatch(r'job\.\d+',p.name)))

    def load(self,path):
        if not path:
            return
        try:
            files = self.candidates(path if path.is_dir() else path.parent)
            if path.is_dir():
                if not files:
                    raise ValueError('No recognized output files. Select an individual text file.')
                path = path/files[0]
            if path.stat().st_size>64*1024**2:
                raise ValueError('For files over 64 MiB use Open run or select a smaller log.')
            text = path.read_text(errors='replace')
            if '\0' in text[:4096]:
                raise ValueError('Choose a text output, not a binary vector.')
            data = parse(text)
        except (OSError,ValueError,OverflowError) as e:
            messagebox.showerror('TURBOMOLE output',str(e),parent=self)
            return
        self.path = path
        self.frontier.load(path,text)
        self.file.configure(values=files if path.name in files else [path.name]+files)
        self.file.set(path.name)
        self.data = data
        self.coord = ''
        self.viewer.set_selected_indices([])
        self.viewer.rows = []
        try:
            c = (path.parent/'coord').read_text()
            self.viewer.rows = [(el,x*BOHR,y*BOHR,z*BOHR) for el,x,y,z,_ in geometry(c)]
            self.coord = c
        except (OSError,ValueError):
            pass
        self.viewer._prepare_geometry()
        self.viewer.request_draw(force=True)
        self.pages.tab(self.structure,state='normal' if self.coord else 'disabled')
        self.summary.configure(text=str(path)+'  ·  '+('Folder coord' if self.coord else 'No folder geometry')+
                               f'  ·  {len(data.get(DIAG,[]))} diagnostic lines')
        self.text.configure(state='normal')
        self.text.delete('1.0','end')
        self.text.insert('1.0',text)
        self.text.mark_set('insert','1.0')
        self.text.configure(state='disabled')
        self.category.configure(values=list(data))
        self.category.set(next(iter(data),''))
        self.display()
        self.pages.select(self.report if data else self.raw)
        self.master.select(self)

    def send(self):
        if self.coord:
            self.transfer(self.coord)
        else:
            messagebox.showinfo('Geometry','No readable coord next to this file.',parent=self)

    def display(self):
        k = self.category.get()
        self.tree.delete(*self.tree.get_children())
        headers = COLUMNS.get(k,())
        self.tree.configure(columns=headers)
        for col in headers:
            self.tree.heading(col,text=col)
            self.tree.column(col,width=630 if col in ('Reported value','Message') else 115,anchor='w')
        rows = self.data.get(k,[])
        for n,(_,row) in enumerate(rows):
            self.tree.insert('','end',iid=str(n),values=row)
        label = f'{len(rows)} records' if rows else 'No structured records recognized. See Raw output.'
        if k==IR:
            label += f'   ·   {sum(row[2]<0 for _,row in rows)} negative frequencies'
        if k==UV:
            label += '   ·   Oscillator strength vs energy (eV)'
        if k in (SCF,ENERGY,GRAD):
            label += '   ·   '+{SCF:'Energy (Eh) vs iteration',ENERGY:'SCF energy (Eh) vs cycle',GRAD:'RMS gradient (Eh/bohr) vs cycle'}[k]
        if k==NTO:
            label += '   ·   Contribution (%) vs pair'
        self.stat.configure(text=label)
        self.chart.pack_forget()
        if k in (IR,UV,SCF,NTO,ENERGY,GRAD):
            self.chart.pack(fill='x',before=self.box)
        self.draw()

    def draw(self):
        c = self.chart
        c.delete('all')
        self.points = []
        k = self.category.get()
        if k not in (IR,UV,NTO,SCF,ENERGY,GRAD):
            return
        x,y = {ENERGY:(0,1),GRAD:(0,2),IR:(2,3),UV:(2,4),NTO:(0,2),SCF:(0,1)}[k]
        values = [(float(r[x]),float(r[y]),str(n)) for n,(_,r) in enumerate(self.data[k]) if r[y]!='']
        if not values:
            c.create_text(15,35,text='No values to draw',anchor='w',fill=self.ink)
            return
        w,h = max(120,c.winfo_width()-20),c.winfo_height()-24
        lo,hi = min(a for a,b,n in values),max(a for a,b,n in values)
        low,high = min(b for a,b,n in values),max(b for a,b,n in values)
        if k not in (SCF,ENERGY,GRAD):
            low,high = min(0,low),max(0,high)
        def py(b):
            return h-(h-15)*(b-low)/(high-low or 1)
        for b in (low,high):
            c.create_text(72,py(b),text=f'{b:.6g}',anchor='e',fill=self.ink)
        baseline = py(low if k in (SCF,ENERGY,GRAD) else 0)
        c.create_line(78,baseline,w,baseline,fill=self.ink)
        for a,b,n in values:
            px = 80+(w-80)*(a-lo)/(hi-lo or 1)
            color = '#eb883c' if n in self.tree.selection() else '#2998bd'
            if k in (SCF,ENERGY,GRAD) and self.points:
                c.create_line(*self.points[-1][:2],px,py(b),fill=color,width=2)
            elif k not in (SCF,ENERGY,GRAD):
                c.create_line(px,baseline,px,py(b),fill=color,width=3)
            c.create_oval(px-2,py(b)-2,px+2,py(b)+2,fill=color,outline='')
            self.points.append((px,py(b),n))
        for a,px in ((lo,80),(hi,w)):
            c.create_text(px,h+12,text=f'{a:g}',fill=self.ink)

    def click(self,event):
        if self.points:
            n = min(self.points,key=lambda p:abs(p[0]-event.x))[2]
            self.tree.selection_set(n)
            self.tree.see(n)

    def highlight(self,pos,end):
        self.pages.select(self.raw)
        self.text.tag_remove('hit','1.0','end')
        self.text.tag_add('hit',pos,end)
        self.text.mark_set('insert',end)
        self.text.see(pos)

    def locate(self,*args):
        if self.tree.selection():
            i = self.data[self.category.get()][int(self.tree.selection()[0])][0]
            self.highlight(f'{i}.0',f'{i}.end')

    def search(self,*args):
        q = self.query.get()
        if q:
            for start in ('insert','1.0'):
                pos = self.text.search(q,start,stopindex='end',nocase=True)
                if pos:
                    self.highlight(pos,f'{pos}+{len(q)}c')
                    return
            self.bell()

    def export(self):
        k = self.category.get()
        if k:
            name = filedialog.asksaveasfilename(parent=self,defaultextension='.csv',initialfile='results.csv')
            if name:
                try:
                    with open(name,'x',newline='',encoding='utf-8') as f:
                        writer = csv.writer(f)
                        writer.writerow(('Line',*COLUMNS[k]))
                        writer.writerows((line,*row) for line,row in self.data[k])
                except OSError as e:
                    messagebox.showerror('CSV export',str(e),parent=self)
