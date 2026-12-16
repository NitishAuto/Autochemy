"""Closed-shell SCF levels and separate, state-resolved CC2 results."""
import re
import tkinter as tk
from tkinter import ttk,messagebox
from PIL import Image,ImageTk,ImageDraw,ImageFont
from modules import turbomole_dialogs as dialogs
from modules.turbomole_input import number


def orbitals(folder):
    text = (folder/'control').read_text(errors='replace')
    closed = re.search(r'(?ims)^\$closed shells[^\n]*\n(.*?)(?=^\$|\Z)',text)
    if not closed or re.search(r'(?im)^\$(uhf|open shells)',text):
        raise ValueError('This diagram requires closed-shell occupations in control.')
    filled = set()
    for line in closed[1].splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        m = re.fullmatch(r'\s*(\S+)\s+([\d,\s-]+)\(\s*2\s*\)\s*',line)
        if not m:
            raise ValueError('Unrecognized occupation in control.')
        for part in m[2].strip().split(','):
            ends = list(map(int,part.split('-')))
            if not 1<=ends[0]<=ends[-1]<=100000:
                raise ValueError('Invalid occupation range.')
            filled.update(str(i)+m[1] for i in range(ends[0],ends[-1]+1))
    levels = {}
    with (folder/'mos').open(errors='replace') as f:
        for line in f:
            if 'eigenvalue' in line:
                m = re.match(r'\s*(\d+)\s+(\S+)\s+eigenvalue\s*=\s*(\S+)',line)
                if m:
                    levels[m[1]+m[2]] = number(m[3])*27.211386245988
    if not filled or not filled.issubset(levels) or not levels.keys()-filled:
        raise ValueError('The mos file and control occupations do not match.')
    occ = sorted(filled,key=levels.get,reverse=True)
    vir = sorted(levels.keys()-filled,key=levels.get)
    return [(label+('' if not i else sign+str(i)),name,levels[name])
            for group,label,sign in [(occ,'HOMO','−'),(vir,'LUMO','+')]
            for i,name in enumerate(group[:3])]


def excitations(text,parse):
    if not re.search(r'(?i)\bcc2\b',text):
        return [],{}
    records = parse(text)
    transitions = [r for _,r in records.get('UV-Vis',[])]
    configs = {}
    for _,(state,occ,vir,coef,pct) in records.get('Configurations',[]):
        try:
            configs.setdefault(state,[]).append((number(pct),occ,vir))
        except ValueError:
            continue
    for rows in configs.values():
        rows.sort(reverse=True)
    if not transitions:
        for m in re.finditer(r'Energy:\s+\S+ H\s+([\d.]+) eV.{0,400}?type: RE0\s+symmetry:\s*(\S+)\s+state:\s*(\d+)',text,re.S):
            e = float(m[1])
            if e>0:
                transitions.append((m[2]+' '+m[3],'',e,round(1239.841984/e,3),''))
    return transitions,configs


