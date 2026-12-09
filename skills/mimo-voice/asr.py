#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MiMo 语音输入 —— 录音并转文字（MiMo-V2.5-ASR）

用法：
    python asr.py                # 弹出「MiMo 听写」对话框，说完点「停止录音」（双端一致）
    python asr.py --seconds 8    # 直接录 8 秒（不弹窗，适合自动化调用）
    python asr.py --file x.wav   # 转写已有音频文件（wav/mp3/m4a/flac/ogg/webm）
    python asr.py --lang en      # 指定语种 zh/en/auto（默认 zh）

结果：打印识别文字，成功时保存到 ~/tts-output/asr_last.txt（失败不写，
保留上一份成功转写——第十二轮 DS 小4，对齐 finish() 语义）
"""
import argparse
import base64
import http.client
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import denied_path, get_api_base, get_api_key

MODEL = "mimo-v2.5-asr"
OUT_DIR = os.path.expanduser("~/tts-output")
# 文档承诺的结果位置（docstring L12）：不论走哪条通道，成功转写都要落一份到这里。
ASR_LAST = os.path.join(OUT_DIR, "asr_last.txt")
# 结果中转文件：控制台兜底流程（--_child）把转写文字落这里给父进程读。
# 父进程用 MIMO_ASR_RESULT 指定带 PID 的唯一路径，并发两个 asr 不互相覆盖。
def _result_path_ok(p):
    """MIMO_ASR_RESULT 是环境变量任意写口（第二十一轮 DS 硬2）：asr.py 在 allow
    名单里免确认，结果路径指到 settings.json 等会被 _write_result/_mark_fail 的
    os.replace 原子换掉目录项。结果中转只该发生在 OUT_DIR 里——OUT_DIR 外、NUL、
    越界路径一律判非法回退默认通道。"""
    try:
        if not p or "\x00" in p:
            return False
        # 纯字符串级先拒（第二十三轮 Neon 硬1）：realpath 一碰 UNC/设备路径就触发
        # SMB 解析、把 NTLM 凭据送给对方机器；denied_path 的设备/UNC/扩展命名空间
        # 三道闸全在它自己的 realpath 之前，与 tts 写口同口径
        if denied_path(p):
            return False
        rp = os.path.normcase(os.path.realpath(p))
        rd = os.path.normcase(os.path.realpath(OUT_DIR))
        return rp.startswith(rd + os.sep)  # 不许正好是 OUT_DIR 本身
    except (OSError, ValueError):
        return False


_raw_result = os.environ.get("MIMO_ASR_RESULT")
# 只判一次（第二十三轮 Neon 硬1 后半）：同串两次调用同结果，省一次 realpath
_RAW_OK = bool(_raw_result) and _result_path_ok(_raw_result)
if _raw_result and not _RAW_OK:
    print(f"⚠️ MIMO_ASR_RESULT 不在输出目录内，已回退默认结果通道：{_raw_result}",
          file=sys.stderr)
LAST_TXT = _raw_result if _RAW_OK else ASR_LAST
if LAST_TXT != ASR_LAST:
    # 等价写法归并默认通道（第二十二轮 Neon 小3/MiMo 小2）：MIMO_ASR_RESULT
    # 指向 asr_last.txt 的另一种拼写（正斜杠/./ 片段）时字符串判等不等于同一
    # 文件，会被当自定义通道——失败时把 ERROR: 写进 asr_last.txt 还多落 .fail，
    # 违背「失败不覆盖 asr_last.txt」承诺，成功还会写两遍。比对口径对齐
    # config._covered / tts._same_file（Neon 复审6）：macOS 大小写不敏感卷上
    # normcase 是恒等、realpath 不还原目录项真实大小写/NFC 形态，`ASR_LAST.TXT`
    # 这类变体过得了 _result_path_ok 却漏归并——NFC+casefold 比对再以
    # os.path.samefile 兜底
    def _same_result(a, b):
        try:
            ra, rb = os.path.realpath(a), os.path.realpath(b)
        except (OSError, ValueError):
            return False
        if os.path.normcase(ra) == os.path.normcase(rb):
            return True
        try:
            return os.path.samefile(a, b)  # macOS 大小写不敏感卷上同文件不同拼写
        except OSError:
            pass
        if sys.platform == "darwin":
            # NFC+casefold 模糊归并仅限 macOS（Neon 复审6 的场景：卷大小写不敏感
            # 而 normcase 是恒等、文件可能还没建、samefile 会 OSError）。Linux
            # 大小写敏感卷上 asr_last.TXT 是独立文件，不能归并（DS 复核意见）
            return (unicodedata.normalize("NFC", ra).casefold()
                    == unicodedata.normalize("NFC", rb).casefold())
        return False

    if _same_result(LAST_TXT, ASR_LAST):
        LAST_TXT = ASR_LAST


def _write_result(path, text):
    """mkstemp 随机名 + os.replace 原子落盘：并发跑两个 asr 不互踩；
    随机名+O_EXCL 也堵住预置同名符号链接写穿（第十三轮 MiMo 小1）"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_txt = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                                   suffix=".tmp", dir=d)
    try:
        # errors="replace"（第十九轮 DS 硬1）：网关 content 可能带孤立代理字符
        # （JSON "\udcff" 会被 json.loads 原样保留），严格 UTF-8 写盘抛
        # UnicodeEncodeError（ValueError 子类，不是 OSError），会穿透 finish()
        # 的 except OSError 把转写文字整个掀掉；替换字节写盘保住主体内容
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            f.write(text)
        os.replace(tmp_txt, path)
    except BaseException:
        try:
            os.remove(tmp_txt)
        except OSError:
            pass
        raise


