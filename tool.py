"""外呼语音注入工具 - 硬件话机版
选中音频 -> 注入声卡 -> 经一分二线并接进话机耳麦麦克风通道。
坐席照常用话机耳麦说话，随时可插话；工具不碰通话控制，不影响计费时长。
快捷键：数字 1-8 播放对应语音，空格/Esc 停止。
语音自动峰值归一化；配置（语音列表/设备/音量）自动保存。
"""
import os
import sys
import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    from audio_engine import Player, load_audio
except Exception as e:
    sys.stderr.write('依赖加载失败: %s\n' % e)
    raise

HOTKEY_MAX = 8

# 配置文件放在程序所在目录（打包后即 EXE 旁边）
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, 'config.json')


def fmt_time(sec):
    sec = int(sec)
    return '%d:%02d' % (sec // 60, sec % 60)


class App:
    def __init__(self, root):
        self.root = root
        root.title('外呼语音注入')
        root.geometry('600x700')
        self.player = Player()
        self.voices = []       # [(文件名, 音频数据, 源路径), ...]
        self.dev_map = {}
        self.vol = tk.DoubleVar(value=1.0)
        self.build()
        self.refresh_devices()
        self.load_config()
        self.bind_keys()
        self.tick()
        root.protocol('WM_DELETE_WINDOW', self.on_close)

    def build(self):
        r = self.root

        f = ttk.LabelFrame(r, text='输出设备（接话机耳麦的那路声卡）')
        f.pack(fill='x', padx=12, pady=(12, 6))
        self.cb_dev = ttk.Combobox(f, width=52, state='readonly')
        self.cb_dev.pack(padx=8, pady=6, fill='x')
        bf = ttk.Frame(f)
        bf.pack(pady=(0, 6))
        ttk.Button(bf, text='刷新', command=self.refresh_devices).pack(side='left', padx=4)
        self.btn_start = ttk.Button(bf, text='启动', command=self.toggle)
        self.btn_start.pack(side='left', padx=4)

        v = ttk.LabelFrame(r, text='语音库')
        v.pack(fill='both', expand=True, padx=12, pady=6)
        bar = ttk.Frame(v)
        bar.pack(fill='x', pady=6)
        ttk.Button(bar, text='添加音频', command=self.add_files).pack(side='left', padx=8)
        ttk.Button(bar, text='移除', command=self.remove).pack(side='left', padx=4)
        ttk.Button(bar, text='上移', command=lambda: self.move(-1)).pack(side='left', padx=4)
        ttk.Button(bar, text='下移', command=lambda: self.move(1)).pack(side='left', padx=4)
        ttk.Label(bar, text='wav / mp3 / ogg / flac', foreground='#888').pack(side='right', padx=8)
        self.listbox = tk.Listbox(v, activestyle='none')
        self.listbox.pack(fill='both', expand=True, padx=8)

        cf = ttk.LabelFrame(r, text='播放')
        cf.pack(fill='x', padx=12, pady=6)
        row1 = ttk.Frame(cf)
        row1.pack(fill='x', pady=6)
        ttk.Label(row1, text='音量').pack(side='left', padx=8)
        ttk.Scale(row1, from_=0.05, to_=1.0, variable=self.vol,
                  orient='horizontal', length=220).pack(side='left')
        self.vol_lbl = ttk.Label(row1, text='100%')
        self.vol_lbl.pack(side='left', padx=8)

        def on_vol(*_):
            g = self.vol.get()
            self.vol_lbl.config(text='%d%%' % round(g * 100))
            self.player.set_gain(g)
            self.save_config()

        self.vol.trace_add('write', on_vol)

        row2 = ttk.Frame(cf)
        row2.pack(fill='x', pady=(0, 4))
        ttk.Button(row2, text='播放选中', command=self.play).pack(side='left', padx=8)
        ttk.Button(row2, text='停止', command=self.stop).pack(side='left', padx=8)
        self.status = ttk.Label(row2, text='就绪', foreground='#666')
        self.status.pack(side='right', padx=8)

        row3 = ttk.Frame(cf)
        row3.pack(fill='x', pady=(2, 8), padx=8)
        self.pb = ttk.Progressbar(row3, mode='determinate', maximum=1000)
        self.pb.pack(side='left', fill='x', expand=True)
        self.time_lbl = ttk.Label(row3, text='0:00 / 0:00', width=12, anchor='e')
        self.time_lbl.pack(side='left', padx=8)

        helpf = ttk.LabelFrame(r, text='接线与快捷键')
        helpf.pack(fill='x', padx=12, pady=(6, 12))
        txt = ('话机耳麦口 —(一分二线)— 坐席耳麦 + 电脑音频输出。\n'
               '数字 1–8 播放前 8 条，空格 / Esc 停止；未启动时会自动启动。\n'
               '各条语音已自动统一响度，音量滑块一次调好即可；上移/下移调整键位顺序。\n'
               '语音列表、设备和音量自动保存，下次打开直接恢复。\n'
               '此工具不发起/结束通话，计费时长不受影响。')
        ttk.Label(helpf, text=txt, foreground='#555', justify='left',
                  wraplength=560).pack(anchor='w', padx=8, pady=6)

    # ---- 配置持久化 ----
    def save_config(self):
        cfg = {
            'volume': self.vol.get(),
            'device': self.cb_dev.get(),
            'voices': [p for (_, _, p) in self.voices],
        }
        try:
            with open(CONFIG_FILE, 'w', encoding='utf-8') as fp:
                json.dump(cfg, fp, ensure_ascii=False, indent=2)
        except Exception:
            pass    # 只读目录等情况下静默跳过，不影响使用

    def load_config(self):
        if not os.path.exists(CONFIG_FILE):
            return
        try:
            with open(CONFIG_FILE, encoding='utf-8') as fp:
                cfg = json.load(fp)
        except Exception:
            return
        if 'volume' in cfg:
            try:
                self.vol.set(float(cfg['volume']))
            except Exception:
                pass
        dev = cfg.get('device', '')
        if dev in self.dev_map:
            self.cb_dev.set(dev)
        for p in cfg.get('voices', []):
            if not os.path.exists(p):
                continue
            try:
                data = load_audio(p)
                self.voices.append((os.path.basename(p), data, p))
            except Exception:
                continue
        self.refresh_list()

    # ---- 快捷键 ----
    def bind_keys(self):
        for i in range(HOTKEY_MAX):
            self.root.bind_all('<KeyPress-%d>' % (i + 1),
                               lambda e, idx=i: self._key_play(idx))
        self.root.bind_all('<space>', self._key_stop)
        self.root.bind_all('<Escape>', self._key_stop)

    def _key_play(self, idx):
        self.play_index(idx)
        return 'break'

    def _key_stop(self, e=None):
        self.stop()
        return 'break'

    # ---- 列表 ----
    def refresh_list(self):
        self.listbox.delete(0, 'end')
        for i, (name, data, _) in enumerate(self.voices):
            self.listbox.insert('end', self.voice_label(i, name, data))

    def voice_label(self, i, name, data):
        tag = str(i + 1) if i < HOTKEY_MAX else ' '
        return '%s   %s  (%.1fs)' % (tag, name, len(data) / 48000)

    def tick(self):
        cur, total = self.player.progress()
        if total > 0:
            self.pb['value'] = cur / total * 1000
            self.time_lbl.config(text='%s / %s' % (fmt_time(cur), fmt_time(total)))
        else:
            self.pb['value'] = 0
            self.time_lbl.config(text='0:00 / 0:00')
        self.root.after(100, self.tick)

    def refresh_devices(self):
        self.dev_map = self.player.devices()
        self.cb_dev['values'] = list(self.dev_map)
        if self.dev_map and not self.cb_dev.get():
            self.cb_dev.current(0)

    def auto_start(self):
        if self.player.running:
            return True
        name = self.cb_dev.get()
        if name not in self.dev_map:
            messagebox.showwarning('设备', '请先选择输出设备')
            return False
        try:
            self.player.start(self.dev_map[name])
            self.player.on_done = lambda: self.root.after(
                0, lambda: self.status.config(text='播放结束', foreground='#666'))
            self.btn_start.config(text='停止')
            self.status.config(text='运行中', foreground='#060')
            return True
        except Exception as e:
            messagebox.showerror('启动失败', str(e))
            return False

    def toggle(self):
        if self.player.running:
            self.player.stop_stream()
            self.btn_start.config(text='启动')
            self.status.config(text='已停止', foreground='#666')
            return
        self.auto_start()
        self.save_config()

    # ---- 语音库操作 ----
    def add_files(self):
        paths = filedialog.askopenfilenames(filetypes=[
            ('音频', '*.wav *.mp3 *.ogg *.flac *.aiff'),
            ('所有文件', '*.*'),
        ])
        for p in paths:
            try:
                data = load_audio(p)
                self.voices.append((os.path.basename(p), data, p))
            except Exception as e:
                messagebox.showwarning('跳过', '%s\n%s' % (p, e))
        self.refresh_list()
        self.save_config()

    def remove(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        i = sel[0]
        if self.player.is_playing():
            self.player.stop_voice()
        self.voices.pop(i)
        self.refresh_list()
        if self.voices:
            self.listbox.selection_set(min(i, len(self.voices) - 1))
        self.save_config()

    def move(self, delta):
        sel = self.listbox.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if j < 0 or j >= len(self.voices):
            return
        self.voices[i], self.voices[j] = self.voices[j], self.voices[i]
        self.refresh_list()
        self.listbox.selection_set(j)
        self.listbox.see(j)
        self.save_config()

    def play_index(self, i):
        if i >= len(self.voices):
            return
        if not self.auto_start():
            return
        self.listbox.selection_clear(0, 'end')
        self.listbox.selection_set(i)
        self.listbox.see(i)
        self.player.play(self.voices[i][1], self.vol.get())
        tag = str(i + 1) if i < HOTKEY_MAX else ''
        self.status.config(text='播放中…' + (' (' + tag + ')' if tag else ''),
                           foreground='#060')

    def play(self):
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showinfo('提示', '请先选择一条语音')
            return
        self.play_index(sel[0])

    def stop(self):
        self.player.stop_voice()
        self.status.config(text='已停止播放', foreground='#666')

    def on_close(self):
        self.player.stop_stream()
        self.save_config()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