class Frontier(ttk.Frame):
    def __init__(self,parent,parse):
        super().__init__(parent,padding=6)
        self.parse = parse
        self.levels,self.states,self.configs = [],[],{}
        self.error = 'Open a folder with control and mos.'
        self.source = None
        self.on_nto = None
        line = ttk.Frame(self)
        line.pack(fill='x',pady=(0,5))
        ttk.Label(line,text='CC2 state').pack(side='left')
        self.pick = ttk.Combobox(line,width=19,state='readonly')
        self.pick.pack(side='left',fill='x',expand=True,padx=6)
        self.pick.bind('<<ComboboxSelected>>',lambda _:self.draw())
        self.nto = ttk.Button(line,text='View NTOs',command=self.jump)
        self.nto.pack(side='left')
        ttk.Button(line,text='Save diagram…',command=self.save).pack(side='left',padx=3)
        self.canvas = tk.Canvas(self,highlightthickness=0,bg='#f5f8fc',height=150,width=200)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda _:self.draw())
        self.canvas.bind('<Map>',lambda _:self.refresh())

    def load(self,path,text):
        self.source = path
        self.loaded = False
        self.raw = text if path.name.lower()=='ricc2.out' or 'type: RE0' in text else ''
        self.levels,self.states,self.configs = [],[],{}
        self.pick.set('')
        self.pick.configure(values=[])
        if self.winfo_ismapped():
            self.refresh()

    def refresh(self):
        if not self.source or self.loaded:
            return
        self.loaded = True
        self.error = ''
        folder = self.source.parent
        try:
            self.levels = orbitals(folder)
        except (ValueError,OSError) as exc:
            self.error = str(exc) if isinstance(exc,ValueError) else 'Keep control and mos beside the output.'
        try:
            file = folder/'ricc2.out'
            data = self.raw or (file.read_text(errors='replace') if file.exists() and file.stat().st_size<=64*1024**2 else '')
            self.states,self.configs = excitations(data,self.parse)
        except (ValueError,OSError,OverflowError):
            self.error = 'Could not parse the CC2 output.'
        self.pick.configure(values=[f'{s}   ·   {e:.5f} eV   ·   {nm:.1f} nm' for s,m,e,nm,f in self.states])
        if self.states:
            self.pick.current(0)
        else:
            self.pick.set('No CC2 transitions found')
        self.draw()

    def jump(self):
        if self.states and self.on_nto:
            s,m,*_ = self.states[self.pick.current()]
            sym,root = s.split()
            idx = {"a'":1,'a"':2,'a':1}.get(sym)
            self.on_nto(self.source.parent,f'CCRE0-{idx}--{m}---{root}' if idx and m else '')

    def picture(self):
        im = Image.new('RGB',(1400,800),'#f5f8fc')
        d = ImageDraw.Draw(im)
        ink,muted,teal,blue,orange = '#142e48','#52687b','#00796d','#255ac5','#bc5109'
        def text(x,y,value,size=24,color=ink,bold=False,anchor='lm'):
            try:
                font = ImageFont.truetype('DejaVuSans'+('-Bold' if bold else '')+'.ttf',size)
            except OSError:
                font = ImageFont.load_default(size=size)
            d.text((x,y),value,font=font,fill=color,anchor=anchor)
        for rect in [(16,16,811,784),(828,16,1384,784)]:
            d.rounded_rectangle(rect,22,fill='white',outline='#d9e3ed',width=2)
        text(52,65,'SCF orbital energies',34,ink,True)
        text(769,65,'eV',25,muted,anchor='rm')
        text(866,65,'CC2 excitation',34,ink,True)
        state = self.states[self.pick.current()] if self.states else None
        configs = self.configs.get(state[0],[]) if state else []
        names = {code:label for label,code,e in self.levels}
        if self.levels:
            occ = [e for l,c,e in self.levels if l.startswith('HOMO')]
            vir = [e for l,c,e in self.levels if l.startswith('LUMO')]
            gap = min(vir)-max(occ)
            text(52,120,f'HOMO–LUMO gap   {gap:.5f} eV',27,muted)
            energies = [e for l,c,e in self.levels]
            lo,hi = min(energies),max(energies)
            points = {}
            rows = sorted(self.levels,key=lambda r:-r[2])
            last = 122
            for i,(label,code,e) in enumerate(rows):
                y = 201+492*(hi-e)/max(1e-8,hi-lo)
                ty = min(max(y,last+65),706-(len(rows)-1-i)*65)
                last = ty
                color = teal if label.startswith('HOMO') else blue
                points[code] = y
                d.line([(252,ty),(312,y),(539,y),(597,ty)],fill='#b9ccdb',width=3)
                d.line((312,y,539,y),fill=color,width=7)
                text(48,ty,label,25,color,True)
                text(239,ty,code,21,muted,anchor='rm')
                text(770,ty,f'{e:+.5f}',26,ink,True,'rm')
            for i,(pct,a,b) in enumerate(configs[:3]):
                if a in points and b in points and pct>=1:
                    x = 363+57*i
                    y0,y1 = points[a],points[b]
                    color = orange if i==0 else '#ae91ce'
                    d.line((x,y0-4,x,y1+12),fill=color,width=7 if i==0 else 4)
                    d.polygon([(x-11,y1+22),(x+11,y1+22),(x,y1+4)],fill=color)
            text(53,752,'Level positions use the SCF energy scale.',21,muted)
        else:
            text(50,235,self.error[:52],23,muted)
        if state:
            s,m,e,nm,f = state
            text(866,132,'State '+s+('    ·    multiplicity '+m if m else ''),26,muted)
            text(866,210,f'{e:.5f} eV',48,blue,True)
            text(866,272,f'{nm:.2f} nm     ·     f = {f if f!="" else "—"}',25,muted)
            d.line((865,326,1345,326),fill='#dce6ee',width=2)
            text(866,378,'Leading configurations',28,ink,True)
            for i,(pct,a,b) in enumerate(configs[:4]):
                y = 439+i*63
                text(866,y,names.get(a,a)+' → '+names.get(b,b),24,orange if not i else ink)
                text(1345,y,f'{pct:.1f}%',24,ink,True,'rm')
            if not configs:
                text(866,454,'No RE0 weights reported.',23,muted)
            text(866,706,'Arrows show contributions within',22,muted)
            text(866,739,'the six levels shown (≥1%, top three).',22,muted)
        else:
            text(866,164,'Open ricc2.out for excited states.',24,muted)
        return im

    def draw(self):
        if not self.winfo_ismapped():
            return
        self.nto.state(['!disabled' if self.states else 'disabled'])
        w,h = self.canvas.winfo_width(),self.canvas.winfo_height()
        if min(w,h)<10:
            return
        im = self.picture()
        im.thumbnail((w,h),Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(im,master=self.canvas)
        self.canvas.delete('all')
        self.canvas.create_image(w//2,h//2,image=self.photo)

    def save(self):
        name = dialogs.asksaveasfilename(parent=self,initialfile='frontier.png',defaultextension='.png',filetypes=[('PNG','*.png')])
        if name:
            try:
                with open(name,'xb') as f:
                    self.picture().save(f,format='PNG')
            except OSError as exc:
                messagebox.showerror('Save diagram',str(exc),parent=self)
