"""Original dark hyperpop / rage-trap instrumental + lyric visualizer.

Genre vibe: Russian underground hyperpop/trap (distorted 808s, bells,
supersaw leads, triplet hats). All melodies and lyrics are original.

Pure NumPy + Pillow + ffmpeg (no Manim needed):
    python animations/angel_track.py
Writes build/angel_track/track.wav and videos/angel_track.mp4
"""
import os
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFont

SR = 44100
BPM = 150
BEAT = 60 / BPM
BAR = 4 * BEAT
BARS = 24  # 4 intro, 8 verse, 8 hook, 4 outro -> 38.4 s
DUR = BARS * BAR + 1.5
OUT_DIR = "build/angel_track"
rng = np.random.default_rng(9)

N = int(DUR * SR)
mix = np.zeros((N, 2))


def note_hz(n):  # MIDI -> Hz
    return 440.0 * 2 ** ((n - 69) / 12)


def place(sig, t, gain=1.0, pan=0.0):
    i = int(t * SR)
    if i >= N:
        return
    sig = sig[: N - i]
    l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
    mix[i : i + len(sig), 0] += sig * gain * l * 1.414
    mix[i : i + len(sig), 1] += sig * gain * r * 1.414


def env(n, a=0.005, d=0.2, s=0.0, length=None):
    t = np.arange(n) / SR
    e = np.minimum(t / a, 1.0) if a > 0 else np.ones(n)
    dec = s + (1 - s) * np.exp(-t / d)
    return e * dec


def saw(freq, n, phase=0.0):
    ph = (np.cumsum(np.full(n, freq) if np.isscalar(freq) else freq) / SR + phase) % 1
    return 2 * ph - 1


def lowpass(x, cutoff):
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):  # simple one-pole
        acc = (1 - a) * v + a * acc
        y[i] = acc
    return y


def fft_conv(x, ir):
    n = len(x) + len(ir) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:n]


# ---------------------------------------------------------------- sounds
def kick():
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    f = 45 + 140 * np.exp(-t / 0.03)
    s = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.12)
    s[: int(0.003 * SR)] += rng.uniform(-1, 1, int(0.003 * SR)) * 0.6
    return np.tanh(s * 2.5)


def clap():
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    noise = rng.uniform(-1, 1, n)
    e = np.exp(-t / 0.09)
    for k in (0.0, 0.011, 0.022):  # flam bursts
        e += (t >= k) * np.exp(-np.maximum(t - k, 0) / 0.006) * 0.8
    bright = noise - np.concatenate([[0], noise[:-1]])  # crude highpass
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.04)
    return np.tanh((bright * e * 0.7 + tone * 0.5) * 1.5)


def hat(open_=False):
    n = int((0.25 if open_ else 0.05) * SR)
    t = np.arange(n) / SR
    x = rng.uniform(-1, 1, n)
    x = x - np.concatenate([[0], x[:-1]])
    return x * np.exp(-t / (0.08 if open_ else 0.012)) * 0.5


