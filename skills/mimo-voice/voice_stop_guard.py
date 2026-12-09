#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stop 钩子：语音简报开关开着时，主对话每轮收尾必须【真的执行过】语音播报。
正文里把命令写成文字不算数；cat/grep 碰到 speak_bg 字样不算数；跑了但报错不算数。
没跑就 block，让主 Agent 补跑再收尾。
开关：~/.config/mimo-tts/voice_reply.on（是普通文件=开；不存在或非普通文件=关，直接放行）
派活子进程：MIMO_VOICE_REPLY=0 时直接放行（子代理不播报）。
防死循环：stop_hook_active 为真时放行（最多催一次）。
2026-12-08 三家深审后修：播报判定收紧为「解释器+脚本+参数」真调用且 tool_result 非报错
（cat/grep/rm 等伪命中一律不算，tts.py --play 的「读给我听」算）；transcript 只读尾部
（大会话超 20s 钩子超时就静默失效；十六轮 DS 小3 改口径：注册的 timeout 是 20）；修前结构已对照真实 transcript 核实
（tool_result 带 tool_use_id/is_error，缺 is_error=成功）。
同日复审再收紧（Neon/MiMo 共识）：命令段首 token 必须是解释器本体（echo 里写
python 字样不算）；解释器与脚本之间只许 Python 选项（-c 后面是代码参数、
-m 按模块名导入，都不是被直接执行的脚本）；
speak_bg.py 之后必须有非重定向的非空文本参数（2>/dev/null 不是摘要）；
双引号内 \" 转义不再截断语句段。
三家第三轮再收紧：重定向符与目标成对跳过（`> /dev/null` 的目标不是摘要）；
`#` 注释、heredoc 体不当命令（写文档里的 speak_bg 字样不算）；纯选项（--、-v）
不是摘要；tts.py 的 --list/--clean/--help 先 return 不播放，带 --play 也不算；
回扫 end 偏移记账（每块只读新增段，块间零重复，O(文件)）。
三家第四轮再收紧：行切分用 split("\\n") 不用 splitlines（U+2028/U+2029/U+0085
会把一条 JSONL 切碎丢锚点）；`&` 紧邻 `>` 是重定向（2>&1、&>log）不切段；`<<<`
here-string 的第二/三个 `<` 不再误当 heredoc 定界符；命令位剥 `( `/`{ ` 分组括号、
认 bash/sh/zsh/dash -c 内层、timeout（含选项与时长）/sudo/nice/env 前缀；
纯选项参数 speak_bg 侧同步静默退出（守卫判没播 ⇒ 真的没播，不再双音轨）。
三家第五轮再收紧：`_tokens` 只剥最外层一对匹配引号（多剥会毁 bash -c 内层引号）
且未加引号的尾部 ) } 当分组语法剥掉；`>&`/`<<<` 进重定向表（成对跳目标）；
$(( … )) 算术里的 `<<` 是位移不是 heredoc；wrapper 值选项按前缀分表
（nice -n 5 / env -u FOO / sudo -u root 不再误拦——误拦＝催补跑＝双音轨）；
bash -lc/-ic 选项簇、powershell/pwsh -Command、cmd /c 的内层一并认；
引号不闭合＝bash 解析失败整条没执行，判「没播」。
三家第六轮再收紧：分词自写不再用 shlex（posix=False 不认 \\" 转义、posix=True 吃
Windows 路径反斜杠），双引号内 \\"/\\\\ 转义与 bash 对齐；引号外紧贴的括号是分组
语法剥干净（`"摘要")`、`("摘要")` 不再把 `)`/引号搅进值）；powershell/cmd 多 token
内层按「引号保留形态」拼回（带空格路径/# 开头摘要不劈裂）；tts.py 按 argparse
位置解析（`--` 后是文本、-o/--voice 等值选项吃下一个）；python --help/-V 先退出
不跑脚本；裸 (( … )) 算术同 $(( 记深度。
三家第七轮再收紧：CRLF 行尾 \\r 当空白（`--play\\r` 不再误拦、`--clean\\r` 不再误放）；
_join_cmd 先剥重定向再拼（`-Command '整串' 2>/dev/null` 剩一个时走去引号值）；
bash -l/-o pipefail -c、powershell -WindowStyle/-ExecutionPolicy -Command、cmd /s /c
的前置带值选项跳过再找 -c//c；heredoc 任意非空定界符都认（数字/中文也吞体）、
未闭合时剩余内容全是体不再解析、`<<` 不留裸 token 吞位置参数；催补文案改单引号
防 $()/反引号注入，并提示「确实播过就忽略」防 transcript 滞后双音轨。
三家第八轮再收紧：引号外 \\X 转义对齐 bash（`echo \\; python …` 的 \\; 不切段、
`echo \\"hi\\"` 不开引号、`'it'\\''s done'` 拼写合法），\\<换行>/\\CRLF 续行删干净
（残留 \\r 会劈词），heredoc 单槽改队列（`cat <<A; cat <<B` 两个体都吞），
FLAG 用 isfile（目录占位不当「开」）。已知边缘留档：`$(python speak_bg.py …)`、
反引号包裹、`xargs python speak_bg.py …`、`eval "python …"` 单字符串形态、
`cmd /c start python …`、`coproc`/`setsid`/`stdbuf` 外层启动器、
`python -m speak_bg …`（cwd/PYTHONPATH 对时 `__main__` 真会出声，但 -m 是按模块名
导入不是按脚本名直跑，判「没播」催补→双音轨边缘），在 shell 里会出声但
命令位不是解释器本体（-m 也不是），一律判「没播」催补——注入文案示范的是直跑命令，
触发面极小，接受不修（第八轮 MiMo 意见；eval 多参数形态第十二轮已认；
启动器形态第十三轮 MiMo 缺5 补档并加锚定用例；-m 形态第十五轮 MiMo 小3 补档同加锚定；
`case x in y) python …;; esac` 形态（case/in/模式词卡死命令位，判「没播」催补→双音轨
边缘）与 `#` 紧贴 `)`/`))` 的注释（`(echo x)#c; python …` 里 bash 当注释、守卫不认而
把后半句判「已播」→漏催一轮；修它要按词边界区分 $() 收尾与子壳层收尾，属解析级改动）
第十六轮 MiMo 小1/小2 同类存档＋锚定，接受不修）。第十七轮再补档同类形态：
`./speak_bg.py '…'`（shebang 直跑，命令位不是解释器本体）、`python -c 'import speak_bg…'`
（-c 是代码参数不是脚本）、`fish -c '…'`（fish 不在 _SHELL 里、-c 内层不再展开）、
`speak_bg.py "$EMPTY"`（变量展开静态不可知，`"$EMPTY"` 带引号算字面文本→判「已播」，
展开为空就漏吹一轮）——锁现状加锚定，接受不修；`sudo -v python …`（-v 只校验不执行
的说法跨版本不一、本机无 sudo 不可核实）同档处理但不加锚定，现状判「已播」。
第十八轮再补档同类边缘：`python speak_bg.py '…' && false`（前段真播报、`&&` 后段
失败把整条 tool_result 抹成报错→判「没播」催补→双音轨；成败按整条 Bash 调用粒度、
不按语句段粒度，修它要把 tool_result 拆到段级，解析级改动）——锁现状加锚定，接受不修。
第十九轮再补档同类边缘：`powershell -Command "if (1) { python …/speak_bg.py '…' }"`、
`cmd /c if exist x python …`（PS/CMD 内层串被 bash 语义的 _CMD_LEAD 递归套用，if/for/
foreach/try/switch 当前缀跳过后 1/exist 卡断命令位→判「没播」催补→双音轨；按各家
shell 语法分别跳控制关键字是解析级改动）——锁现状加锚定，接受不修。
三家第九轮再收紧：反斜杠转义字面参数（`\\#1`/`\\>90%`）算摘要文本不当注释/重定向，
双引号内 \\<换行>/\\CRLF 也是续行删掉（词内拼回），wrapper 早退形态（timeout --help、
env --help、sudo -V/-l、command -v/-V）不再误认播报、python -VV 同 -V 早退、
cmd //c//k 双斜杠写法照认（Git Bash 防 MSYS 转换的写法实际会执行），
催补文案摘要长度口径统一 20–40 秒（与 SessionStart 注入一致）。
三家第十轮再收紧：子壳层自身早退（bash/sh/zsh/dash --help/--version、powershell
-help/--help/-?、cmd /?）打印帮助即退出、内层 -c 不执行，不再递归误认；裸 `-` 是
stdin 脚本位（`python - speak_bg.py …` 不执行任何脚本）不跳过、卡断脚本位；
pythonw 解释器变体认（与 pyw 对称）；`<&` 重定向（`0<&-`）里的 & 不再误切段。
第二十一轮再补档同类边缘：`true || python speak_bg.py '…'`（|| 短路后段压根没跑、
整条却成功退出→判「已播」漏催一轮）、`python speak_bg.py '…' || true`（播报失败
被 || true 救平→整条成功→同样漏催）、`… | cat`（管道整体成功吞掉前段失败→漏催）
——与第十八轮 `&& false` 同根（成败按整条 Bash 调用粒度不按语句段/管道段粒度）、
方向相反，修它要把 tool_result 拆到段级，解析级改动，锁现状加锚定，接受不修；
`python speak_bg.py} '…'`（引号外尾部 `}` 被当分组语法剥掉→脚本名伪命中；真 bash
里 `}` 是词的一部分、脚本不存在会报错——tool_result 报错时判「没播」反而对，但
`; true`/`|| true` 把整条救成成功时就漏催；剥 `}` 与「报错不算数」两条一松一紧，
属词法级改动）——锁现状加锚定，接受不修。
"""
import json
import os
import re
import sys

FLAG = os.path.expanduser("~/.config/mimo-tts/voice_reply.on")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
TAIL_BYTES = 2 * 1024 * 1024  # 从尾部按 2MB 分块扫，防大会话把钩子拖过 20s 超时
MAX_SCAN_BYTES = 32 * 1024 * 1024  # 回扫上限：超大文件没找到锚点就按已扫部分处理


def _visible_text(s):
    """去掉 system-reminder 注入后还剩不剩真内容"""
    return REMINDER.sub("", s).strip()


def is_real_user(entry):
    """transcript 里的 user 条目有真用户文字才算（排除 tool_result、isMeta、纯注入、子代理）"""
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return False
    if entry.get("isMeta") or entry.get("isSidechain"):
        return False
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return bool(_visible_text(content))
    if isinstance(content, list):
        blocks = [x for x in content if isinstance(x, dict)]
        if any(x.get("type") == "tool_result" for x in blocks):
            return False
        for x in blocks:
            if x.get("type") == "text" and _visible_text(str(x.get("text") or "")):
                return True
            if x.get("type") in ("image", "document"):
                return True
        return False
    return False


def _read_lines(path):
    """读 transcript 行；超大文件从尾部按 2MB 分块往回扫到锚点为止（上限 32MB），
    不无条件全量读——单轮 >2MB 工具输出的大会话曾会把钩子拖过 10s 超时被静默放行。
    每块只读到上一块的起点（end 偏移记账）：块间零重复、零重复解析，回扫总量 O(文件)。
    跨块边界的整行在前一块完整保留（半行只丢尾不丢头）。找不到锚点/超上限时返回
    已扫部分（无锚点→主流程放行）。单行超 2MB 的极端情况只取到其头部，属可接受降级。
    边界边缘（第十九轮 MiMo 小4 提出、第二十轮 MiMo 小1 复审改实）：块首非行首时
    首行是跨块半行、只丢尾不丢头（半行段由下一块 next_end 交接补全）；「块内首个
    \\n 恰是块尾末字节且块首非行首」时丢的是该半行尾段（与旧版 readline 的
    actual_start >= end 跳块一致，存档不锚定）。行首块（前哨字节是 \\n）整块都是
    完整行照收不切头——旧版无条件切头会把 2MB 网格对齐的单行整条丢掉（第二十轮已修）。"""
    try:
        size = os.path.getsize(path)

        def _split_keep(text):
            # split("\n") 而非 splitlines()：后者按 Unicode 行边界（U+2028 等）切，
            # ensure_ascii=False 落盘的 JSONL 里这些字符裸存，一条会被切碎、锚点丢失。
            # 末尾换行带来的幽灵空段要丢掉，否则分块拼接会在块边界多出空行
            parts = text.split("\n")
            if text.endswith("\n") and parts:
                parts = parts[:-1]
            return parts

        def _load(fp):
            return _split_keep(fp.read().decode("utf-8", "replace"))

        with open(path, "rb") as f:
            if size <= TAIL_BYTES:
                return _load(f)
            acc = []  # 从尾往前累积的行（返回时按文件顺序）
            end = size
            scanned = 0
            carry = b""  # 跨块半行头交接（12-09 全量复审）：块首切下的半行头留内存、
                # 下一块拼到尾部，不重读——旧版靠下一块重读 [start, next_end) 补半行，
                # scanned 却按整块记账，连续 2MB 长行时成倍虚增、32MB 预算提前烧穿
                # 就丢锚点静默放行；零重读后「每块只读到上一块的起点」才真正成立，
                # scanned=实际读入字节（唯一覆盖），IO 与覆盖同口径双封顶
            while end > 0 and scanned < MAX_SCAN_BYTES:
                start = max(0, end - TAIL_BYTES)
                read_n = max(0, end - len(carry) - start)
                f.seek(start)
                data = f.read(read_n) + carry  # 合成块即真实 [start, end)：
                # 严格块内读（第十八轮 DS 小2）语义不变——旧的 f.readline() 丢边界
                # 半行会一路读到行尾，单行横跨多块时每块都从块起点读到文件尾，回扫
                # IO 退化成 O(n²)（100MB 单行累计 GB 级）、慢盘上能拖过钩子超时被
                # 静默放行；等价改法只在块内找换行
                carry = b""
                next_end = start  # 半行横跨整个块/空块：整块跳过时下一块从 start 接手
                if start > 0:
                    # 行首判定（第二十轮 MiMo 小1）：前一字节是 \n 时块首恰是行首，整块
                    # 都是完整行（end 恒在行边界：上一块 next_end 交接或文件尾），全收
                    # 不切头。旧写法无条件切掉首行，块内只有那一条完整行时（首个 \n 恰是
                    # 块尾末字节）切完剩空、整条完整行被丢——2MB 网格对齐的 JSONL 行会
                    # 整条消失（锚点/播报行丢了会误催补或漏催）
                    f.seek(start - 1)
                    at_line_head = f.read(1) == b"\n"
                    if not at_line_head:
                        nl = data.find(b"\n")
                        if nl < 0:
                            # 半行横跨整个块（单行 >2MB）：本块无完整行，直接往前找
                            scanned += read_n
                            end = start
                            continue
                        carry = data[:nl + 1]
                        data = data[nl + 1:]
                        # 边界半行的字节留给下一块当完整行（下一块 end 收到半行之后，
                        # 跨块整行零丢失——对齐旧版 end = readline 后 tell() 的语义）
                        next_end = start + nl + 1
                if not data:
                    # 非行首块切头后只剩空（nl 恰是块尾末字节）：丢半行尾段是既定降级，
                    # end = start（不能走 next_end=end 原地打转）；半行也不交接出去，
                    # 否则下一轮整块都是 carry、读不到新字节同样原地打转
                    carry = b""
                    scanned += read_n
                    end = start
                    continue
                chunk = _split_keep(data.decode("utf-8", "replace"))
                # 从尾往回扫，前面块里若有用户消息，后面块早已命中返回——只需判本块
                if any(is_real_user(_parse(x)) for x in chunk):
                    return chunk + acc
                acc = chunk + acc
                scanned += read_n
                end = next_end
            return acc
    except Exception:
        return []


def _parse(line):
    try:
        return json.loads(line)
    except Exception:
        return None


# 引号外 \X 转义的 X 集合（shell 元字符 + 空白）：`\'`、`\;`、`\"` 这类要当字面字符，
# 不能开引号/当分隔符/当重定向（第七轮 Neon 硬3）；普通 Windows 路径反斜杠（\U \p 等）不在此列
_ESC = set("\"'`;$&|<>()# \t-")


def _tokens(seg):
    """返回 (去引号值, 引号保留形态) 对；引号不闭合返回 None（bash 解析失败整条没执行）。
    判文本靠 raw 看带不带引号（`"#1 完成"` 是摘要，没引号的 `# 完成` 是注释）。
    自写分词不用 shlex（2026-12-08 第六轮）：posix=False 不认 \\" 转义，摘要里一个
    `\\"`（如 `"屏幕 27\\" 已校准"`）就误判引号不闭合、把真播报拦掉；posix=True
    又会吃掉 Windows 路径反斜杠。规则与 bash/_split_segs 对齐：单引号全字面；
    双引号内 \\"/\\\\ 转义成字面、其余反斜杠原样保留（Windows 路径）；引号外 \\X
    （X 是 _ESC 元字符或反斜杠）转义成字面 X、其余反斜杠原样保留；引号外紧贴的
    ( { 前缀与 ) } 后缀是 ( … )/ { …; } 分组语法剥掉（引号内的括号不动）；剥完
    变空的纯括号 token 丢掉（bash 不会把它传给命令）。raw 是「括号已剥、引号保留」
    形态（`"摘要")` 的 raw 是 `"摘要"`，调用方看 raw[0] 判引号）。"""
    out = []
    i, n = 0, len(seg)
    while True:
        # \r 也是空白：CRLF 命令的行尾 \r 不剥，`--play\r` 会匹配不上 --play 误拦、
        # `--clean\r` 又绕开 _EARLY_EXIT 误放（第七轮 Neon 意见）
        while i < n and seg[i] in " \t\r":
            i += 1
        while i < n and seg[i] in "({":
            i += 1  # 引号外的分组前缀（`(python …`、`{ python …`）
        if i >= n:
            break
        val, raws = [], []
        while i < n and seg[i] not in " \t\r":
            ch = seg[i]
            if ch == "'":
                q = seg.find("'", i + 1)
                if q == -1:
                    return None
                val.append(seg[i + 1:q])
                raws.append(seg[i:q + 1])
                i = q + 1
            elif ch == "\"":
                j = i + 1
                closed = False
                while j < n:
                    c = seg[j]
                    if c == "\\" and j + 1 < n:
                        nxt = seg[j + 1]
                        if nxt == "\n":
                            j += 2  # 双引号内 \<换行> 是续行，删掉（第九轮 DS 小6）
                            continue
                        if nxt == "\r" and j + 2 < n and seg[j + 2] == "\n":
                            j += 3  # CRLF 续行同上，连 \r 一起删
                            continue
                        if nxt in ("\"", "\\"):
                            val.append(nxt)  # bash：双引号内 \" \\ 转义成字面
                        else:
                            val.append(c)  # 其余反斜杠原样保留（Windows 路径）
                            val.append(nxt)
                        j += 2
                        continue
                    if c == "\"":
                        closed = True
                        break
                    val.append(c)
                    j += 1
                if not closed:
                    return None
                raws.append(seg[i:j + 1])
                i = j + 1
            elif ch == "\\":
                # 引号外 \X：元字符转义成字面（\' 不开引号、\; 不切段），
                # \X 的 X 不在 _ESC 时反斜杠原样保留（Windows 路径）（第七轮 Neon 硬3）
                nxt = seg[i + 1] if i + 1 < n else ""
                if nxt == "\\" or nxt in _ESC:
                    val.append(nxt)
                    raws.append(seg[i:i + 2])
                    i += 2
                else:
                    val.append(ch)
                    raws.append(ch)
                    i += 1
            elif ch in ")}":
                i += 1  # 引号外的分组后缀（`"摘要")`、`--play)`）
            else:
                val.append(ch)
                raws.append(ch)
                i += 1
        raw = "".join(raws)
        if raw:
            out.append(("".join(val), raw))
    return out


def _is_interp(tok):
    name = os.path.basename(tok.replace("\\", "/")).lower()
    return bool(re.match(r"^(pythonw|python(\d+(\.\d+)*)?|py|pyw)(\.exe|\.cmd|\.bat)?$", name))


def _skip_heredoc(cmd, body_start, delim, strip_tabs):
    """heredoc 体从 body_start 跳到定界符行之后；找不到定界符返回 None
    （不是 heredoc——比如 $((a << b)) 的位移——不吞任何内容）。"""
    p = body_start
    while p <= len(cmd):
        q = cmd.find("\n", p)
        line_end = q if q != -1 else len(cmd)
        line = cmd[p:line_end].rstrip("\r")  # 容忍 \r\n 换行
        if (line.lstrip("\t") if strip_tabs else line) == delim:
            return line_end + 1 if q != -1 else len(cmd)
        if q == -1:
            return None
        p = q + 1
    return None


def _split_segs(cmd):
    """按引号感知切 shell 语句段（摘要文本里的 & ; | 不切开）。
    双引号内 \\ 转义下一字符：`echo "a \\" ; python speak_bg.py x \\"` 不再切出伪段。
    引号外 \\X（X 是 _ESC 元字符或反斜杠）是转义字面量，原样进 cur 交给 _tokens 还原
    （`echo \\; python speak_bg.py` 的 \\; 不切段；`echo \\"hi\\"` 的 \\" 不开引号，
    第七轮 Neon 硬3）；\\<换行>（含 \\CRLF）是续行，删掉后前后并成同一段
    （`python \\` 换行 `speak_bg.py "摘要"` 是同一条命令，第七轮 DS 意见）。
    引号外词首的 # 是注释，吞到行尾（`# 备注; python speak_bg.py` 不再切出伪段）。
    heredoc 体不当命令（`cat <<EOF` 里写 python speak_bg.py 字样不算，防文档误命中）；
    单行多个 heredoc 排队依次吞体（`cat <<A; cat <<B` 的 B 体不再当命令，第八轮 Neon 小7）。"""
    segs, cur, quote = [], [], None
    heredocs = []  # [(定界符, <<-是否剥行首tab)] 队列，命令行到行尾后按序跳过各自 body
    arith = 0  # $(( … )) 深度：算术里的 << 是位移不是 heredoc（第五轮 DS 意见）
    i, n = 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            if quote == '"' and ch == "\\" and i + 1 < n:
                if cmd[i + 1] == "\n":
                    i += 2  # 双引号内 \<换行> 续行：\ 与换行都删（第九轮 DS 小6）
                    continue
                if cmd[i + 1] == "\r" and i + 2 < n and cmd[i + 2] == "\n":
                    i += 3  # CRLF 续行同上
                    continue
                cur.append(ch)
                cur.append(cmd[i + 1])
                i += 2
                continue
            cur.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            cur.append(ch)
            i += 1
            continue
        if ch == "\\":
            # 引号外反斜杠：转义对/续行原样保语义。raw 对（`\\;`）进 cur，
            # 由 _tokens 还原成字面字符——不能在这儿直接吞掉，_tokens 靠 raw 判引号。
            if i + 1 < n and cmd[i + 1] == "\n":
                i += 2  # 续行：\ 与换行都删掉，前后同一段（bash 语义）
                continue
            if i + 2 < n and cmd[i + 1] == "\r" and cmd[i + 2] == "\n":
                i += 3  # CRLF 续行：连 \r 一起删，残留 \r 会把词劈开（第八轮 Neon 小2）
                continue
            nxt = cmd[i + 1] if i + 1 < n else ""
            if nxt == "\\" or nxt in _ESC:
                cur.append(cmd[i:i + 2])  # 转义对原样留给 _tokens
                i += 2
            else:
                cur.append(ch)  # 普通 Windows 路径反斜杠
                i += 1
            continue
        if ch == "$" and i + 2 < n and cmd[i + 1] == "(" and cmd[i + 2] == "(":
            cur.append("$(")
            cur.append("(")
            arith += 1
            i += 3
            continue
        if ch == "(" and i + 1 < n and cmd[i + 1] == "(" and not (i > 0 and cmd[i - 1] == "$"):
            # 裸 (( … )) 算术命令：((a << b)) 的 << 是位移不是 heredoc（第六轮 MiMo 意见，
            # 与 $(( 同族）；深度同记，)) 处统一回落
            cur.append("((")
            arith += 1
            i += 2
            continue
        if ch == ")" and i + 1 < n and cmd[i + 1] == ")" and arith > 0:
            cur.append("))")
            arith -= 1
            i += 2
            continue
        if ch == "<" and arith == 0 and i + 1 < n and cmd[i + 1] == "<" \
                and not (i + 2 < n and cmd[i + 2] == "<") \
                and not (i > 0 and cmd[i - 1] == "<"):
            # heredoc 起始 <<[-] 定界符（<<< here-string 整体不是）；
            # 前后两个否定条件缺一不可：`<<<` 会在第二/三个 `<` 处凑出假 `<<`
            # （任意非空定界符都认，arith 已挡位移——别加「像变量名才认」的校验，
            # 那会退回第七轮漏 heredoc 的 bug（第十三轮 DS 小2））
            j = i + 2
            strip_tabs = False
            if j < n and cmd[j] == "-":
                strip_tabs = True
                j += 1
            while j < n and cmd[j] in " \t":
                j += 1
            if j < n and cmd[j] in "\"'":
                q = cmd.find(cmd[j], j + 1)
                delim = cmd[j + 1:q] if q != -1 else ""
                j = q + 1 if q != -1 else n
            else:
                while j < n and cmd[j] == "\\":  # <<\EOF 反斜杠转义的定界符
                    j += 1
                k = j
                while k < n and cmd[k] not in " \t\r\n;&|<>()":
                    k += 1
                delim = cmd[j:k]
                j = k
            if delim:
                # 任意非空定界符都认（数字/中文也行）：$((a << 2)) 的位移已由 arith 挡掉，
                # 这里再排除字母开头反而漏 `<<2`/`<<中文`（第七轮 DS 意见）；
                # 排队不设单槽：`cat <<A; cat <<B` 的两个 body 都要吞（第八轮 Neon 小7）
                heredocs.append((delim, strip_tabs))
            # 不向 cur 留裸 `<<`：它在 _has_text_arg 里会把后面的位置参数当重定向目标
            # 吞掉（`speak_bg.py <<EOF "摘要"` 的 "摘要" 是真文本，第七轮 Neon 意见）
            i = j
            continue
        if ch == "#" and (not cur or cur[-1] in " \t\n;&|("):
            # shell 注释：跳到行尾，后面的 ; 不能再切段
            while i < n and cmd[i] != "\n":
                i += 1
            continue
        if ch == "&" and ((i + 1 < n and cmd[i + 1] == ">") or (cur and cur[-1] in "<>")):
            # 2>&1、&>log、&>>log、0<&- 里的 & 是重定向的一部分，不是后台/&& 分隔符
            # （第十轮 Neon 小5：<& 同 >& 一样是重定向符，原来只认 > 后的 &）
            cur.append(ch)
            i += 1
            continue
        if ch in ";&|\n":
            # 续行不在这里判：\<换行> 已在上面的反斜杠分支整体吃掉（第八轮 Neon 小2）
            segs.append("".join(cur))
            cur = []
            if ch == "\n" and heredocs:
                # 命令行到此结束，各 heredoc 体按排队顺序从下一行到各自定界符行整体不当命令
                p = i + 1  # body 起点；每个 _skip_heredoc 返回下一个 body 的起点，不 +1
                stop = False
                while heredocs:
                    p = _skip_heredoc(cmd, p, *heredocs.pop(0))
                    if p is None:
                        # 定界符没闭合（或缩进 EOF）：bash 把剩余内容全当体，一条都不执行——
                        # 停止解析，别把 body 里的 speak_bg 字样误判成真播报（第七轮 DS 意见）
                        stop = True
                        break
                if stop:
                    break
                i = p
                continue
            i += 1
            continue
        cur.append(ch)
        i += 1
    segs.append("".join(cur))
    return segs


_REDIR_OP = re.compile(r"^(\d*)(&>>|&>|&>\||>&|>>|<<<|<<|<>|<&|>\||[<>])(.*)$")  # >log、2>&1、&>log、>&/dev/null、<<<here、0<&-、>|noclobber、&>|
# 长的在前：`<<<` 不能被 `<<` 吃掉一半、`>&`/`&>>` 各是独立运算符（第五轮修）
_NOEXEC = re.compile(r"^-[BbdEhiIOqsuvx]*[cm]")  # -c/-m 及捆绑形态（-mpy_compile、-um）
_VALUE_OPTS = {"-X", "-W", "--check-hash-based-pycs"}  # 后面跟值的 Python 选项（大小写敏感）
_PURE_OPT = re.compile(r"^--?$|^--?[A-Za-z][A-Za-z0-9_-]*$")  # --、-v 这类选项不是摘要文本
_EARLY_EXIT = {"--list", "--clean", "--help", "-h"}  # tts.py 这些模式先 return，不播放
_TTS_VAL_OPTS = {"-o", "--output", "--file", "--voice", "--style"}  # tts.py 吃值的选项
# python 自带帮助/版本：先打印就退出，后面的脚本根本不跑
# --help-env/--help-xoptions/--help-all（3.11+）同理，startswith 兜住后续新增（第十三轮 Neon 小7）
_EARLY_OPT = {"--help", "--version", "-h", "-V"}
_WRAPPER = {"env", "time", "nohup", "command", "sudo", "nice"}  # 命令前缀（KEY=val 同样跳过）
# wrapper 自己的早退形态（第九轮 DS 小4/MiMo 小2）：这些选项让 wrapper 打印帮助/
# 版本/列表后直接退出，后面的命令根本不会被执行——不算播报（伪命中一律不认）。
# sudo 的 -h 是 --host（带值），不在此列；command -v/-V 是查询不执行。
_WR_EARLY = {
    "command": {"-v", "-V", "--help", "--version"},
    "sudo": {"-V", "--version", "--help", "-l", "--list"},
    "env": {"-h", "-V", "--help", "--version"},
    "time": {"-h", "-V", "--help", "--version"},
    "nohup": {"-h", "-V", "--help", "--version"},
    "nice": {"-h", "-V", "--help", "--version"},
    "timeout": {"-h", "-V", "--help", "--version"},
}
_PY_EARLY = re.compile(r"^-V+$")  # python -VV/-VVV 同 -V：打印版本就退出（第九轮 DS 小4）
# py 启动器的早退形态（第二十一轮 DS 小2）：--list/--list-paths/-0/-0p 打印列表
# 即退出、后面的脚本根本没跑——不认的话 `py --list speak_bg.py '…'` 里后面的
# speak_bg.py 会被当真执行判已播（伪命中漏催）；这些形态对 CPython 同样是报错即
# 退出，break 安全。注意 -V:<tag> 不是早退（第二十二轮 Neon 硬1 纠二十一轮误判，
# 本机实测 `py -V:3 marker.py` 真执行脚本）：它是版本选择器、等价 `py -3.11`，
# 当早退会把真播报判没播催补出双音轨——照 -3.11 一样跳词续找脚本
_PY_LAUNCH_EARLY = {"--list", "--list-paths", "-0", "-0p"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# 段首关键字（小写精确匹配：大写 THEN/IF 不是 bash 关键字，不当关键字跳）：
# if/while/until 的条件、then/do/else/elif 的后随命令、! 的否定目标、exec 的替换
# 目标都是真会执行的命令，`if x; then python …` 按 ; 切段后段首是 then 不是命令名
# （第十一轮 DS 小2：漏认=催补=双音轨）。eval 多参数形态（`eval python …`，
# bash 会拼接参数执行）经跳词已认（第十二轮 MiMo 小1）；eval 的单字符串形态
# （`eval "python …"`）整串还原不了，同 $() 一起记已知边缘。
_CMD_LEAD = {"if", "while", "until", "then", "do", "else", "elif", "!", "exec", "eval"}
_SHELL = {"bash", "sh", "zsh", "dash"}  # bash -c '…' 里再套真播报
_SHELL_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")  # -c/-lc/-ic 选项簇（c 取下一参数当命令串）
# 这些选项后面跟值（按前缀分表）：nice -n 5 / env -u FOO / sudo -u root 的值
# 不能卡在命令位上——误拦真播报＝催补跑＝双音轨（2026-12-08 第五轮 MiMo 意见）
_VAL_OPTS = {
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "sudo": {"-u", "--user", "-g", "--group", "-p", "--prompt", "-r", "--role",
             "-t", "--type", "-h", "--host", "-U", "--other-user", "-T",
             "--command-timeout", "-D", "--close-from"},
    "time": {"-f", "--format", "-o", "--output"},
}
# powershell/pwsh 带值选项：-WindowStyle Hidden / -ExecutionPolicy Bypass 的值不能
# 卡在命令位上把后面的 -Command 挤丢（第七轮 Neon 意见；tts/asr 自己就这么调）。
# 不含 -File/-EncodedCommand（第十一轮 Neon 小1）：它们一出现本段就不再是
# PowerShell 命令——-File 之后全是脚本参数、-EncodedCommand 之后没有别的命令会执行，
# 再向后找 -Command 会把数据当命令伪命中（误判已播=漏催补）
_PS_VAL_OPTS = {"-windowstyle", "-w", "-executionpolicy", "-ep", "-inputformat",
                "-if", "-outputformat", "-of", "-version", "-v", "-workingdirectory",
                "-wd", "-settingsfile"}
# 命中即放弃本段的 PowerShell 选项（同上）；-e 歧义（EncodedCommand/ExecutionPolicy
# 两个前缀）时 powershell 自己就报错退出，放弃本段同样是对的
_PS_STOP = {"-file", "-f", "-encodedcommand", "-enc", "-ec", "-e"}
_DUR = re.compile(r"^(\d+(\.\d+)?[smhd]?)+$")  # timeout 的时长参数（5、1.5、1m30s）


def _has_text_arg(rest):
    """rest 里存在非空且非重定向/注释/纯选项的文本参数才算真摘要（rest 是 (值, 原始) 对）。
    带引号的参数是字面文本：`"#1 完成"`、`">90% 通过"` 都是摘要，不按注释/重定向剔。
    没引号的：重定向符与其目标成对跳过（`2> /dev/null` 的目标不是摘要），`#` 开头是注释。
    纯选项（`--`、`-v`）不是摘要：speak_bg 收到 `--` 剥掉后是空文本、静默退出。"""
    first = True  # 首个有效位置（跳过空白/重定向/注释后）
    i = 0
    while i < len(rest):
        t, raw = rest[i]
        t = t.strip()  # 去空白再判：speak_bg 侧也按去空白形态判纯选项，两边对称
        if not t:
            i += 1  # 空/纯空白参数不是摘要（speak_bg 侧同样静默，两边对称）
            continue
        # 反斜杠转义的字面参数（`\#1`、`\>90%`）也算字面文本：bash 传给 speak_bg 的
        # 是 #1/>90% 真会播，不当注释/重定向剔（第九轮 Neon 小2/DS 小5）
        quoted = bool(raw) and raw[0] in "\"'\\"
        if not quoted:
            m = _REDIR_OP.match(t)
            if m:
                i += 1 if m.group(3) else 2  # 目标黏连就自己完事；裸运算符连目标一起吃
                continue
            if t.startswith("#"):
                # 未引号 # 是注释到行尾（与 _split_segs 同口径，DeepSeek L1）：
                # `speak_bg.py #x 摘要.txt` 的 shell 只交 argv=[speak_bg.py]，
                # 摘要.txt 在注释里根本不执行——continue 会把它当正文误判已播
                break
        # 首个有效位置是裸 --file 即「文件模式」（Neon 复审8）：`--file -summary` 里
        # -summary 是文件名（形状同 _PURE_OPT）会被当纯选项跳过、误判没播催补，与
        # speak_bg 实播相撞双音轨。后续有任何非空参数就算真播报（文件成不成由
        # speak_bg 退码 + _voice_succeeded 把关）；判定不看引号——speak_bg 的
        # --file 分支看的是去引号 argv，引号包住的 --file 同样进文件模式
        if first and t == "--file":
            # 后续参数按主循环同口径剔除未加引号的重定向（含目标）与 # 注释（12-09
            # 全量复审）：`--file 2>/dev/null`/`--file >out.log` 的重定向不是文件名，
            # shell 剥掉后 speak_bg 收到裸 --file 退 1；旧版把重定向当非空参数误判
            # 有效播报，配合 `|| true` 直接漏催补。纯选项不剔（`--file -summary` 的
            # -summary 是文件名，speak_bg 会真去开它），遇首个剩余非空参数即算真播报
            j = i + 1
            while j < len(rest):
                t2, raw2 = rest[j]
                t2 = t2.strip()
                if not t2:
                    j += 1
                    continue
                quoted2 = bool(raw2) and raw2[0] in "\"'\\"
                if not quoted2:
                    m2 = _REDIR_OP.match(t2)
                    if m2:
                        j += 1 if m2.group(3) else 2
                        continue
                    if t2.startswith("#"):
                        # 同主循环：# 到行尾是注释，后面的"文件名"不存在（DeepSeek L1）
                        break
                return True
            return False
        first = False
        if _PURE_OPT.match(t):
            i += 1
            continue
        return True
    return False


def _join_cmd(pairs):
    """把 token 切片拼回命令串再递归判定。多 token 用「引号保留形态」拼：
    `cmd /c "C:/Program Files/…/python.exe" … "摘要"` 的带空格路径、`"#1 完成"`、
    `">90%"` 拼去引号值会被劈裂/当注释/当重定向（第六轮 Neon 意见）。
    单 token 用去引号值：`powershell -Command '整串'` 的整串本身就是命令。
    先剥未加引号的重定向 token（连目标）：`-Command '整串' 2>/dev/null` 剥完剩 1 个
    必须走去引号值分支，否则整串还带引号会被递归当成一个命令名（第七轮 Neon 意见）。"""
    keep = []
    i = 0
    while i < len(pairs):
        t, raw = pairs[i]
        # 反斜杠转义（`\>90%`）是字面文本，不当重定向剥（第九轮 DS 小5，与 _has_text_arg 对称）
        if raw and raw[0] not in "\"'\\":
            m = _REDIR_OP.match(t.strip())
            if m:
                i += 1 if m.group(3) else 2  # 目标黏连就自己完事；裸运算符连目标一起吃
                continue
        keep.append(pairs[i])
        i += 1
    if len(keep) == 1:
        return keep[0][0]
    return " ".join(raw for _t, raw in keep)


def _is_voice_cmd(cmd):
    """真正【执行】播报才算：
    - 语句段的命令位是解释器 + speak_bg.py + 非空非重定向文本参数（后台语音简报）
    - 语句段的命令位是解释器 + tts.py + --play（「读给我听」的阻塞播报，别逼出双音轨）
    echo/grep/rm 里写 python+speak_bg 字样不算；python -m py_compile 不算；
    `python speak_bg.py 2>/dev/null` 没有文本参数不算；只把命令写成文字更不算。
    """
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    segs = _split_segs(cmd)
    # 先全段校验引号（第十七轮 DS 小13）：旧逻辑逐段扫、前段命中真播报就早退，
    # 后面段的引号不闭合会被漏看——bash 对整条命令行是全有或全无，任一段坏＝
    # 整条没执行，必须先过一遍 _tokens 再逐段判播报
    if any(_tokens(seg) is None for seg in segs):
        return False  # 引号不闭合：bash 解析失败整条不执行，判「没播」
    for seg in segs:
        toks = _tokens(seg)  # [(去引号值, 原始), ...]；上面已滤掉 None
        i = 0
        while i < len(toks):
            val = toks[i][0]
            low = val.lower()
            if val in _CMD_LEAD:
                i += 1  # 段首关键字后一个 token 才是命令位（第十一轮 DS 小2）
                continue
            if _ASSIGN.match(val):
                i += 1  # VAR=val 前缀
                continue
            # 分组括号的剥离已在 _tokens 做完（引号外 ( { 前缀、) } 后缀）；这里再
            # lstrip 会把带引号的字面 `"(python"` 的括号剥掉（第七轮 Neon 意见，删）
            wname = os.path.basename(low.replace("\\", "/"))
            if wname.endswith(".exe"):
                wname = wname[:-4]  # env.exe / timeout.exe 同名认（对齐命令位归一，第十一轮 MiMo 小2）
            if wname in _WRAPPER or wname == "timeout":
                i += 1  # env/time/nohup/command/sudo/nice/timeout 前缀
                dead = False
                while i < len(toks) and toks[i][0].startswith("-"):
                    raw_opt = toks[i][0]
                    opt = raw_opt.split("=", 1)[0]
                    i += 1  # 前缀自带的选项
                    if opt in _WR_EARLY.get(wname, ()):
                        dead = True  # wrapper 早退形态：后面命令没执行，整段不算播报
                        break
                    if opt in _VAL_OPTS.get(wname, ()) and "=" not in raw_opt and i < len(toks):
                        i += 1  # -k 5 / -s TERM / nice -n 5 的值（--signal=TERM 自带值不吃下一个）
                if dead:
                    i = len(toks)  # 放弃本段（落到 i>=len 的 continue，看下一段）
                    break
                if wname == "timeout":
                    while i < len(toks) and _DUR.match(toks[i][0]):
                        i += 1  # 时长参数（timeout 5 / 1m30s python …）
                continue
            break
        if i >= len(toks):
            continue
        base = os.path.basename(toks[i][0].replace("\\", "/")).lower()
        if base.endswith(".exe"):
            base = base[:-4]  # bash.exe / powershell.exe 同名认（Windows 路径）
        if base in _SHELL:
            # bash -l -c / bash -o pipefail -c '…'：跳过前置选项（带值的连值一起吃）找 -c，
            # 内层按完整命令再判一层（第七轮三家共识：原来只看紧邻一个 token）
            k = i + 1
            while k < len(toks):
                t = toks[k][0]
                if t in ("--help", "--version"):
                    # 打印帮助/版本即退出，后面的 -c 根本不执行（第十轮 Neon 小4）
                    break
                if t == "-c" or _SHELL_C.match(t):
                    ci = k + 1
                    if ci < len(toks) and toks[ci][0] == "--":
                        # `bash -c -- '…'`：-c 与命令串之间的选项终止符不是命令串
                        # （12-09 全量复审，bash 实测 -- 被跳过、取下一词当 -c 的参数）；
                        # 旧版拿 `--` 递归判定即断链，漏认真播报误催补（双音轨）
                        ci += 1
                    if ci < len(toks) and _is_voice_cmd(toks[ci][0]):
                        return True
                    break
                if t == "--" or len(t) < 2 or t[0] not in "-+" or t == "-":
                    break  # 非选项词卡住：不是 -c 形态
                opt = t.split("=", 1)[0]
                k += 1
                if "=" not in t and k < len(toks) and (
                        opt in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file")
                        # 选项簇末位是 o/O 同样吃下一个词（第二十一轮 DS 小1）：
                        # `bash -euo pipefail -c …` 里 -euo 是 -e -u -o 三选项、
                        # -o 的值是 pipefail；旧写法只认裸 -o，pipefail 被当非选项词
                        # 断链、永远见不到 -c——真播报被判没播催补（双音轨）。
                        # 只认短选项簇（第二十二轮 Neon 小2）：-- 长选项（--no-foo
                        # 之类末位碰巧是 o）不是 o 簇，把下一个词当值吃会吞掉 -c
                        # 漏认播报；+O 与 -O 对称吃值（同裸单列）
                        or (not opt.startswith("--") and len(opt) > 2
                            and opt[0] in "-+" and opt[1:].isalpha()
                            and opt[-1] in "oO")):
                    k += 1  # -o pipefail / -O extglob 的值（--rcfile=/x 自带值不吃下一个）
            continue
        if base in ("powershell", "pwsh"):
            # powershell -NoProfile -WindowStyle Hidden -Command '…'：跳选项找 -c/-command，
            # 带值选项（-WindowStyle/-ExecutionPolicy…）连值一起吃，否则值词处就断链
            # 误拦真播报（第七轮 Neon 硬伤；项目自己的 tts/asr 就用这两种参数）
            k = i + 1
            while k < len(toks):
                t = toks[k][0]
                opt = t.lower().split("=", 1)[0]
                if opt in ("-?", "-help", "--help"):
                    # 打印帮助即退出，-Command 不执行（第十轮 Neon 小4；不收 -h，
                    # 撤成 -Host 之类缩写有歧义，误拦真播报才是大事故）
                    break
                if opt in _PS_STOP:
                    # -File 之后是脚本参数、-EncodedCommand 之后无命令可执行：
                    # 后面的 -Command '…' 只是数据不是命令（第十一轮 Neon 小1）
                    break
                if opt in ("-c", "-command") and k + 1 < len(toks):
                    if _is_voice_cmd(_join_cmd(toks[k + 1:])):
                        return True
                    break
                if not t.startswith("-") or t == "-":
                    break
                k += 1
                if opt in _PS_VAL_OPTS and "=" not in t and k < len(toks):
                    k += 1
            continue
        if base == "cmd":
            # cmd /s /c python …：/c 前可以有 /s /a /q /d 等开关（不带独立值），
            # /c 后面整段都是命令（多 token 按引号保留形态拼回去）（第七轮 DS 意见）。
            # Git Bash 写 cmd //c 防 MSYS 把 /c 转成路径，cmd 实际收到 /c 照样执行——
            # 双斜杠形态同样认（第九轮 MiMo 小3）
            k = i + 1
            while k < len(toks):
                t = re.sub(r"^/+", "/", toks[k][0].lower())
                if t == "/?":
                    break  # 打印帮助即退出，/c 不执行（第十轮 Neon 小4）
                if t in ("/c", "/k"):
                    if k + 1 < len(toks) and _is_voice_cmd(_join_cmd(toks[k + 1:])):
                        return True
                    break
                if not t.startswith("/") or len(t) < 2 or t.startswith(("/c", "/k")):
                    break
                k += 1  # /s /a /q /d /e:on 这类开关不带独立值
            continue
        if not _is_interp(toks[i][0]):
            continue  # 命令位不是解释器本体：echo python … 之类一律不算
        j = i + 1
        while j < len(toks):
            t = toks[j][0]
            name = os.path.basename(t.replace("\\", "/")).lower()
            if name in ("speak_bg.py", "tts.py"):
                break
            if t.startswith("-") and t != "-":
                # 裸 `-` 不是选项：是「脚本从 stdin 读」的脚本位，python - 后面的
                # speak_bg.py 只是 argv，什么都不会执行（第十轮 MiMo 小1，对齐 tts 分支）
                if _NOEXEC.match(t):
                    break  # -c 后面是代码参数、-m 按模块名导入，都不是被直接执行的脚本
                if t.split("=", 1)[0] in _EARLY_OPT or _PY_EARLY.match(t) \
                        or t.startswith("--help-") or t in _PY_LAUNCH_EARLY:
                    break  # python --help/-V/-VV/--help-* 先打印就退出，脚本根本没跑（第六轮 DS 意见，第九轮 DS 小4 扩 -V+，第十三轮 Neon 小7 扩 --help-*；第二十一轮 DS 小2 扩 py 启动器 --list/-0 形态；-V:<tag> 是版本选择器不早退、照 -3.11 跳词，第二十二轮 Neon 硬1 纠正）
                j += 1
                if t in _VALUE_OPTS and j < len(toks):
                    j += 1  # -X utf8 等带值选项连值一起吃掉（大小写敏感，-x/-q 是开关）
                continue
            break  # 非选项词卡在解释器与脚本之间（python foo.py speak_bg.py）→ 不算
        if j >= len(toks):
            continue
        name = os.path.basename(toks[j][0].replace("\\", "/")).lower()
        rest = toks[j + 1:]
        if name == "speak_bg.py":
            if _has_text_arg(rest):
                return True
        elif name == "tts.py":
            # 按 argparse 位置解析（第六轮 DS/MiMo 意见）：`--` 之后全是位置文本，
            # -o/--output/--file/--voice/--style 吃掉下一个值——`tts.py -- "文字" --play`
            # 的 --play 是文本没播放、`tts.py -o --play x` 的 --play 是 -o 的值，
            # 拍平成集合都会判错；`--play -- "--list"` 播的恰是文本 "--list"
            opts = set()
            no_opt = False
            k = 0
            while k < len(rest):
                t = rest[k][0]
                if not no_opt:
                    if t == "--":
                        no_opt = True
                    elif t.startswith("-") and t != "-":
                        opt = t.lower().split("=", 1)[0]
                        opts.add(opt)
                        if opt in _TTS_VAL_OPTS and "=" not in t:
                            k += 1  # 值选项把下一个 token 当值吃掉
                        k += 1
                        continue
                k += 1
            # --list/--clean/--help 先 return 不播放，带 --play 也不算播报过
            if "--play" in opts and not (opts & _EARLY_EXIT):
                return True
    return False


def _voice_tool_ids(lines, start):
    """收集本轮真正执行过播报的 Bash tool_use id"""
    ids = set()
    for line in lines[start:]:
        entry = _parse(line)
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        if entry.get("isSidechain"):
            continue
        msg = entry.get("message")
        if not isinstance(msg, dict):
            continue
        content = msg.get("content") or []
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") != "Bash":
                continue
            inp = block.get("input")
            cmd = inp.get("command") if isinstance(inp, dict) else None
            if _is_voice_cmd(cmd):
                tid = block.get("id")
                if isinstance(tid, str) and tid:
                    ids.add(tid)
    return ids


def _voice_succeeded(lines, start, ids):
    """播报命令的 tool_result 必须存在且非报错（执行失败/被拒不算播报过）"""
    for line in lines[start:]:
        entry = _parse(line)
        if not isinstance(entry, dict) or entry.get("type") != "user":
            continue
        if entry.get("isSidechain"):
            continue
        msg = entry.get("message")
        if not isinstance(msg, dict):
            continue
        content = msg.get("content") or []
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tid = block.get("tool_use_id")
            if isinstance(tid, str) and tid in ids and not block.get("is_error"):
                return True
    return False


def main():
    if not os.path.isfile(FLAG) or os.environ.get("MIMO_VOICE_REPLY") == "0":
        return
    try:
        # 必须按 UTF-8 读原始字节：中文 Windows 下 sys.stdin 默认 cp936，
        # 路径里的「测试用户」等字符会被 GBK 成对吞字节搞坏 JSON 转义（2026-12-08 Neon 审出）
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    if payload.get("stop_hook_active"):
        return  # 已经是补跑续轮，别再催，防死循环
    tp = payload.get("transcript_path")
    if not isinstance(tp, str) or not tp or not os.path.exists(tp):
        return
    lines = _read_lines(tp)
    if not lines:
        return

    last_user_idx = -1
    for i in range(len(lines) - 1, -1, -1):
        entry = _parse(lines[i])
        if is_real_user(entry):
            last_user_idx = i
            break

    if last_user_idx < 0:
        return  # 空 transcript 或找不到真实用户消息，无从判断，放行

    ids = _voice_tool_ids(lines, last_user_idx + 1)
    ran = bool(ids) and _voice_succeeded(lines, last_user_idx + 1, ids)

    if not ran:
        py = "python" if sys.platform == "win32" else "python3"
        print(json.dumps({
            "decision": "block",
            "reason": (
                "语音简报开关开着，但本轮没有成功执行过语音播报（把命令写成文字、"
                f"cat/grep 碰文件、或执行报错都不算）。请运行 {py} "
                "~/.claude/skills/mimo-voice/speak_bg.py '20–40 秒的摘要'，"
                "命令返回后结束本轮。摘要长度按内容需要（通常 20–40 秒），用单引号包"
                "（含单引号的文本改传 "
                "speak_bg.py --file 临时txt，临时 txt 统一放 ~/tts-output/——cwd 可能"
                "在 ~/.claude 等拒读目录里），别用双引号——$、反引号会被 shell 展开。"
                "若你确定本轮已成功执行过 speak_bg.py 或 tts.py --play（只是本钩子没看到），"
                "忽略本提示直接结束，别再跑一次（会双音轨）。"
            ),
        }, ensure_ascii=True))


if __name__ == "__main__":
    main()
