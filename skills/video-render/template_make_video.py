# -*- coding: utf-8 -*-
"""代码渲染介绍视频生成器模板（Pillow 画帧 + MiMo TTS 旁白）
复制本模板后，替换下方 SCENES 中的标题、要点、步骤与旁白即可生成新视频。
输出: frames/ 逐帧PNG + narration.wav + 时长信息，再由 ffmpeg 合成 MP4。
"""
import json
import os
import platform
import sys
import wave

from PIL import Image, ImageDraw, ImageFont

# Windows GBK 控制台打印 ❌/✅ 会 UnicodeEncodeError（12-09 全量复审）：无论调用方
# shell 有没有设 PYTHONUTF8=1，进程内先把 stdout/stderr 收成 UTF-8（失败不影响主流程）
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

W, H = 1920, 1080
FPS = 24
ROOT = os.path.dirname(os.path.abspath(__file__))
FRAME_DIR = os.path.join(ROOT, "frames")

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
        # 字体目录跟 %WINDIR% 走（12-09 全量复审）：写死 C:/Windows 在 Windows 装到
        # 别的盘/目录的机器上会全落空；WINDIR 缺失时用 SystemRoot 别名兜底
        windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or "C:/Windows"
        fdir = os.path.join(windir, "Fonts")
        candidates = [
            (os.path.join(fdir, "msyhbd.ttc"), os.path.join(fdir, "msyh.ttc")),
            (os.path.join(fdir, "simhei.ttf"), os.path.join(fdir, "simsun.ttc")),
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
    # 全都没命中不 `return candidates[0]` 假装成功（12-09 全量复审）：旧版把不存在的
    # 路径当结果，到 font() 才炸「cannot open resource」裸 OSError，看不出是缺字体；
    # 返回 None 哨兵，font() 首次使用时给安装指引（导入不掀桌，测试可先 import 再跳过）
    return None, None


F_BOLD, F_REG = _pick_fonts()

font_cache = {}
def font(path, size):
    if path is None:
        raise SystemExit("❌ 找不到中文字体，请先安装：Windows=微软雅黑（msyh）、"
                         "macOS=苹方（PingFang）或 STHeiti、Linux=Noto Sans CJK / 文泉驿，"
                         "装完重跑")
    key = (path, size)
    if key not in font_cache:
        try:
            font_cache[key] = ImageFont.truetype(path, size)
        except OSError:
            raise SystemExit(f"❌ 中文字体加载失败：{path}\n   请确认字体文件完整（或改用其他中文字体）")
    return font_cache[key]

def mix(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))

