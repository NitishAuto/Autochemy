#!/usr/bin/env python3
"""Build a self-contained, offline dashboard for TURBOMOLE jobex calculations.

Usage:
  python3 tm_dashboard.py                         # current directory
  python3 tm_dashboard.py run1 run2/BACK -o compare.html
  python3 tm_dashboard.py --scan project --open
  python3 tm_dashboard.py gradient --all-records

Runs on Python 3.9+ with only the standard library. The resulting HTML includes
coordinates and energies. Treat it as you would the original research data.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import webbrowser

BOHR = 0.529177210903
N = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DdEe][+-]?\d+)?'
HEADER = re.compile(r'^\s*cycle\s*=\s*(\d+)\s+(.*?)\s*energy\s*=\s*('+N+')', re.I)
CHECKS = ('de', 'gr', 'gm', 'dr', 'dm')


def read(path):
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except FileNotFoundError:
        return ''


def number(s):
    v = float(s.replace('d', 'e').replace('D', 'E'))
    if not math.isfinite(v):
        raise ValueError('Non-finite number')
    return v


def find(pattern, text, default=None):
    m = re.search(pattern, text, re.I | re.M)
    return m.group(1).strip() if m else default


def value(pattern, text):
    s = find(pattern, text)
    return number(s) if s else None


def vectors(lines):
    return [[number(v) for v in line.split()[:3]] for line in lines]


def flat(v):
    return [x for row in v for x in row]


def stats(v):
    length = math.sqrt(math.fsum(x*x for x in v))
    return length, length/math.sqrt(len(v)), max(map(abs, v))


def gradients(text, notes):
    """Read complete gradient blocks only. Decimal and Fortran exponents work."""
    frames = []
    block = 0
    lines = text.splitlines()
    for i, line in enumerate(lines):
        h = HEADER.match(line)
        if not h:
            continue
        block += 1
        j = i + 1
        while j < len(lines):
            p = lines[j].split()
            if len(p) < 4 or not re.fullmatch(r'[A-Za-z][\w+-]*', p[3]):
                break
            if not all(re.fullmatch(N, x) for x in p[:3]):
                break
            j += 1
        n = j-i-1
        try:
            if not n or j+n > len(lines):
                raise ValueError()
            labels = [r.split()[3] for r in lines[i+1:j]]
            xyz = vectors(lines[i+1:j])
            grad = vectors(lines[j:j+n])
            if any(len(r) != 3 for r in grad) or any(len(r.split()) != 3 for r in lines[j:j+n]):
                raise ValueError()
            gn, gr, gm = stats(flat(grad))
            frames.append(dict(position=block,record=int(h[1]), method=h[2].strip(), E=number(h[3]),
                               atoms=labels, xyz=xyz, grad=grad, gn=gn, gr=gr, gm=gm))
        except (ValueError, IndexError):
            notes.append('Skipped incomplete or unreadable gradient record '+h[1]+'.')
    return frames


def get_coord(text, labels):
    lines = text.splitlines()
    if not lines or not lines[0].lower().startswith('$coord') or 'frac' in lines[0].lower():
        return None
    rows = [r for r in lines[1:] if r.strip() and not r.lstrip().startswith('#')][:len(labels)]
    if [r.split()[3].lower() if len(r.split()) >= 4 else '' for r in rows] != [x.lower() for x in labels]:
        return None
    try:
        p = vectors(rows)
        if 'angs' in lines[0].lower():
            p = [[v/BOHR for v in row] for row in p]
        return p
    except ValueError:
        return None


def limits(start):
    # job.start uses 10**(-n) for AIOPT and Fortran scientific notation for STATPT.
    result = {}
    for line in start.upper().splitlines():
        if 'CRITERION FOR' not in line or ' IS ' not in line:
            continue
        label, raw = line.rsplit(' IS ', 1)
        key = ('d' if 'DISPLACEMENT' in label else 'g') + ('r' if 'RMS' in label else 'm')
        if 'TOTAL' in label:
            key = 'de'
        expr = re.fullmatch(r'(?:(\d+)\*)?10\*\*\((-?\d+)\)', raw.strip())
        if expr:
            result[key] = int(expr[1] or 1) * 10.0**int(expr[2])
        elif re.fullmatch(N, raw.strip()):
            result[key] = number(raw.strip())
    return result


def optimization_table(log):
    """A STATPT or AIOPT step at the start of job n+1 evaluates job n."""
    table = {}
    for key, label in [('de','Energy change'), ('gm','Max gradient'), ('gr','RMS of gradient'),
                       ('dr','RMS of displacement'), ('dm','Max displacement')]:
        m = re.search(r'^\s*'+label+r'\s+(yes|no)\s+('+N+r')\s+('+N+r')\s*$', log, re.I|re.M)
        if m:
            table[key] = [number(m[2]), number(m[3]), m[1].lower() == 'yes']
        else:
            m = re.search(r'^\s*'+label+r'\s+('+N+r')\s+('+N+r')\s+(yes|no)\s*$', log, re.I|re.M)
            if m:
                table[key] = [number(m[1]), number(m[2]), m[3].lower() == 'yes']
    return table


def electronic(log):
    """Keep distinct roots in the target symmetry and multiplicity, in output order."""
    out = {}
    target = re.search(r'energy/gradient for the\s+(\S+)\s+(\d+)\s+state', log, re.I)
    mult = find(r'for the excited state \(mult[^\n]*\n\s*(\d+)', log)
    group = None
    match = re.search(r'\bCC2 excitation energies\s*\|', log)
    roots = []
    if match:
        for line in log[match.end():].splitlines():
            fields = [t.strip().rstrip('*') for t in line.strip().strip('|').split('|')]
            if len(fields) >= 6 and fields[1].isdigit() and fields[2].isdigit():
                if target and (fields[0] != target[1] or (mult and fields[1] != mult)):
                    continue
                group = group or fields[:2]
                if fields[:2] == group:
                    try:
                        roots.append([int(fields[2]), number(fields[4])])
                    except ValueError:
                        pass
            elif roots and '====' in line:
                break
            elif 'Energy:' in line or 'Warning!' in line:
                break
    if roots:
        out['roots'] = roots
        out['sym'] = group[0]
        if target:
            out['slot'] = int(target[2])
        for k, ev in roots:
            out['e'+str(k)] = ev
        if 'e1' in out and 'e2' in out:
            out['signedGap'] = out['e1']-out['e2']
            out['gap'] = abs(out['signedGap'])
        sel = out.get('slot')
        if sel and 'e'+str(sel) in out and len(roots)>1:
            out['near'] = min(abs(out['e'+str(sel)]-v) for k,v in roots if k != sel)
    ov = re.search(r'RE0\s+\\+\s+RHV[^\n]*\n\s*\+[-+]+\+\s*\n((?:[ \t]*\|\s*\d+[^\n]*\n)+)', log)
    if ov:
        for line in ov[1].splitlines():
            bits = line.strip().strip('|').split('|')
            if len(bits)>1 and re.fullmatch(N,bits[1].strip()):
                out['o'+bits[0].split()[0]] = abs(number(bits[1].strip()))
    if target:
        block = re.search(r'type: RE0\s+symmetry:\s*'+re.escape(target[1])+r'\s+state:\s*'+target[2]+r'\s*\|([\s\S]*?)norm of printed',log)
        if block:
            row = re.search(r'\|\s*(\d+)\s+(\S+)\s+\d+[^|]*\|\s*(\d+)\s+(\S+)\s+\d+[^|]*\|\s*'+N+r'\s+('+N+r')\s*\|',block[1])
            if row:
                out['transition'] = f'{row[1]}{row[2]} → {row[3]}{row[4]} ({row[5]}%)'
    out['ground'] = value(r'Final CC2 energy\s*:\s*('+N+')',log)
    out['dip'] = value(r'Analysis of relaxed properties:[\s\S]*?\| dipole moment \|[^\n]*?=\s*('+N+r') debye',log)
    out['complex'] = bool(re.search(r'Low lying complex roots', log, re.I))
    out['error'] = 'PROBLEM WITH LE/RE EIGENVALUES' in log
    out['leftDiff'] = value(r'state\s+\d+\S*\s*:\s*deviation\s*=\s*('+N+')',log)
    out['badState'] = find(r'for state no\.\s*(\d+)',log)
    if out['complex']:
        out['imag'] = value(r'imaginary part[\s\S]*?\|\s*'+N+r'\s+('+N+r')\s*\|\s*\n',log)
    return {k:v for k,v in out.items() if v is not None}



def job_evidence(log):
    """Use only the calculated result, never STATPT's incoming ENERGY = line."""
    marks = list(re.finditer(r'^\s*gradient norm\s*:\s*('+N+r')',log,re.I|re.M))
    if len(marks)!=1:
        return None
    section = log[:marks[0].start()]
    norm = number(marks[0][1])
    energy = None
    for pattern in (r'Total energy of excited state\s*:',r'ECC2\+Excitation energy\s*:',
                    r'Final CC2 energy\s*:',r'\|\s*total energy\s*='):
        found = re.findall(pattern+r'\s*('+N+')',section,re.I)
        if found:
            if len(found)!=1:
                return None
            energy = number(found[0])
            break
    if energy is None:
        return None
    headers = list(re.finditer(r'atomic coordinates\s+atom\s+charge[^\n]*\n',section,re.I))
    coords = None
    if headers:
        coords = []
        for line in section[headers[-1].end():].splitlines():
            p = line.split()
            if len(p)<4 or not all(re.fullmatch(N,v) for v in p[:3]):
                if coords or p:
                    break
                continue
            coords.append((p[3].lower(),[number(v) for v in p[:3]]))
    return energy,norm,coords


