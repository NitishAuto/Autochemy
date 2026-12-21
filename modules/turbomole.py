"""TURBOMOLE jobex analysis for AutoChemy. Calculation directories are read only."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from modules import turbomole_dialogs as filedialog
from tkinter import messagebox, ttk
import webbrowser

from modules import app_theme
from modules.turbomole_terminal import TerminalDock
from modules.turbomole_input import Creator
from modules.turbomole_results import Results
from modules.turbomole_nto import NTOView
from modules.turbomole_freq import FrequenciesView, has_turbomole_freq_data
from modules import turbomole_dashboard as tm
from modules.autochemy_viewer import AutoChemyViewer
from modules.base_module import BaseModule


CONVERGENCE = [
    ('E', 'Total energy', 'Eh'), ('de', '|Energy change|', 'Eh'),
    ('gr', 'RMS gradient', 'Eh/bohr'), ('gm', 'Max gradient', 'Eh/bohr'),
    ('dr', 'RMS displacement', 'bohr'), ('dm', 'Max displacement', 'bohr'),
]
STATES = [
    ('e1', 'Excitation 1', 'eV'), ('e2', 'Excitation 2', 'eV'),
    ('o1', '|Reference overlap 1|', ''), ('o2', '|Reference overlap 2|', ''),
    ('gap', 'Gap between 1 and 2', 'eV'), ('dip', 'Relaxed dipole', 'D'),
]
ENERGIES = [
    ('ground', 'CC2 ground state', 'Eh'), ('scf', 'SCF energy', 'Eh'),
    ('delta', 'Energy change', 'Eh'), ('gn', 'Gradient norm', 'Eh/bohr'),
    ('step', 'Step length', 'bohr'), ('distance', 'Picked distance', 'Å'),
]
GROUPS = {'Convergence': CONVERGENCE, 'States': STATES, 'Energy & geometry': ENERGIES}


def fmt(value, digits=6):
    if value is None:
        return '—'
    return f'{value:.3e}' if 0 < abs(value) < 1e-4 else f'{value:.{digits}f}'


def inspect_folders(paths, scan=False):
    """Run on a worker thread. Never touch Tk from this function."""
    paths = (tm.discover(paths[0]) if scan else (tm.resolve(p) for p in paths))
    runs, issues = [], []
    for folder in dict.fromkeys(paths):
        try:
            runs.append(tm.analyze(folder))
        except (OSError, ValueError, IndexError, OverflowError) as exc:
            issues.append(f'{folder} — {exc}')
    if scan:
        runs.sort(key=lambda r: (-sum('o1' in f for f in r['frames']),
                                 -len(r['frames']), r['folder']))
    return runs, issues


def xyz_text(run, frame):
    rows = [str(len(run['atoms'])), f"{frame['label']} | cycle {frame['record']} | frame {frame['frame']} | gradient position {frame['position']} | {frame['mapping']} | {frame['evidence']} | E = {frame['E']:.12f} Eh | {run['folder']}"]
    for element, p in zip(run['atoms'], frame['xyz']):
        rows.append(element.capitalize()+'   '+'  '.join(f'{v*tm.BOHR:.10f}' for v in p))
    return '\n'.join(rows)+'\n'


def export_result(dest, kind, runs, index, step):
    run = runs[index]
    frames = run['frames']
    if kind == 'html':
        # The portable dashboard initially shows the active run and geometry.
        ordered = [run]+[item for item in runs if item is not run]
        data = json.dumps(ordered, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
        page = tm.PAGE
        if frames:
            page = page.replace('openRun(0);\n</script>', f'openRun(0);jump({int(step)});\n</script>')
        dest.write_text(page.replace('/*DATA*/', data, 1), encoding='utf-8')
    elif kind == 'csv':
        fields = ['job','record','position','frame','mapping','evidence','startCycle','sourceFolder', 'E', 'delta', 'de', 'gr', 'gm', 'gn', 'dr', 'dm',
                  'step', 'ground', 'scf', 'slot', 'gap', 'near', 'dip', 'pass', 'tested',
                  'inertia', 'gdiis']
        headers = ['job','gradient_record','gradient_position','display_frame','mapping','evidence','start_cycle','source_folder','energy_Eh','delta_Eh','abs_delta_Eh',
                   'rms_gradient_Eh_bohr','max_gradient_Eh_bohr','gradient_norm_Eh_bohr',
                   'rms_displacement_bohr','max_displacement_bohr','step_bohr',
                   'ground_CC2_Eh','SCF_Eh','target_slot','gap_1_2_eV','nearest_gap_eV',
                   'dipole_D','passed','tested','hessian_warning','gdiis']
        for k in sorted({k for f in frames for k in f if k[0] in 'eo' and k[1:].isdigit()}):
            fields.append(k)
            headers.append(('excitation_'+k[1:]+'_eV') if k[0]=='e' else ('abs_overlap_'+k[1:]))
        with dest.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(headers+[k+'_pass' for k in tm.CHECKS])
            for f in frames:
                writer.writerow([run['folder'] if k=='sourceFolder' else run['startCycle'] if k=='startCycle' else f.get(k) for k in fields]+[f['checks'].get(k) for k in tm.CHECKS])
    elif kind == 'coord':
        rows = [' '.join(f'{v:21.14f}' for v in p)+'  '+el
                for el,p in zip(run['atoms'],frames[step]['xyz'])]
        dest.write_text('$coord\n'+'\n'.join(rows)+'\n$end\n', encoding='utf-8')
    elif kind in ('xyz','trajectory'):
        with dest.open('w',encoding='utf-8') as stream:
            for frame in (frames if kind=='trajectory' else [frames[step]]):
                stream.write(xyz_text(run,frame))
    else:
        raise ValueError('Unknown export format')


class TurbomoleModule(BaseModule):
    def __init__(self, parent_frame):
        super().__init__(parent_frame)
        self.runs = []
        self.folders = []
        self.scan = False
        self.index = self.step = 0
        self.play_id = None
        self.busy = False
        self.plot_jobs = {}
        self.ctx = app_theme.build_context('light')
        self.pending = {}
        self.issues = []

    def get_name(self):
        return 'Excited State'

    @property
    def run(self):
        return self.runs[self.index] if self.runs else None

    @property
    def frames(self):
        return self.run['frames'] if self.run else []

    def create_ui(self):
        self.main_frame = ttk.Notebook(self.parent_frame)
        self.creator = Creator(self.main_frame)
        self.output = ttk.Notebook(self.main_frame)
        self.main_frame.add(self.creator,text='  Input Creator  ')
        self.main_frame.add(self.output,text='  Output Analysis  ')
        frame = self.optimization = ttk.Frame(self.output,padding=6)
        self.results = Results(self.output,self.transfer)
        self.output.add(frame,text='Optimization')
        self.output.add(self.results,text='Files & spectra')
        self.nto = NTOView(self.output)
        self.results.frontier.on_nto = self.open_ntos
        self.output.add(self.nto,text='Natural transition orbitals')
        self.freq_view = FrequenciesView(self.output, on_transfer=self.transfer)
        self.output.add(self.freq_view, text='Frequencies')
        ttk.Button(self.results.category.master,text='View NTOs',command=self.from_results).pack(side='left',padx=3)
        ttk.Button(self.results.category.master,text='View Frequencies',command=self.open_frequencies_from_results).pack(side='left',padx=3)
        ttk.Button(self.creator.mode.master,text='Generate / view NTOs…',command=self.from_creator).pack(
            before=self.creator.geo,fill='x',pady=2)
        self.main_frame.bind('<<NotebookTabChanged>>',lambda _:self.stop())
        self.output.bind('<<NotebookTabChanged>>',lambda _:self.stop())
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        top = ttk.Frame(frame)
        top.grid(row=0,column=0,sticky='ew')
        ttk.Label(top, text='Excited State',font=('TkDefaultFont',13,'bold')).pack(side='left',padx=(0,12))
        self.load_buttons = []
        for label, func in [('Open run…',self.open_run), ('Open file…',self.results.open), ('Scan project…',self.scan_project),
                            ('Reload',self.reload)]:
            btn = ttk.Button(top, text=label, command=func)
            btn.pack(side='left',padx=2)
            self.load_buttons.append(btn)
        self.load_buttons[-1].state(['disabled'])
        self.report_btn = ttk.Button(top,text='Save dashboard…',command=lambda:self.export('html'))
        self.report_btn.pack(side='right')
        self.report_btn.state(['disabled'])
        self.status = ttk.Label(frame,anchor='w',text='Optimization analysis  ·  CC2 and SCF/DFT')
        self.status.grid(row=1,column=0,sticky='ew',pady=(5,3))
        self.status.bind('<Configure>', lambda event:self.status.configure(wraplength=max(200,event.width-12)))
        self.bar = bar = ttk.Frame(frame)
        bar.columnconfigure(0,weight=1)
        self.choice = ttk.Combobox(bar,state='readonly',width=15)
        self.choice.grid(row=0,column=0,sticky='ew',padx=(0,7))
        self.choice.bind('<<ComboboxSelected>>',lambda _:self.select_run(self.choice.current(),chosen=True))
        self.group = ttk.Combobox(bar,state='readonly',width=18,values=list(GROUPS)+['Step table'])
        self.group.current(0)
        self.group.grid(row=0,column=1,padx=3)
        self.group.bind('<<ComboboxSelected>>',lambda _:self.show_group())
        self.zoom = tk.BooleanVar(master=frame,value=False)
        ttk.Checkbutton(bar,text='±5 steps',variable=self.zoom,command=self.draw_plots).grid(row=0,column=2)
        self.empty = ttk.Frame(frame)
        self.empty.grid(row=3,column=0,sticky='nsew')
        card = ttk.Frame(self.empty,padding=18)
        card.place(relx=.5,rely=.46,anchor='center')
        self.intro = ttk.Label(card,text='Explore a geometry optimization',font=('TkDefaultFont',16,'bold'))
        self.intro.pack(pady=(0,10))
        self.help = ttk.Label(card,justify='center',wraplength=550,text=(
            'Open a TURBOMOLE run or its BACK folder to link the molecular geometry to each energy and gradient. '
            'Scan a project to compare several runs.'))
        self.help.pack(pady=5)
        ttk.Label(card,text='Keep job.N files with jobex -keep for detailed CC2 state tracking.').pack(pady=6)
        self.body = body = ttk.Frame(frame)
        body.columnconfigure(0,weight=1,uniform='parts')
        body.columnconfigure(1,weight=2,uniform='parts')
        body.rowconfigure(0,weight=1)
        side = ttk.Frame(body)
        side.grid(row=0,column=0,sticky='nsew',padx=(0,6))
        side.columnconfigure(0,weight=1)
        side.rowconfigure(1,weight=1)
        self.heading = ttk.Label(side,font=('TkDefaultFont',11,'bold'))
        self.heading.grid(row=0,column=0,sticky='ew',pady=4)
        self.heading.bind('<Configure>',lambda e:self.heading.configure(wraplength=max(120,e.width-8)))
        host = ttk.Frame(side)
        host.grid(row=1,column=0,sticky='nsew')
        self.viewer = AutoChemyViewer(host,[],max_selection=4,on_selection_change=self._measure)
        self.viewer.canvas.configure(width=120,height=100)
        self.viewer.btn_frame.place_configure(rely=1.0,anchor='se',y=-5)
        self.energy = ttk.Label(side, anchor='w',font=('TkDefaultFont',11,'bold'))
        self.energy.grid(row=2,column=0,sticky='ew',pady=(4,0))
        self.tests = ttk.Frame(side)
        self.tests.grid(row=3,column=0,sticky='ew',pady=(2,4))
        self.tests.columnconfigure(1,weight=1)
        self.test_cells = {}
        for n,(key,label) in enumerate([('de','|ΔE|'),('gr','RMS g'),('gm','Max g'),
                                        ('dr','RMS step'),('dm','Max step')]):
            ttk.Label(self.tests,text=label).grid(row=n,column=0,sticky='w')
            val = ttk.Label(self.tests,anchor='e')
            val.grid(row=n,column=1,sticky='ew',padx=3)
            mark = ttk.Label(self.tests,anchor='e',width=6)
            mark.grid(row=n,column=2,sticky='e')
            self.test_cells[key]=(val,mark)
        nav = ttk.Frame(side)
        nav.grid(row=4,column=0,sticky='ew')
        nav.columnconfigure(1,weight=1)
        self.play_btn = ttk.Button(nav,text='Play',width=5,command=self.toggle)
        self.play_btn.grid(row=0,column=0)
        self.slider_pos = tk.DoubleVar(master=frame)
        self.slider = ttk.Scale(nav,variable=self.slider_pos,from_=0,to=1,command=self._slide,length=65)
        self.slider.grid(row=0,column=1,sticky='ew',padx=3)
        self.jobs = ttk.Combobox(nav,width=5,state='readonly')
        self.jobs.grid(row=0,column=2)
        self.jobs.bind('<<ComboboxSelected>>',lambda _:self.jump(self.jobs.current()))
        self.right = right = ttk.Frame(body)
        right.grid(row=0,column=1,sticky='nsew')
        right.columnconfigure(0,weight=1)
        right.rowconfigure(1,weight=1)
        self.links = ttk.Frame(right)
        self.links.grid(row=0,column=0,sticky='ew',pady=(0,4))
        self.panels = ttk.Frame(right)
        for k in range(2):
            self.panels.columnconfigure(k,weight=1,uniform='plots')
        for k in range(3):
            self.panels.rowconfigure(k,weight=1,uniform='rows')
        self.plots = []
        for k in range(6):
            canvas = tk.Canvas(self.panels,highlightthickness=1,width=135,height=82)
            canvas.grid(row=k//2,column=k%2,sticky='nsew',padx=2,pady=2)
            canvas.bind('<Configure>',lambda _,i=k:self.draw_plot(i))
            canvas.bind('<Button-1>',lambda e,i=k:self.plot_click(i,e.x))
            self.plots.append(canvas)
        self.table_box = ttk.Frame(right)
        columns = ('Job','Record','E / Eh','|ΔE|','RMS g','Max g','RMS step','Max step','|O1|','Gap / eV','Pass','File pos.','Frame','Job ID','Verified')
        self.table = ttk.Treeview(self.table_box,columns=columns,show='headings',selectmode='browse',height=5)
        self.table_box.columnconfigure(0,weight=1)
        self.table_box.rowconfigure(0,weight=1)
        self.table.grid(row=0,column=0,sticky='nsew')
        for i,col in enumerate(columns):
            self.table.heading(col,text=col,command=lambda c=i:self.sort_rows(c))
            self.table.column(col,anchor='e',width=135 if i==2 else 65 if i in (0,1,8,10) else 95)
        self.sort_column = None
        for direction in ('x','y'):
            scroll = ttk.Scrollbar(self.table_box,orient='horizontal' if direction=='x' else 'vertical',
                                   command=getattr(self.table,direction+'view'))
            scroll.grid(row=int(direction=='x'),column=int(direction=='y'),sticky='ew' if direction=='x' else 'ns')
            self.table.configure(**{direction+'scrollcommand': scroll.set})
        self.table.bind('<<TreeviewSelect>>',self._table_jump)
        self.info = ttk.Label(right,anchor='w',justify='left')
        self.info.grid(row=2,column=0,sticky='ew',pady=4)
        self.info.bind('<Configure>',lambda e:self.info.configure(wraplength=max(175,e.width-10)))
        self.bottom = footer = ttk.Frame(frame)
        for kind,name in [('coord','Save coord'),('xyz','XYZ'),('trajectory','Trajectory'),('csv','CSV')]:
            ttk.Button(footer,text=name,command=lambda k=kind:self.export(k)).pack(side='left',padx=2)
        ttk.Button(footer,text='Run details',command=self.details).pack(side='right',padx=2)
        self.restart_btn=ttk.Button(footer,text='Step → Input',command=self.step_input)
        self.restart_btn.pack(side='left',padx=2)
        self.terminal = TerminalDock(self)
        self.apply_app_theme(self.ctx)

    def open_ntos(self,folder=None,vector='',pair=1):
        self.main_frame.select(self.output)
        self.output.select(self.nto)
        if self.nto.busy:
            return
        if folder:
            self.nto.load(folder,vector,pair)
        elif not self.nto.source:
            self.nto.open()

    def from_creator(self):
        c = self.creator
        folder = c.assets or c.source
        if not self.nto.busy:
            self.nto.count.set(c.v['pairs'].get())
        self.open_ntos(folder,c.v['vector'].get() if folder else '')

    def from_results(self):
        r = self.results
        folder = r.path.parent if r.path else None
        vector = ''
        pair = 1
        if folder and r.tree.selection():
            row = r.data[r.category.get()][int(r.tree.selection()[0])][1]
            if r.category.get()=='NTO pairs':
                pair = int(row[0])
                import re
                match = re.search(r'vector\s+(CCRE[\d-]+)',r.text.get('1.0','end'))
                if match:
                    vector = match[1]
            elif r.category.get()=='UV-Vis':
                irrep,root = row[0].split()
                index = {"a'":1,'a"':2,'a':1}.get(irrep)
                if index:
                    vector = f'CCRE0-{index}--{row[1]}---{root}'
        if folder and not vector and r.path.name.lower().endswith('.out'):
            import re
            match = re.search(r'vector\s+(CCRE[\d-]+)',r.text.get('1.0','end'))
            if match:
                vector = match[1]
        self.open_ntos(folder,vector,pair)

    def transfer(self,text):
        if self.creator.geo.get('1.0','end').strip() and not messagebox.askyesno(
                'Use structure','Replace the current input geometry and detach the template?',parent=self.main_frame):
            return
        self.creator.set_geometry(text)
        self.main_frame.select(self.creator)

    def step_input(self):
        if not self.busy and self.frames and self.frames[self.step]['verified']:
            self.transfer(xyz_text(self.run,self.frames[self.step]))

    def open_frequencies(self, path):
        self.main_frame.select(self.output)
        self.output.select(self.freq_view)
        self.freq_view.load(path, auto_play=True)

    def open_frequencies_from_results(self):
        r = self.results
        target = r.folder or (r.path.parent if getattr(r, 'path', None) else None)
        if target and has_turbomole_freq_data(Path(target)):
            self.open_frequencies(target)
        else:
            self.main_frame.select(self.output)
            self.output.select(self.freq_view)
            self.freq_view.open_folder()

    def choose(self,scan):
        folder = filedialog.askdirectory(parent=self.main_frame,mustexist=True,
                    title='Scan a project for jobex runs' if scan else 'Open a TURBOMOLE run or BACK folder',
                    initialdir=self.folders[0] if self.folders else None)
        if folder:
            if not scan and not any((tm.resolve(folder)/n).is_file() for n in ('gradient','job.0','job.start','job.last')) and not any(p.suffix[1:].isdigit() for p in tm.resolve(folder).glob('job.*')):
                if has_turbomole_freq_data(Path(folder)):
                    self.open_frequencies(folder)
                    return
                self.results.load(Path(folder))
                return
            self.load([folder],scan)

    def open_run(self):
        self.choose(False)

    def scan_project(self):
        self.choose(True)

    def reload(self):
        if self.folders:
            self.load(self.folders,self.scan,self.get_session_state())

    def load(self,folders,scan=False,restore=None):
        if self.busy or not folders:
            return
        self.stop()
        self.busy=True
        for b in self.load_buttons:
            b.state(['disabled'])
        self.restart_btn.state(['disabled'])
        self.status.configure(text='Reading optimization files…')
        results=Queue()
        def worker():
            try:
                results.put(inspect_folders(folders,scan))
            except Exception as exc:
                results.put(([],[str(exc)]))
        def poll():
            try:
                runs,issues=results.get_nowait()
            except Empty:
                self.main_frame.after(75,poll)
                return
            self.busy=False
            for b in self.load_buttons:
                b.state(['!disabled'])
            if not runs:
                if not self.runs:
                    self.load_buttons[-1].state(['disabled'])
                self.status.configure(text='No readable optimization found. '+(issues[0] if issues else 'Select a jobex folder with a gradient or job output.'))
                return
            self.runs,self.issues,self.folders,self.scan=runs,issues,list(folders),scan
            self.report_btn.state(['!disabled'])
            self.choice.configure(values=[f"{i+1}. {r['name']}  ·  {len(r['frames'])} steps  ·  {r['status']}" for i,r in enumerate(runs)])
            self.bar.grid(row=2,column=0,sticky='ew',pady=(1,7))
            state=restore or {}
            group=state.get('group','Convergence')
            self.group.set(group if group in GROUPS or group=='Step table' else 'Convergence')
            target=next((i for i,r in enumerate(runs) if r['folder']==state.get('folder')),0)
            self.select_run(target,state.get('job'))
            if state.get('job') is None and state.get('position') is not None:
                self.jump(next((i for i,f in enumerate(self.frames) if f['position']==state['position']),self.step))
            self.pending={}
        threading.Thread(target=worker,daemon=True).start()
        poll()

    def select_run(self,index,job=None,chosen=False):
        if chosen:
            filedialog.remember(self.runs[index]["folder"])
        self.stop()
        self.index=index
        self.choice.current(index)
        r=self.run
        text='  ·  '.join(str(v) for v in (r['method'],r['basis'],r['optimizer'],r['reason']) if v)
        if self.issues:
            text+=f'  ·  {len(self.issues)} folder(s) skipped'
        self.status.configure(text=r['mapping']+'  ·  Axis: '+r['axis']+'\n'+text,
                              foreground=self.good if r['startCycle'] is not None and r['axis']=='Job' else self.alert)
        self.viewer.selected.clear()
        self.viewer.selected_order.clear()
        self.table.delete(*self.table.get_children())
        self.sort_column=None
        if not self.frames:
            self.body.grid_remove()
            self.bottom.grid_remove()
            self.empty.grid(row=3,column=0,sticky='nsew')
            self.intro.configure(text='No completed gradient')
            self.help.configure(text=r['reason'] or 'The geometry history is missing or incomplete.')
            self.step=0
            return
        self.empty.grid_remove()
        self.body.grid(row=3,column=0,sticky='nsew')
        self.bottom.grid(row=4,column=0,sticky='ew',pady=(7,0))
        for child in self.links.winfo_children():
            child.destroy()
        entries=[('Min E','E'),('Min max g','gm'),('Min RMS g','gr'),('Most tests','pass')]
        for c,(label,key) in enumerate(entries):
            j=self.extreme(key)
            self.links.columnconfigure(c,weight=1,uniform='links')
            ttk.Button(self.links,text=f"{label}\n{self.frames[j]['i']}",width=7,
                       command=lambda k=j:self.jump(k)).grid(row=0,column=c,padx=1,sticky='ew')
        self.jobs.configure(values=[f['i'] for f in self.frames])
        self.table.heading('Job',text='Axis')
        self.table.heading('Record',text='Cycle')
        self.slider.configure(to=max(1,len(self.frames)-1))
        self.play_btn.state(['!disabled'] if len(self.frames)>1 else ['disabled'])
        target=len(self.frames)-1 if r['status']=='Converged' else self.extreme('gm')
        self.step=next((j for j,f in enumerate(self.frames) if job is not None and f['job']==job),target)
        self.show_group()
        self.jump(self.step)

    def extreme(self,key):
        return (max if key=='pass' else min)(range(len(self.frames)),key=lambda i:self.frames[i][key])

    def _slide(self,value):
        if self.frames and round(float(value))!=self.step:
            self.jump(round(float(value)))

    def _table_jump(self,_):
        items=self.table.selection()
        if items and int(items[0])!=self.step:
            self.jump(int(items[0]))

    def jump(self,j,playing=False):
        if not self.frames:
            return
        if not playing:
            self.stop()
        self.step=max(0,min(j,len(self.frames)-1))
        f=self.frames[self.step]
        self.slider_pos.set(self.step)
        self.jobs.current(self.step)
        self.heading.configure(text=f"{f['label']}  ·  Cycle {f['record']}",foreground=self.good if f['verified'] else self.alert)
        self.restart_btn.state(['!disabled' if f['verified'] and not self.busy else 'disabled'])
        self.energy.configure(text=f"{f['E']:.10f} Eh")
        self.viewer.rows=[(el,*(x*tm.BOHR for x in p)) for el,p in zip(self.run['atoms'],f['xyz'])]
        self.viewer.last.clear()
        self.viewer._prepare_geometry()
        self.viewer.request_draw(force=True)
        for key,(val,mark) in self.test_cells.items():
            ok=f['checks'].get(key)
            val.configure(text=fmt(f.get('optimizerValues',{}).get(key,f.get(key)),7))
            mark.configure(text='—' if ok is None else 'Pass' if ok else 'High',
                           foreground=self.ctx['fg_muted'] if ok is None else self.good if ok else self.alert)
        parts=[f"Frame {f['frame']} · Gradient position {f['position']} · {f['mapping']} — {f['evidence']}"]
        if not f['verified']:
            parts.append('Step → Input blocked. Raw export only.')
        if f['tested']:
            parts.append(f"{f['pass']}/{f['tested']} tests passed")
        if f.get('slot'):
            parts.append(f"Target {f['sym']} {f['slot']}")
        if 'o1' in f:
            parts.append(f"|Overlap 1| {f['o1']:.3f}")
        if 'gap' in f:
            parts.append(f"Gap {f['gap']:.5f} eV")
        if f.get('transition'):
            parts.append(f['transition'])
        if f.get('inertia'):
            parts.append('Hessian inertia warning on next move')
        self.info.configure(text='  ·  '.join(parts) or 'Click a plot to select a job.')
        if self.group.get()=='Step table':
            uid=str(self.step)
            if self.table.exists(uid):
                if self.table.selection()!=(uid,):
                    self.table.selection_set(uid)
                self.table.see(uid)
        else:
            self.draw_plots()

    def show_group(self):
        if not self.frames:
            return
        if self.group.get()=='Step table':
            self.panels.grid_remove()
            self.table_box.grid(row=1,column=0,sticky='nsew')
            if not self.table.get_children():
                for j,f in enumerate(self.frames):
                    values=[f['i'],f['record'],fmt(f['E'],9)]
                    values.extend(fmt(f.get(k),6) for k in ('de','gr','gm','dr','dm','o1','gap'))
                    values.append(f"{f['pass']}/{f['tested']}" if f['tested'] else '—')
                    values.extend((f['position'],f['frame'],f['job'] if f['verified'] else '—','Yes' if f['verified'] else 'No'))
                    self.table.insert('', 'end', iid=str(j),values=values)
            self.table.selection_set(str(self.step))
            self.table.see(str(self.step))
        else:
            self.table_box.grid_remove()
            self.panels.grid(row=1,column=0,sticky='nsew')
            self.draw_plots()

    def sort_rows(self,col):
        self.reverse=not getattr(self,'reverse',False) if self.sort_column==col else False
        self.sort_column=col
        key=('i','record','E','de','gr','gm','dr','dm','o1','gap','pass','position','frame','job','verified')[col]
        order=sorted(range(len(self.frames)),key=lambda j:(self.frames[j].get(key) is None,
                     (-1 if self.reverse else 1)*(self.frames[j].get(key) or 0)))
        for pos,j in enumerate(order):
            self.table.move(str(j),'',pos)

    def toggle(self):
        if self.play_id is not None:
            self.stop()
            return
        self.play_btn.configure(text='Pause')
        def advance():
            self.jump((self.step+1)%len(self.frames),True)
            if self.step==len(self.frames)-1:
                self.stop()
            else:
                self.play_id=self.main_frame.after(350,advance)
        advance()

    def stop(self):
        if self.play_id is not None:
            self.main_frame.after_cancel(self.play_id)
            self.play_id=None
        if self.main_frame is not None:
            self.play_btn.configure(text='Play')
        if getattr(self, 'freq_view', None) is not None:
            self.freq_view.pause()

    def activate(self):
        super().activate()
        self.terminal.pack()

    def cleanup(self):
        if getattr(self,'terminal',None):
            self.terminal.cleanup()
            self.terminal=None
        super().cleanup()

    def deactivate(self):
        if getattr(self,'terminal',None):
            self.terminal.dock.pack_forget()
        self.stop()
        super().deactivate()

    def _measure(self,indices):
        if len(indices)==2:
            self.group.set('Energy & geometry')
            self.show_group()
        else:
            self.draw_plots()

    def draw_plots(self):
        for i in range(6):
            self.draw_plot(i)

    def draw_plot(self,i):
        if not self.frames or self.group.get() not in GROUPS:
            return
        c=self.plots[i]
        w,h=c.winfo_width(),c.winfo_height()
        if w<100 or h<45:
            return
        c.delete('all')
        self.plot_jobs.pop(i,None)
        key,title,unit=GROUPS[self.group.get()][i]
        p=self.ctx['palette']
        start=max(0,self.step-5) if self.zoom.get() else 0
        stop=min(len(self.frames),self.step+6) if self.zoom.get() else len(self.frames)
        rows=self.frames[start:stop]
        chosen=self.viewer.get_selected_indices()
        if key=='distance' and len(chosen)==2:
            a,b=chosen
            title=f"Atoms {a+1} and {b+1}"
            values=[math.dist(f['xyz'][a],f['xyz'][b])*tm.BOHR for f in rows]
        else:
            values=[f.get(key) for f in rows]
        threshold=self.run['limits'].get(key)
        valid=[x for x in values if x is not None]
        c.create_text(8,5,anchor='nw',text=title,fill=p['fg'],font=('TkDefaultFont',9,'bold'))
        if not valid:
            c.create_text(w/2,h/2+6,width=w-16,justify='center',fill=p['fg_muted'],
                          text='Select two atoms' if key=='distance' else 'No values for these steps')
            return
        if threshold:
            valid.append(threshold)
        low,high=min(valid),max(valid)
        log=low>0 and high/low>8 and key in ('de','gr','gm','dr','dm','step','gn','gap')
        if log:
            low,high=math.log10(low),math.log10(high)
        pad=(high-low)*.08 or max(abs(low)*1e-6,1e-7)
        low-=pad
        high+=pad
        def ordinate(v):
            return bottom-(bottom-top)*((math.log10(v) if log else v)-low)/(high-low)
        def x(j):
            return left+(right-left)*(j/(len(rows)-1) if len(rows)>1 else .5)
        left,right,top,bottom=(83 if key in ('E','ground','scf') else 68),w-14,32,h-20
        if h<85:
            top,bottom=22,h-14
        if right-left<12 or bottom-top<8:
            return
        unit_text=('log  ·  ' if log else '')+unit
        if w>=245:
            c.create_text(w-8,6,anchor='ne',text=unit_text,fill=p['fg_muted'],font=('TkDefaultFont',8))
        for frac in ([0,.5,1] if h>108 else [0,1]):
            s=low+(high-low)*frac
            val=10**s if log else s
            y=bottom-(bottom-top)*frac
            c.create_line(left,y,right,y,fill=p['border'])
            tick=f'{val:.5f}' if abs(val)>=10 else f'{val:.2g}'
            c.create_text(left-5,y,anchor='e',text=tick,fill=p['fg_muted'],font=('TkDefaultFont',8))
        if threshold:
            c.create_line(left,ordinate(threshold),right,ordinate(threshold),dash=(4,3),fill=self.good,width=1.5)
        for j in sorted({0,len(rows)//2,len(rows)-1}):
            c.create_text(x(j),h-9,text=rows[j]['i'],font=('TkDefaultFont',8),fill=p['fg_muted'])
        last=None
        for j,v in enumerate(values):
            if v is None:
                last=None
                continue
            xx,yy=x(j),ordinate(v)
            if last:
                c.create_line(*last,xx,yy,width=1.8,fill=p['accent'])
            if len(rows)<120 or last is None:
                c.create_oval(xx-1.6,yy-1.6,xx+1.6,yy+1.6,fill=p['accent'],outline='')
            last=(xx,yy)
        index=self.step-start
        xx=x(index)
        c.create_line(xx,top,xx,bottom,fill=self.alert,dash=(3,2))
        if values[index] is not None:
            yy=ordinate(values[index])
            c.create_oval(xx-4,yy-4,xx+4,yy+4,fill=self.alert,outline=p['tree_bg'])
        self.plot_jobs[i]=(left,right,start,len(rows))

    def plot_click(self,i,position):
        if i in self.plot_jobs:
            left,right,start,n=self.plot_jobs[i]
            self.jump(start+round(max(0,min(1,(position-left)/(right-left)))*(n-1)))

    def details(self):
        r=self.run
        lines=[r['folder'],r['title'],r['reason'],*r['notes'][:8]]
        if self.frames:
            f=self.frames[self.step]
            lines.append(f"{f['label']} · gradient cycle {f['record']} · file position {f['position']} · displayed frame {f['frame']}\n{f['mapping']} — {f['evidence']}. This verifies numbering only. Check state identity and convergence separately.")
        lines.append('Stored limits in atomic units')
        lines.extend(f'{name}    {r["limits"][key]:g}' for key,name,_ in CONVERGENCE if key in r['limits'])
        lines.extend(['Green dashed lines mark thresholds. Orange selects a job. Check the axis label for job or frame numbering.',
                      'Steps describe the outgoing move. Reported tests take priority over reconstructed values.',
                      'Saved coord files contain geometry only. Reapply constraints before a restart.'])
        lines.extend(self.issues[:5])
        messagebox.showinfo('TURBOMOLE · Run details','\n\n'.join(filter(None,lines)),parent=self.main_frame)

    def export(self,kind):
        if not self.run or (not self.frames and kind!='html'):
            return
        self.stop()
        job=self.frames[self.step]['job'] if self.frames else 0
        names={'html':'turbomole_dashboard.html','coord':f'coord_job_{job}',
               'xyz':f'job_{job}.xyz','trajectory':'trajectory.xyz','csv':'optimization.csv'}
        if kind in ('coord','xyz','trajectory'):
            f=self.frames[self.step]
            raw=not f['verified'] if kind!='trajectory' else any(not t['verified'] for t in self.frames)
            if raw:
                reason=f['evidence'] if kind!='trajectory' else 'Contains unverified job assignments.'
                if not messagebox.askyesno('Raw geometry only',f"{self.run['folder']}\n{reason}\nExport raw coordinates without a verified job assignment?",parent=self.main_frame):
                    return
            tag=f"job_{f['job']}" if f['verified'] else f"unverified_frame_{f['frame']}"
            tag+=f"_cycle_{f['record']}"
            names.update(coord='coord_'+tag,xyz=tag+'.xyz',trajectory='raw_trajectory.xyz' if raw else 'trajectory.xyz')
        name=names[kind]
        path=filedialog.asksaveasfilename(parent=self.main_frame,initialfile=name,
                    defaultextension=Path(name).suffix,title='Save and open dashboard' if kind=='html' else 'Export '+kind)
        if not path:
            return
        destination=Path(path).expanduser().resolve()
        if any(destination.parent==Path(r['folder']) and
               (destination.name in {'coord','control','basis','auxbasis','gradient','energy','mos','exstates','optinfo','hessapprox'}
                or destination.name.startswith(('job.','CCRE','CCLE','GEO_OPT'))) for r in self.runs):
            messagebox.showerror('Choose another name','Preserve the calculation files by choosing another name or folder.',parent=self.main_frame)
            return
        if kind=='html' and destination.suffix.lower() not in ('.html','.htm'):
            messagebox.showerror('Choose an HTML file','Use a filename ending in .html.',parent=self.main_frame)
            return
        try:
            export_result(destination,kind,self.runs,self.index,self.step)
            if kind=='html':
                webbrowser.open(destination.as_uri())
        except (OSError,ValueError,webbrowser.Error) as exc:
            messagebox.showerror('TURBOMOLE export',str(exc),parent=self.main_frame)

    def apply_app_theme(self,ctx):
        self.ctx=ctx
        if self.main_frame is None:
            return
        p=ctx['palette']
        dark=ctx['mode']=='dark'
        self.good='#68d4a0' if dark else '#11704e'
        self.alert='#ffb55e' if dark else '#b54814'
        for c in self.plots:
            c.configure(bg=p['tree_bg'],highlightbackground=p['border'])
        self.results.ink=p['fg']
        self.results.chart.configure(bg=p['tree_bg'])
        self.results.draw()
        for text in (self.creator.text,self.creator.geo,self.results.text):
            text.configure(bg=p['tree_bg'],fg=p['fg'],insertbackground=p['fg'])
        for viewer in (self.viewer,self.creator.viewer,self.results.viewer):
            self.theme_viewer(viewer,p,dark)
        if getattr(self, 'freq_view', None) is not None:
            self.freq_view.apply_app_theme(ctx)
        if self.run:
            self.status.configure(foreground=self.good if self.run['startCycle'] is not None and self.run['axis']=='Job' else self.alert)
        if self.frames:
            self.jump(self.step)

    def theme_viewer(self,v,p,dark):
        v.is_dark=dark
        v.hint=p['fg_muted']
        v.canvas.configure(bg=p['tree_bg'],highlightbackground=p['border'])
        v.btn_frame.configure(bg=p['tree_bg'])
        for b in (v.btn_labels,v.btn_numbers):
            b.configure(bg=p['button_bg'],fg=p['button_fg'],activebackground=p['border'],
                        activeforeground=p['fg'],font=('TkDefaultFont',8))
        v.request_draw(force=True)

    def get_session_state(self):
        freq_state = self.freq_view.get_session_state() if getattr(self, 'freq_view', None) is not None else {}
        if not self.run:
            base = dict(self.pending or {'folders':[]})
            base['frequencies'] = freq_state
            return base
        return {'folders':self.folders,'scan':self.scan,'folder':self.run['folder'],
                'group':self.group.get(),'job':self.frames[self.step]['job'] if self.frames else None,
                'position':self.frames[self.step]['position'] if self.frames else None,
                'frequencies': freq_state}

    def apply_session_state(self,state):
        if not isinstance(state,dict):
            return
        if getattr(self, 'freq_view', None) is not None and isinstance(state.get('frequencies'), dict):
            self.freq_view.restore_session_state(state['frequencies'])
        paths=state.get('folders',[])
        if paths:
            self.main_frame.select(self.output)
        if isinstance(paths,list) and paths and all(isinstance(p,str) and Path(p).is_dir() for p in paths):
            self.pending=state
            self.load(paths,bool(state.get('scan')),state)
