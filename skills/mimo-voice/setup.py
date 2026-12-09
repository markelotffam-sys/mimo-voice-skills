#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MiMo 语音工具箱 —— 首次配置向导

一步步引导你完成：依赖检查 → 输入 API Key → 选择网关 → 连通测试。
密钥只保存在本机 ~/.config/mimo-tts/，不会写入 skill 文件、不会上传。

用法：
    python setup.py
"""
import getpass
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tts
from config import CONFIG_DIR, CONFIG_FILE, ConfigError, KEY_FILE, get_api_key

GATEWAYS = {
    "1": ("官方 API 网关（推荐）", "https://api.xiaomimimo.com/v1"),
    "2": ("MiMo Token Plan 网关", "https://token-plan-cn.xiaomimimo.com/v1"),
}


def step(n, title):
    print(f"\n【{n}】{title}")


def _atomic_write_json(path, obj):
    """临时文件 + os.replace 原子落盘：settings.json 写坏=整份 Claude 配置没了。
    mkstemp 建文件即 0o600（config.json 可能带 api_key，别留默认 umask 的可读窗口）；
    随机名+O_EXCL 堵预置符号链接写穿，失败删临时件不留残留（第十三轮 Neon 小5/MiMo 小1）"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                               suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            # errors="replace"（第二十一轮 DS 小5）：config.json 里合法 JSON 的孤立
            # 代理字符（\udcff 之类）在 ensure_ascii=False 下 encode 抛
            # UnicodeEncodeError（ValueError 子类），step 4/5 只兜 OSError 会裸
            # traceback；替换符落盘虽损失这一个坏字符，但绝不炸向导
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)  # 只删目录项；失败残留的也是 0o600 随机名文件
        except OSError:
            pass
        raise
    if sys.platform != "win32":
        try:
            # 兜底：替换后的目标也确认收紧（settings.json 里也可能带 token，别只管 config.json）
            os.chmod(path, 0o600)
        except OSError:
            pass


def _atomic_create(path, text=""):
    """mkstemp+os.replace 原子创建/覆盖短文本（Key、开关文件）：path 被预置成符号/
    硬链接时 open("w")/O_TRUNC 会写穿链接目标（把 settings.json 等截成 0 字节），
    rename 换掉目录项本身、不碰链接目标（第十四轮 DS 小1/MiMo 小2）；
    mkstemp 建文件即 0o600，失败删临时件不留残留。"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                               suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _ask(prompt, default=""):
    """input + EOF 兜底：非交互环境（管道/CI）下裸 EOFError 会炸 traceback，而
    step 7/8 的 except 兜的是「配置写入失败」不是「读不到回答」（第十四轮 MiMo 小1）。
    读不到就按 default 走——各调用点对空串的处理本来就是「默认选项」。"""
    try:
        return input(prompt)
    except EOFError:
        print("  （非交互环境读不到输入，按默认继续）")
        return default


def _ask_secret(prompt):
    """getpass + EOF/OSError 兜底：同 _ask；返回空串让调用方的「保留原 Key/退出」分支处理。
    OSError 一并兜（第二十一轮 DS 小9）：无控制台/输入流被关时 getpass 抛的是
    OSError 不是 EOFError，漏兜会裸 traceback。"""
    try:
        return getpass.getpass(prompt)
    except (EOFError, OSError):
        print("  （非交互环境读不到输入，按默认继续）")
        return ""


def _gateway_ok(base):
    """网关地址格式校验（第十七轮 DS 小4 抽出可测）：urlsplit 对 http://[ 这类
    畸形地址抛 ValueError，按「格式不对」（False→重问）处理，不能裸 traceback 退出。"""
    try:
        p = urllib.parse.urlsplit(base)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)


def _covered_scripts(allow):
    """按脚本组返回最终 allow 已覆盖的标签（tts/asr/speak_bg/开关），缺的不出现。
    第 7 步收尾提示按实际组集报（12-09 全量复审）：只跳过 asr 时旧的二值判断
    （全覆盖/只两组）会把 tts 也说成弹确认，与现实矛盾。脏项（None/数字）混进来
    不能 TypeError——L446 曾在写盘成功后炸 TypeError，被兜成「自动写入失败」误导
    （第十四轮 Neon 小1/DS 小2）；限定本 skill 目录（skills/mimo-voice/），别把
    用户别处的 tts.py 规则算进提示（第十七轮 DS 小10：裸子串 "mimo-voice" 会把
    /other/mimo-voice/tts.py 也算成已安装，注释与实现此前不同口径）。"""
    out = []
    for script, label in (("tts.py", "tts"), ("asr.py", "asr"),
                          ("speak_bg.py", "speak_bg"),
                          ("voice_reply_switch.py", "开关")):
        if any(isinstance(r, str) and "skills/mimo-voice/" in r.replace("\\", "/")
               and script in r for r in allow):
            out.append(label)
    return out


def _load_json(path):
    """读 JSON 配置：文件不存在 → {}；存在但坏 → 抛错中止。
    绝不把解析失败当空配置返回——调用方会拿 {} 写回，把 settings.json 整份清空
    （UTF-8 BOM/手工编辑语法错误都会触发，2026-12-08 复审硬伤）。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"{path} 解析失败（{e}）。请先备份并手动修复该文件，向导拒绝覆盖写入")
    if not isinstance(data, dict):
        raise ValueError(f"{path} 顶层不是 JSON 对象。请先备份并手动修复该文件，向导拒绝覆盖写入")
    return data