def map_jobs(frames,logs,notes):
    """One-to-one evidence matching, independent of cycle counters and gaps."""
    candidates = {}
    seen = {}
    conflicts = set()
    for index,f in enumerate(frames):
        f.update(job=None,verified=False,
                 evidence='No unique job output with matching calculated energy and gradient norm')
    for j,log in logs.items():
        labels = re.findall(r'(?im)^ *OPTIMIZATION CYCLE\s+(\d+)',log)
        if labels and (len(labels)!=1 or int(labels[0])!=j):
            notes.append(f'job.{j} has conflicting cycle labels.')
            continue
        ev = job_evidence(log)
        if ev is None:
            continue
        energy,norm,coords = ev
        matches = []
        for idx,f in enumerate(frames):
            if abs(energy-f['E'])>2e-8 or abs(norm-f['gn'])>max(1e-8,abs(norm)*1e-6):
                continue
            if coords is not None:
                if len(coords)!=len(f['xyz']) or any(
                        el!=atom.lower() or any(abs(u-v)>5.1e-9 for u,v in zip(row,p))
                        for (el,row),atom,p in zip(coords,f['atoms'],f['xyz'])):
                    f['evidence']='Coordinate or atom-order mismatch'
                    continue
            matches.append(idx)
        if len(matches)==1:
            i=matches[0]
            candidates[j]=(i,coords is not None)
            if i in seen:
                conflicts.update((seen[i],j))
            seen[i]=j
        elif matches:
            for i in matches:
                frames[i]['evidence']='Repeated geometry or indistinguishable records'
    for j in conflicts:
        frames[candidates.pop(j)[0]]['evidence']='Multiple jobs match this geometry'
    ordered = sorted((i,j) for j,(i,has_xyz) in candidates.items() if has_xyz)
    if any(a[1] >= b[1] for a,b in zip(ordered,ordered[1:])):
        notes.append('WARNING: matched jobs appear out of order. Check for mixed runs before restarting.')
        for i,j in ordered:
            frames[i]['evidence']='Conflicting job order across the gradient history'
        return None
    direct = {j:i for j,(i,has_xyz) in candidates.items() if has_xyz}
    for j,(i,has_xyz) in candidates.items():
        f=frames[i]
        if not has_xyz and not (0<i<len(frames)-1 and frames[i+1]['position']==frames[i]['position']+1==frames[i-1]['position']+2 and direct.get(j-1)==i-1 and direct.get(j+1)==i+1
                                and frames[i-1]['record']+1==f['record']==frames[i+1]['record']-1):
            f['evidence']='No coordinates and insufficient independently verified neighbors'
            continue
        f.update(job=j,verified=True,evidence=('Coordinates and atom order' if has_xyz else 'Both neighboring jobs')
                 +' + calculated energy + gradient norm')
    return next((i for i,f in enumerate(frames) if f['job']==0),None)


def mapping_summary(frames,start_cycle,earlier):
    if not frames:
        return 'Start unknown · no complete gradient'
    count=sum(f['verified'] for f in frames)
    if start_cycle is not None:
        start=f'Job 0 starts at gradient cycle {start_cycle} · {earlier} earlier records'
    else:
        start=f'Start uncertain · first displayed gradient cycle {frames[0]["record"]} · job 0 unverified'
        if earlier:
            start+=f' · {earlier} possible earlier records hidden'
    return start+f' · {count}/{len(frames)} verified'+(' · check unverified frames' if count<len(frames) else '')


def resolve(p):
    p = Path(p).expanduser().resolve()
    if p.is_file():
        return p.parent
    if (p/'job.start').exists() or (p/'job.last').exists() or any(x.suffix[1:].isdigit() for x in p.glob('job.*')):
        return p
    b = p/'BACK'
    if (b/'job.start').exists() or (b/'gradient').exists() or (b/'GEO_OPT_FAILED').exists():
        return b
    return p


def discover(root):
    for parent, sub, files in os.walk(root):
        sub[:] = sorted(x for x in sub if not x.startswith('.'))
        if ({'GEO_OPT_FAILED','GEO_OPT_CONVERGED','job.start','job.last'} & set(files) or any(re.fullmatch(r'job\.\d+',n) for n in files)
                or ('jobex.out' in files and re.search(r'OPTIMIZATION CYCLE|ERROR in ',read(Path(parent)/'jobex.out')))):
            yield resolve(parent)