def bass808(midi, length, glide_from=None):
    n = int(length * SR)
    t = np.arange(n) / SR
    f = np.full(n, note_hz(midi))
    if glide_from is not None:
        f = note_hz(midi) + (note_hz(glide_from) - note_hz(midi)) * np.exp(-t / 0.05)
    f = f * (1 + 0.8 * np.exp(-t / 0.01))  # punchy attack
    s = np.sin(2 * np.pi * np.cumsum(f) / SR)
    e = env(n, 0.002, length * 0.9, 0.0)
    e[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    return np.tanh(s * e * 4.0) * 0.9  # distortion


def bell(midi, length=1.2):
    n = int(length * SR)
    t = np.arange(n) / SR
    f = note_hz(midi)
    mod = np.sin(2 * np.pi * f * 3.5 * t) * 2.2 * np.exp(-t / 0.3)
    return np.sin(2 * np.pi * f * t + mod) * np.exp(-t / 0.45)


def supersaw(midi, length, cutoff=3500):
    n = int(length * SR)
    s = np.zeros(n)
    for d in (-0.18, -0.09, 0, 0.09, 0.18):
        s += saw(note_hz(midi + d), n, rng.random())
    s /= 5
    s = lowpass(s, cutoff)
    e = env(n, 0.01, 0.35, 0.55)
    e[-int(0.03 * SR):] *= np.linspace(1, 0, int(0.03 * SR))
    return s * e


def pad(midis, length):
    n = int(length * SR)
    s = np.zeros(n)
    for m in midis:
        for d in (-0.1, 0.1):
            s += saw(note_hz(m + d), n, rng.random())
    s = lowpass(s / (2 * len(midis)), 900)
    t = np.arange(n) / SR
    return s * np.minimum(t / 0.6, 1) * np.minimum((length - t) / 0.6, 1)


# ------------------------------------------------------------- arrangement
# Key: F# minor. Progression (1 bar each): F#m  D  A  C#m  (i - VI - III - v)
CHORDS = [[54, 57, 61], [50, 54, 57], [49, 52, 57], [49, 52, 56]]
ROOTS = [30, 26, 33, 25]  # 808 notes
BELL_RIFF = [78, 73, 76, 73, 81, 80, 76, 73]  # 8th-note riff per bar (varied)
HOOK_LEAD = [  # (beat offset in 2-bar phrase, midi, length in beats)
    (0, 73, 1.0), (1, 76, 0.5), (1.5, 78, 1.5), (3, 76, 1.0),
    (4, 81, 1.0), (5, 80, 0.5), (5.5, 76, 1.0), (6.5, 73, 1.5),
]

kick_s, clap_s, hat_c, hat_o = kick(), clap(), hat(), hat(True)

for bar in range(BARS):
    t0 = bar * BAR
    ci = bar % 4
    intro, outro = bar < 4, bar >= 20
    hook = 12 <= bar < 20

    # pad everywhere
    place(pad(CHORDS[ci], BAR + 0.1), t0, 0.22)

    # bells: riff transposed down on the D/A bars for movement
    shift = [0, -4, -1, -5][ci]
    for k, m in enumerate(BELL_RIFF):
        if intro and k % 2:
            continue
        place(bell(m + shift), t0 + k * BEAT / 2, 0.16, pan=0.4 if k % 2 else -0.4)

    if intro:
        if bar == 3:  # riser into the drop
            n = int(BAR * SR)
            r = rng.uniform(-1, 1, n) * np.linspace(0, 1, n) ** 2
            place(lowpass(r, 4000), t0, 0.35)
        continue

    # drums
    for b in range(4):
        tb = t0 + b * BEAT
        if b in (1, 3):
            place(clap_s, tb, 0.55)
    kicks = [0, 1.75, 2.5] if bar % 2 == 0 else [0, 0.75, 2.5, 3.5]
    if not outro or bar < 22:
        for k in kicks:
            place(kick_s, t0 + k * BEAT, 0.75)

    # hats: 8ths with triplet rolls at the end of every other bar
    for s in range(8):
        if bar % 2 == 1 and s >= 6:
            continue
        place(hat_c, t0 + s * BEAT / 2, 0.35 if s % 2 == 0 else 0.22, pan=0.2)
    if bar % 2 == 1:
        for s in range(9):  # 32nd-triplet roll over last beat
            place(hat_c, t0 + 3 * BEAT + s * BEAT / 9, 0.18 + 0.02 * s, pan=-0.2)
    place(hat_o, t0 + 2.5 * BEAT, 0.2, pan=0.3)

    # 808 with glides
    if not (outro and bar >= 22):
        prev = ROOTS[(ci - 1) % 4]
        place(bass808(ROOTS[ci], BEAT * 1.6, prev + 12 if ci == 0 else None), t0, 0.7)
        place(bass808(ROOTS[ci], BEAT * 0.9), t0 + 1.75 * BEAT, 0.6)
        place(bass808(ROOTS[ci] + 12 if bar % 2 else ROOTS[ci] + 7, BEAT * 1.2,
                      ROOTS[ci]), t0 + 2.5 * BEAT, 0.6)

    # hook supersaw lead
    if hook and bar % 2 == 0:
        for off, m, ln in HOOK_LEAD:
            place(supersaw(m, ln * BEAT * 0.95), t0 + off * BEAT, 0.28, pan=-0.15)
            place(supersaw(m - 12, ln * BEAT * 0.95, 2000), t0 + off * BEAT, 0.14, pan=0.15)

# ------------------------------------------------------------------ master
ir_n = int(2.2 * SR)
t_ir = np.arange(ir_n) / SR
for ch in range(2):
    ir = rng.normal(0, 1, ir_n) * np.exp(-t_ir / 0.55)
    ir[: int(0.02 * SR)] = 0
    wet = fft_conv(mix[:, ch], ir)[:N]
    mix[:, ch] += wet / np.max(np.abs(wet)) * 0.12 * np.max(np.abs(mix[:, ch]))

mix = np.tanh(mix * 1.3)  # glue/saturation
fade = int(1.2 * SR)
mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
mix /= np.max(np.abs(mix)) * 1.02

os.makedirs(OUT_DIR, exist_ok=True)
wav_path = os.path.join(OUT_DIR, "track.wav")
pcm = (mix * 32767).astype("<i2")
import wave

with wave.open(wav_path, "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
print("audio ->", wav_path)

# ------------------------------------------------------------------ video
W, H, FPS = 1280, 720, 30
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
f_big = ImageFont.truetype(FONT, 46)
f_title = ImageFont.truetype(FONT, 92)
f_small = ImageFont.truetype(FONT, 22)

# original lyrics, one line per bar (bar index -> text)
LYRICS = {
    4: "ночь как бархат, мысли — лезвие",
    5: "я в огнях, но сердце в инее",
    6: "телефон горит, а я не отвечаю",
    7: "этот город мой — я его качаю",
    8: "кровь на кедах? нет, это вишня",
    9: "я в тени, но меня всё слышно",
    10: "звон в ушах, как будто колокол",
    11: "падаю вверх — и мне не холодно",
    12: "АНГЕЛ В ЧЁРНОМ, КРЫЛЬЯ В ДЫМЕ",
    13: "город спит — а мы на стиле",
    14: "холод в сердце, свет на коже",
    15: "никто на нас не похожий",
    16: "АНГЕЛ В ЧЁРНОМ, КРЫЛЬЯ В ДЫМЕ",
    17: "мы горим, но мы живые",
    18: "холод в сердце, свет на коже",
    19: "завтра будет то же самое… может",
}

mono = mix.mean(axis=1)
spf = SR // FPS
n_frames = int(DUR * FPS)
BINS = 48
window = np.hanning(8192)
edges = np.geomspace(30, 12000, BINS + 1)
freqs = np.fft.rfftfreq(8192, 1 / SR)
bin_idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BINS)]
smooth = np.zeros(BINS)

