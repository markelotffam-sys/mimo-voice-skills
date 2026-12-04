# -*- coding: utf-8 -*-
"""代码渲染介绍视频生成器模板（Pillow 画帧 + MiMo TTS 旁白）
复制本模板后，替换下方 SCENES 中的标题、要点、步骤与旁白即可生成新视频。
输出: frames/ 逐帧PNG + narration.wav + 时长信息，再由 ffmpeg 合成 MP4。
"""
import json
import os
import platform
import wave

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FPS = 24
ROOT = os.path.dirname(os.path.abspath(__file__))
FRAME_DIR = os.path.join(ROOT, "frames")
os.makedirs(FRAME_DIR, exist_ok=True)

BG = (15, 23, 42)
PANEL = (30, 41, 59)
FG = (248, 250, 252)
MUTED = (148, 163, 184)
ACCENT = (86, 140, 255)      # 飞书蓝
GOLD = (255, 203, 77)

def _pick_fonts():
    sys_name = platform.system()
    if sys_name == "Darwin":
        candidates = [
            ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/PingFang.ttc"),
            ("/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/STHeiti Light.ttc"),
        ]
    elif sys_name == "Windows":
        candidates = [
            ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc"),
            ("C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc"),
        ]
    else:
        candidates = [
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
            ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
             "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
        ]
    for bold_p, reg_p in candidates:
        if os.path.exists(bold_p) and os.path.exists(reg_p):
            return bold_p, reg_p
    return candidates[0]


F_BOLD, F_REG = _pick_fonts()

font_cache = {}
def font(path, size):
    key = (path, size)
    if key not in font_cache:
        font_cache[key] = ImageFont.truetype(path, size)
    return font_cache[key]

def mix(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))

# ---------------- 场景定义（复制后替换为你的主题与旁白） ----------------
# appear: 该元素在场景内第几秒开始淡入
SCENES = [
    dict(kind="title", dur_extra=1.2,
         narration="这里放你的项目主标题与一句话简介，控制在十到二十五字。",
         items=[
            (0.3, ("title", "你的项目名称")),
            (1.1, ("sub", "Project Subtitle / Tagline")),
            (1.9, ("ask", "一句话说明它解决什么问题")),
         ]),
    dict(kind="problem",
         narration="说明用户当前遇到的痛点，两到三条短句讲清楚为什么需要这个工具。",
         items=[
            (0.3, ("h", "痛点与背景")),
            (1.2, ("li", "现状痛点一：手动操作繁琐易出错")),
            (2.6, ("li", "现状痛点二：跨环境兼容问题多")),
            (4.2, ("root", "结论：需要一套自动化、可校验的流程")),
         ]),
    dict(kind="pipeline",
         narration="概括整体工作流：分四步依次执行，每一步都有校验。",
         items=[
            (0.3, ("h", "核心流程")),
            (1.0, ("slogan", "把复杂流程拆成清晰可控的四个阶段")),
            (2.6, ("pipe", None)),
         ]),
    dict(kind="step", num="01", name="步骤一",
         narration="介绍第一步做什么，以及关键设计亮点。",
         items=[
            (0.8, ("li", "要点 1：输入解析与预处理")),
            (2.2, ("li", "要点 2：自动处理常见边界情况")),
            (3.8, ("li", "要点 3：输出标准化中间产物")),
         ]),
    dict(kind="step", num="02", name="步骤二",
         narration="介绍第二步如何验证或执行核心操作。",
         items=[
            (0.8, ("li", "要点 1：自动校验结果完整性")),
            (2.2, ("li", "要点 2：失败立刻报错，不静默")),
            (3.6, ("check", "校验通过：0 误差")),
         ]),
    dict(kind="usage",
         narration="展示最简安装与运行命令，让观众一眼看懂怎么上手。",
         items=[
            (0.3, ("h", "快速上手")),
            (1.0, ("li", "安装依赖后，按顺序运行以下命令")),
            (2.4, ("cmd", "python step1.py <输入>")),
            (3.6, ("cmd", "python step2.py <输出>")),
         ]),
    dict(kind="end", dur_extra=1.6,
         narration="完整代码与文档都在仓库中，欢迎试用和反馈。",
         items=[
            (0.3, ("title", "你的项目名称")),
            (1.2, ("sub", "Windows / macOS 通用")),
            (2.2, ("url", "github.com/<owner>/<repo>")),
            (3.4, ("star", "欢迎 Star 支持 ★")),
         ]),
]