def analyze(path, keep_all=False, start_record=None):
    folder = resolve(path)
    if not folder.is_dir():
        raise ValueError('Directory does not exist')
    get = lambda name: read(folder/name)
    start, control = get('job.start'), get('control')
    top = folder.parent if re.fullmatch(r'BACK(?:-\d+)?',folder.name) else folder
    summary = get('jobex.out') or (read(top/'jobex.out') if top!=folder else '')
    failed, converged = get('GEO_OPT_FAILED'), get('GEO_OPT_CONVERGED')
    last = get('job.last')
    lastno = find(r'OPTIMIZATION CYCLE\s+(\d+)',last)
    logs = {}
    for p in folder.glob('job.*'):
        if p.is_file() and p.suffix[1:].isdigit():
            logs[int(p.suffix[1:])] = read(p)
    if lastno is not None:
        n=int(lastno)
        if n in logs and job_evidence(logs[n])!=job_evidence(last):
            logs[n]=''
        else:
            logs.setdefault(n,last)
    latest = logs[max(logs)] if logs else last
    if not (start or summary or last or logs or failed or converged or (folder/'gradient').is_file() or re.search(r'^\$grad\b',control,re.M)):
        raise ValueError('No TURBOMOLE optimization data found')
    notes = []
    gradient_file = find(r'^\$grad\s+file\s*=\s*(\S+)',control,'gradient')
    if Path(gradient_file).name != gradient_file:
        gradient_file = 'gradient'
    frames = gradients(get(gradient_file) or get('gradient') or control, notes)
    nraw = len(frames)
    file_start=frames[0]['record'] if frames else None
    missing_blocks=len(notes)
    first = map_jobs(frames,logs,notes)
    start_cycle = frames[first]['record'] if first is not None else None
    if not frames and not (start or last or logs or failed or converged or summary or notes):
        raise ValueError('No complete gradient or job output found')
    if start_record is not None:
        indices = [i for i,f in enumerate(frames) if f['record']==start_record]
        if not indices:
            raise ValueError('Requested gradient record was not found')
        if len(indices)!=1:
            raise ValueError('Repeated gradient cycle. Select a unique starting record.')
        frames = frames[indices[0]:]
    elif not keep_all and frames:
        cut = first or 0
        if first is None:
            jumps = [i for i in range(1,len(frames)) if frames[i]['record']<=frames[i-1]['record']
                     or frames[i]['atoms']!=frames[i-1]['atoms'] or frames[i]['method']!=frames[i-1]['method']
                     or (frames[i]['record']>frames[i-1]['record']+1 and
                         (('ECC2+Excitation energy' in last) or (lastno and len(frames)-i==int(lastno)+1)))]
            if jumps:
                cut = jumps[-1]
        if first is None and (not cut or any(f['verified'] for f in frames[:cut])):
            cut = 0
        frames = frames[cut:]
    if nraw>len(frames):
        notes.append(f'Hidden {nraw-len(frames)} earlier records. See all records to check the boundary.')
    if len({tuple(f['atoms']) for f in frames})>1:
        raise ValueError('The atom lists differ. Select a single trajectory with --start-record.')
    mapping=mapping_summary(frames,start_cycle,first if first is not None else nraw-len(frames))
    if file_start is not None:
        mapping+=f' · First complete cycle in file: {file_start}'
    if missing_blocks:
        mapping+=f' · WARNING: {missing_blocks} unreadable gradient block(s)'
    notes.insert(0,mapping)
    if first is None:
        notes.append('The first displayed cycle may include inherited history. A missing or ambiguous job.0 prevents start verification.')
    axis='Job' if frames and all(f['verified'] for f in frames) else 'Frame'
    limits0 = limits(start)
    opt = 'STATPT' if 'STATPT' in start.upper() or 'CONVERGENCE INFORMATION' in latest else (
        'AIOPT' if 'AIOPT' in start.upper() or 'aiopt cycle' in latest.lower() else 'Unknown optimizer')
    # Some jobex modes calculate the new gradient before the optimizer,
    # others start with the optimizer using the previous gradient.
    def gradient_first(s):
        grad = re.search(r'^\s*gradient norm\s*:',s,re.I|re.M)
        step = re.search(r'aiopt cycle\s+\d+\s+summary|CONVERGENCE INFORMATION',s,re.I)
        return bool(grad and step and grad.start()<step.start())

    last_coord = get_coord(get('coord'),frames[-1]['atoms']) if frames else None
    en = {}
    for line in get('energy').splitlines():
        bits = line.split()
        if len(bits)>=2 and bits[0].isdigit() and re.fullmatch(N,bits[1]):
            n=int(bits[0])
            en[n] = number(bits[1]) if n not in en else None
    for i,f in enumerate(frames):
        j = f['job']
        f['frame']=i+1
        f['i']=j if axis=='Job' else i+1
        f['label']=f'Job {j}' if j is not None else f'Frame {i+1} · unverified'
        f['mapping']='Verified' if f['verified'] else 'Unverified'
        linked = i>0 and frames[i-1]['position']+1==f['position'] and frames[i-1]['record']+1==f['record'] and (not frames[i-1]['verified'] or not f['verified'] or frames[i-1]['job']+1==j)
        log = logs.get(j,'')
        reportE = value(r'ECC2\+Excitation energy\s*:\s*('+N+')',log)
        if reportE is not None and abs(reportE-f['E'])>2e-8:
            notes.append(f'Job {j} energy differs from the gradient. Its electronic data were omitted.')
            log = ''
        if log:
            f.update(electronic(log))
            if reportE is not None:
                f['E'] = reportE
        if f['record'] in en and en[f['record']] is not None:
            f['scf'] = en[f['record']]
        if linked:
            f['delta'] = f['E']-frames[i-1]['E']
            f['de'] = abs(f['delta'])
        # Use the subsequent geometry, including the last attempted point only
        # if a following log confirms that an optimizer step was taken.
        nextlog = logs.get(j if gradient_first(log) else j+1,'') if j is not None else ''
        prevE = value(r'^\s*ENERGY =\s*('+N+r') a\.u\.',nextlog)
        if prevE is None:
            prevE = value(r'^\s*Energy\s+('+N+r')\s*$',nextlog)
        if nextlog and (prevE is None or abs(prevE-f['E'])>2e-8):
            nextlog = ''
            notes.append(f'Ignored mismatched optimizer summary after job {j}.')
        table = optimization_table(nextlog)
        if table and not limits0:
            limits0.update({k:v[1] for k,v in table.items()})
        dest = frames[i+1]['xyz'] if i+1<len(frames) else (last_coord if table else None)
        if i+1<len(frames):
            after=frames[i+1]
            if after['position']!=f['position']+1 or after['record']!=f['record']+1 or (j is not None and after['verified'] and after['job']!=j+1):
                dest=None
        if dest and (dest != f['xyz'] or i+1<len(frames)):
            disp = [a-b for a,b in zip(flat(dest),flat(f['xyz']))]
            f['step'],f['dr'],f['dm'] = stats(disp)
        for k in ('dr','dm'):
            if k in table and k not in f:
                f[k] = table[k][0]
        f['inertia'] = 'WRONG INERTIA' in nextlog
        f['gdiis'] = 'GDIIS step:' in nextlog
        f['checks'] = {}
        for k,threshold in limits0.items():
            if k in f and (k!='de' or linked):
                f['checks'][k] = table[k][2] if k in table else f[k]<=threshold
        f['reported'] = [k for k in table if k in f['checks']]
        f['pass'] = sum(f['checks'].values())
        f['tested'] = len(f['checks'])
        if table:
            f['optimizerValues'] = {k:v[0] for k,v in table.items() if k!='de' or i}
    failedlog = latest+'\n'+failed+'\n'+summary
    reason = []
    failure = electronic(latest)
    if failure.get('complex'):
        roots = failure.get('roots',[])
        pair = (' at %.5f ± %.5fi eV' % (roots[0][1],abs(failure['imag']))) if roots and failure.get('imag') else ''
        reason.append('Complex excitation energies'+pair+'.')
    if 'PROBLEM WITH LE/RE EIGENVALUES' in failedlog:
        state = failure.get('badState')
        deviation = failure.get('leftDiff')
        reason.append('Left and right eigenvalues disagree'+(' for state '+state if state else '')+
                      (f' by {deviation:.6g} Eh' if deviation else '')+'.')
    if 'could not find file <mos>' in failedlog:
        reason.append('DSCF could not find the starting orbitals in mos.')
    limit = find(r'NOT CONVERGE WITHIN\s+(\d+)\s+CYCLES',failedlog)
    if limit:
        reason.append('Reached the limit of '+limit+' optimization cycles.')
    if not reason:
        why = find(r'^(ERROR in [^\n]+|[^\n]*ended abnormally[^\n]*)',failed+'\n'+summary+'\n'+latest)
        if why:
            reason.append(why[:180])
    status = 'Converged' if (folder/'GEO_OPT_CONVERGED').exists() else (
        'Cycle limit' if limit else 'Failed' if reason or (folder/'GEO_OPT_FAILED').exists() else 'Incomplete')
    if status=='Converged' and (folder/'GEO_OPT_FAILED').exists():
        status='Conflicting markers'
        notes.append('Both success and failure markers are present. Verify which run they belong to.')
    if status=='Converged':
        reason=['TURBOMOLE wrote GEO_OPT_CONVERGED. Confirm a minimum with vibrational analysis.']
    if logs and status=='Failed' and (not frames or frames[-1]['verified'] and max(logs)>frames[-1]['job']):
        reason.insert(0,'Job '+str(max(logs))+' stopped before a complete gradient.')
    if status=='Converged' and 'relaxed echange' in last:
        notes.append('AIOPT reported a relaxed energy-change test. The success marker takes precedence over individual nominal limits.')
    if frames and len(logs)<len(frames):
        notes.append(f'Only {sum(f["verified"] for f in frames)} of {len(frames)} frames have matching job outputs. Missing values are left blank.')
    if not limits0 and frames:
        notes.append('No convergence limits were recovered. No default thresholds were assumed.')
    if frames and not logs:
        notes.append('Step numbers are local indices. Original cycle IDs are preserved as record numbers.')
    if 'aiopt applies no criteria' in start.lower():
        notes.append('AIOPT does not test the two RMS values. They are shown as diagnostics.')
    atoms = frames[0]['atoms'] if frames else []
    for f in frames:
        del f['atoms']
    basis = find(r'^\s*basis\s*=\s*(\S+)', control,'')
    method = find(r'^\s*functional\s+(\S+)',control) or (frames[-1]['method'] if frames else '')
    if any(f['i']<0 for f in frames):
        notes.append('Negative local indices represent inherited records before job 0. Check the original record numbers.')
    name = top.name if folder==top or folder.name=='BACK' else top.name+' / '+folder.name
    return dict(name=name,folder=str(folder),mapping=mapping,axis=axis,startCycle=start_cycle,frames=frames,atoms=atoms,status=status,
                reason=' '.join(reason),notes=notes,limits=limits0,optimizer=opt,method=method,
                basis=basis,symmetry=find(r'^\$symmetry\s+(\S+)',control,''),source=sorted(logs),
                failure=failure if status=='Failed' else {},title=find(r'^\$title\s*\n([^\n$]+)',control,''))