# per-frame kick envelope for flashes
kick_times = []
for bar in range(4, 22):
    for k in ([0, 1.75, 2.5] if bar % 2 == 0 else [0, 0.75, 2.5, 3.5]):
        kick_times.append(bar * BAR + k * BEAT)
kick_times = np.array(kick_times)

stars = rng.uniform(0, 1, (120, 3))

ff = subprocess.Popen(
    ["ffmpeg", "-y", "-loglevel", "error",
     "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
     "-i", wav_path, "-c:v", "libx264", "-preset", "medium", "-crf", "22",
     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest",
     "videos/angel_track.mp4"],
    stdin=subprocess.PIPE,
)

for fi in range(n_frames):
    t = fi / FPS
    bar = int(t // BAR)
    since = t - kick_times[kick_times <= t].max() if np.any(kick_times <= t) else 9
    flash = np.exp(-since / 0.08)

    i = fi * spf
    seg = mono[i : i + 8192]
    if len(seg) < 8192:
        seg = np.pad(seg, (0, 8192 - len(seg)))
    spec = np.abs(np.fft.rfft(seg * window))
    vals = np.array([spec[b].mean() if len(b) else 0 for b in bin_idx])
    vals = np.clip(np.log1p(vals) / 5.0, 0, 1)
    smooth = np.maximum(vals, smooth * 0.85)

    bg = int(10 + 40 * flash)
    img = Image.new("RGB", (W, H), (bg, 0, int(bg * 0.4)))
    d = ImageDraw.Draw(img)

    # drifting "snow"
    for x, y, s in stars:
        yy = (y + t * 0.03 * (0.5 + s)) % 1
        r = 1 + 2 * s
        c = int(120 + 135 * s)
        d.ellipse([x * W - r, yy * H - r, x * W + r, yy * H + r], fill=(c, c, c))

    # mirrored spectrum bars around the centre
    cx, base = W // 2, H - 90
    bw = (W // 2 - 40) // BINS
    for k, v in enumerate(smooth):
        h = int(v * 260)
        col = (255, int(40 + 180 * (1 - v)), int(90 + 120 * v))
        for sgn in (-1, 1):
            x0 = cx + sgn * (k * bw + 4)
            d.rectangle([min(x0, x0 + sgn * (bw - 3)), base - h,
                         max(x0, x0 + sgn * (bw - 3)), base], fill=col)

    # title / lyrics
    if bar < 4:
        a = min(t / 2, 1)
        txt = "АНГЕЛ В ДЫМУ"
        tw = d.textlength(txt, font=f_title)
        jitter = int(6 * flash + (4 if (fi // 3) % 7 == 0 else 0))
        d.text(((W - tw) / 2 - jitter, 220), txt, font=f_title, fill=(0, 220, 255))
        d.text(((W - tw) / 2 + jitter, 220), txt, font=f_title, fill=(255, 0, 90))
        d.text(((W - tw) / 2, 220), txt, font=f_title, fill=(int(255 * a),) * 3)
        sub = "original type beat · 150 bpm · F# minor"
        d.text(((W - d.textlength(sub, font=f_small)) / 2, 340), sub,
               font=f_small, fill=(200, 200, 200))
    else:
        for row, b in enumerate((bar - 1, bar)):
            if b in LYRICS and b >= 4:
                cur = b == bar
                txt = LYRICS[b]
                tw = d.textlength(txt, font=f_big)
                y = 170 + row * 80
                if cur:
                    j = int(5 * flash)
                    d.text(((W - tw) / 2 - j, y), txt, font=f_big, fill=(0, 200, 255))
                    d.text(((W - tw) / 2 + j, y), txt, font=f_big, fill=(255, 0, 90))
                    d.text(((W - tw) / 2, y), txt, font=f_big, fill=(255, 255, 255))
                else:
                    d.text(((W - tw) / 2, y), txt, font=f_big, fill=(110, 90, 110))
        label = "ХУК" if 12 <= bar < 20 else ("КУПЛЕТ" if bar < 12 else "АУТРО")
        d.text((40, 30), label, font=f_small, fill=(255, 0, 90))
    d.text((W - 150, 30), f"{int(t // 60)}:{int(t % 60):02d}", font=f_small, fill=(200, 200, 200))

    ff.stdin.write(img.tobytes())

ff.stdin.close()
ff.wait()
print("video -> videos/angel_track.mp4")
