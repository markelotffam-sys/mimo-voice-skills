#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MiMo TTS —— 文本转语音（MiMo-V2.5-TTS）

用法：
    python tts.py '要朗读的文本' -o out.wav
    python tts.py --file 长文本.txt -o out.wav --play
    python tts.py '文本' --voice 苏打 --style 沉稳
    python tts.py --list          # 查看音色与风格预设
    python tts.py --clean         # 清理旧音频

文本参数用单引号包（双引号会让 shell 先展开 $()、反引号——与 SKILL.md 安全规则
一致）；含单引号/美元符/反引号的文本写临时 txt 走 --file。
"""
import argparse
import base64
import http.client
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import ConfigError, denied_path, get_api_base, get_api_key, get_pref

MODEL = "mimo-v2.5-tts"
VOICES = {"冰糖": "中文女声（默认）", "茉莉": "中文女声", "苏打": "中文男声", "白桦": "中文男声"}
PRESETS = {
    "解说": "声音明亮带点磁性，连贯自然，语速偏快，吐字干净利落，像一位熟练的科技区博主在给朋友介绍实用工具，节奏紧凑不拖沓。",
    "沉稳": "沉稳清晰的解说风格，语速适中，吐字清楚，有亲和力，娓娓道来。",
    "温柔": "温柔治愈的声音，语速舒缓，语气温柔自然，让人放松。",
    "活泼": "活泼轻快，语调上扬，充满活力，像在和朋友分享好消息。",
    "新闻": "标准新闻播报腔，字正腔圆，语速中等偏快，客观正式。",
}
DEFAULT_STYLE = "解说"
OUT_DIR = os.path.expanduser("~/tts-output")

PRUNE_DAYS = 3
PRUNE_MAX_FILES = 30
PRUNE_MAX_TOTAL_MB = 100


def _wav_name():
    """默认 wav 名带毫秒+PID：两个并发 tts/speak_bg 同毫秒不互相覆盖（对齐 asr._wav_name）"""
    ms = int(time.time() * 1000) % 1000
    return f"tts_{time.strftime('%Y%m%d_%H%M%S')}_{ms:03d}_{os.getpid() % 10000:04d}.wav"


def _pref_str(name):
    """config.json 偏好必须是非空字符串才算（null/数字/空白串都回退默认）"""
    v = get_pref(name)
    return v.strip() if isinstance(v, str) and v.strip() else None


def synth(text, out_path, voice=None, style=None):
    # 写口也要挡敏感/网络路径（第十八轮 DS 硬1）：`-o \\attacker\share\x.wav` 过得了
    # .wav 后缀检查，islink/makedirs/mkstemp 一碰文件系统就把 NTLM 凭据送给远端。
    # denied_path 的 UNC/设备/扩展命名空间判定是纯字符串级（realpath 之前就拦），
    # 不触发任何 fs 操作；本地敏感路径（~/.ssh/x.wav 之类）同拒，与 --file 读面
    # 共用同一套名单
    if denied_path(out_path):
        raise SystemExit(f"❌ 拒绝写入敏感/网络路径：{out_path}")
    # 符号链接/非普通文件拒绝（第九轮 DS 小8）：open 会跟着链接写穿到目标
    # （x.wav → settings.json）；放在最前面，别等 API 调完才发现写不了。
    # 临时文件 + os.replace 换的是目录项，链接/硬链接的指向文件也不会被写穿。
    if os.path.islink(out_path):
        raise SystemExit(f"❌ 输出路径是符号链接，拒绝写入：{out_path}")
    if os.path.exists(out_path) and not os.path.isfile(out_path):
        raise SystemExit(f"❌ 输出路径不是普通文件，拒绝写入：{out_path}")
    # config.json 里 voice 为 null/""/非字符串时不能被当有效值
    voice = (voice.strip() if isinstance(voice, str) and voice.strip() else None) \
        or _pref_str("voice") or "冰糖"
    style = (style.strip() if isinstance(style, str) and style.strip() else None) \
        or _pref_str("style")  # --style 未给时读 config.json 偏好
    preset = PRESETS.get(style) if isinstance(style, str) else None
    style_text = preset or style or PRESETS[DEFAULT_STYLE]
    body = {
        "model": MODEL,
        "messages": [
            {"role": "user", "content": style_text},
            {"role": "assistant", "content": text},
        ],
        "audio": {"format": "wav", "voice": voice},
    }
    base = get_api_base()  # ConfigError 原样上抛（调用方有专门处理）
    key = get_api_key()
    try:
        # Request 构造就要解析协议头：缺 http:// 时它自己就抛 ValueError，
        # 必须在 try 里，否则下面的 except ValueError 是死代码（2026-12-08 Neon 复审）
        req = urllib.request.Request(
            base + "/chat/completions",
            # ensure_ascii=True（第十七轮 DS 小2）：body 里的孤立代理字符（\udcff 等）
            # 在 ensure_ascii=False 下 encode("utf-8") 抛 UnicodeEncodeError，会被下面
            # 的 except 误报成「API Key 含非 Latin-1」；转义后 body 只含 ASCII，
            # 这个 except 的 UnicodeEncodeError 只剩 Key 编码一种来源，报错才对得上
            data=json.dumps(body, ensure_ascii=True).encode("utf-8"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except (OSError, ValueError, http.client.HTTPException):
            # 响应体截断/断流时 e.read() 自己抛异常，兄弟 except 接不住（第二十一轮
            # DS 小6）：详情读不到给占位，HTTP 状态码仍然报出来
            detail = "（错误响应体读取失败）"
        # 错误回显可能把 Authorization 头/Key 原样吐回来（12-09 DeepSeek L5）：
        # 与 ValueError 分支同口径收掉，禁止打印 Key 的承诺覆盖所有分支
        if (key and key in detail) or "bearer" in detail.lower() or "header" in detail.lower():
            detail = "（错误详情疑似含 API Key，已省略）"
        hint = ""
        if e.code == 401:
            hint = "\n   → Key 无效或网关不匹配：检查 setup.py 里配置的 Key 与网关"
        raise SystemExit(f"❌ API 请求失败 HTTP {e.code}：{detail}{hint}")
    except urllib.error.URLError as e:
        reason = str(e.reason)
        if (key and key in reason) or "bearer" in reason.lower() or "header" in reason.lower():
            reason = "（错误详情疑似含 API Key，已省略）"
        raise SystemExit(f"❌ 网络错误：{reason}")
    except UnicodeEncodeError as e:  # 必须在 ValueError 前
        # Key 含中文时 Bearer 头编码失败；网关地址含非 ASCII 时 URL 编码失败是同一
        # 异常——分开报（第二十一轮 DS 小7）：错怪 Key 会把用户带去改 Key。
        # 阈值 255 不是 127（第二十二轮 Neon 小4）：http.client 的头按 Latin-1
        # 编码，é（ord 233）这类合法 Latin-1 字符不是 Key 的锅；>255（中文/乱码）
        # 才归 Key，否则归因网关 URL（URL 纯 ASCII）。与 asr.py 同口径
        if any(ord(c) > 255 for c in (key or "")):
            raise SystemExit(f"❌ API Key 含非 Latin-1 字符（疑似粘贴进了中文/乱码）：{e}")
        raise SystemExit(f"❌ 网关地址含非 ASCII 字符（api_base 疑似带中文/空格）：{e}")
    except http.client.HTTPException as e:  # IncompleteRead/BadStatusLine 不是 OSError 子类
        raise SystemExit(f"❌ HTTP 响应异常：{e}")
    except ValueError as e:  # api_base 缺协议头时 Request/urlopen 抛 unknown url type
        # 某些 ValueError（如 http.client 拒绝非法请求头）会把请求头原文拼进报错，
        # 而 Bearer 里就是 Key——命中就把详情收掉（第七轮 DS 意见，禁止打印 Key）。
        # repr() 转义过的 Key 原文匹配不上，故再看 Bearer/header 字样兜底（第八轮 Neon 小6）
        msg = str(e)
        if (key and key in msg) or "bearer" in msg.lower() or "header" in msg.lower():
            msg = "（错误详情疑似含 API Key，已省略）"
        raise SystemExit(f"❌ 网关地址无效（api_base 疑似缺 http:// 前缀）：{msg}")
    except OSError as e:  # 含 TimeoutError / 断流
        raise SystemExit(f"❌ 网络读取失败：{e}")
    try:
        d = json.loads(raw.decode("utf-8-sig", "replace"))
    except (ValueError, TypeError):
        # HTTP 200 但不是 JSON（代理错误页/网关页面）：给前 300 字而不是裸 traceback
        raise SystemExit(f"❌ API 返回的不是 JSON（前 300 字）：{raw[:300]!r}")
    try:
        b64 = d["choices"][0]["message"]["audio"]["data"]
    except (KeyError, IndexError, TypeError):
        raise SystemExit(f"❌ API 返回缺少音频数据：{json.dumps(d, ensure_ascii=False)[:300]}")
    try:
        audio = base64.b64decode(b64)
    except (ValueError, TypeError) as e:
        raise SystemExit(f"❌ 返回的音频数据不是合法 base64：{e}")
    # 先内存校验、后落盘（第九轮 Neon 硬1/MiMo 硬1）：坏 wav 绝不碰目标文件——
    # 上一版先写后验，created 只挡了事后删除，目标已被截断覆写成坏字节。
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate = w.getframerate()
            if not rate:
                raise wave.Error("采样率为 0")
            if not w.getnframes():
                # 采样率合法但 0 帧的 wav 会被当成功落盘、「已播放」却无声
                # （第十七轮 DS 小3）：与 0 采样率同按坏音频拒
                raise wave.Error("音频为空（0 帧）")
            dur = w.getnframes() / rate
    except (wave.Error, EOFError) as e:
        raise SystemExit(f"❌ 返回的音频数据不是合法 wav（{e}）：请检查网关是否为 MiMo TTS")
    tmp_out = None
    try:
        d_out = os.path.dirname(os.path.abspath(out_path)) or "."
        os.makedirs(d_out, exist_ok=True)
        # mkstemp 随机名+O_EXCL：预置同名符号链接不能再写穿（第十三轮 MiMo 小1，
        # 对齐本函数开头的 islink 防护口径）
        fd, tmp_out = tempfile.mkstemp(prefix=os.path.basename(out_path) + ".",
                                       suffix=".tmppart", dir=d_out)
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        os.replace(tmp_out, out_path)  # 原子替换：目标原内容只在这一刻被换掉
    except OSError as e:  # -o 指向不可写路径：给一句人话，别裸 traceback（DS 第五轮）
        if tmp_out:
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        raise SystemExit(f"❌ 无法写入输出文件 {out_path}：{e}")
    except BaseException:
        # KeyboardInterrupt 等非 OSError 也要清 .tmppart（第二十一轮 Neon 小4）：
        # 只在 OSError 里清会把残件留在输出目录，与 asr/setup 的 BaseException
        # 清理口径对齐；照常向上抛不吞
        if tmp_out:
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        raise
    return dur


def _find_ffplay():
    import glob as _glob
    p = shutil.which("ffplay")
    if p:
        return p
    if sys.platform == "win32":
        hits = _glob.glob(os.path.join(
            os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
            "Gyan.FFmpeg_*", "ffmpeg-*", "bin", "ffplay.exe"))
        if hits:
            return hits[0]
    return None


def play(path):
    """后台静默播放。首选 ffplay（-nodisp 无窗口）；兜底 SoundPlayer/afplay。
    返回是否真的拉起播放器（调用方据此决定打不打「已播放」）。
    注意：SoundPlayer.PlaySync() 在隐藏窗口下会挂死，禁止使用。"""
    path = os.path.abspath(path)
    # 分离进程本身没有控制台；ffplay 是控制台程序，不加 CREATE_NO_WINDOW 会新开一个黑窗
    no_window = 0x08000000 if sys.platform == "win32" else 0

    def _popen(args, **kw):
        # 播放器在 which 与 Popen 之间消失/起不来时别裸 traceback（第六轮 Neon 意见）：
        # 返回 False 让调用方落下一个兜底，全都失败才报「未播放」
        try:
            subprocess.Popen(args, **kw)
            return True
        except OSError:
            return False

    ff = _find_ffplay()
    if ff and _popen([ff, "-nodisp", "-autoexit", "-loglevel", "quiet", path],
                     stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=no_window,
                     start_new_session=(sys.platform != "win32")):
        return True
    if sys.platform == "win32":
        try:
            with wave.open(path) as w:
                dur = w.getnframes() / w.getframerate()
        except (OSError, EOFError, wave.Error, ZeroDivisionError):
            # wav 读不出时长（被占用/丢失/采样率 0）：跳过 SoundPlayer 兜底继续往下，
            # 别裸 traceback——play() 约定只返回 bool（第十三轮 Neon 小3）
            dur = None
        if dur is not None:
            # 通过环境变量传递路径：PowerShell -Command 会拼接后续参数而不是填充 $args[0]，
            # 用环境变量可彻底避免空格/中文/引号等路径解析问题。
            env = os.environ.copy()
            env["MIMO_PLAY_WAV"] = path
            # Load() 先同步加载完再 Play+计时（12-09 全量复审）：Play 的加载是异步的，
            # 低配机/大 wav 下加载耗时超 2 秒余量就把尾音掐掉；PlaySync 在隐藏窗口
            # 会挂死（见函数 docstring），仍走 Play+Sleep，只把加载挪到计时之前
            ps = ("$p = New-Object System.Media.SoundPlayer $env:MIMO_PLAY_WAV; $p.Load(); "
                  "$p.Play(); "
                  f"Start-Sleep -Seconds {int(dur) + 2}")
            if _popen(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                    env=env, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=no_window):
                return True
    if platform.system() == "Darwin":
        if _popen(["afplay", path],
                  stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                  start_new_session=True):
            return True
    if shutil.which("aplay") and _popen(["aplay", "-q", path],
                                        stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=(sys.platform != "win32")):
        return True
    print("⚠️ 未找到可用播放器（ffplay/SoundPlayer/afplay/aplay）：wav 已生成但未播放，"
          "请安装 ffmpeg 后重试", file=sys.stderr)
    return False


def _same_file(a, b):
    """samefile 判同文件（含硬链接/Unicode 形态差异）；任一路径失效时退回 False，
    由 realpath 字符串比对兜底（第十六轮 DS 硬1）"""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def prune_old(keep=None):
    out_dir = OUT_DIR
    if not os.path.isdir(out_dir):
        return 0
    keep_abs = os.path.normcase(os.path.realpath(keep)) if keep else None
    n = 0
    cutoff = time.time() - PRUNE_DAYS * 86400
    wavs = []
    # 删不掉但仍占磁盘的体积/数量：必须计入总量，否则 100MB/30 个封顶被少算
    # （第九轮 DS 小9 记体积；第十四轮 MiMo 小3 补数量——drop 即便没删掉也 pop 出
    # 列表，锁住的 wav 会逃出「最多 30 个」封顶）
    dead_sz = 0
    dead_n = 0
    try:
        names = os.listdir(out_dir)
    except OSError:
        return 0  # 目录读不了就当没得清（第十三轮 Neon 小4）：prune 是顺手活，不能炸掉主流程
    for name in names:
        low = name.lower()
        if low.endswith(".tmppart") or low.endswith(".tmp") \
                or low.endswith(".fail") \
                or (low.startswith("_asr_stop_dialog_") and low.endswith(".ps1")) \
                or (low.endswith(".txt") and low != "asr_last.txt"):
            # 强杀进程留下的残件（synth 的 .tmppart、_write_result/save_wav 的 .tmp、
            # 写失败哨兵 x.fail——父进程被强杀时哨兵没人消费（第二十二轮 Neon 小7/
            # DS 小2：旧版不扫 .fail 就永远留着），以及 asr 弹窗期间被强杀留下的
            # _asr_stop_dialog_*.ps1，第十七轮 Neon 小3）：
            # asr_last.txt 是「最近一次成功转写」长留不删
            p = os.path.join(out_dir, name)
            try:
                if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
                    os.remove(p)
                    n += 1  # 计入清理数（第二十一轮 DS 缺）：只删临时残件时 --clean
                    # 会误报「没有需要清理」，账要全
            except OSError:
                pass
            continue
        if not low.endswith((".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm")):
            # asr --file 的音频白名单家族同规则（第二十一轮 DS 小3）：SKILL 承诺
            # 「原文件留在 ~/tts-output/ 仍会被 3 天/30 个/100MB 规则清掉」，旧版只收
            # .wav，转写留下的 mp3/m4a 等永不清理也不占额度
            continue
        p = os.path.join(out_dir, name)
        if not os.path.isfile(p):
            continue  # 名字像 x.wav 的目录不算数（删不动还会把账记错，第六轮 DS 意见）
        if keep_abs and (os.path.normcase(os.path.realpath(p)) == keep_abs
                         or _same_file(p, keep)):
            # keep 保护要认「同一个文件」不只是「同一个字符串」（第十六轮 DS 硬1）：
            # abspath 不解符号链接（asr --file 传链接名时原音频会被当缓存删掉），
            # macOS NFD/NFC 形态也会串——realpath 对比 + samefile 兜底（硬链接/
            # Unicode 形态差异）。SKILL.md「原文件只在当次清理里跳过」按此口径
            # ——跳过删除但额度照计（12-09 全量复审）：只 continue 不记账，keep
            # 文件不进 dead_n/dead_sz，「最多 30 个/100MB」封顶会稳定超额一个
            try:
                dead_sz += os.path.getsize(p)
                dead_n += 1
            except OSError:
                pass
            continue
        try:
            mtime = os.path.getmtime(p)
            size = os.path.getsize(p)
        except OSError:
            continue
        if mtime < cutoff:
            try:
                os.remove(p)
                n += 1
            except OSError:
                # 超期但删不掉：还占磁盘，体积/数量都进死账（第十五轮三家同点：
                # 少记 dead_n 会让这类文件逃出「最多 30 个」封顶，与 drop() 口径不一致）
                dead_sz += size
                dead_n += 1
        else:
            wavs.append((mtime, size, p))
    wavs.sort()

    def drop():
        nonlocal n, dead_sz, dead_n
        _, sz, p = wavs.pop(0)
        try:
            os.remove(p)
            n += 1
            return sz
        except OSError:
            # 没删掉不扣账：该文件体积仍占总额度（计入 dead_sz/死账），while 继续删
            # 其余可删文件以逼近上限（第八轮 Neon 小8；第九轮 DS 小9 补记账）
            dead_sz += sz
            dead_n += 1
            return 0

    # 数量上限也算上删不掉的（第十四轮 MiMo 小3）：继续删别的补足到 30 个；
    # wavs 每轮必减一，循环有界
    while wavs and len(wavs) + dead_n > PRUNE_MAX_FILES:
        drop()
    limit = PRUNE_MAX_TOTAL_MB * 1024 * 1024
    total = dead_sz + sum(sz for _, sz, _ in wavs)
    while wavs and total > limit:
        total -= drop()
    return n


def main():
    # allow_abbrev=False：`--p` 不能再被补全成 --play（第十一轮 MiMo 小3）——
    # 守卫按全名判定，缩写真播了守卫却判没播＝催补＝双音轨；锁死后 `--p` 直接
    # 报错不播，argparse 与守卫假设一致
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("text", nargs="*", help="要合成的文本")
    ap.add_argument("--file", help="从文本文件读取内容（长文本推荐）")
    ap.add_argument("-o", "--output", help="输出 wav 路径")
    ap.add_argument("--voice", default=None, help="音色：冰糖/茉莉/苏打/白桦")
    ap.add_argument("--style", default=None, help="风格预设名或自然语言描述")
    ap.add_argument("--play", action="store_true", help="生成后后台播放（不弹窗口）")
    ap.add_argument("--list", action="store_true", help="列出音色和风格预设")
    ap.add_argument("--clean", action="store_true", help="清理旧音频后退出")
    args = ap.parse_args()

    if args.list:
        print("音色：")
        for k, v in VOICES.items():
            print(f"  {k}  {v}")
        print("风格预设（--style）：")
        for k, v in PRESETS.items():
            print(f"  {k}  {v[:30]}…")
        return

    if args.clean:
        n = prune_old()
        print(f"✅ 已清理 {n} 个旧文件（音频缓存与临时残件）" if n
              else "✅ 没有需要清理的旧文件")
        return

    if args.file is not None and args.text:
        # --file 与位置文本二选一（第二十四轮 DS 终审小3，修法经 Neon 审定）：
        # 旧版静默丢位置文本、退出 0，用户以为两句都播了。结构冲突先于值/文件
        # 校验报错（--file '' 'x' 一次给到位），与 -o ""/--file "" 拒空串同哲学；
        # 不合并播报——argparse 丢顺序语义，通配符展开还会把文件名当正文念出来。
        # 空白位置参数（"" / "   "）同样拒：外层脚本误传空变量是要揪的 bug
        raise SystemExit(
            "❌ --file 与位置文本不能同时使用，请二选一"
            "（如需合并播报，请将内容一并写入文件后仅传 --file）")

    if args.output:
        # 引号包住的 ~ 不经 shell 展开（`-o '~/tts-output/x.wav'`）（第二十二轮 DS 小5）
        args.output = os.path.expanduser(args.output)
    if args.output is not None and not args.output.strip():
        # `-o ""`（变量展开成空）不能静默回落默认名（第十六轮 DS 小1）：
        # 与 --file 空串同口径，显式报错
        raise SystemExit("❌ -o 不能为空（请传 .wav 路径）")
    if args.output and not args.output.lower().endswith(".wav"):
        # -o 是任意路径写入口（本脚本在 allow 里免确认）：只放行 .wav，
        # 防提示注入覆盖 settings.json/凭据/脚本本身（第八轮 DS 硬2）
        raise SystemExit("❌ -o 只接受 .wav 路径，拒绝写入非音频目标")

    if args.file is not None:
        # 引号包住的 ~ 补展开（第二十二轮 DS 小5，与 asr.py 同口径）
        args.file = os.path.expanduser(args.file)
        # `--file ""`（变量展开成空）不能静默滑回位置参数/空文本（第十三轮 Neon 小1）：
        # 与 asr.py 同口径，空串直接报错
        if not args.file.strip():
            raise SystemExit("❌ --file 不能为空（请传文本文件路径）")
        # --file 也是任意文件读取口（内容送 TTS 网关）：敏感路径拒读，
        # 与 speak_bg --file 同一套名单（第九轮 Neon 硬2：免确认下可读凭据外泄）
        if denied_path(args.file):
            raise SystemExit(f"❌ 拒绝读取敏感路径：{args.file}")
        try:
            if os.path.exists(args.file) and not os.path.isfile(args.file):
                # FIFO/目录/设备（/dev/zero 之类）会把 read 卡死或读进无限流
                # （第十七轮 DS 硬2）：存在但非普通文件才拒；不存在让下面 getsize/
                # open 抛 OSError，走「无法读取文本文件」人话（缺文件语义不变）
                raise SystemExit(f"❌ --file 不是普通文件，拒绝读取：{args.file}")
            try:
                if os.stat(args.file).st_nlink > 1:
                    # 硬链接拒读（第二十一轮 DS 硬1）：realpath 不解硬链接，非敏感
                    # 目录的链接名指向 ~/.ssh/id_rsa 也过得了名单比对，内容会经
                    # --file 送 TTS 网关出声外泄——nlink>1 一律拒（ERR_LOG 写面同口径）
                    raise SystemExit(
                        f"❌ --file 拒绝读取硬链接（同一文件有多条目录项，防经链接把"
                        f"敏感文件内容送网关）：{args.file}\n   请复制到独立文件后再读"
                        f"（同一文件的所有硬链接路径都会被拒，原路径同样是硬链接）")
            except OSError:
                pass  # stat 不到的缺文件场景交给下面 getsize 的「无法读取」人话
            sz = os.path.getsize(args.file)
            if sz > 2 * 1024 * 1024:
                # 对齐 asr 的 10MB 音频上限思路（第十七轮 DS 硬2）：文本超限先分段
                raise SystemExit(f"❌ 文本文件过大（{sz / 1024 / 1024:.1f}MB > 2MB）：{args.file}"
                                 "\n   请分段合成（长文一次合成也会拖垮 TTS 网关）")
            with open(args.file, encoding="utf-8-sig") as f:
                text = f.read(2 * 1024 * 1024 + 1)
            if len(text) > 2 * 1024 * 1024:
                # getsize 后文件再长大（TOCTOU）也绝不整读进内存（第十九轮 Neon 小3/
                # DS 小2，与 asr/speak_bg 有界读同口径）：按字符数二次卡 2MB
                raise SystemExit(f"❌ 文本文件过大（> 2MB）：{args.file}"
                                 "\n   请分段合成（长文一次合成也会拖垮 TTS 网关）")
            text = text.strip()
        except (OSError, UnicodeDecodeError) as e:
            raise SystemExit(f"❌ 无法读取文本文件 {args.file}：{e}")
        if "\x00" in text:
            # UTF-16 文本/二进制误当 UTF-8 读进来会带 NUL，送网关等于外泄整份字节
            # （第十七轮 DS 硬2；与 speak_bg 的 NUL 预检同口径）
            raise SystemExit("❌ 文本含 NUL 字节（疑似二进制/UTF-16 文件），拒绝送网关")
    else:
        text = " ".join(args.text).strip()
    if not text:
        raise SystemExit("❌ 没有输入文本。用法：python tts.py '文本' -o out.wav")

    out = args.output or os.path.join(OUT_DIR, _wav_name())
    try:
        dur = synth(text, out, voice=args.voice, style=args.style)
    except ConfigError as e:
        raise SystemExit(str(e))
    print(f"✅ 已生成：{os.path.abspath(out)}（{dur:.1f} 秒）")
    removed = prune_old(keep=out)
    if removed:
        print(f"   （顺手清理了 {removed} 个旧文件）")
    if args.play:
        if play(out):
            print("▶ 已播放")
        else:
            # play() 已向 stderr 说明原因。退出码必须非 0：工具调用报错才算「没播成」，
            # 收尾守卫才会继续催补而不是把这轮当已播过（第七轮 DS 意见）
            raise SystemExit(1)


if __name__ == "__main__":
    main()