def _wav_name():
    """wav 文件名带毫秒+PID：并发两个 asr 不互踩（对齐 tts 的毫秒命名）"""
    ms = int((time.time() % 1) * 1000)
    return f"asr_{time.strftime('%Y%m%d_%H%M%S')}_{ms:03d}_{os.getpid() % 10000:04d}.wav"


def _mark_fail(path):
    """控制台兜底协议的失败哨兵文件（path + '.fail'，第十八轮 DS 小1）：
    真转写可能以「ERROR:」开头（照着错误信息念），父进程不能拿文本前缀判成败——
    失败时先落哨兵再写结果文本（顺序防父进程读到结果时哨兵还没落盘的竞态），
    父进程见哨兵即判失败。原子写防预置链接写穿，哨兵写失败尽力而为不掀桌"""
    try:
        _write_result(path + ".fail", "1")
    except OSError:
        pass


def _result_failed(result_txt):
    """父进程判失败看哨兵文件、不看「ERROR:」前缀（第十八轮 DS 小1）：
    前缀判据会把「ERROR:」开头的成功转写误判成失败（exit 1）"""
    return os.path.exists(result_txt + ".fail")


class DialogLaunchError(RuntimeError):
    """系统停止对话框未能正常弹出（区别于麦克风/录音设备错误）。"""