# ---------------- 场景定义（复制后替换为你的主题与旁白） ----------------
# appear: 该元素在场景内第几秒开始淡入
# pipeline 场景：阶段名写进 ("pipe", [...]) 的列表、底部注脚写 note=（渲染分支不再
# 硬编码，12-09 全量复审）；li/阶段多了布局自动收紧行距缩方框，不出画、不用改坐标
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
         note="每一步都有校验，失败即报错，不静默",
         items=[
            (0.3, ("h", "核心流程")),
            (1.0, ("slogan", "把复杂流程拆成清晰可控的四个阶段")),
            (2.6, ("pipe", ["导出", "清洗", "写入", "校验"])),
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
        with open(os.path.expanduser("~/.config/mimo-tts/config.json"), encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except Exception:
        pass
    if not isinstance(cfg, dict):
        # config.json 被手改成数组/字符串时 .get 会 AttributeError（12-09 全量复审）：
        # 按「没配」走环境变量/Key 文件兜底，别掀桌
        cfg = {}
    base = base or str(cfg.get("api_base") or "").strip().rstrip("/") or "https://api.xiaomimimo.com/v1"
    if not key:
        key = str(cfg.get("api_key") or "").strip()
    if not key:
        try:
            with open(os.path.expanduser("~/.config/mimo-tts/mimo_key.txt"), encoding="utf-8-sig") as f:
                key = f.read().strip()
        except OSError:
            key = ""
    if not key:
        raise SystemExit("❌ 找不到 API Key：请先运行 mimo-voice 的 setup.py 完成配置")
    if any(c in key for c in "\r\n\x00"):
        # CRLF/NUL 混进 Key 会拼出非法 Authorization 头（\r\n 即头注入）（12-09 全量
        # 复审）：http.client 的 ValueError 会把请求头原文拼进报错、Key 随之漏出——
        # 在源头拦下，与 mimo-voice/tts.py「禁止打印 Key」同口径
        raise SystemExit("❌ API Key 含换行/NUL 字符（疑似粘贴进了多余内容），请重新复制")
    return base + "/chat/completions", key

def _scrub(msg, key):
    """报错文案里的 Key 抹掉（禁止打印 Key，DeepSeek L5）：网关/代理的错误回显
    可能把 Authorization 头原样吐回来，ValueError 之外的分支同样要过这道——
    命中 Key 原文或 bearer/header 语境就整段收掉，与 mimo-voice/tts.py 同口径。"""
    s = str(msg)
    if (key and key in s) or "bearer" in s.lower() or "header" in s.lower():
        return "（错误详情疑似含 API Key，已省略）"
    return s


def tts(text, wav_path):
    import base64
    import http.client
    import urllib.error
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
    try:
        # ensure_ascii=True（同 mimo-voice/tts.py 口径）：body 里的孤立代理字符在
        # ensure_ascii=False 下 encode("utf-8") 抛 UnicodeEncodeError，会被下面的
        # except 误报成「Key 编码问题」；转义后 body 只含 ASCII，报错才对得上
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=True).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except (OSError, ValueError, http.client.HTTPException):
            detail = "（响应体读取失败）"
        raise SystemExit(f"❌ API 请求失败 HTTP {e.code}：{_scrub(detail, key)}")
    except urllib.error.URLError as e:
        raise SystemExit(f"❌ 网络错误：{_scrub(e.reason, key)}")
    except ValueError as e:  # 含 UnicodeEncodeError（Key/URL 含中文）与非法请求头
        # 某些 ValueError（如 http.client 拒绝非法请求头）会把请求头原文拼进报错，
        # 而 Bearer 里就是 Key——命中就把详情收掉（同 mimo-voice/tts.py，禁止打印 Key）
        raise SystemExit(f"❌ 请求构造失败（Key/网关地址疑似含中文、换行或缺协议头）：{_scrub(e, key)}")
    except OSError as e:  # 含 TimeoutError / 断流
        raise SystemExit(f"❌ 网络读取失败：{_scrub(e, key)}")
    try:
        d = json.loads(raw.decode("utf-8-sig", "replace"))
    except (ValueError, TypeError):
        # HTTP 200 但不是 JSON（代理错误页/网关页面）：给前 300 字而不是裸 traceback
        raise SystemExit(f"❌ API 返回的不是 JSON（前 300 字）：{_scrub(raw[:300], key)!r}")
    try:
        audio = base64.b64decode(d["choices"][0]["message"]["audio"]["data"])
    except (KeyError, IndexError, TypeError):
        raise SystemExit(f"❌ API 返回缺少音频数据：{_scrub(json.dumps(d, ensure_ascii=False)[:300], key)}")
    except ValueError as e:  # base64 解码失败（binascii.Error 是 ValueError 子类）
        raise SystemExit(f"❌ 返回的音频数据不是合法 base64：{e}")
    try:
        with open(wav_path, "wb") as f:
            f.write(audio)
    except OSError as e:
        raise SystemExit(f"❌ 音频文件写入失败 {wav_path}：{e}")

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
        # y 按 li 序号递推、结论框跟在最后一条 li 后落位（12-09 全量复审）：旧版拿
        # items 全表下标 *130 定 y，中间插一条非 li 元素就错位、li 多于两条直接压到
        # 结论框上；.index() 重复元素还会取错序号
        n_li = sum(1 for it in scene["items"] if it[1][0] == "li")
        # 行距自动收紧（DeepSeek L4）：结论框跟最后一条 li 下推，li 多时按剩余空间
        # 缩行距，结论框不出画（1080 高、底部留 80）；≤3 条维持 130 原布局不变
        li_sp = 130
        if n_li > 1 and 380 + (n_li - 1) * 130 + 290 + 80 > H:
            li_sp = max(60, (H - 380 - 290 - 80) // (n_li - 1))
        li_idx = -1
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "h":
                fade_text(draw, (160, 160), txt, font(F_BOLD, 72), FG, a)
                if a > 0:
                    draw.line([160, 280, 160 + int(320 * clamp01(a)), 280], fill=ACCENT, width=6)
            elif k == "li":
                li_idx += 1
                y = 380 + li_idx * li_sp
                fade_text(draw, (200, y), "•", font(F_BOLD, 48), ACCENT, a)
                fade_text(draw, (270, y), txt, font(F_REG, 48), FG, a)
            elif k == "root":
                yy = min(380 + max(n_li - 1, 0) * li_sp + 290, H - 110)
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
                # 阶段名与底部注脚来自 SCENES（12-09 全量复审）：旧版在渲染分支硬编码
                # ["导出","清洗","写入","校验"] 与注脚文案，模板改主题忘了改这里就图文不符
                labels = txt or []
                bw, bh, gap = 280, 150, 120
                total = len(labels) * bw + max(len(labels) - 1, 0) * gap
                if total > W - 80:
                    # 阶段太多等比缩到画布内（DeepSeek L4）：6 个阶段旧版 total=2280
                    # 直接画出画布、静默裁切
                    scale = (W - 80) / total
                    bw, gap = int(bw * scale), int(gap * scale)
                    total = len(labels) * bw + max(len(labels) - 1, 0) * gap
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
                if scene.get("note"):
                    fade_text(draw, (W // 2, 780), scene["note"],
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
        # y 递推同 problem（12-09 全量复审）：旧版所有 li 固定画在 y=370，两条以上
        # 直接叠印；命令块起点跟在最后一条 li 后动态落位，.index() 重复元素取错序号
        # 也一并消掉
        n_li = sum(1 for it in scene["items"] if it[1][0] == "li")
        n_cmd = sum(1 for it in scene["items"] if it[1][0] == "cmd")
        # 行距自动收紧（DeepSeek L4）：li+cmd 总行超出画布就缩行距，命令框不出画；
        # 典型两三条 li+两条 cmd 总行不超 630px，维持 90/112 原布局不变
        li_sp, cmd_sp = 90, 112
        if n_li * 90 + n_cmd * 112 > H - 370 - 80:
            li_sp = max(50, (H - 370 - 80) // max(n_li + n_cmd, 1))
            cmd_sp = max(70, li_sp + 22)
        li_idx = -1
        cmd_idx = -1
        for appear, (k, txt) in scene["items"]:
            a = A(appear)
            if k == "h":
                fade_text(draw, (160, 160), txt, font(F_BOLD, 72), FG, a)
                if a > 0:
                    draw.line([160, 280, 160 + int(320 * clamp01(a)), 280], fill=ACCENT, width=6)
            elif k == "li":
                li_idx += 1
                y = 370 + li_idx * li_sp
                fade_text(draw, (220, y), "•", font(F_BOLD, 52), ACCENT, a)
                fade_text(draw, (300, y + 4), txt, font(F_REG, 48), FG, a)
            elif k == "cmd":
                cmd_idx += 1
                y = 370 + n_li * li_sp + 40 + cmd_idx * cmd_sp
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
    # frames/ 只在真跑渲染时才建（12-09 全量复审）：原来在模块级 makedirs，测试 import
    # 模板就会在仓库里留下 frames/ 目录
    os.makedirs(FRAME_DIR, exist_ok=True)
    if not SCENES:
        raise SystemExit("❌ SCENES 为空：至少要有一个场景")
    # 字体预检（DeepSeek L4）：缺字体/字体坏的报错提前到 1/3 TTS 合成之前——
    # 否则全量旁白烧完 API 调用才在 2/3 渲染掀桌，白烧钱白等
    font(F_REG, 12)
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
                # 各场景 WAV 参数必须与首场景一致（12-09 全量复审）：网关可能对不同
                # 句子返回不同采样率/声道，直接首尾拼会静默变速变调——先对表，不一致
                # 就点名报错，别出一条听感诡异的成片
                if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != \
                        (params.nchannels, params.sampwidth, params.framerate):
                    raise SystemExit(f"❌ scene {i:02d} 音频参数与首个场景不一致"
                                     f"（{(w.getnchannels(), w.getsampwidth(), w.getframerate())}"
                                     f" vs {(params.nchannels, params.sampwidth, params.framerate)}），"
                                     "无法拼接")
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