def _hook_cmd(script_name):
    """与实际安装的 hooks 对齐：Windows 用 python -X utf8 + 正斜杠路径（防 cp936 炸）"""
    if sys.platform == "win32":
        p = os.path.expanduser(
            os.path.join("~/.claude/skills/mimo-voice", script_name)).replace("\\", "/")
        return f'python -X utf8 "{p}"'
    return f"python3 ~/.claude/skills/mimo-voice/{script_name}"


def _cmd_runs_script(command, script_name):
    """命令是否在跑这个脚本：按文件名边界精确匹配，不用子串——
    `my_voice_reply_hook.py`/`voice_reply_hook.py.bak` 里都含 `voice_reply_hook.py`，
    子串匹配会把别人的钩子误改成我们的命令甚至 purge 掉（第九轮 DS 小2）。
    边界=文件名前不能是字母/数字/下划线/点/横杠（路径分隔、引号都算边界）。
    第二十三轮 DS 硬2 再收紧：空格不再是边界——`echo voice_reply_hook.py`、
    `grep -n voice_reply_hook.py` 这种「只提到文件名」会命中，_register_hook 把
    用户无关钩子改写成我们的命令、purge 误删；现在文件名前必须是路径分隔或引号。
    代价：裸 `python voice_reply_hook.py`（相对路径无分隔符）不再判重，宁可重复
    注册也不动用户无关钩子。"""
    return bool(re.search(
        r"[/\\\"']" + re.escape(script_name) + r"(?![\w.-])",
        str(command)))