PAGE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Optimization explorer · TURBOMOLE</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f8;color:#182f42;font:14px/1.45 system-ui,-apple-system,Arial,sans-serif;font-variant-numeric:tabular-nums}main{max-width:1640px;padding:18px 26px 35px;margin:auto}h1,h2,h3,p{margin:0}h1{font-size:21px;letter-spacing:-.6px}h2{font-size:16px;letter-spacing:-.25px}h3{font-size:14px}small,.hint{color:#566e81;font-size:12px}button,select,input{font:inherit;color:inherit;min-width:0}button,select{background:white;border:1px solid #cad6df;border-radius:7px;padding:7px 10px;cursor:pointer;font-size:13px;font-weight:550;max-width:100%}button:hover,select:hover{border-color:#147568;background:#eff9f8}button.on,.primary{color:white;background:#116963;border-color:#116963}button:disabled{opacity:.42;cursor:default}input{accent-color:#136f67}input[type=range]{flex:1;min-width:80px}input[type=checkbox]{vertical-align:middle}label{cursor:pointer}header{background:#102e41;color:white}header>div{max-width:1640px;margin:auto;padding:16px 26px}header button{color:#14374c}header select{color:#14374c;max-width:460px;width:100%;flex:1}header button:hover{background:#e2f6f1}header .hint{color:#a7c7d4;letter-spacing:1.55px;font-weight:700;font-size:10px}header svg{flex-shrink:0}.row,.between,.exports,.pair{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.between{justify-content:space-between}.panel{background:white;border:1px solid #d9e3ea;border-radius:12px;padding:15px;min-width:0}#status{padding:5px 10px;font-size:12px;font-weight:bold;border-radius:6px;color:#8f420e;background:#fff0d9}#status.ok,.ok{color:#12654d;background:#e4f6ed}.warn{color:#98420b;background:#fff2e6}.fail{color:#953d29}.meta{margin:0 0 12px}.meta #reason{flex:1;font-size:13px}#method{font-size:12px;color:#496377}.grid{display:grid;grid-template-columns:minmax(330px,31%) minmax(0,1fr);gap:16px;align-items:start}.left{display:grid;gap:12px;min-width:0}.right{min-width:0}.viewer{padding:0;overflow:hidden}.viewer>.row,.viewer>.between{padding:12px 14px}.viewer canvas{display:block;width:100%;height:288px;cursor:grab;touch-action:none;background:radial-gradient(ellipse at 50% 40%,#fafcff,#eaf1f6)}.viewer canvas:active{cursor:grabbing}.tools{background:#f8fafc;border-bottom:1px solid #e4ebf0}.tools label{font-size:12px}.tools button,.exports button{font-size:12px;padding:6px 9px}.step{color:#af4a17}.exports{gap:6px}.controlrow{margin-bottom:12px}.controlrow button{padding:5px 9px}.controlrow select{max-width:138px}.controlrow>div{display:flex;align-items:center;gap:6px}.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px}.cards button{text-align:left;padding:11px 13px;border-color:#d6e1ea;border-radius:9px}.cards button.focus{border-color:#db8f57;box-shadow:inset 0 3px #dd8547}.cards b,.cards span{display:block}.cards b{font-size:21px;margin:2px 0;letter-spacing:-.4px}.cards span{color:#516c80;font-weight:500;font-size:12px}.cards small{font-weight:600;color:#26536d;display:block;overflow-wrap:anywhere}.tabs{gap:4px}.tabs button{border:0;background:transparent;color:#536c80;padding:7px 9px}.tabs button.on{background:#dcefea;color:#085e52}.toolbar{margin-bottom:10px;gap:8px}.plots{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.chart{padding:12px 12px 6px;overflow:hidden;border:1px solid #dce5eb;background:white;border-radius:10px}.chart canvas{width:100%;height:174px;display:block;cursor:crosshair}.chart .between{gap:3px;flex-wrap:nowrap}.chart button{padding:2px 5px;border:0;background:transparent;color:#647c8d;line-height:1}.legend{margin:8px 0 10px;gap:14px;font-size:12px;color:#526b7e}.key{display:inline-block;width:11px;height:3px;vertical-align:middle;margin-right:5px}.line{background:#156399}.select{background:#ca561f}.ref{background:#9060af}.limit{background:#308963}.hint.notes{margin-top:10px}table{border-collapse:collapse;font-size:12px;width:100%;white-space:nowrap}td,th{padding:8px 7px;text-align:right;border-bottom:1px solid #e6ecf1}th{font-weight:600;color:#526a7a}th:first-child,td:first-child{text-align:left}thead th{background:#f5f8fa;position:sticky;top:0;z-index:1}.scroll{overflow:auto;max-height:520px}.scroll tr[data-j]{cursor:pointer}.scroll tr[data-j]:hover{background:#eef6fa}.scroll tr.current{background:#fff0db;color:#8b3b0a}.scroll th button{border:0;color:#3c5669;font-size:12px;background:none;padding:0}#checks td,#checks th{padding:7px 5px;font-size:12px}.event{width:100%;display:flex;justify-content:space-between;border:0;text-align:left;align-items:center;border-bottom:1px solid #e4e9ef;border-radius:0;padding:9px 0;gap:12px;background:transparent}.event b{min-width:63px;color:#146159}.event small{display:block;font-weight:400}.event:hover{background:#f2f9fa}.summary{margin-top:14px}.minor{margin-top:10px}.minor p{font-size:12px;color:#526a7d;margin-top:6px}.minor summary{color:#42677b;cursor:pointer;font-weight:600;font-size:13px}.big{font-size:20px;letter-spacing:-.5px;font-weight:650}.sub{color:#5c7587;font-size:12px}.pill{font-size:11px;color:#476378;background:#ecf2f5;padding:3px 6px;border-radius:5px}#tip{position:fixed;z-index:9;pointer-events:none;background:#0e2e43;color:#fff;padding:8px 11px;font-size:12px;max-width:90vw;border-radius:6px;white-space:pre-line}.path{overflow-wrap:anywhere;font-family:monospace;font-size:11px}.left select{max-width:42%}#compare{max-width:225px}#compareStep{max-width:100px}#atoms{max-height:230px}.selected{background:#f8f2ff}.empty{padding:26px;color:#527085;border:1px dashed #bbccd9;border-radius:9px;grid-column:1/-1;background:white}.statsline{margin:10px 0}.em{font-weight:650;color:#10685c}#noData{margin-top:14px}#runTable tr{cursor:pointer}#measurement{font-size:12px;padding:10px 14px;color:#35546a}#measurement button{font-size:11px;padding:3px 6px}.tag{font-size:11px;color:#557183;letter-spacing:.9px;font-weight:700;text-transform:uppercase}.shrink{min-width:0}#colNote{margin-top:10px;font-size:12px;color:#516c80}#runTable{max-height:290px}#energyline{overflow-wrap:anywhere}.tools{gap:7px}.tools label{white-space:nowrap}#report{padding:12px 0 0}.hidden,[hidden]{display:none!important}
@media(min-width:1450px){.chart canvas{height:196px}}@media(max-width:1150px){.grid{grid-template-columns:318px minmax(0,1fr)}.cards{grid-template-columns:repeat(2,1fr)}main{padding:14px}.chart h3{font-size:13px}.chart canvas{height:156px}.chart .hint{font-size:11px}}@media(max-width:920px){.grid{grid-template-columns:1fr}.left{grid-template-columns:1fr 1fr}.viewer{grid-row:span 2}.left .panel{min-width:0}header select{min-width:180px}.viewer canvas{height:282px}}@media(max-width:660px){main,header>div{padding:10px}.left,.plots{grid-template-columns:1fr}.chart canvas{height:190px}.grid{gap:10px}.cards{gap:6px}.cards button{padding:8px}.cards b{font-size:17px}header select{min-width:94%}.summary{padding:9px}.meta #method{width:100%}.controlrow{align-items:stretch}.controlrow input{width:100%}}
@media print{body{background:white}.grid{display:block}.left{grid-template-columns:1fr 1fr}.chart,.panel{break-inside:avoid}.tools,.exports,.controlrow,.tabs,button#reset,#tip{display:none!important}.chart canvas{height:165px}.chart{border:1px solid #ddd}header{color:#123;background:white}.scroll{max-height:none}main{padding:0}}
</style></head>
<body><header><div class="between"><div class="row"><svg width="35" height="35" viewBox="0 0 40 40" aria-hidden="true"><path d="M7 25L16 8L32 15L29 32Z" fill="none" stroke="#88ddd3" stroke-width="2.4"/><g fill="#ccf3e8"><circle cx="7" cy="25" r="5"/><circle cx="16" cy="8" r="4"/><circle cx="32" cy="15" r="5"/><circle cx="29" cy="32" r="4"/></g></svg><div><div class="hint">TURBOMOLE  /  JOBEX</div><h1>Optimization explorer</h1></div></div><select aria-label="Calculation" id="run"></select><button id="allRuns">Compare runs</button></div></header>
<main><div id="mapping" class="panel"></div><div class="row meta"><b id="status"></b><span id="reason"></span><span id="method"></span></div>
<div class="panel" id="noData" hidden></div>
<div id="work"><div class="grid"><aside class="left">
<div class="viewer panel"><div class="between"><h2>Geometry <span id="frame" class="step"></span></h2><span id="record" class="pill"></span></div>
<canvas id="mol" aria-label="Rotate the molecule by dragging. Select two atoms to plot a distance."></canvas>
<div id="measurement"></div><div class="row tools"><label><input id="labels" type="checkbox">Labels</label><label><input id="forces" type="checkbox">Forces</label><label><input id="ghost" type="checkbox">Overlay</label><button id="reset">Reset view</button></div>
<div id="proof" class="minor"></div><div class="exports row"><button id="coord" class="primary">Save coord</button><button id="xyz">XYZ</button><button id="trajectory">Trajectory</button><button id="snapshot">PNG</button></div></div>
<div class="panel"><div class="between"><h2>Convergence</h2><span id="score" class="pill"></span></div><div class="minor"><div class="sub">Total energy · Eh</div><div id="energyline" class="big"></div></div><div id="checks" class="scroll minor"></div><div class="minor hint" id="checknote"></div></div>
<div class="panel"><div class="between"><h2>Steps to inspect</h2><span class="pill">Jump to job</span></div><div id="events"></div></div>
</aside>
<section class="right"><div class="panel row controlrow"><div><button id="back" title="Previous frame">‹</button><button id="play">Play</button><button id="next" title="Next frame">›</button></div><input id="slide" aria-label="Current point" type="range" min="0" value="0"><select id="step" aria-label="Select point"></select><button id="csv">Save CSV</button></div>
<div class="cards" id="highlights"></div>
<div class="between toolbar"><div class="row tabs" id="tabs"><button data-tab="conv">Convergence</button><button data-tab="energy">Energy &amp; steps</button><button data-tab="states">States</button><button data-tab="rows">Step table</button></div>
<select id="zoom" aria-label="Plot range"><option value="0">Full range</option><option value="4">±4 steps</option><option value="10">±10 steps</option><option value="20">±20 steps</option></select></div>
<div class="row legend"><span><i class="key line"></i>Current run</span><span><i class="key select"></i>Selected job</span><span><i class="key limit"></i>Limit</span><span id="legendRef"><i class="key ref"></i>Comparison</span><span>Click a point to inspect it.</span><span id="legendNote"></span></div>
<div id="charts" class="plots"></div><div id="rowBox" class="panel" hidden><div class="between"><h2>All completed geometries</h2><select id="filter"><option value="all">All steps</option><option value="low">Passed gradient tests</option><option value="flag">Warnings and close roots</option></select></div><div class="scroll minor" id="history"></div></div>
<div id="colNote"></div>
<div class="panel summary"><div class="between"><h2>Compare geometries</h2><div class="row"><label class="hint"><input id="overlayRun" type="checkbox"> Plot both runs</label><select id="compare" aria-label="Comparison run"></select><select id="compareStep" aria-label="Comparison job"></select></div></div><div class="scroll minor" id="compareGrid"></div><div class="hint minor" id="compareInfo"></div></div>
<div class="panel summary"><h2>Electronic state and optimizer</h2><div id="electronic"></div><details class="minor"><summary>Atomic coordinates and gradient magnitudes</summary><div id="atoms" class="scroll minor"></div></details><details class="minor" open><summary>Run details and data coverage</summary><div id="sources"></div></details></div>
</section></div></div>
<div class="panel summary" id="runlist"><div class="between"><h2>All calculations</h2><span id="nrun" class="hint"></span></div><div id="runTable" class="scroll minor"></div></div>
<div class="hint" id="report">Offline report · Only saved gradients appear as completed geometries. Convergence markers come from TURBOMOLE. Testing a stationary point as a minimum requires an independent vibrational check.</div>
</main><div id="tip" hidden></div>
<script>
'use strict';
const runs=/*DATA*/;
const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),B=.529177210903;
const num=(v,n=4)=>v==null?'—':Math.abs(v)<.0001&&v!==0?v.toExponential(3):v.toFixed(n);
const labels={E:'Total energy',de:'Absolute energy change',gr:'RMS gradient',gm:'Maximum gradient',dr:'RMS displacement',dm:'Maximum displacement',gn:'Gradient norm',step:'Proposed step length',delta:'Signed energy change',ground:'Ground-state CC2 energy',scf:'SCF energy',relative:'Energy above sampled minimum',gap:'Absolute gap · 1 and 2',signedGap:'Signed gap · 1 minus 2',near:'Nearest state to target',dip:'Relaxed dipole',dist:'Selected bond distance',margin:'Overlap difference · 1 minus 2',pass:'Tests passed'};
const baseKeys=['de','gr','gm','dr','dm'], units=k=>['gn','gr','gm'].includes(k)?'Eh/bohr':['step','dr','dm'].includes(k)?'bohr':k==='dist'?'Å':k==='dip'?'D':k==='relative'?'mEh':/^e\d+$/.test(k)||['gap','signedGap','near'].includes(k)?'eV':/^o\d+$/.test(k)||['pass','margin'].includes(k)?'':'Eh';
let run=0,ix=0,ref=0,ri=0,tab='conv',timer=null,sortKey='i',sortDir=1,charts=[],angleX=0,angleY=0,magnify=1,pick=[],atomsXY=[],bonds=[],drag=null;
const R=()=>runs[run], F=()=>R().frames, A=()=>F()[ix], Q=()=>runs[ref], P=()=>Q().frames[ri],same=()=>R().atoms.join(',')===Q().atoms.join(','),valid=v=>typeof v==='number'&&Number.isFinite(v);
function best(rows,key,max=false){let b=-1;rows.forEach((f,i)=>{if(key==='pass'&&!f.tested)return;if(valid(f[key])&&(b<0||(max?f[key]>rows[b][key]:f[key]<rows[b][key])))b=i});return b}
function opts(el,items,value){el.replaceChildren();items.forEach(([k,v])=>el.add(new Option(v,k)));el.value=String(value)}
const allOpts=r=>r.frames.map((f,k)=>[k,f.label+' · Cycle '+f.record]),sel=(a,n)=>a[n]||null;
const distance=(a,b)=>Math.hypot(...a.map((v,k)=>v-b[k]));
const flag=f=>f.inertia||f.complex||f.error||f.gap!=null&&f.gap<.05||f.margin!=null&&Math.abs(f.margin)<.1;
function short(s){return String(s).replace(/[^A-Za-z0-9_.-]/g,'_')}
function download(name,content,type='text/plain'){const link=document.createElement('a'),url=URL.createObjectURL(new Blob([content],{type}));link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000)}
function png(c,n){c.toBlob(blob=>download(n+'.png',blob,'image/png'))}
function xyz(f){return R().atoms.length+'\n'+short(R().name)+' '+f.label+' · Cycle '+f.record+' · Frame '+f.frame+' · Position '+f.position+' · '+f.mapping+' · '+f.evidence+' · '+R().folder+'  E = '+f.E.toFixed(12)+' Eh\n'+f.xyz.map((row,j)=>R().atoms[j]+'  '+row.map(x=>(x*B).toFixed(10)).join('  ')).join('\n')+'\n'}
function saveCSV(){
 const cols={job:'job',record:'gradient_record',position:'gradient_position',frame:'display_frame',mapping:'mapping',evidence:'evidence',startCycle:'start_cycle',sourceFolder:'source_folder',E:'energy_Eh',delta:'delta_Eh',de:'abs_delta_Eh',gm:'max_grad_Eh_bohr',gr:'rms_grad_Eh_bohr',gn:'grad_norm_Eh_bohr',dm:'max_next_displ_bohr',dr:'rms_next_displ_bohr',step:'next_step_bohr',ground:'ground_CC2_Eh',scf:'SCF_Eh',slot:'target_slot',gap:'gap_1_2_eV',near:'nearest_gap_eV',dip:'relaxed_dipole_D',pass:'passed',tested:'tested',inertia:'next_hessian_warning',gdiis:'next_gdiis',dist:'picked_distance_A'};
 for(const k of rootKeys(F()))cols[k]=k[0]==='o'?'abs_overlap_'+k.slice(1):'root_'+k.slice(1)+'_eV';
 let lines=[[...Object.values(cols),...baseKeys.map(k=>k+'_pass')].join(',')];
 for(const f of F())lines.push([...Object.keys(cols).map(k=>k==='sourceFolder'?'"'+R().folder.replaceAll('"','""')+'"':k==='startCycle'?(R().startCycle??''):(f[k]??'')),...baseKeys.map(k=>f.checks[k]??'')].join(','));
 download(short(R().name)+'_steps.csv',lines.join('\r\n'),'text/csv')
}
function rootKeys(fr){return [...new Set(fr.flatMap(t=>Object.keys(t).filter(k=>/^[eo]\d+$/.test(k))))].sort((a,b)=>a[0].localeCompare(b[0])||+a.slice(1)- +b.slice(1))}
for(const r of runs){
 let rows=r.frames,b=best(rows,'E');r.rootKeys=rootKeys(rows);
 for(const f of rows){f.relative=(f.E-rows[b].E)*1000;if(valid(f.o1)&&valid(f.o2))f.margin=f.o1-f.o2}
 for(const k of r.rootKeys)labels[k]=(k[0]==='o'?'Absolute reference overlap · ':'Excitation energy · ')+k.slice(1)
}
function metrics(){
 let a=F();const m=[['Lowest energy','E',false,8],['Lowest max gradient','gm',false,7],['Lowest RMS gradient','gr',false,7],['Most tests passed','pass',true,0]];
 $('highlights').innerHTML=m.map(([title,k,high,n])=>{let j=best(a,k,high),f=a[j];if(k==='pass'&&!a.some(x=>x.tested))return '<button disabled><span>Tests passed</span><b>—</b><small>No limits available</small></button>';return '<button data-j="'+j+'" class="'+(j===ix?'focus':'')+'"><span>'+title+'</span><b>'+f.label+'</b><small>'+(k==='pass'?f.pass+' of '+f.tested+' checked':num(f[k],n)+' '+units(k))+'</small></button>'}).join('');
 let important=[['Closest energy change','de',false],['Largest gradient','gm',true],['Largest proposed step','step',true],['Smallest 1–2 gap','gap',false],['Strongest reference match','o1',true],['Most similar overlaps','ambig',false]];
 for(const f of a)if(valid(f.margin))f.ambig=Math.abs(f.margin);
 let ev=important.map(([title,k,high])=>{let j=best(a,k,high);if(j<0)return '';let f=a[j];return '<button class="event" data-j="'+j+'"><span>'+title+'<small>'+num(f[k],k==='de'?8:5)+' '+units(k==='ambig'?'margin':k)+'</small></span><b>'+f.label+'</b></button>'}).join('');
 let ok=a.filter(t=>t.checks.gm&&(!('gr' in R().limits)||t.checks.gr));
 $('events').innerHTML=ev+'<div class="minor hint">'+(ok.length?'Gradient tests passed at '+ok.slice(0,20).map(t=>'<button data-j="'+a.indexOf(t)+'">'+t.i+'</button>').join(' ')+(ok.length>20?' and '+(ok.length-20)+' more.':''):'No recorded gradient pass.')+'</div>'
}
function checks(){
 let f=A(),r=R();$('frame').textContent='· '+f.label;$('record').textContent='Cycle '+f.record;
 $('proof').textContent='Frame '+f.frame+' · Gradient position '+f.position+' · '+f.mapping+' — '+f.evidence;
 $('proof').className='minor '+(f.verified?'ok':'warn');$('coord').textContent=f.verified?'Save coord':'Raw coord';$('energyline').textContent=f.E.toFixed(10);
 $('score').textContent=f.tested?f.pass+' / '+f.tested+' checked':'No tests';
 $('checks').innerHTML='<table><thead><tr><th>Quantity</th><th>Value</th><th>Limit</th></tr></thead><tbody>'+baseKeys.map((k,i)=>{let v=f.optimizerValues?.[k]??f[k];if(valid(f[k])&&valid(v)&&Math.abs(v-f[k])<=Math.max(5.1e-8,Math.abs(v)*.00051))v=f[k];return '<tr><td>'+['|ΔE|','RMS grad.','Max grad.','RMS step','Max step'][i]+'</td><td class="'+(f.checks[k]==null?'':f.checks[k]?'ok':'warn')+'">'+num(v,7)+'</td><td>'+num(r.limits[k],5)+'</td></tr>'}).join('')+'</tbody></table>';
 $('checknote').textContent=(f.reported.length?'Printed tests take priority. ':'Tests estimated from saved Cartesian data. ')+'Green passes, peach exceeds the limit. Missing or unused tests stay blank. Energy in Eh, gradients in Eh/bohr, steps in bohr.';
 $('electronic').innerHTML='<div class="minor row">'+[f.slot?'Target '+esc(f.sym)+' · '+f.slot:'',f.gdiis?'Next step uses GDIIS':'',f.inertia?'Hessian inertia warning on next step':'',f.complex?'Complex roots':'',f.error?'Left/right mismatch':'',valid(f.near)?'Nearest gap '+num(f.near,5)+' eV':'',valid(f.dip)?'Dipole '+num(f.dip,4)+' D':''].filter(Boolean).map(s=>'<span class="pill">'+s+'</span>').join('')+'</div>'+(f.roots?'<div class="scroll"><table><thead><tr><th>Slot</th><th>Excitation · eV</th><th>|Overlap|</th></tr></thead><tbody>'+f.roots.map(([k,v])=>'<tr><td>'+k+(k===f.slot?' · target':'')+'</td><td>'+num(v,5)+'</td><td>'+num(f['o'+k],3)+'</td></tr>').join('')+'</tbody></table></div>':'<div class="hint minor">No CC2 excitation table for this step.</div>')+(f.transition?'<p class="minor">Leading transition · '+esc(f.transition)+'</p>':'')+(valid(f.margin)&&Math.abs(f.margin)<.1?'<p class="warn minor">The first two absolute overlaps differ by less than 0.10. Check state character before using this geometry.</p>':'');
 $('atoms').innerHTML='<table><thead><tr><th>Atom</th><th>x / Å</th><th>y / Å</th><th>z / Å</th><th>|g| / au</th></tr></thead><tbody>'+r.atoms.map((el,j)=>'<tr><td>'+esc(el)+(j+1)+'</td>'+f.xyz[j].map(v=>'<td>'+num(v*B,5)+'</td>').join('')+'<td>'+num(Math.hypot(...f.grad[j]),6)+'</td></tr>').join('')+'</tbody></table>';
}
function comparison(){
 let f=A(),q=P(),k=['E','de','gr','gm','dr','dm','gap','o1'];if(pick.length===2)k.push('dist');
 k=k.filter(x=>valid(f[x])||valid(q[x]));$('compareGrid').innerHTML='<table><thead><tr><th>Metric</th><th>Selected · '+f.label+'</th><th>Compare · '+q.label+'</th><th>Difference</th></tr></thead><tbody>'+k.map(x=>{let n=x==='E'?10:x==='de'?9:x==='o1'?3:7;let diff=valid(f[x])&&valid(q[x])?f[x]-q[x]:null;return '<tr><td>'+esc(labels[x])+' '+units(x)+'</td><td>'+num(f[x],n)+'</td><td>'+num(q[x],n)+'</td><td>'+num(diff,n)+'</td></tr>'}).join('')+'</tbody></table>';
 let d=same()?Math.sqrt(f.xyz.reduce((s,p,i)=>s+distance(p,q.xyz[i])**2,0)/f.xyz.length)*B:null;
 $('compareInfo').textContent=(d==null?'Atom lists differ. Overlay unavailable.':'RMS distance in the saved coordinate frame · '+num(d,6)+' Å per atom. No alignment applied.')+(run!==ref?' Cross-run differences require compatible systems, methods and state definitions.':'');
 $('ghost').disabled=!same();if(!same())$('ghost').checked=false;
}
function overview(){
 $('runTable').innerHTML='<table><thead><tr><th>Calculation</th><th>Status</th><th>Optimizer</th><th>Steps</th><th>Lowest energy / Eh</th><th>Min max |g|</th><th>Best max |g| point</th><th>Last max |g|</th></tr></thead><tbody>'+runs.map((r,j)=>{let a=r.frames,m=a[best(a,'gm')];return '<tr data-run="'+j+'" class="'+(j===run?'current':'')+'"><td>'+esc(r.name)+'</td><td>'+esc(r.status)+'</td><td>'+r.optimizer+'</td><td>'+a.length+'</td><td>'+num(a[best(a,'E')]?.E,9)+'</td><td>'+num(m?.gm,7)+'</td><td>'+(m?.label??'—')+'</td><td>'+num(a.at(-1)?.gm,7)+'</td></tr>'}).join('')+'</tbody></table>';
 $('nrun').textContent=runs.length+' runs · Select a row to open it';
}
function history(){
 const keys=['i','record','E','de','gr','gm','dr','dm','o1','gap','pass','position','frame','job','verified'];let mode=$('filter').value;
 let rows=F().map((f,j)=>({f,j})).filter(({f})=>mode==='all'||(mode==='flag'?flag(f):f.checks.gm&&(!('gr' in R().limits)||f.checks.gr)));
 rows.sort((a,b)=>a.f[sortKey]==null?1:b.f[sortKey]==null?-1:(a.f[sortKey]-b.f[sortKey])*sortDir);
 $('history').innerHTML='<table><thead><tr>'+['Axis','Cycle','E / Eh','|ΔE|','RMS g','Max g','RMS step','Max step','|O₁|','Gap / eV','Pass','File pos.','Frame','Job ID','Verified'].map((t,j)=>'<th><button data-sort="'+keys[j]+'">'+t+(sortKey===keys[j]?(sortDir===1?' ↑':' ↓'):'')+'</button></th>').join('')+'</tr></thead><tbody>'+rows.map(({f,j})=>'<tr data-j="'+j+'" class="'+(ix===j?'current':'')+'">'+keys.map(k=>'<td class="'+(f.checks[k]==null?'':f.checks[k]?'ok':'warn')+'">'+(k==='verified'?(f.verified?'Yes':'No'):k==='pass'?(f.tested?f.pass+'/'+f.tested:'—'):num(f[k],['i','record','position','frame','job'].includes(k)?0:k==='E'?9:k==='o1'?3:6))+'</td>').join('')+'</tr>').join('')+'</tbody></table>'+(rows.length?'':'<p class="hint">No matching steps.</p>');
}

