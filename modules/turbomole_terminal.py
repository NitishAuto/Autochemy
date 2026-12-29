"""A local shell that can move between a dock and its own window."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tkinter as tk
from tkinter import ttk, messagebox

from modules.embedded_terminal import EmbeddedTerminal, default_shell
from modules import responsive
from modules import turbomole_dialogs as dialogs


def shell_command():
    if os.name=='nt':
        # The existing Windows widget uses pipes. Use cmd's line-oriented mode.
        return [os.environ.get('COMSPEC','cmd.exe'),'/D','/Q']
    shell=default_shell()
    # The PTY is already open when Popen creates the new session. Acquire it
    # as the controlling terminal so job control and Ctrl-C work.
    if not getattr(sys,'frozen',False):
        return [sys.executable,'-c',
                'import fcntl,termios,os,sys\n'
                'try: fcntl.ioctl(0,termios.TIOCSCTTY,0)\n'
                'except (OSError,AttributeError): pass\n'
                'os.execv(sys.argv[1],[sys.argv[1],"-i"])',shell]
    return [shell,'-i']


def external_command(path):
    if sys.platform=='darwin':
        return ['open','-a','Terminal',str(path)]
    if os.name=='nt':
        return ['wt.exe','-d',str(path)] if shutil.which('wt.exe') else [os.environ.get('COMSPEC','cmd.exe'),'/D']
    for name in ('x-terminal-emulator','gnome-terminal','konsole','xfce4-terminal','kitty','xterm'):
        if shutil.which(name):
            if name=='gnome-terminal':
                return [name,'--working-directory',str(path)]
            if name=='konsole':
                return [name,'--workdir',str(path)]
            return [name]
    raise OSError('No desktop terminal found. Use the embedded shell.')


class ShellPane(EmbeddedTerminal):
    def _render(self):
        super()._render()
        self.text.xview_moveto(0)

    def _pixel_size(self):
        rows,cols=super()._pixel_size()
        return max(2,rows-1),max(10,cols-3)

    def _on_destroy(self,event):
        if event.widget is self:
            for attr in ('_resize_job','_poll_job'):
                token=getattr(self,attr,None)
                if token:
                    self.after_cancel(token)
        super()._on_destroy(event)

    def after(self,ms,func=None,*args):
        token=super().after(ms,func,*args)
        if func==self._poll:
            self._poll_job=token
        return token

    def _on_key(self,event):
        if os.name=='nt' and self.is_live() and event.keysym in ('Return','KP_Enter'):
            self.session.write(b'\r\n')
            return 'break'
        return super()._on_key(event)


class FolderShell:
    """A private tmux server routes only to this pane, never the desktop."""
    def __init__(self):
        import tempfile
        self.temp=tempfile.TemporaryDirectory(prefix='ac-tm-',dir='/tmp')
        self.base=Path(self.temp.name)
        self.cmd=[shutil.which('tmux'),'-S',str(self.base/'socket'),'-f',str(self.base/'config')]
        # Leave selection and clipboard ownership with xterm. Route only the
        # two wheel directions to tmux, including while viewing history.
        (self.base/'config').write_text(r'''
set -g mouse off
set -g status off
set -g history-limit 12000
set -g escape-time 10
set -g default-terminal "xterm-256color"
set -g destroy-unattached on
set -s user-keys[0] "\e[991~"
set -s user-keys[1] "\e[992~"
bind-key -n User0 if-shell -F '#{==:#{alternate_on},0}' 'copy-mode -e ; send-keys -X -N 4 scroll-up'
bind-key -n User1 if-shell -F '#{pane_in_mode}' 'send-keys -X -N 4 scroll-down'
bind-key -T copy-mode User0 send-keys -X -N 4 scroll-up
bind-key -T copy-mode User1 send-keys -X -N 4 scroll-down
bind-key -T copy-mode-vi User0 send-keys -X -N 4 scroll-up
bind-key -T copy-mode-vi User1 send-keys -X -N 4 scroll-down
''')
        # A private Readline binding only acts on an empty prompt. The folder
        # is data, never shell source. A second key refreshes the prompt.
        (self.base/'rc').write_text(r'''
if [[ -f ~/.bashrc ]]; then source ~/.bashrc; fi
__ac_folder() {
    local target
    bind '"\e[997~": ""'
    [[ -z $READLINE_LINE ]] || return
    IFS= read -r -d '' target < "@BASE@/target" || return
    builtin cd -- "$target" || return
    bind '"\e[997~": accept-line'
}
bind -x '"\e[996~":__ac_folder'
bind '"\e[997~": ""'
'''.replace('@BASE@',str(self.base)))
    def command(self,cwd):
        return self.cmd+['new-session','-s','autochemy','-c',cwd,default_shell(),'--rcfile',str(self.base/'rc'),'-i']
    def call(self,*args):
        return subprocess.check_output(self.cmd+list(args),stderr=subprocess.PIPE,timeout=2,text=True).strip()
    def go(self,folder):
        info=self.call('display-message','-p','-t','autochemy:0.0','#{pane_pid} #{pane_current_command}')
        pid,cmd=info.split(' ',1)
        stat=Path('/proc',pid,'stat').read_text().rsplit(')',1)[1].split()
        if cmd!='bash' or stat[2]!=stat[5] or stat[0]!='S':
            raise ValueError('Wait for the original Bash prompt before changing folders.')
        (self.base/'target').write_bytes(os.fsencode(folder)+b'\0')
        self.call('send-keys','-t','autochemy:0.0','-l','\x1b[996~\x1b[997~')
        return Path('/proc',pid,'cwd')
    def close(self):
        try:
            self.call('kill-server')
        except (OSError,subprocess.SubprocessError):
            pass
        self.temp.cleanup()


class LinuxPane(tk.Frame):
    """Host a real xterm. XCB uses a separate connection from Tk."""
    def __init__(self,parent):
        import ctypes as c
        super().__init__(parent,bg='#171a20',height=236,width=360,takefocus=True)
        self.text=self
        self.bridge=None
        self.proc=None
        self.window=0
        self.timer=None
        self.c=c
        self.lib=c.CDLL('libxcb.so.1')
        self.free=c.CDLL(None).free
        self.free.argtypes=[c.c_void_p]
        ptr,u=c.c_void_p,c.c_uint32
        signatures={
            'connect':(ptr,c.c_char_p,ptr),'connection_has_error':(c.c_int,ptr),
            'disconnect':(None,ptr),'flush':(c.c_int,ptr),
            'query_tree':(u,ptr,u),'query_tree_reply':(ptr,ptr,u,ptr),
            'query_tree_children_length':(c.c_int,ptr),
            'query_tree_children':(c.POINTER(u),ptr),
            'configure_window':(u,ptr,u,c.c_uint16,ptr),
            'reparent_window':(u,ptr,u,u,c.c_int16,c.c_int16),
            'map_window':(u,ptr,u),'set_input_focus':(u,ptr,c.c_uint8,u,u)}
        for name,(result,*args) in signatures.items():
            fn=getattr(self.lib,'xcb_'+name)
            fn.argtypes=args
            fn.restype=result
        self.conn=self.lib.xcb_connect(None,None)
        if not self.conn or self.lib.xcb_connection_has_error(self.conn):
            if self.conn:
                self.lib.xcb_disconnect(self.conn)
            self.destroy()
            raise OSError('X11 connection unavailable')
        self.hint=tk.Label(self,bg='#171a20',fg='#d6e0ea',text='Start Linux terminal   ·   Ctrl+Shift+C to copy   ·   Ctrl+Shift+V to paste')
        self.hint.place(relx=.5,rely=.5,anchor='center')
        self.bind('<Configure>',self.resize)
        self.bind('<Map>',self.mapped)
        self.bind('<Enter>',self.focus_terminal)
        self.bind('<FocusIn>',self.focus_terminal)
        self.bind('<Destroy>',self.dispose)

    def mapped(self,event):
        self.resize()
        if self.window:
            self.after_idle(self.focus_terminal)

    def child(self):
        x,d=self.lib,self.conn
        reply=x.xcb_query_tree_reply(d,x.xcb_query_tree(d,self.winfo_id()),None)
        if reply:
            try:
                if x.xcb_query_tree_children_length(reply):
                    return x.xcb_query_tree_children(reply)[x.xcb_query_tree_children_length(reply)-1]
            finally:
                self.free(reply)
        return 0

    def resize(self,event=None):
        if self.window and self.winfo_ismapped():
            values=(self.c.c_uint32*2)(max(1,self.winfo_width()),max(1,self.winfo_height()))
            self.lib.xcb_configure_window(self.conn,self.window,12,values)
            self.lib.xcb_flush(self.conn)

    def focus_terminal(self,event=None):
        if self.window and self.winfo_viewable() and self.winfo_toplevel().focus_displayof() is not None:
            self.lib.xcb_set_input_focus(self.conn,2,self.window,0)
            self.lib.xcb_flush(self.conn)

    def is_live(self):
        return self.proc is not None and self.proc.poll() is None

    def open(self,command,cwd):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer=None
        self.window=0
        self.hint.destroy()
        self.update_idletasks()
        args=['xterm','-into',str(self.winfo_id()),'-tn','xterm-256color',
              '-fa','DejaVu Sans Mono','-fs','11','-bg','#171a20','-fg','#e5e9f0',
              '-cr','#89dceb','-b','7','-sb','-rightbar','-sl','12000',
              '-xrm','XTerm*vt100.translations: #override\\nCtrl Shift <Key>C: copy-selection(CLIPBOARD)\\nCtrl Shift <Key>V: insert-selection(CLIPBOARD)',
              '-e',default_shell(),'-i']
        idx=args.index('-xrm')+1
        args[idx]+=(r'\nCtrl <Key>equal: larger-vt-font()'
                    r'\nCtrl <Key>plus: larger-vt-font()'
                    r'\nCtrl <Key>minus: smaller-vt-font()'
                    r'\nCtrl <Key>0: set-vt-font(d)'
                    r'\nCtrl <Key>KP_Add: larger-vt-font()'
                    r'\nCtrl <Key>KP_Subtract: smaller-vt-font()'
                    r'\nCtrl <Btn4Down>: larger-vt-font()'
                    r'\nCtrl <Btn5Down>: smaller-vt-font()')
        for n,size in enumerate((7,9,10,12,14,17,21),1):
            args[-3:-3]=['-xrm',f'XTerm*faceSize{n}: {size}']
        try:
            if self.bridge:
                self.bridge.close()
                self.bridge=None
            if Path(default_shell()).name=='bash' and shutil.which('tmux'):
                self.bridge=FolderShell()
                args[args.index('-sb')]='+sb'  # tmux owns scrollback in the alternate screen
                # Private escape sequences handle the wheel without enabling
                # mouse reporting for clicks, selections or button releases.
                idx=args.index('-xrm')+1
                args[idx]+=(r'\n~Ctrl <Btn4Down>: string(0x1b) string("[991~")'
                            r'\n~Ctrl <Btn5Down>: string(0x1b) string("[992~")')
                args=args[:-2]+self.bridge.command(cwd)
            self.proc=subprocess.Popen(args,cwd=cwd,start_new_session=True)
        except OSError:
            self.watch()
            raise
        self.watch()

    def watch(self):
        self.timer=None
        if not self.is_live():
            self.window=0
            self.hint=tk.Label(self,bg='#171a20',fg='#d6e0ea',text='Session ended. Click Start to open a shell.')
            self.hint.place(relx=.5,rely=.5,anchor='center')
            self.event_generate('<<TerminalExited>>',when='tail')
            return
        if not self.window:
            self.window=self.child()
            if self.window:
                self.resize()
                self.focus_terminal()
        # xterm changes its outer size on zoom. Keep it inside the dock.
        if self.window and self.winfo_viewable():
            self.resize()
        self.timer=self.after(350 if self.window else 40,self.watch)

    def take(self,old):
        if old.is_live():
            self.hint.destroy()
            self.update_idletasks()
            self.bridge,old.bridge=old.bridge,None
            self.proc,old.proc=old.proc,None
            self.window=old.window or old.child()
            old.window=0
            if self.window:
                self.lib.xcb_reparent_window(self.conn,self.window,self.winfo_id(),0,0)
                self.lib.xcb_map_window(self.conn,self.window)
                self.child()  # Wait for the reparent before Tk destroys the old host.
            self.watch()
            self.resize()

    def close(self):
        if self.is_live():
            self.proc.terminate()
        if self.bridge:
            self.bridge.close()
            self.bridge=None

    def dispose(self,event):
        if event.widget is self:
            if self.timer:
                self.after_cancel(self.timer)
            self.close()
            self.lib.xcb_disconnect(self.conn)


class TerminalDock:
    def __init__(self,module):
        self.module=module
        self.dock=ttk.Frame(module.parent_frame,padding=(4,2))
        self.popup=None
        self.visible=False
        self.folder=dialogs.current()
        self.height=380
        self.dock.configure(height=self.height)
        self.dock.pack_propagate(False)
        self.fit_id=module.parent_frame.bind('<Configure>',self.fit,add='+')
        dialogs.listeners.add(self.changed)
        self.native=sys.platform.startswith('linux') and bool(shutil.which('xterm')) and self.dock.tk.call('tk','windowingsystem')=='x11' and os.environ.get('AUTOCHEMY_TERMINAL')!='basic'
        self.view=None
        self.views=[]
        self.serial=0
        self.toggle=ttk.Button(module.main_frame,text='>_ Terminal',command=self.show)
        self.toggle.place(relx=1.0,x=-5,y=0,anchor='ne')
        responsive.set_tab_trailing(module.main_frame,self.toggle)
        self.folder_text=tk.StringVar(master=self.dock)
        self.build(self.dock)
        self.panel=self.dock

    def current(self):
        return dialogs.current() or Path.home()

    def changed(self,folder):
        self.folder=folder
        self.show_folder()

    def begin_drag(self,event):
        self.anchor=event.y_root,self.dock.winfo_height()

    def drag(self,event):
        y,height=self.anchor
        self.height=max(215,min(height+y-event.y_root,self.module.parent_frame.winfo_height()-175))
        self.dock.configure(height=self.height)

    def fit(self,event=None):
        available=self.module.parent_frame.winfo_height()
        if available>1 and self.visible and not self.popup:
            self.dock.configure(height=max(215,min(self.height,available-175)))

    def go(self):
        import shlex
        folder=self.folder or self.current()
        if not folder.is_dir():
            messagebox.showwarning('Folder unavailable',str(folder),parent=self.view)
            return
        if not self.view.is_live():
            self.start()
            return
        try:
            if self.native:
                if not self.view.bridge:
                    raise ValueError('Live folder switching requires Bash and tmux. Open System terminal for this folder.')
                if self.view.bridge.call('display-message','-p','#{pane_in_mode}')=='1':
                    self.scroll(0)
                cwd=self.view.bridge.go(folder)
                def confirm():
                    if not self.view.is_live():
                        return
                    try:
                        ok=cwd.samefile(folder)
                    except OSError:
                        ok=False
                    if not ok:
                        messagebox.showwarning('Folder unchanged','Return to an empty Bash prompt and try again.',parent=self.view)
                self.dock.after(450,confirm)
                self.view.focus_terminal()
            else:
                if any(c in str(folder) for c in '\r\n'):
                    raise ValueError('This terminal cannot use paths with line breaks.')
                if os.name=='nt':
                    if any(c in str(folder) for c in '%!"'):
                        raise ValueError('This path requires a new shell. Use System terminal.')
                    cmd='cd /d "'+str(folder)+'"\r\n'
                else:
                    cmd='cd -- '+shlex.quote(str(folder))+'\r'
                if not messagebox.askyesno('Change directory','Is the shell at an empty local prompt? This will send a cd command to the terminal.',parent=self.view):
                    return
                self.view.session.write(os.fsencode(cmd))
                self.view.text.focus_set()
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            messagebox.showwarning('Cannot change folder',str(exc),parent=self.view)

    def build(self,parent):
        if parent is self.dock:
            grip=tk.Label(parent,text='━━━   Drag to resize   ━━━',cursor='sb_v_double_arrow',pady=0)
            grip.pack(fill='x')
            grip.bind('<ButtonPress-1>',self.begin_drag)
            grip.bind('<B1-Motion>',self.drag)
        bar=ttk.Frame(parent)
        bar.pack(fill='x')
        for label,fn in [('Start',self.start),('Folder…',self.choose),('Go to folder',self.go),
                         ('System terminal',self.external),('Clear',self.clear),('+ New tab',self.new_tab),('Close tab',self.close_tab),
                         ('Attach' if self.popup else 'Detach',self.move),('Hide',self.hide)]:
            if label=='Clear' and self.native:
                continue
            if label=='+ New tab':
                bar=ttk.Frame(parent)
                bar.pack(fill='x')
            ttk.Button(bar,text=label,command=fn,width=len(label)+1).pack(side='left',padx=1)
        if self.native and shutil.which('tmux') and Path(default_shell()).name=='bash':
            for title,step in [('↑ Page',-1),('↓ Page',1),('Live',0)]:
                ttk.Button(bar,text=title,width=len(title)+1,command=lambda n=step:self.scroll(n)).pack(side='left',padx=1)
        ttk.Label(parent,textvariable=self.folder_text,anchor='w').pack(fill='x')
        old_book=getattr(self,'book',None)
        previous=self.views
        selected=previous.index(self.view) if previous else 0
        self.book=ttk.Notebook(parent)
        self.book.pack(fill='both',expand=True)
        self.views=[]
        for old in previous or [None]:
            self.add_tab(old)
        self.view=self.views[selected]
        self.book.select(self.view)
        self.book.bind('<<NotebookTabChanged>>',self.tab_changed)
        if old_book:
            for item in old_book.master.winfo_children():
                item.destroy()
        self.show_folder()
        self.view.text.focus_set()

    def add_tab(self,old=None):
        parent=self.book
        if self.native:
            try:
                new=LinuxPane(parent)
            except OSError:
                if self.views or old: raise
                self.native=False
        if not self.native:
            new=ShellPane(parent,height=9,placeholder='Start opens a shell. Each tab keeps its own session.')
            new.text.configure(width=36)
        if old:
            new.number=old.number
        else:
            self.serial+=1
            new.number=self.serial
        self.views.append(new)
        parent.add(new,text=f'  Shell {new.number}  ')
        new.bind('<<TerminalExited>>',lambda _:self.show_folder())
        if old and self.native:
            new.take(old)
        elif old:
            new.session,old.session=old.session,None
            new.screen,new.parser=old.screen,old.parser
            new._exit_noted=old._exit_noted
            if new.session:
                new._render()
                if new._exit_noted:
                    new.text.insert('end','\n[session ended]\n')
        return new

    def tab_changed(self,event=None):
        if event and event.widget is not self.book:
            return
        if self.book.select():
            self.view=self.book.nametowidget(self.book.select())
            self.view.text.focus_set()
            if self.native:
                self.view.resize()
                self.view.focus_terminal()
            self.show_folder()

    def new_tab(self):
        self.view=self.add_tab()
        self.book.select(self.view)
        self.book.update_idletasks()
        self.start()

    def close_tab(self):
        old=self.view
        if old.is_live() and not messagebox.askyesno('Close tab',f'Close Shell {old.number}? Running commands in this tab may stop.',parent=old):
            return
        index=self.views.index(old)
        if len(self.views)==1:
            self.add_tab()
        self.views.remove(old)
        self.book.forget(old)
        self.book.select(self.views[min(index,len(self.views)-1)])
        self.tab_changed()
        old.close()
        old.destroy()

    def scroll(self,direction):
        pane=self.view
        if not self.native:
            pane.text.yview_scroll(direction,'pages') if direction else pane.text.yview_moveto(1)
            return
        if not pane.is_live() or not pane.bridge:
            return
        try:
            bridge=pane.bridge
            mode=bridge.call('display-message','-p','#{pane_in_mode}')=='1'
            if direction and bridge.call('display-message','-p','#{alternate_on}')=='1':
                if mode:
                    bridge.call('send-keys','-X','cancel')
                pane.focus_terminal()
                return
            if direction<0:
                if mode:
                    bridge.call('send-keys','-X','page-up')
                else:
                    bridge.call('copy-mode','-u')
            elif mode:
                bridge.call('send-keys','-X','page-down' if direction else 'cancel')
            pane.focus_terminal()
        except (OSError,subprocess.SubprocessError) as exc:
            messagebox.showwarning('Scrollback',str(exc),parent=pane)

    def show_folder(self):
        prefix='Selected folder'
        self.folder_text.set(('Ctrl+wheel or Ctrl +/− to zoom   ·   Ctrl+0 reset   ·   Ctrl+Shift+C / V   ·   ' if self.native else '')+f'{prefix}   {self.folder or self.current()}')

    def pack(self):
        if self.module.is_active and self.visible and not self.popup:
            self.fit()
            self.dock.pack(side='bottom',before=self.module.main_frame,fill='x')

    def show(self):
        if self.visible and not self.popup:
            self.hide()
            return
        self.visible=True
        if self.folder is None:
            self.folder=self.current()
        if self.popup:
            self.popup.deiconify()
            self.popup.lift()
        else:
            self.pack()
        self.show_folder()
        self.view.text.focus_set()

    def hide(self):
        self.visible=False
        if self.popup:
            self.popup.withdraw()
        self.dock.pack_forget()

    def move(self):
        if self.native and any(v.is_live() and not v.window for v in self.views):
            self.dock.after(80,self.move)
            return
        self.visible=True
        if self.popup:
            win,self.popup=self.popup,None
            self.build(self.dock)
            win.destroy()
            self.pack()
        else:
            self.dock.pack_forget()
            self.popup=tk.Toplevel(self.module.main_frame)
            self.popup.title('TURBOMOLE · Local terminal')
            self.popup.geometry('940x520')
            self.popup.protocol('WM_DELETE_WINDOW',self.move)
            self.build(self.popup)

    def choose(self):
        dialogs.askdirectory(parent=self.view,mustexist=True,title='Select working folder')

    def start(self):
        if self.view.is_live():
            self.view.text.focus_set()
            return
        try:
            self.folder=self.folder or self.current()
            self.view.open(shell_command(),cwd=str(self.folder))
            self.show_folder()
        except (OSError,ValueError) as e:
            messagebox.showerror('Start shell',str(e),parent=self.view)

    def external(self):
        try:
            folder=self.folder or self.current()
            flags=subprocess.CREATE_NEW_CONSOLE if os.name=='nt' else 0
            subprocess.Popen(external_command(folder),cwd=str(folder),creationflags=flags)
        except (OSError,ValueError) as e:
            messagebox.showerror('Open system terminal',str(e),parent=self.view)

    def clear(self):
        self.view.clear()

    def cleanup(self):
        dialogs.listeners.discard(self.changed)
        self.module.parent_frame.unbind("<Configure>",self.fit_id)
        for pane in self.views:
            pane.close()
        if self.popup:
            self.popup.destroy()
        self.dock.destroy()