def _register_hook(conf, event, script_name):
    """按脚本文件名判重（不是全等命令串）：防 -X utf8/斜杠差异导致重复注册、双重注入。
    命中同名脚本但命令串是旧路径/旧写法时就地更新（重跑 setup 自愈，别让旧命令永远失效）。
    同事件里其余同名项一并删掉——只修一个留着旧的会双重注入/双重拦截（第七轮 DS 意见）。
    hooks/事件值被手工编辑成 null/非 list 时先归一（null 当空），别 AttributeError 中止注册；
    组内 hooks 非 list 归一成 []、去重清空的组删掉不留空壳、非 dict 垃圾组删掉
    （留着可能让整个事件被 Claude Code 忽略，第八轮 Neon/DS 共识）"""
    want = _hook_cmd(script_name)
    hooks_all = conf.setdefault("hooks", {})
    if not isinstance(hooks_all, dict):
        hooks_all = conf["hooks"] = {}
    grp = hooks_all.setdefault(event, [])
    if not isinstance(grp, list):
        grp = hooks_all[event] = []
    changed = False
    kept_first = False
    out = []
    for g in grp:
        if not isinstance(g, dict):
            changed = True  # 垃圾组删掉：留着可能让整个事件被 Claude Code 忽略（第八轮 DS 小4）
            continue
        hooks = g.get("hooks")
        if not isinstance(hooks, list):
            g["hooks"] = hooks = []  # null/非 list 归一成空 list（同上）
            changed = True
        kept = []
        for h in hooks:
            if not isinstance(h, dict):
                # 条目级非 dict 垃圾同组级口径删掉（第十九轮 MiMo 小1）：留着可能
                # 让整个事件被 Claude Code 忽略，与组级清理保持一致
                changed = True
                continue
            if _cmd_runs_script(h.get("command", ""), script_name):
                if not kept_first:
                    kept_first = True
                    if str(h.get("command", "")) != want:
                        h["command"] = want
                        changed = True  # 修了旧命令
                    try:
                        cur_to = int(h.get("timeout") or 0)
                    except (TypeError, ValueError):
                        cur_to = 0
                    if cur_to < 20:
                        # 10s 对 32MB 回扫预算零余量，慢盘/冷缓存上守卫会被超时静默
                        # 放行（第十一轮 MiMo 小4）；低于 20 的提到 20，用户自己设的更大值不动
                        h["timeout"] = 20
                        changed = True
                    kept.append(h)
                else:
                    changed = True  # 多余的同名项：删（去重）
                continue
            kept.append(h)
        if len(kept) != len(hooks):
            g["hooks"] = kept
            changed = True
        if not kept and "matcher" not in g:
            # 空壳组（无 matcher 且无钩子）不留：`{"hooks": None}` 归一成 [] 后
            # len(kept)==len(hooks) 不触发上面的删，会漏成 {"hooks": []} 空壳
            # （第九轮 DS 小3）；带 matcher 的空组是别处的占位，不动
            changed = True
            continue
        out.append(g)
    grp[:] = out
    if not kept_first:
        grp.append({"hooks": [{"type": "command", "command": want, "timeout": 20}]})
        changed = True
    return changed


def _ensure_allow(conf):
    """取 settings.json 的 permissions.allow，null/非 list 先归一（第七轮 Neon 意见）。
    返回可就地 extend 的列表；调用方落盘职责不变。"""
    perms = conf.setdefault("permissions", {})
    if not isinstance(perms, dict):
        perms = conf["permissions"] = {}
    allow = perms.setdefault("allow", [])
    if not isinstance(allow, list):
        allow = perms["allow"] = []
    return allow


def _filter_ext_rules(added, allow, ask_fn=None):
    """SKILL.md 教用户「介意就删掉 tts/asr 两组」——删过之后重跑 setup 不能悄悄加回
    （第九轮 DS 硬1）：某脚本规则一条不剩＝老用户删过整组，按脚本问一句（12-09 全量
    复审改逐脚本判定：旧版把 tts/asr 混判，只删过 asr 时问句「没有 tts/asr 规则」
    与现实矛盾）；某脚本还剩任何一条就当没删干净，缺口照常补齐不打扰（用户删的粒度
    是整组，见 SKILL.md）。全新安装（一条 mimo-voice 规则都没有）默认全加。
    allow 里混入非字符串脏项（手工编辑的 null/数字）不崩（第十轮 Neon 小3）。"""
    if ask_fn is None:
        ask_fn = input
    # 同 _covered_scripts 的目录口径（第十七轮 DS 小10）：别处的 mimo-voice 规则
    # 不算「本 skill 装过」，否则老用户误判成删过、全新安装被误问一句
    had_voice = any(isinstance(r, str) and "skills/mimo-voice/" in r.replace("\\", "/")
                    for r in allow)
    if not had_voice:
        return added
    skipped = []
    for script, label, act in (("tts.py", "tts", "「读给我听」"),
                               ("asr.py", "asr", "「听」")):
        ext_s = [r for r in added if script in r]
        have = any(isinstance(r, str) and "skills/mimo-voice/" in r.replace("\\", "/")
                   and script in r for r in allow)
        if not ext_s or have:
            continue
        ans = ask_fn(f"  白名单里没有 {label} 规则（可能被你手动删过），要加回吗？"
                     "[y/N] ").strip().lower()
        if ans not in ("y", "yes"):
            added = [r for r in added if r not in ext_s]
            skipped.append((label, act))
    if skipped:
        print("  已跳过 " + "/".join(s[0] for s in skipped) + " 规则（"
              + "、".join(s[1] for s in skipped) + " 会弹权限确认）")
    return added