function ctxFor(c){
 const w=c.clientWidth,h=c.clientHeight,scale=Math.max(2,window.devicePixelRatio||1);
 if(c.width!==Math.round(w*scale)||c.height!==Math.round(h*scale)){c.width=Math.round(w*scale);c.height=Math.round(h*scale)}
 const x=c.getContext('2d');x.setTransform(scale,0,0,scale,0,0);x.clearRect(0,0,w,h);x.lineJoin='round';x.lineCap='round';return [x,w,h]
}
function graph(c,k,save=false){
 const [g,w,h]=ctxFor(c);c.pos=null;if(w<100)return;
 g.fillStyle='#fff';g.fillRect(0,0,w,h);
 const l=k==='E'||k==='ground'||k==='scf'?87:67,r=w-14,t=save?34:14,b=h-26;
 let zoom=+$('zoom').value,lo=zoom?Math.max(0,ix-zoom):0,hi=zoom?Math.min(F().length-1,ix+zoom):F().length-1;
 const fr=F().slice(lo,hi+1),limit=R().limits[k],other=ref!==run&&$('overlayRun')?.checked;
 let v=fr.map(f=>f[k]),v2=other?fr.map(f=>f.verified?Q().frames.find(q=>q.verified&&q.job===f.job)?.[k]:null):[];
 let points=[...v,...v2,limit].filter(valid);if(!points.length){g.fillStyle='#5e7180';g.fillText('No values in this interval',16,38);return}
 let mn=points.reduce((a,x)=>Math.min(a,x)),mx=points.reduce((a,x)=>Math.max(a,x));
 let log=['de','gr','gm','dr','dm','step','gn','gap','near'].includes(k)&&mn>0&&mx/mn>8;
 const cv=x=>log?Math.log10(x):x,inv=x=>log?10**x:x;
 let low=cv(mn),high=cv(mx),pad=(high-low)*.08||Math.max(1e-8,Math.abs(high)*.00001);
 low-=pad;high+=pad;if(!log&&mn>=0&&low<0)low=0;
 const X=j=>l+(r-l)*(fr.length===1?.5:j/(fr.length-1)),Y=y=>b-(cv(y)-low)/(high-low)*(b-t);
 function line(x1,y1,x2,y2,col,wide=1,dash=[]){g.strokeStyle=col;g.lineWidth=wide;g.setLineDash(dash);g.beginPath();g.moveTo(x1,y1);g.lineTo(x2,y2);g.stroke();g.setLineDash([])}
 function dot(x,y,rad,col){g.fillStyle=col;g.beginPath();g.arc(x,y,rad,0,2*Math.PI);g.fill()}
 if(limit){g.fillStyle='#ecf7ef';g.fillRect(l,Y(limit),r-l,b-Y(limit))}
 g.font='11px system-ui';g.fillStyle='#516b7b';g.textAlign='right';
 const digits=Math.min(9,Math.max(0,1-Math.floor(Math.log10(Math.max(1e-10,(high-low)/4)))));
 for(let n=0;n<5;n++){
   const tick=low+(high-low)*n/4,y=inv(tick),py=Y(y);line(l,py,r,py,'#dfe8ee');
   let lab=log?Number(y.toPrecision(2)).toString():Math.abs(y)>0&&Math.abs(y)<1e-4?y.toExponential(1):y.toFixed(digits);
   g.fillText(lab,l-8,py+4,l-9)
 }
 g.textAlign='center';let nTicks=Math.max(1,Math.min(fr.length-1,Math.floor((r-l)/43)));if(fr.length>12){let step=Math.ceil((fr.length-1)/nTicks),base=Math.pow(10,Math.floor(Math.log10(step)));let good=[1,2,2.5,5,10].map(v=>Math.ceil(v*base)).find(v=>v>=step);nTicks=(fr.length-1)/good}
 for(let j=0;j<=nTicks;j++){const pos=Math.round((fr.length-1)*j/nTicks);if(pos!==fr.length-1&&X(fr.length-1)-X(pos)<27)continue;g.fillText(fr[pos].i,X(pos),b+17);if(fr.length===1)break}if(!Number.isInteger(nTicks))g.fillText(fr.at(-1).i,r,b+17)
 if(!log&&mn<0&&mx>0)line(l,Y(0),r,Y(0),'#9cb1bf');
 if(limit)line(l,Y(limit),r,Y(limit),'#308963',1.5,[5,4]);
 function series(vals,col,dash){
   g.beginPath();g.strokeStyle=col;g.lineWidth=1.9;g.setLineDash(dash);let started=false;
   vals.forEach((v,j)=>{if(!valid(v)){started=false;return}if(started)g.lineTo(X(j),Y(v));else g.moveTo(X(j),Y(v));started=true});g.stroke();g.setLineDash([]);
   if(vals.length<=160||vals.filter(valid).length<10)vals.forEach((v,j)=>{if(valid(v))dot(X(j),Y(v),fr.length<21?3:1.55,col)})
 }
 if(v2.length)series(v2,'#9464b2',[4,3]);series(v,'#156399',[]);
 const selected=ix-lo,compare=ri-lo;
 if(ref===run&&compare>=0&&compare<v.length&&compare!==selected){
   line(X(compare),t,X(compare),b,'#9464b2',1.25,[3,3]);
   if(valid(v[compare]))dot(X(compare),Y(v[compare]),3.4,'#9060af')
 }
 line(X(selected),t,X(selected),b,'#ca561f',1.5,[4,3]);
 if(valid(v[selected])){dot(X(selected),Y(v[selected]),5.8,'#fff');dot(X(selected),Y(v[selected]),4.1,'#ca561f')}
 if(save){g.font='600 13px system-ui';g.textAlign='left';g.fillStyle='#19374f';g.fillText(labels[k]+' · '+units(k)+' vs '+R().axis+(log?' · log':'')+' · '+R().name,8,19,w-12)}
 c.parentElement.querySelector('.scale').textContent=[units(k),log?'log':''].filter(Boolean).join(' · ');
 c.pos=e=>lo+Math.max(0,Math.min(fr.length-1,Math.round((e.clientX-c.getBoundingClientRect().left-l)/(r-l)*(fr.length-1))))
}
function buildCharts(){
 let isRows=tab==='rows';$('charts').hidden=isRows;$('rowBox').hidden=!isRows;
 document.querySelectorAll('[data-tab]').forEach(x=>x.classList.toggle('on',x.dataset.tab===tab));
 const state=R().rootKeys;let keys=tab==='conv'?['E','de','gr','gm','dr','dm']:tab==='states'?[...state,'gap','signedGap','near','margin','dip']:['E','delta','relative','gn','step','ground','scf','dip'];
 if(pick.length===2)keys.unshift('dist');
 keys=keys.filter(k=>F().some(f=>valid(f[k])));charts=[];$('charts').replaceChildren();
 $('colNote').textContent=isRows?'Sort by a column or select a row. Flags include Hessian warnings, complex roots, gaps below 0.05 eV or absolute overlaps within 0.10. These are inspection aids.':tab==='states'?'Slots follow the program’s output order within the target symmetry. Overlaps use the first homing reference. Missing electronic data are left blank. The 1–2 gap refers to those slots.':'Horizontal axis · '+R().axis+'. Step sizes refer to the move proposed from each geometry. Plots use Cartesian values. The checks at left use printed optimizer tests where available.';
 if(isRows){history();return}
 if(!keys.length){$('charts').innerHTML='<p class="empty">No retained state information for this run. Use jobex -keep to preserve individual CC2 outputs.</p>';return}
 for(let k of keys){
   let el=document.createElement('div');el.className='chart';el.innerHTML='<div class="between"><h3>'+esc(labels[k])+'</h3><div class="row"><small class="scale"></small><button title="Save plot as PNG" aria-label="Save '+esc(labels[k])+' plot">↓</button></div></div><canvas></canvas>';
   $('charts').append(el);let c=el.querySelector('canvas');c.setAttribute('aria-label',labels[k]+' versus job');charts.push([c,k]);
   c.onclick=e=>{if(c.pos)jump(c.pos(e))};
   c.onpointermove=e=>{if(!c.pos)return;let j=c.pos(e),t=$('tip'),f=F()[j];t.textContent=f.label+'  ·  Cycle '+f.record+' · Frame '+f.frame+'\n'+labels[k]+'   '+num(f[k],k==='E'?10:7)+' '+units(k)+(R().limits[k]?'\nLimit   '+R().limits[k]:'');t.hidden=false;t.style.left=Math.max(5,Math.min(e.clientX+10,innerWidth-t.offsetWidth-9))+'px';t.style.top=Math.max(6,e.clientY-t.offsetHeight-10)+'px'};
   c.onpointerleave=()=>$('tip').hidden=true;
   el.querySelector('button').onclick=()=>{graph(c,k,true);png(c,short(R().name)+'_'+k);graph(c,k)};
 }
}
const radii={h:.31,b:.84,c:.76,n:.71,o:.66,f:.57,si:1.11,p:1.07,s:1.05,cl:1.02,br:1.20,i:1.39,fe:1.32,cu:1.32,na:1.66,mg:1.41,zn:1.22};
const atomColors={c:'#43586a',n:'#285fe3',h:'#f6f9ff',o:'#d7433d',s:'#efb928',p:'#ea7e1d',f:'#55b745',cl:'#24a15e',br:'#9e4c34',i:'#7050b0'};
function guessBonds(){
 bonds=[];let a=R().atoms.map(x=>x.toLowerCase()),pos=F()[0].xyz;
 for(let j=0;j<a.length;j++)for(let k=0;k<j;k++){let d=B*distance(pos[j],pos[k]);if(d>.3&&d<1.22*((radii[a[j]]??.95)+(radii[a[k]]??.95)))bonds.push([j,k])}
}
function molecule(){
 let c=$('mol'),[g,w,h]=ctxFor(c),f=A(),atoms=R().atoms.map(x=>x.toLowerCase());if(!w)return;
 g.fillStyle='#eff4f8';g.fillRect(0,0,w,h);
 const centre=xyz=>[0,1,2].map(n=>xyz.reduce((s,p)=>s+p[n],0)/xyz.length);
 let cen=centre(f.xyz),max=f.xyz.reduce((m,p)=>Math.max(m,distance(p,cen)),.5),scale=magnify*Math.min(w-50,h-44)/(max*2);
 const transform=([x,y,z])=>{let u=x*Math.cos(angleY)+z*Math.sin(angleY),v=-x*Math.sin(angleY)+z*Math.cos(angleY);return [u,y*Math.cos(angleX)-v*Math.sin(angleX),v*Math.cos(angleX)+y*Math.sin(angleX)]};
 function proj(xyz,ct){return xyz.map(p=>{let [x,y,z]=transform(p.map((v,k)=>v-ct[k]));return [w/2+x*scale,h/2-y*scale,z]})}
 function stick(a,b,color,width){g.lineWidth=width;g.strokeStyle=color;g.beginPath();g.moveTo(a[0],a[1]);g.lineTo(b[0],b[1]);g.stroke()}
 const size=Math.max(4,Math.min(14,scale*.57));let points=proj(f.xyz,cen);atomsXY=points;
 if($('ghost').checked&&same()){let ghost=proj(P().xyz,centre(P().xyz));g.globalAlpha=.6;for(let [j,k] of bonds)stick(ghost[j],ghost[k],'#915eae',size*.46);for(const q of ghost){g.beginPath();g.arc(q[0],q[1],size*.8,0,2*Math.PI);g.strokeStyle='#75479c';g.lineWidth=1.5;g.stroke()}g.globalAlpha=1}
 for(let [j,k] of bonds){stick(points[j],points[k],'#7a8f9c',size*.45);stick(points[j],points[k],'#c0cdd4',size*.23)}
 if(pick.length===2){g.setLineDash([5,4]);stick(points[pick[0]],points[pick[1]],'#c55c1b',2.2);g.setLineDash([])}
 points.map((p,j)=>j).sort((a,b)=>points[a][2]-points[b][2]).forEach(j=>{
   let [x,y]=points[j],r=atoms[j]==='h'?size*.67:size,color=atomColors[atoms[j]]||'#8084ad';
   let grad=g.createRadialGradient(x-.32*r,y-.38*r,r*.03,x,y,r);grad.addColorStop(0,'#ffffff');grad.addColorStop(.42,color);grad.addColorStop(1,atoms[j]==='h'?'#bccbd6':color);
   g.fillStyle=grad;g.beginPath();g.arc(x,y,r,0,2*Math.PI);g.fill();g.strokeStyle=pick.includes(j)?'#cc5c12':'#304c644d';g.lineWidth=pick.includes(j)?3:1;g.stroke();
   if($('labels').checked||pick.includes(j)){let tx=atoms[j].toUpperCase()+(j+1);g.font='bold 11px system-ui';g.textAlign='center';g.lineWidth=3;g.strokeStyle='white';g.strokeText(tx,x,y-r-4);g.fillStyle='#173c55';g.fillText(tx,x,y-r-4)}
 });
 if($('forces').checked){
   let mx=f.grad.reduce((m,v)=>Math.max(m,Math.hypot(...v)),1e-15);
   f.grad.forEach((v,j)=>{let [x,y]=points[j],[a,b]=transform(v),dx=-a/mx*36,dy=b/mx*36;if(Math.hypot(dx,dy)<1.8)return;let end=[x+dx,y+dy],theta=Math.atan2(dy,dx);stick([x,y],end,'#d34412',2.2);for(let r of [-.5,.5])stick(end,[end[0]-6*Math.cos(theta+r),end[1]-6*Math.sin(theta+r)],'#d34412',2)})
 }
 g.fillStyle='#526e82';g.textAlign='left';g.font='11px system-ui';g.fillText($('forces').checked?'Forces · −gradient, scaled per frame':'Drag to rotate  ·  Scroll to zoom',12,h-12);
 $('measurement').innerHTML=(pick.length===2?'<b>'+esc(atoms[pick[0]])+(pick[0]+1)+' – '+esc(atoms[pick[1]])+(pick[1]+1)+' &nbsp; '+num(A().dist,5)+' Å</b>':pick.length?'Select a second atom.':'Select two atoms to plot their distance.')+(pick.length?' <button id="clearPick">Clear</button>':'');
 if($('clearPick'))$('clearPick').onclick=()=>{pick=[];measure()}
}
function measure(){
 for(const r of runs)for(const f of r.frames){delete f.dist;if(pick.length===2&&r.atoms.join(',')===R().atoms.join(','))f.dist=B*distance(f.xyz[pick[0]],f.xyz[pick[1]])}
 buildCharts();render()
}

