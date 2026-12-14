"""语音注入播放器。
把选中音频送到指定输出设备；该设备经一分二线并接进话机耳麦的麦克风通道。
坐席说话仍走话机耳麦本身，随时可插话，且不影响计费。
"""
import threading
import numpy as np
import soundfile as sf
import sounddevice as sd

SAMPLE_RATE = 48000
BLOCK = 480


PEAK_TARGET = 0.9


def load_audio(path, normalize=True):
    """解码为单声道 float32@48k；默认峰值归一化，让各条语音响度一致。"""
    data, rate = sf.read(path, dtype='float32', always_2d=True)
    if data.shape[1] > 1:
        data = data.mean(axis=1)
    else:
        data = data[:, 0]
    data = np.ascontiguousarray(data, dtype=np.float32)
    if rate != SAMPLE_RATE:
        n = int(len(data) * SAMPLE_RATE / rate)
        data = np.interp(np.linspace(0, len(data), n, endpoint=False),
                         np.arange(len(data)), data).astype(np.float32)
    if normalize and len(data):
        peak = float(np.max(np.abs(data)))
        if peak > 1e-6:
            data = (data * (PEAK_TARGET / peak)).astype(np.float32)
    return data


class Player:
    def __init__(self):
        self.stream = None
        self.device = None
        self.running = False
        self.voice = None
        self.pos = 0
        self._gain = 1.0
        self.lock = threading.Lock()
        self.on_done = None

    def devices(self):
        out = {}
        for i, d in enumerate(sd.query_devices()):
            if d['max_output_channels'] > 0:
                out['%d: %s' % (i, d['name'])] = i
        return out

    def start(self, device):
        self.device = device
        self.stream = sd.OutputStream(
            samplerate=SAMPLE_RATE, blocksize=BLOCK, channels=1,
            device=device, callback=self._cb)
        self.stream.start()
        self.running = True

    def stop_stream(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        self.stream = None
        self.running = False

    def play(self, data, gain=None):
        with self.lock:
            self.voice = data
            self.pos = 0
            if gain is not None:
                self._gain = gain

    def set_gain(self, gain):
        """播放中也可调用，实时生效。"""
        with self.lock:
            self._gain = gain

    def stop_voice(self):
        with self.lock:
            self.voice = None
            self.pos = 0

    def is_playing(self):
        with self.lock:
            return self.voice is not None

    def progress(self):
        """返回 (已播秒数, 总秒数)；未播放返回 (0, 0)。"""
        with self.lock:
            if self.voice is None:
                return (0.0, 0.0)
            return (self.pos / SAMPLE_RATE, len(self.voice) / SAMPLE_RATE)

    def _cb(self, outdata, frames, time, status):
        with self.lock:
            voice = self.voice
            pos = self.pos
            gain = self._gain
        out = np.zeros(frames, dtype=np.float32)
        if voice is not None:
            take = min(frames, len(voice) - pos)
            if take > 0:
                out[:take] = voice[pos:pos + take] * gain
                with self.lock:
                    self.pos = pos + take
            if pos + take >= len(voice):
                with self.lock:
                    self.voice = None
                    self.pos = 0
                if self.on_done:
                    self.on_done()
        outdata[:, 0] = np.clip(out, -1.0, 1.0)