def _plan_allow_rules(allow, ask_fn=None):
    """第 7 步要补写的 allow 规则整段接线：生成 24 条候选 → 剔掉已在 allow 的
    （重跑不重复追加）→ 缺 tts/asr 时经 _filter_ext_rules 问一句。抽成函数是为了
    回归测试能直连整条链（第十一轮三家硬伤：原来接线处把未定义的 added 传给
    _filter_ext_rules，UnboundLocalError 被宽 except 吞成「自动写入失败」，
    白名单一条都没写进去，而孤立单测 _filter_ext_rules 根本照不到接线）。"""
    rules = []
    for interp in ("python3", "python", "py -3"):
        for script in ("tts.py", "asr.py", "speak_bg.py", "voice_reply_switch.py"):
            base_cmd = f"Bash({interp} ~/.claude/skills/mimo-voice/{script}"
            rules.append(base_cmd + " *)")
            rules.append(base_cmd + ")")
    added = [r for r in rules if r not in allow]
    return _filter_ext_rules(added, allow, ask_fn)


def _purge_stale_hooks(conf):
    """清掉注册错事件的旧钩子：voice_reply_hook 只该在 SessionStart（UserPromptSubmit
    逐轮注入已弃用，留着会双重注入）、voice_stop_guard 只该在 Stop。返回是否改动。"""
    keep = {"voice_reply_hook.py": "SessionStart", "voice_stop_guard.py": "Stop"}
    changed = False
    hooks_all = conf.get("hooks")
    if not isinstance(hooks_all, dict):
        return False  # 顶层 hooks 被手工写坏：别 AttributeError 掀桌（注册时会归一，第八轮 Neon 小5）
    for event, groups in hooks_all.items():
        if not isinstance(groups, list):
            continue  # 手工编辑写坏的非 list 值不碰（注册时会归一）
        for g in list(groups):
            if not isinstance(g, dict):
                continue
            hooks = g.get("hooks")
            if not isinstance(hooks, list):
                continue  # 手工编辑写坏的非 list 值不碰（注册时会归一，第七轮 DS 意见）
            kept = [h for h in hooks if not (
                isinstance(h, dict) and any(
                    _cmd_runs_script(h.get("command", ""), name) and event != ev
                    for name, ev in keep.items()))]
            if len(kept) != len(hooks):
                g["hooks"] = kept
                changed = True
                if not kept:
                    # 只删「清掉过期钩子后变空」的组；原本就空的无关组不动（第六轮 Neon 意见）
                    groups.remove(g)
    return changed