function redraw(){if(!F().length)return;
 $('legendNote').textContent=ref===run?'Purple marker · '+P().label:($('overlayRun').checked?'Dashed line · '+Q().name+' at matching verified jobs. Limits apply to the current run.':'');
 $('legendRef').hidden=ref!==run&&!$('overlayRun').checked;
 molecule();for(const [c,k] of charts)graph(c,k)}
function render(){
 $('tip').hidden=true;$('slide').value=ix;$('step').value=ix;$('back').disabled=ix===0;$('next').disabled=ix===F().length-1;
 metrics();checks();comparison();redraw();if(tab==='rows')history()
}
function pause(){clearInterval(timer);timer=null;$('play').textContent='Play'}
function jump(i,playing=false){if(!playing)pause();ix=Math.max(0,Math.min(F().length-1,i));render()}
function reference(n){
 ref=n;ri=ref===run?Math.max(0,ix-1):Math.max(0,best(Q().frames,'gm'));
 if(ref===run&&ix===0)ri=F().length-1;
 $('compare').value=ref;opts($('compareStep'),allOpts(Q()),ri);$('overlayRun').disabled=ref===run;$('overlayRun').checked=ref!==run;
 $('legendRef').title=ref===run?'Purple line marks the comparison job':'Dashed series uses matching job numbers from the comparison run';render()
}
function openRun(n){
 pause();$('tip').hidden=true;run=n;$('run').value=n;let r=R(),a=F();$('method').textContent=[r.method,r.basis,r.symmetry,r.optimizer,a.length+' gradients'].filter(Boolean).join('  ·  ');
 $('mapping').textContent=r.mapping+' · Axis: '+r.axis;$('mapping').className='panel '+(r.startCycle!=null&&r.axis==='Job'?'ok':'warn');
 $('status').textContent=r.status;$('status').className=r.status==='Converged'?'ok':'';$('reason').textContent=r.reason||'No final termination marker found.';
 $('work').hidden=!a.length;$('noData').hidden=!!a.length;overview();
 if(!a.length){charts=[];$('noData').textContent='No complete gradient is available in '+r.folder+'. '+r.notes.join(' ');return}
 angleX=angleY=0;magnify=1;pick=[];for(let rr of runs)for(let f of rr.frames)delete f.dist;
 ix=r.status==='Converged'?a.length-1:Math.max(0,best(a,'gm'));tab='conv';$('zoom').value='0';$('filter').value='all';$('ghost').checked=false;
 opts($('step'),allOpts(r),ix);$('slide').max=a.length-1;
 opts($('compare'),runs.map((s,i)=>[i,i===run?'Same run':s.name]).filter(([j])=>runs[j].frames.length),n);
 $('sources').innerHTML='<p class="path">'+esc(r.folder)+'</p><p>'+esc(r.title)+'</p>'+r.notes.map(s=>'<p>'+esc(s)+'</p>').join('')+'<p>Coordinates and gradients come from the gradient file. The next optimizer summary is attached to the geometry it evaluated. Bonds are estimated from the first frame. Exported coord files contain geometry only. Check constraints before restarting.</p>';
 guessBonds();buildCharts();reference(n)
}
$('run').onchange=e=>openRun(+e.target.value);$('allRuns').onclick=()=>$('runlist').scrollIntoView({behavior:'smooth'});
$('runTable').onclick=e=>{let tr=e.target.closest('[data-run]');if(tr){openRun(+tr.dataset.run);window.scrollTo(0,0)}};
$('step').onchange=e=>jump(+e.target.value);$('slide').oninput=e=>jump(+e.target.value);$('back').onclick=()=>jump(ix-1);$('next').onclick=()=>jump(ix+1);
$('play').onclick=()=>{if(timer){pause();return}if(ix===F().length-1)jump(0);$('play').textContent='Pause';timer=setInterval(()=>{if(ix===F().length-1)pause();else jump(ix+1,true)},360)};
$('tabs').onclick=e=>{if(e.target.dataset.tab){tab=e.target.dataset.tab;buildCharts();render()}};
$('zoom').onchange=redraw;$('filter').onchange=history;$('compare').onchange=e=>reference(+e.target.value);$('compareStep').onchange=e=>{ri=+e.target.value;render()};
$('overlayRun').onchange=redraw;document.addEventListener('click',e=>{let t=e.target.closest('[data-j]');if(t)jump(+t.dataset.j);let k=e.target.dataset.sort;if(k){sortDir=k===sortKey?-sortDir:1;sortKey=k;history()}});
$('reset').onclick=()=>{angleX=angleY=0;magnify=1;molecule()};
for(const k of ['forces','ghost','labels'])$(k).onchange=molecule;
const mol=$('mol');mol.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,a:angleX,b:angleY};mol.setPointerCapture(e.pointerId)};
mol.onpointermove=e=>{if(!drag)return;angleY=drag.b+.012*(e.clientX-drag.x);angleX=drag.a+.012*(e.clientY-drag.y);molecule()};
mol.onpointerup=e=>{if(!drag)return;let r=mol.getBoundingClientRect();if(Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<5){
 let j=-1,best=18;atomsXY.forEach(([x,y],k)=>{let d=Math.hypot(e.clientX-r.left-x,e.clientY-r.top-y);if(d<best){best=d;j=k}});
 if(j>=0){pick=pick.includes(j)?pick.filter(k=>k!==j):pick.length===2?[j]:[...pick,j];measure()}}drag=null};