def transcribe(wav_path, lang="zh"):
    ext = os.path.splitext(str(wav_path).lower())[1]
    mime = {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".flac": "audio/flac",
        ".ogg": "audio/ogg",
        ".webm": "audio/webm",
    }.get(ext)
    if not mime:
        # 未知后缀不能回落 audio/wav 硬传：任意文件都会被当音频送网关（第八轮 DS 硬3）。
        # 先验后缀再读，大文件/不该读的文件都别碰
        raise RuntimeError(f"不支持的音频格式 {ext or '(无后缀)'}"
                           "（支持 wav/mp3/m4a/flac/ogg/webm）")
    if denied_path(wav_path):
        # 后缀白名单之外再挡敏感路径：~/.ssh/x.wav 这类也不能送网关（第九轮共享名单）
        raise RuntimeError(f"拒绝读取敏感路径：{wav_path}")
    if os.path.exists(wav_path) and not os.path.isfile(wav_path):
        # FIFO/目录/设备…存在但非普通文件拒读（第十八轮 DS 硬2/Neon 小1，与
        # tts.py --file 同口径）：.wav 后缀的 FIFO/指向设备的符号链接 getsize 为 0
        # 能过 10MB 上限，f.read() 会卡死或读进无限流
        raise RuntimeError(f"不是普通文件，拒绝读取：{wav_path}")
    try:
        if os.stat(wav_path).st_nlink > 1:
            # 硬链接拒读（第二十一轮 DS 硬1）：realpath 不解硬链接，非敏感目录的
            # 链接名指向 ~/.ssh/id_rsa 也过得了名单比对，音频会经网关转写外泄——
            # nlink>1 一律拒（speak_bg ERR_LOG 写面同口径）
            raise RuntimeError(f"拒绝读取硬链接（同一文件有多条目录项，防经链接把"
                               f"敏感文件内容送网关）：{wav_path}")
    except OSError:
        pass  # stat 不到的缺文件场景交给下面 getsize 的「无法读取」人话
    try:
        sz = os.path.getsize(wav_path)
    except OSError as e:
        raise RuntimeError(f"无法读取音频文件 {wav_path}：{e}")
    if sz > 10 * 1024 * 1024:
        # 整份读进内存再 base64（约 1.33 倍）：超限先压再转写，防 OOM/卡满 120s
        # （第十二轮 DS 小5；SKILL.md 一直写着「超 10MB 先压」，此前没有强制）
        raise RuntimeError(f"音频文件过大（{sz / 1024 / 1024:.1f}MB > 10MB）：{wav_path}\n"
                           "   请先压缩：ffmpeg -i 输入文件 -ar 16000 -ac 1 输出.wav")
    try:
        with open(wav_path, "rb") as f:
            # 有界读兜底（第十八轮 DS 硬2）：getsize 与 read 之间体积变大/特殊文件
            # 报小也挡住，不整份读进内存
            raw = f.read(10 * 1024 * 1024 + 1)
    except OSError as e:
        # 裸 OSError 会以 `ERROR: [Errno 2]…` 落到 finish 兜底，文案与 tts 不一致（第八轮 MiMo 小1）
        raise RuntimeError(f"无法读取音频文件 {wav_path}：{e}")
    if len(raw) > 10 * 1024 * 1024:
        raise RuntimeError(f"音频文件过大（> 10MB）：{wav_path}\n"
                           "   请先压缩：ffmpeg -i 输入文件 -ar 16000 -ac 1 输出.wav")
    audio = base64.b64encode(raw).decode()
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": [
            {"type": "input_audio", "input_audio": {"data": f"data:{mime};base64,{audio}"}}]}],
        "asr_options": {"language": lang},
    }
    base = get_api_base()  # ConfigError 原样上抛
    key = get_api_key()
    try:
        # Request 构造就解析协议头：缺 http:// 时它自己抛 ValueError，
        # 必须在 try 里，否则 except ValueError 是死代码（2026-12-08 Neon 复审）
        req = urllib.request.Request(
            base + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except (OSError, ValueError, http.client.HTTPException):
            # 响应体截断/断流时 e.read() 自己抛异常，兄弟 except 接不住（第二十一轮
            # DS 小6）：详情读不到就给占位，HTTP 状态码仍然报出来
            detail = "（错误响应体读取失败）"
        hint = ""
        if e.code == 401:
            hint = "\n   → Key 无效或网关不匹配：检查 setup.py 里配置的 Key 与网关"
        raise RuntimeError(f"API HTTP {e.code}：{detail}{hint}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"网络错误：{e.reason}")
    except UnicodeEncodeError as e:
        # ValueError 子类必须在 except ValueError 前（与 tts.py 对齐）：
        # Key 含中文/乱码时 Bearer 头编码失败，别误报成「缺 http://」；
        # 网关地址含非 ASCII 时 URL 编码失败是同一异常——分开报（第二十一轮 DS 小7），
        # 错怪 Key 会把用户带去改 Key。阈值 255 不是 127（第二十二轮 Neon 小4）：
        # http.client 的头按 Latin-1 编码，é（ord 233）这类合法 Latin-1 字符不会让
        # Key 编码失败；只有 >255 的码点（中文/乱码）才可能是 Key 的锅，否则归因
        # 网关 URL（URL 纯 ASCII）
        if any(ord(c) > 255 for c in (key or "")):
            raise RuntimeError(f"API Key 含非 Latin-1 字符（疑似粘贴进了中文/乱码）：{e}")
        raise RuntimeError(f"网关地址含非 ASCII 字符（api_base 疑似带中文/空格）：{e}")
    except http.client.HTTPException as e:  # IncompleteRead/BadStatusLine 等不是 OSError
        raise RuntimeError(f"HTTP 响应异常：{e}")
    except ValueError as e:  # api_base 缺协议头时 Request/urlopen 抛 unknown url type
        # 报错文本可能把请求头原文（含 Bearer Key）拼进来，命中就收掉（第七轮 DS 意见）。
        # repr() 转义过的 Key 原文匹配不上，故再看 Bearer/header 字样兜底（第八轮 Neon 小6）
        msg = str(e)
        if (key and key in msg) or "bearer" in msg.lower() or "header" in msg.lower():
            msg = "（错误详情疑似含 API Key，已省略）"
        raise RuntimeError(f"网关地址无效（api_base 疑似缺 http:// 前缀）：{msg}")
    except OSError as e:  # 含 TimeoutError / 断流
        raise RuntimeError(f"网络读取失败：{e}")
    try:
        d = json.loads(raw.decode("utf-8-sig", "replace"))
    except (ValueError, TypeError):
        # HTTP 200 但不是 JSON（代理错误页/网关页面）：给出前 300 字而不是裸 traceback
        raise RuntimeError(f"API 返回的不是 JSON（前 300 字）：{raw[:300]!r}")
    try:
        content = d["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        raise RuntimeError(f"API 返回异常：{json.dumps(d, ensure_ascii=False)[:300]}")
    if content is not None and not isinstance(content, str):
        # list/int 等非文本 content：下面 .strip() 会裸 AttributeError（第九轮 Neon 小4）
        raise RuntimeError(f"API 返回异常（content 非文本）：{json.dumps(d, ensure_ascii=False)[:300]}")
    return (content or "").strip()


def save_wav(frames, samplerate, path):
    # mkstemp+os.replace（第十五轮 MiMo 小2）：与 _write_result/synth 同口径——
    # wave.open(path,"wb") 直写会穿预置符号/硬链接写到目标文件（settings.json 等），
    # rename 换掉目录项本身、不碰链接目标。wave.open 接受文件对象且不关它，外层 with 关
    d = os.path.dirname(os.path.abspath(path)) or "."
    tmp = None
    try:
        # mkstemp 也放 try 里（第十六轮 Neon 小1）：目录只读/磁盘满时它自己就抛
        # OSError，挪到 try 外会绕过下面的人话报错、被 main 兜底说成「麦克风权限」
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                                   suffix=".tmp", dir=d)
        with os.fdopen(fd, "wb") as f:
            with wave.open(f, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(samplerate)
                w.writeframes(b"".join(frames))
        os.replace(tmp, path)
    except OSError as e:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        # 磁盘满/目录不可写落进 main 的通用兜底会被说成「检查麦克风权限」，指错方向
        # （第十轮 DS 小1）：写盘问题直说写盘问题
        raise SystemExit(f"❌ 无法写入录音文件 {path}（磁盘空间/目录权限）：{e}")
    except BaseException:
        # 其余异常（含 KeyboardInterrupt）同样别留 .tmp 残件
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def _require_sounddevice():
    try:
        import sounddevice  # noqa: F401
    except (ImportError, OSError):
        # OSError：sounddevice 装了但 PortAudio 动态库缺失/加载失败
        raise SystemExit("❌ 录音依赖 sounddevice 不可用（未安装或缺 PortAudio）。"
                         "请运行：pip install sounddevice")
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise SystemExit(
            "❌ 缺少 numpy（sounddevice 录音必需）。请运行：pip install numpy")


def record_timed(seconds, path, samplerate=16000):
    _require_sounddevice()
    import sounddevice as sd
    print(f"🎤 录音 {seconds} 秒…", flush=True)
    data = sd.rec(int(seconds * samplerate), samplerate=samplerate, channels=1, dtype="int16")
    sd.wait()
    save_wav([data.tobytes()], samplerate, path)
    print("⏹ 录音结束", flush=True)


def _stop_dialog_win(timeout=300):
    """Windows：PowerShell WinForms 对话框（与 macOS 对话框同标题同按钮）。
    ps1 用 UTF-8-BOM 写入，避免中文在 PowerShell 5.1 下乱码。"""
    # 临时脚本文件由下方 mkstemp 创建（随机名：并发两个 asr 不互踩、防符号链接写穿）
    # ErrorActionPreference=Stop + try/catch：PS 5.1 跑 -File 时语句级错误默认仍以退出码 0
    # 结束，不包这层就探测不到「对话框没弹出来」，空录音会被送去识别（Neon 复审硬伤）
    script = """$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
try {
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$form = New-Object System.Windows.Forms.Form
$form.Text = "MiMo 听写"
$form.TopMost = $true
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.StartPosition = "CenterScreen"
$form.ClientSize = New-Object System.Drawing.Size(330, 150)
$lbl = New-Object System.Windows.Forms.Label
$lbl.Text = "正在录音...`n说完点「停止录音」"
$lbl.AutoSize = $true
$lbl.Location = New-Object System.Drawing.Point(36, 22)
$form.Controls.Add($lbl)
$btn = New-Object System.Windows.Forms.Button
$btn.Text = "停止录音"
$btn.Size = New-Object System.Drawing.Size(130, 38)
$btn.Location = New-Object System.Drawing.Point(100, 82)
$btn.Add_Click({ $form.Close() })
$form.Controls.Add($btn)
$form.CancelButton = $btn  # Esc = 点「停止录音」（与 macOS 对话框 Esc 关闭对齐）
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = __MS__
$timer.Add_Tick({ $form.Close() })
$timer.Start()
$form.ShowDialog() | Out-Null
} catch {
    [Console]::Error.WriteLine($_)
    exit 1
}
""".replace("__MS__", str(int(timeout * 1000)))
    ps1 = None
    try:
        # mkstemp 随机名+O_EXCL（第十三轮 MiMo 小1）：预置同名符号链接写不穿
        fd, ps1 = tempfile.mkstemp(prefix="_asr_stop_dialog_", suffix=".ps1", dir=OUT_DIR)
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(script)
    except OSError as e:
        # 写到一半失败要删掉刚建的临时脚本再报（第十六轮 Neon 小2）：SystemExit
        # 不会进下面的 finally，不删就在 OUT_DIR 留残缺 .ps1（残件由 tts.prune_old
        # 按 3 天规则顺手回收，第十七轮 Neon 小3 已补）
        if ps1:
            try:
                os.remove(ps1)
            except OSError:
                pass
        # 同 save_wav：写临时脚本失败是磁盘/权限问题，别被兜底说成麦克风问题
        raise SystemExit(f"❌ 无法写入临时脚本（磁盘空间/目录权限）：{e}")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=timeout + 30,
            # 隐藏控制台窗口：无窗上下文跑会多弹一个空白 PowerShell 窗（对齐 tts.py）
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            # 对话框根本没弹出来（脚本/环境问题）→ 抛错走兜底，别让录音失控；
            # stderr 留给用户定位（对齐 macOS 分支），别 DEVNULL 吞掉
            # 中文 Windows 下 PS 5.1 的 stderr 默认 cp936，硬按 utf-8 解只会乱码——
            # 先 utf-8 失败再按系统编码（第七轮 Neon 意见）
            raw_err = r.stderr or b""
            try:
                err = raw_err.decode("utf-8")
            except UnicodeDecodeError:
                # 脚本开头已把 stderr 钉成 UTF-8，正常走上面分支；这里是 PS 5.1 旧路径
                # 的兜底。别用 locale.getpreferredencoding：PYTHONUTF8=1 下它也返回
                # UTF-8，拿它回退等于没退（第十四轮 Neon 小2）——Windows 上直接 mbcs
                # （ANSI 代码页，中文机即 cp936）。mbcs 是 Windows 专有编解码器，POSIX
                # 上 LookupError，按平台选（第十五轮 Neon 硬1/DS 小3；本函数在非 win32
                # 被测试直接调用时也走得到这里）
                err = raw_err.decode("mbcs" if sys.platform == "win32" else "utf-8", "replace")
            raise DialogLaunchError(f"WinForms 对话框启动失败：{err.strip()[:200]}")
    except OSError as e:
        # 含 FileNotFoundError（powershell 都没有）：统一转 DialogLaunchError 走控制台
        # 兜底，别漏到外层误报「检查麦克风权限」（第七轮 Neon 意见）
        raise DialogLaunchError(f"powershell 不可用或启动失败：{e}")
    finally:
        try:
            os.remove(ps1)
        except OSError:
            pass


def record_dialog(path, samplerate=16000):
    """系统对话框当「停止录音」按钮，录音在本进程进行。双端同体验：
    macOS 用 osascript display dialog，Windows 用 PowerShell WinForms。
    - Tk 浮窗与 sounddevice 共存会冻死事件循环（点不动关不掉），弃用
    - macOS Terminal 弹窗的 close 会撞「终止进程」确认框 → 窗口永久残留，弃用
    点停止 / 关闭 / Esc / 5 分钟超时，均结束录音并转写。"""
    _require_sounddevice()
    import sounddevice as sd

    frames = []

    def cb(indata, _f, _t, _s):
        frames.append(indata.copy())

    stream = sd.InputStream(samplerate=samplerate, channels=1, dtype="int16", callback=cb)
    stream.start()
    try:
        if sys.platform == "win32":
            _stop_dialog_win()
        else:
            try:
                r = subprocess.run(
                    ["osascript", "-e",
                     'display dialog "正在录音…\n说完点「停止录音」" with title "MiMo 听写" '
                     'buttons {"停止录音"} default button 1 giving up after 300'],
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=320)
            except OSError as e:
                # osascript 缺失/起不来同样走「弹窗失败」路径，别漏到外层误报麦克风权限
                raise DialogLaunchError(f"osascript 不可用或启动失败：{e}")
            if r.returncode != 0:
                err = (r.stderr or b"").decode("utf-8", "replace")
                # 用户关窗 / 按 Esc 时 osascript 返回 -128「User canceled」，
                # 这是正常的停止信号，不能当成弹窗启动失败。
                if "-128" not in err and "User canceled" not in err:
                    raise DialogLaunchError(f"macOS osascript 对话框启动失败：{err.strip()[:200]}")
    except subprocess.TimeoutExpired:
        pass
    finally:
        stream.stop()
        stream.close()
    save_wav([f.tobytes() for f in frames], samplerate, path)
    print("⏹ 录音结束", flush=True)


def _console_prompt(msg, end=""):
    """提示语写到用户看得见的控制台（12-09 全量复审）：CREATE_NEW_CONSOLE 兜底
    子进程的 stdout 是父进程的管道（句柄继承），print 进管道、新控制台窗口全盲；
    win32 且 stdout 非 TTY 时直接写 CONOUT$（新控制台的屏幕缓冲），无控制台
    （CI/管道测试，open 抛 OSError）或非 win32 落回 print"""
    if sys.platform == "win32" and not sys.stdout.isatty():
        try:
            with open("CONOUT$", "w", encoding="utf-8", errors="replace") as con:
                con.write(msg + end)
                con.flush()
            return
        except OSError:
            pass
    print(msg, end=end, flush=True)


def record_until_enter(path, samplerate=16000):
    _require_sounddevice()
    import sounddevice as sd
    frames = []

    def cb(indata, _f, _t, _s):
        frames.append(indata.copy())

    with sd.InputStream(samplerate=samplerate, channels=1, dtype="int16", callback=cb):
        _console_prompt("🎤 录音中… 说完按【回车】结束 ", end="")
        try:
            if sys.platform == "win32" and not sys.stdin.isatty():
                # 父进程 stdin 是 /dev/null/管道时 input() 直接 EOF，控制台兜底窗口
                # 一闪就关；CREATE_NEW_CONSOLE 的新控制台要从 CONIN$ 读回车
                # （第七轮 DS 意见）
                try:
                    with open("CONIN$", "r") as con:
                        con.readline()
                except OSError:
                    input()  # 连 CONIN$ 都没有：落回 input() 走 EOFError 的既有提示
            else:
                input()
        except EOFError:
            # Bash 工具 stdin 非 TTY（</dev/null）时 input 直接 EOF，别裸 traceback
            raise SystemExit("❌ stdin 不是交互终端，无法按回车结束；请改用 --seconds 8")
    save_wav([f.tobytes() for f in frames], samplerate, path)
    _console_prompt("⏹ 录音结束")


def finish(wav_path, lang, exit_on_error=True):
    failed = False
    try:
        text = transcribe(wav_path, lang)
    except Exception as e:
        text = f"ERROR: {e}"
        failed = True
    # 目录/结果文件写失败不能掀桌：转写已经成功，print(text) 必须出来（第八轮 DS 小3）
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
    except OSError as e:
        print(f"⚠️ 无法创建输出目录 {OUT_DIR}：{e}", file=sys.stderr)
    if not failed or LAST_TXT != ASR_LAST:
        # 默认通道（LAST_TXT==ASR_LAST）只记成功转写，语义见下方「最近一次成功转写」注释；
        # 自定义 MIMO_ASR_RESULT 中转文件照写 ERROR，父进程要靠它识别失败。
        # 空成功转写不覆盖上一份（第十七轮 DS 小11）：识别结果为空不值得顶掉
        # 「最近一次成功转写」，对齐 docstring「保留上一份」承诺；自定义中转文件
        # 是失败也写的管道语义，空串照写，父进程靠文件存在/内容识别
        if failed or LAST_TXT != ASR_LAST or text.strip():
            if failed and LAST_TXT != ASR_LAST:
                # 先落失败哨兵再写结果（第十八轮 DS 小1）：父进程靠哨兵判败，
                # 「ERROR:」开头的真转写不再被误判；顺序不能反
                _mark_fail(LAST_TXT)
            try:
                _write_result(LAST_TXT, text)  # 原子落盘，避免读到写一半的文件
            except (OSError, UnicodeEncodeError) as e:
                # UnicodeEncodeError 兜底与 _write_result 的 errors="replace" 双保险
                # （第十九轮 DS 硬1）：写盘失败不掀桌，print(text) 必须出来
                print(f"⚠️ 无法写入结果文件 {LAST_TXT}：{e}", file=sys.stderr)
                if LAST_TXT != ASR_LAST:
                    # 自定义通道写失败也要落哨兵（第二十一轮 DS 缺，第二十二轮
                    # 三家共识配对父进程消费）：子进程随后就退出，父进程退出分支
                    # 只看结果文件会把「转写成功但落盘失败」误报成「窗口提前关闭」
                    # ——哨兵让父进程报准「结果写入失败」。不是省轮询：写失败后
                    # 子进程马上退出，轮询本来就即刻结束（二十一轮「8 分钟等满」
                    # 的说法有误）
                    _mark_fail(LAST_TXT)
    if not failed and text.strip() and LAST_TXT != ASR_LAST:
        # 兜底通道（MIMO_ASR_RESULT 指到别处）也按文档承诺留一份到 asr_last.txt
        # （同样不写空转写，第十七轮 DS 小11）
        try:
            _write_result(ASR_LAST, text)
        except (OSError, UnicodeEncodeError):
            pass
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from tts import prune_old
        # keep=wav_path：--file 转写 ~/tts-output 下的旧音频时不能把原文件当缓存删了
        removed = prune_old(keep=wav_path)
        if removed:
            print(f"（顺手清理了 {removed} 个旧文件）")
    except Exception:
        pass
    print(text)
    if failed and exit_on_error:
        raise SystemExit(1)
    return text


def _ensure_out_dir():
    # 输出目录只在真要落盘时才建（12-09 全量复审）：--file 转写已有文件时建目录
    # 失败不该掀桌——finish() 对此是警告式容错、转写结果照样打印；建目录挪进各
    # 录音分支后，值校验（--seconds 0）也不再先污染真实 ~/tts-output
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
    except OSError as e:
        raise SystemExit(f"❌ 无法创建输出目录 {OUT_DIR}：{e}\n   请检查磁盘空间与目录权限")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="转写已有音频文件（wav/mp3/m4a/flac/ogg/webm）")
    ap.add_argument("--seconds", type=int, help="定时录音 N 秒（不弹窗）")
    ap.add_argument("--lang", default="zh", choices=["zh", "en", "auto"])
    ap.add_argument("--_child", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    # 结构冲突先于值校验（Neon 复审2，与 tts.py/speak_bg.py 同口径）：
    # `--file a.wav --seconds 8` 旧版命中 --file 分支静默丢 --seconds 退 0
    if args.file is not None and args.seconds is not None:
        raise SystemExit("❌ --file 与 --seconds 不能同时使用，请二选一")

    if args._child:
        _ensure_out_dir()
        wav = os.path.join(OUT_DIR, _wav_name())
        try:
            record_until_enter(wav)
            finish(wav, args.lang, exit_on_error=False)
        except (Exception, SystemExit) as e:
            # SystemExit 也要接住（缺 sounddevice/numpy 就是 SystemExit）：
            # 不写结果文件父进程只会报「窗口提前关闭」，把 pip 提示吞掉。
            # 写失败不能盖过原始错误（第十一轮 Neon 小4）：ERROR 必须打出来；
            # 默认通道不写 ERROR（asr_last.txt 语义是「最近一次成功转写」，对齐 finish()）
            if LAST_TXT != ASR_LAST:
                _mark_fail(LAST_TXT)  # 先落哨兵再写结果（第十八轮 DS 小1，顺序防竞态）
                try:
                    _write_result(LAST_TXT, f"ERROR: {e}")
                except (OSError, UnicodeEncodeError):
                    pass
            print(f"ERROR: {e}")
        return

    if args.file is not None:
        # `--file ""`（变量展开成空）不能滑进弹窗录音：白等 5 分钟对话框
        # （第十一轮 DS 小3）；空串直接报错，和 tts.py 的空 --file 口径一致。
        # 引号包住的 ~ 不经 shell 展开（`--file '~/tts-output/x.wav'`）：先补
        # expanduser（第二十二轮 DS 小5），别让「~/…」字面路径报读不了
        args.file = os.path.expanduser(args.file)
        if not args.file.strip():
            raise SystemExit("❌ --file 不能为空（请传音频文件路径）")
        finish(args.file, args.lang)
        return

    if args.seconds is not None:
        if args.seconds <= 0:
            raise SystemExit("❌ --seconds 必须为正整数（如 --seconds 8）")
        if args.seconds > 300:
            # 16kHz 单声道 16-bit = 32000 字节/秒，transcribe 的 10MB 上限约装
            # 327 秒；旧上限 3600 会让 328~3600 秒白等录完再 100% 被「音频文件过大」
            # 拒（Neon 复审5）。限 300 秒与弹窗模式一致、给 327 留余量（DS 复核：
            # 301~327 秒本来能过 10MB，文案别写成必撞）；长录音请分段录
            raise SystemExit("❌ --seconds 超出上限（最多 300 秒：10MB 转写上限约装"
                             " 327 秒，留余量），长录音请分段录")
        _ensure_out_dir()
        wav = os.path.join(OUT_DIR, _wav_name())
        try:
            record_timed(args.seconds, wav)
        except SystemExit:
            raise
        except Exception as e:
            # 麦克风缺失/PortAudio 错误别裸 traceback（SKILL 故障表让用户拿 --seconds 自测）；
            # 提示跨平台，别写死 Windows（第八轮 Neon 小9）
            raise SystemExit(
                f"❌ 录音失败：{e}\n   请检查麦克风权限与默认输入设备"
                "（Windows：隐私→麦克风；macOS：系统设置→隐私与安全性→麦克风；"
                "Linux：检查 PulseAudio/ALSA 默认输入源），或用 --file 转写已有音频测试")
        finish(wav, args.lang)
        return

    # 不预先删 asr_last.txt：录音失败时保住上一份有效结果（finish() 落盘是原子替换，
    # 不存在「读到写一半」；这份文件的语义是「最近一次成功转写」，2026-12-08 Neon 复审）
    _ensure_out_dir()
    wav = os.path.join(OUT_DIR, _wav_name())
    if platform.system() == "Darwin" or sys.platform == "win32":
        # 双端统一体验：系统对话框「停止录音」按钮 + 本进程录音。
        try:
            record_dialog(wav)
        except SystemExit:
            raise
        except DialogLaunchError as e:
            if sys.platform == "win32":
                # 兜底：旧控制台窗口 + 回车（体验不一致但可靠）
                script = os.path.abspath(__file__)
                result_txt = os.path.join(OUT_DIR, f"asr_last_{os.getpid()}.txt")
                # 清掉 PID 复用可能残留的旧结果，防把上一轮的字当本轮结果读走
                # （失败哨兵同清，防陈旧哨兵把本轮成功误判成失败，第十八轮 DS 小1）
                for _stale in (result_txt, result_txt + ".fail"):
                    try:
                        os.remove(_stale)
                    except OSError:
                        pass
                try:
                    proc = subprocess.Popen(
                        [sys.executable, script, "--_child", "--lang", args.lang],
                        env={**os.environ, "MIMO_ASR_RESULT": result_txt},
                        creationflags=subprocess.CREATE_NEW_CONSOLE)
                except OSError as e2:
                    # 兜底自身再失败别裸 traceback（DS 第五轮）；win32 分支按 SKILL 口径用 python
                    raise SystemExit(f"❌ 控制台兜底启动失败：{e2}\n   请改用定时模式：python asr.py --seconds 8")
                print(f"🎙 对话框启动失败（{e}），已回退控制台窗口；说完按回车…", flush=True)
                # 对话框路径最坏 450s（5.5 分钟等待含超时宽限 + 2 分钟转写）；
                # 兜底无录音上限、还要覆盖转写，再留 30s 余量给到 480s（第六轮 DS 意见：
                # 420s 等于 300+120 整包，晚按回车的转写会被 deadline 掐掉）
                deadline = time.time() + 480

                def _read_result():
                    if not os.path.exists(result_txt):
                        return None
                    time.sleep(0.3)  # 等子进程原子落盘完成（os.replace 瞬间，0.3s 绰绰有余）
                    try:
                        with open(result_txt, encoding="utf-8") as f:
                            return f.read()
                    except (OSError, UnicodeDecodeError):
                        return None  # 竞态下被清掉/写坏：下一轮再读

                done = False
                try:
                    while time.time() < deadline:
                        out_txt = _read_result()
                        if out_txt is not None:
                            print(out_txt)
                            # 失败判据是哨兵文件不是「ERROR:」前缀（第十八轮 DS 小1）：
                            # 真转写可能以「ERROR:」开头，按前缀判会把成功当失败
                            if _result_failed(result_txt):
                                raise SystemExit(1)
                            done = True
                            return
                        if proc.poll() is not None:
                            # 「查无结果」和「子进程已退出」之间有竞态：刚落盘即退出要补读
                            out_txt = _read_result()
                            if out_txt is not None:
                                print(out_txt)
                                if _result_failed(result_txt):
                                    raise SystemExit(1)
                                done = True
                                return
                            if _result_failed(result_txt):
                                # 孤哨兵（第二十二轮三家共识）：子进程转写成功但
                                # 结果写入失败时只落 .fail、结果文件永不出现，补读
                                # 永远 None——按哨兵报「结果写入失败」，别误报
                                # 「窗口提前关闭」（录音其实完成了）。只在子进程
                                # 退出后查哨兵：正常失败路径先 .fail 后结果，中途
                                # 查会把写作窗口误判成写失败
                                raise SystemExit(
                                    "❌ 录音子进程写入结果文件失败（转写结果没能落盘，"
                                    "请检查输出目录权限与磁盘空间）")
                            raise SystemExit("❌ 录音控制台窗口已提前关闭，未完成录音")
                        time.sleep(0.5)
                    # 超时也得掐掉子进程，别让它占着麦继续录
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    raise SystemExit("❌ 等待录音窗口超时（约 8 分钟）")
                finally:
                    # 异常退出（Ctrl-C/意外）也要掐子进程（12-09 全量复审）：旧版只有
                    # 超时路径 terminate，KeyboardInterrupt 会把占着麦克风的控制台
                    # 兜底窗口留成孤儿，事后按回车还会重写出已被 finally 清理的
                    # 结果残件；done=True 的正常返回点放子进程自然退（写盘已完成），
                    # 其余退出路径子进程还活着就掐掉
                    if not done and proc.poll() is None:
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                    for _stale in (result_txt, result_txt + ".fail"):
                        try:
                            os.remove(_stale)
                        except OSError:
                            pass
            raise SystemExit(
                f"❌ 弹窗录音失败：{e}\n"
                "   请改用定时模式：python3 asr.py --seconds 8")
        except Exception as e:
            raise SystemExit(f"❌ 录音失败：{e}\n   请检查麦克风权限或改用 --seconds 8 测试")
        finish(wav, args.lang)
        return

    # Linux 交互终端等场景：当前终端直接录音，按回车结束
    try:
        record_until_enter(wav)
    except SystemExit:
        raise
    except Exception as e:
        # 录音异常（缺麦克风/PortAudio 等）给人话，别裸 traceback（第七轮 Neon 意见）
        raise SystemExit(
            f"❌ 录音失败：{e}\n   请检查麦克风权限（Linux：PulseAudio/ALSA 输入设备），"
            "或用 --file 转写已有音频测试")
    finish(wav, args.lang)


if __name__ == "__main__":
    main()
