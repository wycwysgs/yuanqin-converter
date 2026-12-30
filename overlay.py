"""An ordinary topmost companion window with click-driven game refocusing."""
from pathlib import Path
import ctypes
import logging
import subprocess
import sys
import tkinter as tk
from tkinter import ttk
from wininput import find_games, activate_game, foreground_game, process_elevated, preflight
from theme import setup, list_colors, dark_titlebar, card, surface, px, FONT
from runtime import fit_window_position, window_outer_size, place_window


class Overlay:
    def __init__(self, suite, start_hidden=False):
        self.suite, self.player, self.root = suite, suite.player, suite.root
        self.closing, self.pending = False, False
        self.pending_action = 'play'
        self.target = None
        self.ids = ()
        self.window = tk.Toplevel(self.root)
        self.window.withdraw()
        setup(self.root)
        dark_titlebar(self.window)
        self.window.title('原琴 · 游戏悬浮窗')
        self.window.attributes('-topmost', True)
        self.window.resizable(False, False)
        self.window.protocol('WM_DELETE_WINDOW', self.hide)
        self.opacity = tk.IntVar(value=90)
        self.compact = tk.BooleanVar(value=False)
        self.search = self.player.search
        self.song = self.player.song
        self.keys = self.player.hotkey_text
        self.notice = tk.StringVar(value='请打开乐器界面并关闭聊天框。')
        self.game_status = tk.StringVar(value='正在检查游戏…')

        frame = ttk.Frame(self.window, padding=(12, 9))
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        self.frame = frame
        header = ttk.Frame(frame)
        header.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        ttk.Label(header, text='原琴', font=(FONT, 13, 'bold')).pack(side='left')
        ttk.Label(header, textvariable=self.player.count, style='Badge.TLabel').pack(side='left', padx=8)
        self.size_button = ttk.Button(header, text='迷你', style='Compact.TButton', command=self.toggle_size)
        self.size_button.pack(side='right')
        ttk.Button(header, text='工具箱 ↗', style='Link.TButton', command=self.show_main).pack(side='right', padx=5)

        self.library = ttk.Frame(frame)
        self.library.grid(row=1, column=0, sticky='nsew', pady=(0, 8))
        row = ttk.Frame(self.library)
        row.pack(fill='x', pady=(0, 6))
        self.entry = self.player.search_bar(row)
        box = ttk.Frame(self.library)
        box.pack(fill='both', expand=True)
        self.list = tk.Listbox(box, height=2, exportselection=False, font=(FONT, 11))
        list_colors(self.list)
        scroll = ttk.Scrollbar(box, command=self.list.yview)
        scroll.pack(side='right', fill='y')
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side='left', fill='both', expand=True)
        self.list.bind('<<ListboxSelect>>', self.select)
        self.list.bind('<Double-Button-1>', self.double_click)
        self.list.bind('<Return>', lambda _: self.listen())
        self.empty = ttk.Label(box, style='Muted.TLabel')
        self.window.bind('<Control-f>', self.focus_search)

        controls = card(frame, padding=(10, 9))
        controls.grid(row=2, column=0, sticky='ew')
        row = ttk.Frame(controls)
        row.pack(fill='x')
        self.prev_button = ttk.Button(row, text='上一首', style='Small.TButton', command=lambda: self.step(-1))
        self.prev_button.pack(side='left')
        self.next_button = ttk.Button(row, text='下一首', style='Small.TButton', command=lambda: self.step(1))
        self.next_button.pack(side='right')
        ttk.Label(row, textvariable=self.song, width=1, anchor='center', style='CardTitle.TLabel').pack(side='left', fill='x', expand=True, padx=4)
        self.progress = ttk.Progressbar(controls, mode='determinate')
        self.progress.pack(fill='x', pady=(9, 4))
        row = ttk.Frame(controls)
        row.pack(fill='x')
        ttk.Label(row, textvariable=self.player.position, style='Time.TLabel').pack(side='left')
        self.mode_button = ttk.Checkbutton(row, text='三排模式', variable=self.player.three_rows, command=self.player.preview)
        self.mode_button.pack(side='right')
        self.listen_button = ttk.Button(row, text='试听 20 秒', style='Small.TButton', command=self.listen)
        self.listen_button.pack(side='right', padx=8)
        row = ttk.Frame(controls)
        row.pack(fill='x', pady=(6, 0))
        self.start_button = ttk.Button(row, text='开始演奏', style='Primary.TButton', command=self.start)
        self.start_button.pack(side='left', fill='x', expand=True)
        self.pause_button = ttk.Button(row, text='暂停', command=self.pause)
        self.pause_button.pack(side='left', padx=6)
        self.stop_button = ttk.Button(row, text='停止', style='Danger.TButton', command=self.stop)
        self.stop_button.pack(side='left')
        surface(controls)

        self.message = ttk.Label(frame, textvariable=self.player.status, font=(FONT, 9), width=1)
        self.message.grid(row=3, column=0, sticky='ew', pady=(6, 0))
        self.details = ttk.Frame(frame)
        self.details.grid(row=4, column=0, sticky='ew', pady=(4, 0))
        ttk.Label(self.details, textvariable=self.keys, style='Accent.TLabel', font=(FONT, 9), wraplength=px(self.root, 365)).pack(anchor='w')
        row = ttk.Frame(self.details)
        row.pack(fill='x', pady=5)
        ttk.Button(row, text='检查连接', style='Small.TButton', command=self.diagnose).pack(side='left')
        self.test_button = ttk.Button(row, text='测试琴键 A', style='Small.TButton', command=lambda: self.start(test=True))
        self.test_button.pack(side='left', padx=6)
        self.admin_button = ttk.Button(row, text='管理员重开', style='Small.TButton', command=self.relaunch_admin)
        if not process_elevated(): self.admin_button.pack(side='left')
        ttk.Button(row, text='收起工具箱', style='Link.TButton', command=self.root.withdraw).pack(side='right')
        self.connection = ttk.Label(self.details, textvariable=self.game_status, font=(FONT, 9), wraplength=px(self.root, 365), style='Muted.TLabel')
        self.connection.pack(anchor='w')
        self.hint = ttk.Label(frame, textvariable=self.notice, font=(FONT, 9), foreground='#f4c887', width=1)
        self.hint.grid(row=5, column=0, sticky='ew', pady=(3, 0))
        row = ttk.Frame(frame)
        row.grid(row=6, column=0, sticky='ew', pady=(6, 0))
        ttk.Label(row, text='不透明度', style='Muted.TLabel', font=(FONT, 9)).pack(side='left')
        self.percent = ttk.Label(row, style='Accent.TLabel', width=5, anchor='center')
        self.percent.pack(side='right')
        self.slider = ttk.Scale(row, from_=40, to=100, style='Opacity.Horizontal.TScale', command=self.set_opacity)
        self.slider.pack(side='left', fill='x', expand=True, padx=9)
        self.slider.bind('<Double-Button-1>', lambda _: self.slider.set(100))
        self.search.trace_add('write', lambda *_: self.root.after_idle(self.refresh))
        self.player.list.bind('<<TreeviewSelect>>', lambda _: self.refresh(), add='+')
        self.diagnose()
        self.restore(suite.preferences)
        self.refresh()
        self.tick_timer = self.root.after(150, self.tick)
        if not start_hidden: self.show()

    def set_opacity(self, raw):
        value = min(100, max(40, round(float(raw))))
        self.window.attributes('-alpha', value / 100)
        self.percent.configure(text=f'{value}%')
        if self.opacity.get() != value: self.opacity.set(value)

    def restore(self, preferences):
        value = preferences.get('opacity')
        self.slider.set(value if type(value) is int and 40 <= value <= 100 else 90)
        self.compact.set(preferences.get('compact') is True)
        position = preferences.get('overlay_position')
        if not (isinstance(position, list) and len(position) == 2 and all(type(n) is int for n in position)):
            position = [max(0, self.root.winfo_screenwidth() - px(self.root, 455)), px(self.root, 54)]
        self.resize(*position)

    def toggle_size(self):
        self.compact.set(not self.compact.get())
        self.resize(self.window.winfo_x(), self.window.winfo_y())

    def resize(self, x, y):
        mini = self.compact.get()
        self.frame.rowconfigure(1, weight=0 if mini else 1)
        if mini and self.window.focus_get() == self.entry:
            self.window.focus_set()
        for part in (self.library, self.details):
            if mini: part.grid_remove()
            else: part.grid()
        self.size_button.configure(text='展开' if mini else '迷你')
        window = self.window
        width = px(self.root, 350 if mini else 416)
        for label in (self.message, self.hint):
            label.configure(wraplength=width-28)
        window.update_idletasks()
        height = window.winfo_reqheight()
        if not mini: height = max(height, px(self.root, 600))
        height = min(height, window.winfo_screenheight() - px(self.root, 96))
        window.minsize(width, 1)
        window.geometry('' if mini else f'{width}x{height}')
        window.update_idletasks()
        x, y = fit_window_position(x, y, *window_outer_size(window),
                                   (0, 0, window.winfo_screenwidth(), window.winfo_screenheight()))
        if x < 0 or y < 0:
            place_window(window, x, y)
        else:
            window.geometry(f'+{x}+{y}')

    def focus_search(self, event=None):
        if self.compact.get(): self.toggle_size()
        self.entry.focus_set()
        self.entry.selection_range(0, 'end')
        return 'break'

    def show(self):
        self.refresh()
        self.window.deiconify()
        self.window.lift()
        self.window.attributes('-topmost', True)
        self.diagnose()

    def hide(self):
        # Keep a reachable control surface when the floating window is dismissed.
        self.show_main()
        self.window.withdraw()

    def show_main(self):
        self.root.deiconify()
        self.root.lift()

    def diagnose(self):
        games = find_games()
        self.target = games[0] if len(games) == 1 else None
        if not games: text = '未检测到原神，请启动游戏后再点“检查连接”。'
        elif len(games) > 1:text = '检测到多个原神窗口，请只保留要演奏的游戏窗口。'
        else:
            problem = preflight(self.target)
            text = problem or ('原神已连接 · 管理员权限一致' if process_elevated() else '已找到原神 · 可准备演奏')
        self.game_status.set(text)
        self.admin_button.configure(state='disabled' if process_elevated() else 'normal')
        logging.getLogger('yuanqin').info('preflight: %s',text)
        return self.target

    def refresh(self):
        if self.closing: return
        ids = self.player.list.get_children()
        selected = self.player.list.selection()
        if ids != self.ids:
            self.ids = ids
            self.list.configure(state='normal')
            self.list.delete(0, 'end')
            if ids: self.list.insert('end', *(self.player.song_name(iid) for iid in ids))
        if not ids:
            self.empty.configure(text='没有匹配的曲名' if self.search.get().strip() else '打开工具箱添加曲谱')
            self.empty.place(relx=.5, rely=.5, anchor='center')
        else:
            self.empty.place_forget()
        index = ids.index(selected[0]) if selected and selected[0] in ids else None
        if self.list.curselection() != (() if index is None else (index,)):
            self.list.configure(state='normal')
            self.list.selection_clear(0, 'end')
            if index is not None:
                self.list.selection_set(index)
                self.list.activate(index)
                self.list.see(index)
        locked = self.player.active or self.pending
        self.list.configure(state='disabled' if locked else 'normal')
        for button in (self.prev_button, self.next_button):
            button.configure(state='disabled' if locked or len(ids) < 2 else 'normal')

    def select(self, event=None):
        if self.player.active or self.pending: return
        selected = self.list.curselection()
        if selected and self.ids == self.player.list.get_children():
            self.player.choose(self.ids[selected[0]])

    def double_click(self, event):
        bounds = self.list.bbox(self.list.nearest(event.y))
        if bounds and bounds[1] <= event.y < bounds[1] + bounds[3]:
            self.listen()

    def step(self, direction):
        if not self.pending: self.player.step(direction)
        self.refresh()

    def listen(self):
        if not self.pending: self.player.listen()

    def start(self, test=False):
        if self.player.preview_mode:
            self.notice.set('当前是预览模式，不会发送琴键。');return
        if self.pending:return
        if test and self.player.active:
            self.notice.set('请先停止演奏，再测试琴键。');return
        if not self.suite.can_play():
            self.notice.set('正在转换，请等待完成。');return
        if self.player.active and self.player.player.state == 'countdown':return
        if not test and not self.player.active and not self.player.list.selection():
            self.notice.set('请先在曲谱列表中选择一首。')
            return
        target=self.diagnose()
        if not target:
            self.notice.set(self.game_status.get())
            return
        problem=preflight(target)
        if problem:
            self.notice.set(problem);return
        self.notice.set('正在切回原神，请确认已打开乐器演奏界面。')
        self.pending=True
        self.pending_action = 'test' if test else 'play'
        activate_game(target)
        self.await_focus(target,0)

    def await_focus(self,target,attempt):
        if self.closing or not self.pending:return
        if foreground_game()!=target:
            if attempt<15:
                self.root.after(50,lambda:self.await_focus(target,attempt+1));return
            self.pending=False
            self.notice.set('Windows 未切回原神。请自己点击游戏画面，再按开始快捷键。');return
        # Let the mouse button release settle before scheduling notes.
        self.root.after(120,self.begin)

    def begin(self):
        if self.closing or not self.pending:return
        self.pending=False
        if foreground_game()!=self.target:
            self.notice.set('焦点已改变，请重新点击“开始”。');return
        if self.pending_action == 'test':
            self.player.test_key()
            self.notice.set('3秒后只测试一次 A；听到琴声说明游戏收到按键。')
            return
        if self.player.active:
            if self.player.player.state=='paused':self.player.toggle(allow_button=True)
        else:self.player.toggle(allow_button=True)
        self.notice.set('演奏中可随时点“停止”；切出游戏会自动暂停。')

    def pause(self):
        self.pending=False
        if self.player.player.state=='playing':self.player.player.toggle_pause()
        self.notice.set('已暂停。点“继续演奏”会切回原神后继续。')

    def stop(self):
        self.pending=False
        self.player.stop()
        self.notice.set('已停止。再次开始将从曲首演奏。')

    def relaunch_admin(self):
        if self.player.preview_mode:
            self.notice.set('预览模式不请求管理员权限。');return
        if self.suite.converter.busy or self.player.active:
            self.notice.set('请等待转换完成并停止演奏，再重开程序。');return
        if process_elevated():return
        if getattr(sys,'frozen',False):
            args=['--overlay','--relaunch'];executable=sys.executable
        else:
            args=[str(Path(__file__).with_name('app.py')),'--overlay','--relaunch'];executable=sys.executable
        shell=ctypes.WinDLL('shell32',use_last_error=True)
        shell.ShellExecuteW.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_int]
        shell.ShellExecuteW.restype=ctypes.c_void_p
        result=shell.ShellExecuteW(None,'runas',executable,subprocess.list2cmdline(args),str(Path(executable).parent),1)
        if result and result>32:
            self.suite.close()
        else:self.notice.set('未完成管理员重开。你也可以关闭程序，再右键快捷方式选择“以管理员身份运行”。')

    def tick(self):
        if self.closing or self.suite.closed:return
        self.refresh()
        self.progress.configure(maximum=float(self.player.progress['maximum']), value=float(self.player.progress['value']))
        locked = self.player.active or self.pending
        paused = self.player.active and self.player.player.state == 'paused'
        self.start_button.configure(text='继续演奏' if paused else '开始演奏',
                                    state='disabled' if self.pending or (self.player.active and not paused) else 'normal')
        self.pause_button.configure(state='normal' if self.player.player.state == 'playing' else 'disabled')
        for widget in (self.mode_button, self.listen_button, self.test_button):
            widget.configure(state='disabled' if locked else 'normal')
        self.tick_timer = self.root.after(150,self.tick)

    def close(self):
        self.pending=False;self.closing=True
        self.root.after_cancel(self.tick_timer)
        self.window.destroy()