mol.onpointercancel=()=>drag=null;mol.onwheel=e=>{e.preventDefault();magnify=Math.min(5,Math.max(.35,magnify*Math.exp(-e.deltaY*.001)));molecule()};
function rawOK(){return A().verified||confirm(R().folder+'\n'+A().evidence+'\nRaw geometry only. Export without a verified job assignment?')}
function tag(){return (A().verified?'job_'+A().job:'unverified_frame_'+A().frame)+'_cycle_'+A().record}
$('coord').onclick=()=>rawOK()&&download('coord_'+tag(),'$coord\n'+A().xyz.map((p,j)=>p.map(t=>t.toFixed(14).padStart(21)).join(' ')+'  '+R().atoms[j]).join('\n')+'\n$end\n','application/octet-stream');
$('xyz').onclick=()=>rawOK()&&download(short(R().name)+'_'+tag()+'.xyz',xyz(A()));
$('trajectory').onclick=()=>(F().every(f=>f.verified)||confirm('Includes unverified job assignments. Export raw trajectory?'))&&download(short(R().name)+'_trajectory.xyz',F().map(xyz).join(''));
$('snapshot').onclick=()=>png(mol,short(R().name)+'_'+tag());$('csv').onclick=saveCSV;
window.addEventListener('resize',redraw);
opts($('run'),runs.map((r,j)=>[j,r.name+' · '+r.frames.length+' steps']),0);openRun(0);
</script></body></html>'''

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('paths',nargs='*',help='Calculation folders, BACK folders or gradient files')
    p.add_argument('--scan',metavar='ROOT',help='Recursively find jobex runs under ROOT')
    p.add_argument('-o','--output',type=Path,default=Path('optimization_dashboard.html'))
    p.add_argument('--open',action='store_true',help='Open the HTML in your default browser')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--all-records',action='store_true',help='Include inherited gradient records')
    group.add_argument('--start-record',type=int,help='Start at the last occurrence of this gradient cycle')
    args=p.parse_args(argv)
    folders=[resolve(f) for f in args.paths]
    if args.scan:
        folders.extend(discover(args.scan))
    elif not folders:
        folders=[resolve('.')]
    runs=[]
    for f in dict.fromkeys(folders):
        try:
            job=analyze(f,args.all_records,args.start_record)
            runs.append(job)
            print(f"{job['name']}  {job['status']}  {len(job['frames'])} complete gradients  {job['mapping']}")
        except (ValueError,OSError) as exc:
            print(f'Skipping {f}: {exc}',file=sys.stderr)
    if not runs:
        p.error('No readable optimization outputs. Select a calculation folder or use --scan ROOT.')
    if args.scan and not args.paths:
        runs.sort(key=lambda r:(-sum('o1' in x for x in r['frames']),-len(r['frames']),r['name']))
    out=args.output.expanduser().resolve()
    if out.suffix.lower() not in ('.html','.htm'):
        p.error('Choose an .html output file.')
    out.parent.mkdir(parents=True,exist_ok=True)
    data=json.dumps(runs,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=out.parent,delete=False) as t:
        t.write(PAGE.replace('/*DATA*/',data,1))
    os.replace(t.name,out)
    print(out)
    if args.open:
        webbrowser.open(out.as_uri())


if __name__=='__main__':
    main()