def main():
    problems = []  # 半路失败的步骤：结尾别打「✅ 配置完成」假装全部成功（第六轮 DS 意见）
    print("=" * 56)
    print("  MiMo 语音工具箱 · 首次配置向导")
    print("=" * 56)

    step(1, "检查 Python 版本")
    ok = sys.version_info >= (3, 8)
    print(f"  {'✅' if ok else '❌'} Python {sys.version.split()[0]}（需要 >= 3.8）")
    if not ok:
        raise SystemExit("请升级 Python 后重试")

    step(2, "检查录音依赖 sounddevice + numpy（语音输入需要，可选）")
    missing = []
    for mod in ("sounddevice", "numpy"):
        try:
            __import__(mod)
            print(f"  ✅ {mod} 已安装")
        except (ImportError, OSError):
            # OSError：sounddevice 装了但 PortAudio 动态库缺失（import 时就炸）
            missing.append(mod)
    if missing:
        ans = _ask(f"  未安装 {'、'.join(missing)}，现在安装吗？[Y/n] ").strip().lower()
        if ans in ("", "y", "yes"):
            r = subprocess.run([sys.executable, "-m", "pip", "install", *missing], check=False)
            still = []
            importlib.invalidate_caches()  # 同进程刚装完，清掉 import finder 缓存再查
            for mod in missing:  # 装完复查：pip 失败别让 setup 假装成功继续往下走
                try:
                    __import__(mod)
                except (ImportError, OSError):
                    # OSError 同首查：装了包但 PortAudio 动态库缺失，重装 pip 包也没用
                    still.append(mod)
            if r.returncode != 0 or still:
                print(f"  ❌ 安装未成功（{('pip 退出码 ' + str(r.returncode) + '；') if r.returncode else ''}"
                      f"仍缺 {'、'.join(still or missing)}）")
                print(f"     请手动执行：{sys.executable} -m pip install {' '.join(missing)} 后重跑 setup.py")
                problems.append("依赖安装未成功")
        else:
            print("  ⚠️ 跳过：语音输入（录音）将不可用，语音合成不受影响")

    step(3, "检查播放器 ffplay / afplay / aplay（语音播放需要）")
    import platform as plat
    if tts._find_ffplay() or plat.system() == "Darwin" or shutil.which("afplay") \
            or shutil.which("aplay"):
        print("  ✅ 播放器可用（ffplay/afplay/aplay，含 WinGet 安装的 ffplay）")
    elif sys.platform == "win32":
        print("  ✅ 未找到 ffplay，将使用 Windows 内置 SoundPlayer 兜底播放")
        print("     （可选安装 ffmpeg 获得更佳兼容：winget install Gyan.FFmpeg）")
    else:
        print("  ⚠️ 未找到 ffplay/afplay/aplay：仍可生成 wav 文件，但不能自动播放")
        print("     安装 ffmpeg 后恢复（Mac: brew install ffmpeg；Linux: sudo apt install ffmpeg）")

    step(4, "配置 API Key（仅保存到本机）")
    print("  Key 获取：platform.xiaomimimo.com 控制台创建（详见 SKILL.md）")
    existing = ""
    try:
        existing = get_api_key()
    except ConfigError:
        pass
    # 区分「已落盘」和「只在环境变量里」：只有 env 时回车保留会假承诺已保存
    disk_key = ""
    try:
        with open(KEY_FILE, encoding="utf-8-sig") as f:
            disk_key = f.read().strip()
    except (OSError, UnicodeDecodeError):
        # 旧 key 文件含非法 UTF-8 字节也别崩：当成没存过，后面重配覆盖
        pass
    if not disk_key:
        try:
            raw_k = _load_json(CONFIG_FILE).get("api_key")
            # 非字符串 api_key（手工写坏成数字/对象）不算已落盘 Key——str() 包一层
            # 会把 123 变成 "123" 误判有 Key，漏掉「仅依赖环境变量」警告（第七轮 Neon 意见）
            if isinstance(raw_k, str):
                disk_key = raw_k.strip()
        except (ValueError, AttributeError):
            pass
    if existing:
        print("  （已检测到已有 API Key 配置）直接回车保留原 Key，或输入新 Key 覆盖")
    key = _ask_secret("  请粘贴你的 API Key（输入不回显）: ").strip()
    if not key and existing and not disk_key:
        print("  ⚠️ 当前 Key 只来自环境变量 MIMO_API_KEY，本机没有保存——换终端/清环境变量就会缺 Key")
        key = _ask_secret("  请再贴一次 Key 落盘（直接回车=不落盘，仅依赖环境变量）: ").strip()
        if not key:
            print("  ⚠️ 未落盘：仅依赖 MIMO_API_KEY 环境变量（不推荐）")
    elif not key and existing:
        print("  ✅ 已保留原 Key")
        if os.environ.get("MIMO_API_KEY", "").strip():
            # 回车保留路径也要提示（第二十一轮 DS 小10）：环境变量优先级最高，
            # 实际用的可能不是「保留的原 Key」，只说「已保留」会误导
            print("  ⚠️ 但环境变量 MIMO_API_KEY 非空，它的优先级最高——实际用的是环境变量的 Key")
    elif not key:
        raise SystemExit("❌ 未输入 Key，退出")
    if key:
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            # mkstemp+replace（第十四轮 DS 小1）：KEY_FILE 被预置成符号/硬链接时
            # open("w")/O_TRUNC 会写穿链接目标，rename 只换目录项；mkstemp 自带
            # 0o600，覆盖旧文件再补 chmod 收紧（第六轮 Neon 意见）
            _atomic_create(KEY_FILE, key)
            try:
                os.chmod(KEY_FILE, 0o600)
            except OSError:
                pass
            print(f"  ✅ 已保存到 {KEY_FILE}")
        except OSError as e:
            # 落盘失败别裸 traceback 摔死向导，也别打 ✅ 假装已保存（第九轮 MiMo 小5）
            print(f"  ❌ Key 写入失败：{e}\n     请检查磁盘空间与 {CONFIG_DIR} 目录权限后重跑 setup.py")
            problems.append("Key 保存失败")
            key = ""  # 没存上就别再走「清旧 api_key」的落盘流程
        # config.json 的 api_key 优先级比 mimo_key.txt 高，留着会把新 Key 静默遮蔽
        if key:
            try:
                cfg = _load_json(CONFIG_FILE)
            except ValueError as e:
                raise SystemExit(f"❌ {e}")
            if cfg.get("api_key"):
                cfg.pop("api_key")
                try:
                    _atomic_write_json(CONFIG_FILE, cfg)
                    print("  ✅ 已清除 config.json 里的旧 api_key（避免遮蔽新 Key）")
                except OSError as e:
                    print(f"  ⚠️ 清除旧 api_key 失败（{e}）：新 Key 可能被 config.json 里的旧值遮蔽")
                    problems.append("旧 api_key 清除失败")
        env_key = os.environ.get("MIMO_API_KEY", "").strip()
        if env_key:
            print("  ⚠️ 环境变量 MIMO_API_KEY 非空，它的优先级最高——刚保存的 Key 会被它盖住")

    step(5, "选择 API 网关")
    try:
        cfg = _load_json(CONFIG_FILE)
    except ValueError as e:
        raise SystemExit(f"❌ {e}")
    # api_base 非字符串（手工编辑写坏）时别 AttributeError，当没配过处理；
    # 纯空白串不算「已配置」（对齐 config.get_api_base 的 strip 口径，第十一轮 Neon 小5）
    base_raw = cfg.get("api_base")
    current_base = base_raw.strip().rstrip("/") if isinstance(base_raw, str) else ""
    for k, (name, url) in GATEWAYS.items():
        mark = "（当前）" if current_base == url else ""
        print(f"  {k}. {name}  {url}{mark}")
    print("  3. 手动输入其他网关地址")
    if current_base:
        print(f"  当前已配置：{current_base}")
        choice = _ask("  请选择（直接回车=保留当前网关）: ").strip()
    else:
        choice = _ask("  请选择 [1]: ").strip() or "1"
    if not choice:
        base = current_base or GATEWAYS["1"][1]
    elif choice in GATEWAYS:
        base = GATEWAYS[choice][1]
    else:
        while True:
            base = _ask("  请输入网关地址（需以 http:// 或 https:// 开头）: ").strip().rstrip("/")
            if not base:
                # 空值写进去会静默变成官方默认网关，Token Plan 用户 401 还以为已保存
                base = current_base or GATEWAYS["1"][1]
                print(f"  ⚠️ 未输入地址，沿用：{base}")
                break
            if _gateway_ok(base):
                break
            # 缺协议头的裸域名写进去，tts/asr 会抛 unknown url type，用户看不懂；
            # 畸形地址（http://[ 之类）urlsplit 抛 ValueError 也走这里重问而不是
            # 裸 traceback（第十七轮 DS 小4，校验抽 _gateway_ok 可测）
            print("  ❌ 地址需以 http:// 或 https:// 开头（如 https://example.com/v1），请重输")
    cfg["api_base"] = base  # 合并更新，保留 style/voice 等既有偏好
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        _atomic_write_json(CONFIG_FILE, cfg)
        print(f"  ✅ 网关已保存：{base}")
    except OSError as e:
        # 同第 4 步：落盘失败给人话并计入 problems，别裸 traceback（第九轮 MiMo 小5）
        print(f"  ❌ 网关配置写入失败：{e}\n     请检查磁盘空间与 {CONFIG_DIR} 目录权限后重跑 setup.py")
        problems.append("网关配置写入失败")
    print("  （可选偏好后续可写入 config.json：voice / style；Key 建议存 mimo_key.txt——"
          "注意 config.json 的 api_key 优先级更高，已配 api_key 会盖住 mimo_key.txt）")
    env_base = os.environ.get("MIMO_API_BASE", "").strip()
    if env_base:
        print(f"  ⚠️ 环境变量 MIMO_API_BASE 非空，它的优先级最高——刚保存的网关会被它盖住")

    step(6, "连通测试（合成一句 2 秒语音）")
    try:
        out = os.path.join(tts.OUT_DIR, "setup_test.wav")
        dur = tts.synth("配置成功，语音工具箱已就绪。", out)
        print(f"  ✅ 语音合成正常（{dur:.1f} 秒）→ {out}")
    except (Exception, SystemExit) as e:  # synth 的 API 报错是 SystemExit
        print(f"  ❌ 测试失败：{e}")
        print("  常见原因：Key 错误 / 选错网关（Token Plan 的 Key 需选 Token Plan 网关）")
        print("\n" + "=" * 56)
        print("  ❌ 配置未完成：连通测试失败，修好 Key/网关后重跑 setup.py")
        print("=" * 56)
        raise SystemExit(1)  # 失败别 exit 0 装成功（第六轮 DS 意见）

    step(7, "配置 Claude Code 权限白名单（免去每次播报弹确认）")
    try:
        settings = os.path.expanduser("~/.claude/settings.json")
        conf = _load_json(settings)
        allow = _ensure_allow(conf)  # null/非 list 归一，别让白名单写入静默失败
        # 覆盖 macOS/Linux（python3）与 Windows（python / py -3）三种命令名；
        # 每个脚本都要「带参数」和「无参数」两种形态（`xxx *` 不匹配裸命令）
        added = _plan_allow_rules(allow, ask_fn=_ask)
        if added:
            allow.extend(added)
            os.makedirs(os.path.dirname(settings), exist_ok=True)
            _atomic_write_json(settings, conf)
            print(f"  ✅ 已写入 {len(added)} 条 allow 规则 → {settings}")
        else:
            # added 空有两种成因（规则早已存在 / 用户在选择题里跳过了 tts/asr），
            # 「已存在」定性文案会和下面「已按你的选择只放行」自相矛盾（第十五轮 DS 小4）
            print("  ✅ 无需新增 allow 规则（已存在，或按前面的选择跳过了 tts/asr）")
        covered = _covered_scripts(allow)
        missing = [x for x in ("tts", "asr", "speak_bg", "开关") if x not in covered]
        if not missing:
            print("  （覆盖 tts/asr/speak_bg/开关四个脚本，否则每轮播报都会弹权限确认）")
        else:
            # 用户在选择题里跳过了 tts/asr：提示要与实际写入一致（第十三轮 Neon 小6，
            # 12-09 全量复审改组集动态报）：只跳过 asr 时旧文案「只放行 speak_bg/开关
            # 两组；tts/asr 会弹确认」把 tts 也说成弹确认，与现实矛盾
            print(f"  （已按你的选择只放行 {'/'.join(covered) or '（无）'}；"
                  f"{'/'.join(missing)} 会弹确认）")
    except (OSError, ValueError, TypeError, EOFError) as e:
        # 只兜可预期的运行时故障（IO 坏/JSON 坏/脏类型/非交互 EOF）；编程错误
        # （NameError 等）要炸出来，别再被宽 except 吞成「自动写入失败」——
        # 第十一轮 DS 硬1 的 UnboundLocalError 就藏在这层兜底里
        print(f"  ⚠️ 自动写入失败（可手动添加）：{e}")
        problems.append("权限白名单写入失败")

    step(8, "可选：语音简报（每轮回答后自动语音总结）")
    ans = _ask("  要开启语音简报吗？[y/N] ").strip().lower()
    if ans in ("y", "yes"):
        try:
            settings = os.path.expanduser("~/.claude/settings.json")
            conf = _load_json(settings)
            # SessionStart：会话开始注入一次指令（进缓存前缀，省 token）
            # Stop：每轮收尾核对真的跑了 speak_bg，没跑就催补（2026-12-08 三家深审：两个都要）
            added_ss = _register_hook(conf, "SessionStart", "voice_reply_hook.py")
            added_st = _register_hook(conf, "Stop", "voice_stop_guard.py")
            purged = _purge_stale_hooks(conf)  # 旧版 UserPromptSubmit 注入残留要清
            if added_ss or added_st or purged:
                os.makedirs(os.path.dirname(settings), exist_ok=True)
                _atomic_write_json(settings, conf)
            print(f"  ✅ 钩子已注册（SessionStart 注入指令 + Stop 收尾兜底）")
            print(f"     SessionStart: {_hook_cmd('voice_reply_hook.py')}")
            print(f"     Stop:        {_hook_cmd('voice_stop_guard.py')}")
            # 开关文件失败要和钩子注册分开报（第十三轮 MiMo 小2）：钩子已落盘时
            # 别再让用户照 SKILL.md 片段手动补注册（会重复注册）
            try:
                # 创建开关文件复用 voice_reply_switch._touch_flag（Neon 复审12）：
                # win32 下 FLAG 被「指向目录的符号链接」占位时要先摘链接再原子建文件
                # （第二十二轮 Neon 小6），_atomic_create 遇同种占位 os.replace 会
                # PermissionError、开开关静默失败——两处口径别漂移（_touch_flag 自带
                # makedirs）。混合版本安装（本文件新、switch 旧无 _touch_flag）回退
                # _atomic_create 保底建文件（DS 复核意见）
                try:
                    from voice_reply_switch import _touch_flag
                except ImportError:
                    # 回退路径自建目录（12-09 全量复审待复核点③）：_touch_flag 自带
                    # makedirs、_atomic_create 不带——混合版本安装且 ~/.config/mimo-tts/
                    # 不存在时 mkstemp 抛 FileNotFoundError，开关没开成却报「开关文件
                    # 创建失败」，让人白查文件不查目录
                    os.makedirs(CONFIG_DIR, exist_ok=True)
                    _atomic_create(os.path.join(CONFIG_DIR, "voice_reply.on"))
                else:
                    _touch_flag()
                print("  ✅ 开关已开启（voice_reply.on）")
            except (OSError, ImportError) as e:
                # ImportError 一并兜（voice_reply_switch.py 缺失也按「开关没开成」报）：
                # 「别重跑钩子注册会重复」是误导（第十六轮 Neon 小4）：_register_hook
                # 幂等去重，重跑 setup 没问题；真正要防的是照 SKILL.md 片段再手动补一遍
                print(f"  ⚠️ 钩子已注册，但开关文件创建失败：{e}\n"
                      "     请手动创建 ~/.config/mimo-tts/voice_reply.on 再用 "
                      "voice_reply_switch.py status 确认（钩子已生效，无需再手动粘贴"
                      "注册片段；重跑 setup.py 会自动去重）")
                problems.append("开关文件创建失败")
            print("  （开关切换用 voice_reply_switch.py；拦截从本轮起即刻生效，指令注入下次会话生效）")
        except (OSError, ValueError, TypeError, EOFError) as e:
            # 与第 7 步同口径（第十二轮 DS 小1）：只兜可预期运行时故障；编程错误
            # （NameError 等）要炸出来，别再被宽 except 吞成「自动配置失败」
            print(f"  ⚠️ 自动配置失败（钩子注册片段见 SKILL.md『语音简报』一节）：{e}")
            problems.append("钩子注册失败")
    else:
        # 「已跳过」要带当前状态（第二十轮 DS 小3）：开关已开时答 n 是「保持开启」
        # 不是「关闭」，只说已跳过会让用户以为语音已经关了
        if os.path.isfile(os.path.join(CONFIG_DIR, "voice_reply.on")):
            print("  已跳过（语音简报当前是开启状态、保持不变；要关闭跑 "
                  "python voice_reply_switch.py off）")
        else:
            print("  已跳过；以后要开见 SKILL.md『语音简报』一节")

    print("\n" + "=" * 56)
    if problems:
        print(f"  ⚠️ 配置完成（有未完成项：{'、'.join(problems)}，见上方 ⚠️/❌）")
    else:
        print("  ✅ 配置完成！接下来：")
    installed_dir = os.path.normcase(os.path.abspath(os.path.expanduser("~/.claude/skills/mimo-voice")))
    if os.path.normcase(os.path.dirname(os.path.abspath(__file__))) != installed_dir:
        print(f"  1. 若尚未安装 skill，请把本目录（{os.path.dirname(os.path.abspath(__file__))}）")
        print("     整体复制到 ~/.claude/skills/mimo-voice/")
        print("  2. 重启 Claude Code（或新开会话）")
    else:
        print("  1. 重启 Claude Code（或新开会话）即可生效")
    print("  • 说「听」开始语音输入；说「读给我听」体验语音合成")
    print("  • 语音简报管理：voice_reply_switch.py on/off/status（详见 SKILL.md）")
    print("=" * 56)


if __name__ == "__main__":
    main()