# ---------------- TTS（MiMo-V2.5-TTS） ----------------
VOICE = "冰糖"   # 中文女声；备选 "苏打"（中文男声）
STYLE = "声音明亮带点磁性，连贯自然，语速偏快，吐字干净利落，像一位熟练的科技区博主在给朋友介绍实用工具，节奏紧凑不拖沓。"


def _api_conf():
    """密钥与网关解析（本文件不含密钥）：
    Key : MIMO_API_KEY 环境变量 > ~/.config/mimo-tts/config.json > mimo_key.txt
    网关: MIMO_API_BASE 环境变量 > config.json > 官方默认"""
    base = os.environ.get("MIMO_API_BASE", "").strip().rstrip("/")
    key = os.environ.get("MIMO_API_KEY", "").strip()
    cfg = {}
    try:
        with open(os.path.expanduser("~/.config/mimo-tts/config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        pass
    base = base or str(cfg.get("api_base") or "").strip().rstrip("/") or "https://api.xiaomimimo.com/v1"
    if not key:
        key = str(cfg.get("api_key") or "").strip()
    if not key:
        try:
            with open(os.path.expanduser("~/.config/mimo-tts/mimo_key.txt"), encoding="utf-8") as f:
                key = f.read().strip()
        except OSError:
            key = ""
    if not key:
        raise SystemExit("❌ 找不到 API Key：请先运行 mimo-voice 的 setup.py 完成配置")
    return base + "/chat/completions", key

def tts(text, wav_path):
    import base64
    import json
    import urllib.request
    url, key = _api_conf()
    body = {
        "model": "mimo-v2.5-tts",
        "messages": [
            {"role": "user", "content": STYLE},
            {"role": "assistant", "content": text},
        ],
        "audio": {"format": "wav", "voice": VOICE},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.load(r)
    audio = base64.b64decode(d["choices"][0]["message"]["audio"]["data"])
    with open(wav_path, "wb") as f:
        f.write(audio)

def wav_duration(path):
    with wave.open(path, "rb") as w:
        return w.getnframes() / w.getframerate()

# ---------------- 绘制 ----------------
def fade_text(draw, xy, text, fnt, color, alpha, anchor=None):
    alpha = max(0.0, min(1.0, alpha))
    c = mix(BG, color, alpha)
    draw.text(xy, text, font=fnt, fill=c, anchor=anchor)

def render_frame(scene, t, gtime, gtotal):
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    kind = scene["kind"]

    # 底部进度条
    draw.rectangle([0, H - 8, int(W * gtime / gtotal), H], fill=ACCENT)

    def A(appear):
        return (t - appear) / 0.45

    def clamp01(v):
        return max(0.0, min(1.0, v))

    if kind == "title":
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "title":
                fade_text(draw, (W // 2, 380), txt, font(F_BOLD, 84), FG, a, anchor="mm")
            elif k == "sub":
                fade_text(draw, (W // 2, 500), txt, font(F_REG, 40), ACCENT, a, anchor="mm")
            elif k == "ask":
                fade_text(draw, (W // 2, 640), txt, font(F_REG, 48), MUTED, a, anchor="mm")

    elif kind == "problem":
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "h":
                fade_text(draw, (160, 160), txt, font(F_BOLD, 72), FG, a)
                if a > 0:
                    draw.line([160, 280, 160 + int(320 * clamp01(a)), 280], fill=ACCENT, width=6)
            elif k == "li":
                fade_text(draw, (200, 380 + scene["items"].index((appear, (k, txt))) * 130),
                          "•", font(F_BOLD, 48), ACCENT, a)
                fade_text(draw, (270, 380 + scene["items"].index((appear, (k, txt))) * 130),
                          txt, font(F_REG, 48), FG, a)
            elif k == "root":
                yy = 800
                if a > 0:
                    draw.rectangle([160, yy - 30, 160 + int(1600 * min(1, a)), yy + 70],
                                   fill=mix(BG, PANEL, a))
                fade_text(draw, (200, yy), txt, font(F_REG, 42), GOLD, a)

    elif kind == "pipeline":
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "h":
                fade_text(draw, (W // 2, 170), txt, font(F_BOLD, 72), FG, a, anchor="mm")
            elif k == "slogan":
                fade_text(draw, (W // 2, 320), txt, font(F_REG, 46), MUTED, a, anchor="mm")
            elif k == "pipe":
                labels = ["导出", "清洗", "写入", "校验"]
                bw, bh, gap = 280, 150, 120
                total = len(labels) * bw + (len(labels) - 1) * gap
                x0 = (W - total) // 2
                for i, lab in enumerate(labels):
                    la = A(appear + i * 0.7)
                    x = x0 + i * (bw + gap)
                    y = 480
                    box_c = mix(BG, ACCENT, la)
                    draw.rounded_rectangle([x, y, x + bw, y + bh], radius=18,
                                           outline=box_c, width=4, fill=mix(BG, PANEL, la))
                    fade_text(draw, (x + bw // 2, y + bh // 2), lab,
                              font(F_BOLD, 52), FG, la, anchor="mm")
                    if i < len(labels) - 1:
                        ax = x + bw + 20
                        aa = A(appear + (i + 1) * 0.7 - 0.3)
                        draw.polygon([(ax, y + bh // 2 - 18), (ax + 60, y + bh // 2),
                                      (ax, y + bh // 2 + 18)],
                                     fill=mix(BG, MUTED, aa))
                fade_text(draw, (W // 2, 780), "每一步都有校验，失败即报错，不静默",
                          font(F_REG, 40), MUTED, A(appear + 3.2), anchor="mm")

    elif kind == "step":
        num, name = scene["num"], scene["name"]
        fade_text(draw, (160, 130), num, font(F_BOLD, 150), ACCENT, A(0.1))
        fade_text(draw, (420, 190), name, font(F_BOLD, 88), FG, A(0.25))
        la_line = clamp01(A(0.5))
        if la_line > 0:
            draw.line([160, 330, 160 + int(1500 * la_line), 330], fill=PANEL, width=5)
        for i, (appear, (k, txt)) in enumerate(scene["items"]):
            a = A(appear)
            y = 430 + i * 130
            if k == "check":
                if a > 0:
                    draw.rounded_rectangle([190, y - 22, 190 + int(900 * min(1, a)), y + 72],
                                           radius=14, fill=mix(BG, PANEL, a))
                fade_text(draw, (230, y), "√", font(F_BOLD, 52), (94, 222, 155), a)
                fade_text(draw, (310, y + 4), txt, font(F_REG, 48), (94, 222, 155), a)
            else:
                fade_text(draw, (220, y), "•", font(F_BOLD, 52), ACCENT, a)
                fade_text(draw, (300, y + 4), txt, font(F_REG, 48), FG, a)

    elif kind == "usage":
        cmds = [it for it in scene["items"] if it[1][0] == "cmd"]
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "h":
                fade_text(draw, (160, 160), txt, font(F_BOLD, 72), FG, a)
                if a > 0:
                    draw.line([160, 280, 160 + int(320 * clamp01(a)), 280], fill=ACCENT, width=6)
            elif k == "li":
                fade_text(draw, (220, 370), "•", font(F_BOLD, 52), ACCENT, a)
                fade_text(draw, (300, 374), txt, font(F_REG, 48), FG, a)
            elif k == "cmd":
                i = cmds.index((appear, (k, txt)))
                y = 500 + i * 112
                if a > 0:
                    draw.rounded_rectangle([220, y - 14, 220 + int(1480 * min(1, a)), y + 74],
                                           radius=12, fill=mix(BG, PANEL, a))
                fade_text(draw, (260, y + 6), "$ " + txt, font(F_REG, 38), (125, 211, 252), a)

    elif kind == "end":
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "title":
                fade_text(draw, (W // 2, 300), txt, font(F_BOLD, 76), FG, a, anchor="mm")
            elif k == "sub":
                fade_text(draw, (W // 2, 430), txt, font(F_REG, 42), MUTED, a, anchor="mm")
            elif k == "url":
                if a > 0:
                    draw.rounded_rectangle([W // 2 - 690, 530, W // 2 + 690, 640],
                                           radius=16, outline=mix(BG, ACCENT, a), width=3)
                fade_text(draw, (W // 2, 585), txt, font(F_REG, 44), ACCENT, a, anchor="mm")
            elif k == "star":
                fade_text(draw, (W // 2, 760), txt, font(F_BOLD, 52), GOLD, a, anchor="mm")

    return img

# ---------------- 主流程 ----------------
def main():
    print("== 1/3 生成旁白 ==")
    scene_info = []  # (n_frames, wav_path, pad_to_len)
    for i, sc in enumerate(SCENES):
        wav = os.path.join(ROOT, f"scene_{i:02d}.wav")
        tts(sc["narration"], wav)
        d = wav_duration(wav)
        # 场景时长 = 0.35 前导 + 旁白 + 0.55 收尾 + 场景额外静默
        total = 0.35 + d + 0.55 + sc.get("dur_extra", 0)
        n_frames = round(total * FPS)
        scene_info.append((n_frames, wav, 0.35, d))
        print(f"  scene {i:02d} [{sc['kind']}] 旁白 {d:.1f}s → 场景 {n_frames/FPS:.1f}s")

    gtotal = sum(x[0] for x in scene_info) / FPS

    print("== 2/3 渲染帧 ==")
    # 清理旧残留帧，避免缩短视频时长后旧尾部 PNG 混入新 MP4
    for old_name in os.listdir(FRAME_DIR):
        if old_name.lower().endswith(".png"):
            try:
                os.remove(os.path.join(FRAME_DIR, old_name))
            except OSError:
                pass
    frame_idx = 0
    for i, (n_frames, wav, lead, d) in enumerate(scene_info):
        sc = SCENES[i]
        for f in range(n_frames):
            t = f / FPS
            gtime = frame_idx / FPS
            img = render_frame(sc, t, gtime, gtotal)
            img.save(os.path.join(FRAME_DIR, f"{frame_idx:05d}.png"))
            frame_idx += 1
        print(f"  scene {i:02d} 完成 ({n_frames} 帧)")
    print(f"  总帧数 {frame_idx}, 总时长 {gtotal:.1f}s")

    print("== 3/3 合成旁白音轨 ==")
    with wave.open(scene_info[0][1], "rb") as w0:
        params = w0.getparams()
    frame_unit = b"\x00" * (params.sampwidth * params.nchannels)
    out_wav = os.path.join(ROOT, "narration.wav")
    with wave.open(out_wav, "wb") as out:
        out.setnchannels(params.nchannels)
        out.setsampwidth(params.sampwidth)
        out.setframerate(params.framerate)
        silence = frame_unit * int(params.framerate * 0.35)
        for i, (n_frames, wav, lead, d) in enumerate(scene_info):
            scene_len = n_frames / FPS
            out.writeframes(silence)
            with wave.open(wav, "rb") as w:
                out.writeframes(w.readframes(w.getnframes()))
            used = 0.35 + d
            pad_s = scene_len - used
            out.writeframes(frame_unit * int(params.framerate * max(0, pad_s)))
    # 补齐总长
    with wave.open(out_wav, "rb") as w:
        got = w.getnframes() / w.getframerate()
    need = frame_idx / FPS - got
    if need > 0.01:
        with wave.open(out_wav, "rb") as w:
            p = w.getparams()
            data = w.readframes(w.getnframes())
        unit = b"\x00" * (p.sampwidth * p.nchannels)
        with wave.open(out_wav, "wb") as w:
            w.setnchannels(p.nchannels)
            w.setsampwidth(p.sampwidth)
            w.setframerate(p.framerate)
            w.writeframes(data + unit * int(p.framerate * need))

    print(f"DONE frames={frame_idx} total={gtotal:.2f}s")
    print("提示：ffmpeg 合成 MP4 并确认成片无误后，请及时删除 frames/ 目录及临时 scene_*.wav 以释放磁盘空间。")

if __name__ == "__main__":
    main()
