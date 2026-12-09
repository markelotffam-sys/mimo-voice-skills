#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""后台语音播报启动器：调用立即返回，合成与播放交给分离进程。

用法：
    python speak_bg.py '要朗读的文本'          # 文本用单引号包（双引号会让 shell 展开 $ 和反引号）
    python speak_bg.py --file 临时.txt        # 文本含单引号/$/反引号/引号时走文件传参
    python speak_bg.py --file=临时.txt        # 等号黏连形态同上

和 `tts.py --play` 的区别：tts.py 会阻塞到合成完成（2~4 秒），界面一直显示"思考"；
本脚本只负责拉起分离进程，0.1 秒内返回，音画不同步的问题就没有了。
安全面：--file 是任意文件读取口（读到的内容会送 TTS 网关出声），凭据/配置路径
一律拒绝——完整名单见 config.denied_path（敏感目录＋常见凭据单文件，别在此处
抄录枚举，抄了必漂移，第十七轮三家共识）；空文件/读失败/--file 参数问题/缺 Key
都退 1 并在 stderr 留一行原因（第九轮 MiMo 小4：失败不能查无对证），守卫据此判
「没播」催补。无文本或纯选项按「没东西可播」静默退出 0（第十二轮 DS 小2：别把
docstring 读成「一切异常都退 1」）。
注意边界：这只保证「压根没出声」的常见失败可追责；合成阶段（401/断网）发生在分离
进程里，失败只写 ~/tts-output/speak_bg.err，不阻塞本轮也不触发催补（第十轮 DS 小2：
别把口径读成整体保证）。
"""
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import ConfigError, denied_path, get_api_key

BASE = os.path.dirname(os.path.abspath(__file__))
TTS = os.path.join(BASE, "tts.py")
ERR_LOG = os.path.expanduser("~/tts-output/speak_bg.err")
# 与 voice_stop_guard._PURE_OPT 同口径：纯选项形态（`-v`、`--`）不当摘要文本。
# 这边静默退出、守卫判「没播」——两边对称，不会出现守卫催补跑撞上已播的双音轨。
_PURE_OPT = re.compile(r"^--?$|^--?[A-Za-z][A-Za-z0-9_-]*$")


def _denied(path):
    """敏感路径拒读（第九轮起共享 config.denied_path，含 \\?\\ 扩展前缀防护）"""
    return denied_path(path)


def main(argv):
    argv = list(argv)
    src_path = None  # --file 来源记路径：超长文本拉起 tts 时传路径（见下方 Popen 分支）
    # --file 形态 token 出现在非首位也算互斥（Neon 复审1）：`speak_bg.py '补充说明'
    # --file a.txt` 旧版落 else 把 `--file a.txt` 当正文念出、退 0 还被守卫算播过。
    # 扫首个 `--` 之前的所有独立参数（`-- --file foo.txt` 的 --file 是选项终止符后
    # 的字面文本不触发；整句含 "--file" 子串的引号文本是单个 argv 元素也不触发），
    # 与 tts.py 任意位置解析对称；结构冲突先于一切值校验
    if argv and argv[0] != "--":
        stop = argv.index("--") if "--" in argv else len(argv)
        if any(a == "--file" or a.startswith("--file=")
               for a in argv[1:stop]):
            print("❌ --file 与位置文本不能同时使用，请二选一"
                  "（如需合并播报，请将内容一并写入文件后仅传 --file；"
                  "正文里要出现 --file 字样请整句加单引号）", file=sys.stderr)
            return 1
    if argv and (argv[0] == "--file" or argv[0].startswith("--file=")):
        # 文本含 $、反引号、单/双引号时走文件传参，绕开 shell 展开/截断/注入
        # （第七轮 DS 意见：双引号包摘要会被 shell 先展开再交给本脚本）。
        # 先判 --file 再剥 `--`：`-- --file foo.txt` 里 --file 是选项终止符后的字面文本，
        # 不是选项（第八轮 Neon 小1）
        if argv[0] == "--file":
            if len(argv) < 2:
                print("❌ --file 缺少文件路径", file=sys.stderr)
                return 1
            path = argv[1]
            if len(argv) > 2:
                # --file 与位置文本二选一（第二十四轮 DS 终审小3 同类：tts.py 修法
                # 经 Neon 审定，全仓调用方核查时发现本脚本同款静默丢弃）。旧版静默
                # 丢 argv[2:]、退 0 还被守卫算播过，用户以为都播了；结构冲突先于
                # 空串/文件校验报错（--file '' 'x' 一次给到位），与 tts.py 同口径
                print("❌ --file 与位置文本不能同时使用，请二选一"
                      "（如需合并播报，请将内容一并写入文件后仅传 --file；"
                      "正文里要出现 --file 字样请整句加单引号）", file=sys.stderr)
                return 1
            # 空串/纯空白路径（变量展开成空）显式报错，与 tts.py --file 同口径
            # （第十七轮 Neon 缺4 配对）：别让 open("") 的 OSError 冒充「文件读不了」
            if not path.strip():
                print("❌ --file 不能为空（请传文本文件路径）", file=sys.stderr)
                return 1
        else:
            path = argv[0][len("--file="):]
            if len(argv) > 1:
                print("❌ --file 与位置文本不能同时使用，请二选一"
                      "（如需合并播报，请将内容一并写入文件后仅传 --file；"
                      "正文里要出现 --file 字样请整句加单引号）", file=sys.stderr)
                return 1
            if not path.strip():
                print("❌ --file= 缺少文件路径", file=sys.stderr)
                return 1
        # 引号包住的 ~ 不经 shell 展开（`--file '~/tts-output/x.txt'`）（第二十二轮
        # DS 小5）：补 expanduser，也保证上面的敏感路径比对拿到真实路径
        path = os.path.expanduser(path)
        src_path = path  # --file 来源记下路径：超长文本拉起 tts 时走 --file=（见下方 Popen）
        if _denied(path):
            # 敏感路径不读（第八轮 DS 硬1，第九轮扩名单）：失败留一行痕迹（MiMo 小4）
            print(f"❌ 拒绝读取敏感路径：{path}", file=sys.stderr)
            return 1
        try:
            if os.path.exists(path) and not os.path.isfile(path):
                # FIFO/目录/设备…存在但非普通文件拒读（第十八轮 Neon 硬1/DS 硬3，与
                # tts.py --file 同口径）：open 会卡死或读进无限流；不存在让下面
                # open 抛 OSError，走「无法读取文本文件」人话（缺文件语义不变）
                print(f"❌ --file 不是普通文件，拒绝读取：{path}", file=sys.stderr)
                return 1
            try:
                if os.stat(path).st_nlink > 1:
                    # 硬链接拒读（第二十一轮 DS 硬1）：realpath 不解硬链接，链接名
                    # 绕过敏感名单后内容会经播报送 TTS 网关出声外泄——nlink>1 一律拒
                    #（ERR_LOG 写面同口径）；stat 不到的缺文件交给下面 getsize 人话
                    print(f"❌ --file 拒绝读取硬链接（同一文件有多条目录项，防经链接"
                          f"把敏感文件内容送网关）：{path}", file=sys.stderr)
                    return 1
            except OSError:
                pass
            sz = os.path.getsize(path)
            if sz > 2 * 1024 * 1024:
                # 2MB 上限与 tts.py --file 同口径（第十八轮 Neon 硬1/DS 硬3）：
                # 本应 0.1 秒返回的前台调用不能整读巨型文件进内存
                print(f"❌ 文本文件过大（{sz / 1024 / 1024:.1f}MB > 2MB）：{path}"
                      "\n   请分段播报（长文本一次播报也会拖垮 TTS 网关）", file=sys.stderr)
                return 1
            with open(path, encoding="utf-8-sig") as f:
                text = f.read(2 * 1024 * 1024 + 1)
            if len(text) > 2 * 1024 * 1024:
                # getsize 后文件再长大（TOCTOU）也绝不整读进内存（第十九轮 Neon 小3/
                # DS 小2，与 asr 有界读同口径）：按字符数二次卡 2MB
                print(f"❌ 文本文件过大（> 2MB）：{path}"
                      "\n   请分段播报（长文本一次播报也会拖垮 TTS 网关）", file=sys.stderr)
                return 1
            text = text.strip()
        except (OSError, UnicodeDecodeError) as e:
            print(f"❌ 无法读取文本文件 {path}：{e}", file=sys.stderr)
            return 1  # 文件读不到：退出码非 0，守卫判「没播」才对称
        if not text:
            print(f"❌ 文件为空（无内容可播报）：{path}", file=sys.stderr)
            return 1  # 空/纯空白文件退 1：不出声就不能让守卫当成播过（第八轮三家共识）
    else:
        if argv and argv[0] == "--":
            argv = argv[1:]  # 选项终止符，不当文本念出来（其后是字面文本）
        argv = [a.strip() for a in argv if a.strip()]  # 空白参数不当文本；去空白再判纯选项（与守卫对称）
        text = " ".join(argv).strip()
        if not text:
            return 0  # 没文本不播（守卫判「没播」才对称）
        if all(_PURE_OPT.match(a) for a in argv):
            return 0  # 全是纯选项也不播（守卫判「没播」才对称）

    if "\x00" in text:
        # --file 读进二进制脏数据时文本会带 NUL：Popen 会抛 ValueError
        # （本机实测 both 平台同步抛「embedded null character」），预检给句人话
        # 并提前退 1（第十一轮 MiMo 小1）
        print("❌ 文本含 NUL 字节（文件疑似二进制/损坏），拒绝播报", file=sys.stderr)
        return 1

    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "close_fds": True,
    }
    # 缺 Key 同步探一下再拉起（第十轮 DS 小2）：这是最常见失败，放分离进程里会
    # 只写 err 日志、守卫看到退出 0 照常放行；同步退 1 才能被守卫催补追责
    try:
        get_api_key()
    except ConfigError as e:
        print(e, file=sys.stderr)  # ConfigError 自带 ❌ 前缀，别叠成 ❌❌（第十一轮 Neon 小3）
        return 1
    # 目录/日志/拉起失败都退 1 并留人话（第九轮 MiMo 小1）：裸 traceback 不该出现
    try:
        os.makedirs(os.path.dirname(ERR_LOG), exist_ok=True)
        # 预置符号/硬链接会让 open("ab") 把后台 stderr 追加进链接目标（settings.json
        # 等），是全家最后一个裸写点（第十七轮 DS 小1）：链接/硬链接/非普通文件占位
        # 一律只删目录项再新建（os.remove 对普通文件同样换成新档，不碰链接目标）
        try:
            st = os.lstat(ERR_LOG)
        except OSError:
            st = None  # 不存在/读不了都走「正常新建」
        if st is not None and (os.path.islink(ERR_LOG) or not os.path.isfile(ERR_LOG)
                               or st.st_nlink > 1):
            # islink/isfile 都在这里看目录项本体（isfile 跟随链接，islink 先兜住链接）；
            # st_nlink>1 认硬链接。命中就只删目录项，链接目标毫发无损。
            # 删除失败必须中止退 1（第十八轮 Neon 小2）：旧版 lstat/remove 同吞一个
            # except OSError: pass，删不掉的链接会落回 open("ab") 写穿链接目标——
            # 这里的 OSError 抛给外层「无法准备日志文件」退 1
            os.remove(ERR_LOG)
        # err 日志只追加不清理，加个大小上限轮转（超 512KB 丢弃旧内容），别无限涨
        try:
            if os.path.exists(ERR_LOG) and os.path.getsize(ERR_LOG) > 512 * 1024:
                os.remove(ERR_LOG)
        except OSError:
            pass
        err = open(ERR_LOG, "ab")
    except OSError as e:
        print(f"❌ 无法准备日志文件 {ERR_LOG}：{e}", file=sys.stderr)
        return 1
    kwargs["stderr"] = err

    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP：脱离当前控制台，父进程退出后继续运行
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True

    try:
        inline_argv = [sys.executable, TTS, "--play", "--", text]
        # 超长判定按「拼好的命令行实际长度」实测，不再拿字符数毛估（12-09 全量复审）：
        # Windows CreateProcessW 上限 32,767 UTF-16 码元，转义膨胀（引号/反斜杠）和
        # 4 字节 emoji（1 字符占 2 码元）都能让旧的「24K 字符」阈值失守（WinError 206）；
        # Linux 侧单参数上限 MAX_ARG_STRLEN≈128KB（UTF-8 字节），同样按字节实测。
        # 各留 2K 码元 / 20KB 余量给解释器路径与转义波动。
        # O(1) 短路挡超大文本（DeepSeek L3）：码点数超 3 万必超 32K 码元阈值（每码点
        # 至少 1 码元），直接走文件分支，别为整段文本做 list2cmdline+encode 两份
        # O(n) 临时拷贝——超大 --file 会 MemoryError 裸 traceback
        if src_path and (len(text) > 30000
                         or len(subprocess.list2cmdline(inline_argv).encode("utf-16-le")) // 2 > 30000
                         or len(text.encode("utf-8", "surrogatepass")) > 100 * 1024):
            # 超长文本才传路径不传全文（第十九轮 Neon 小2/DS 小1，第二十轮 Neon 小2
            # 收窄适用面）：`--file=绝对路径` 单 token
            # 形态防 `-` 开头相对文件名被 tts 的 argparse 当选项（第二十轮 Neon 小1）。
            # 调用方「返回后立刻删临时文件」会打断后台重读——仅超长文本有此窗口
            subprocess.Popen([sys.executable, TTS, "--play",
                              "--file=" + os.path.abspath(src_path)], **kwargs)
        else:
            # 阈值内（含全部摘要场景）直传文本：无后台重读、删临时文件不怕
            # text 前必须有 "--" 终止选项解析：摘要以 "-" 开头（如 "- 第一项…"）会被 argparse 当选项吞掉
            subprocess.Popen(inline_argv, **kwargs)
    except (OSError, ValueError) as e:
        # ValueError：参数含 NUL 等非法字符（上面已预检，兜个底）；OSError：拉不起进程
        print(f"❌ 后台播报进程启动失败：{e}", file=sys.stderr)
        err.close()
        return 1
    err.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
