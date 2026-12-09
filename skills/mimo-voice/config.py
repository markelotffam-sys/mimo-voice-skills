#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置解析 —— 密钥与网关的统一读取（本文件不含任何密钥）

解析优先级：
    API Key : 环境变量 MIMO_API_KEY
              > ~/.config/mimo-tts/config.json 的 api_key
              > ~/.config/mimo-tts/mimo_key.txt（纯文本，仅本机）
    网关地址: 环境变量 MIMO_API_BASE
              > config.json 的 api_base
              > https://api.xiaomimimo.com/v1（官方默认）

首次使用请运行同目录的 setup.py 完成配置。
"""
import json
import os
import sys
import unicodedata

try:
    # 全平台强制 UTF-8 输出：POSIX 在 LC_ALL=C/PYTHONIOENCODING=ascii 下打印中文会
    # UnicodeEncodeError 当掉，不只是乱码（第七轮 DS 意见；SKILL 承诺「已强制 UTF-8」）
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CONFIG_DIR = os.path.expanduser("~/.config/mimo-tts")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
KEY_FILE = os.path.join(CONFIG_DIR, "mimo_key.txt")
DEFAULT_API_BASE = "https://api.xiaomimimo.com/v1"

# --file 读面共享拒读名单（第九轮 Neon 硬2/DS 硬2）：tts/speak_bg/asr 的 --file 都
# 会把读到的内容送 TTS/ASR 网关，凭据目录/凭据文件一律拒绝（提示注入防音频外泄）。
# 目录+文件粒度（~/.claude.json 是 ~/.claude 旁边的单文件，只封 ~/.claude 目录拦不到）。
# 第十六轮 DS 小4 补常见凭据单文件：git-credentials/netrc/npmrc/docker/kube 明文密钥；
# 第十七轮 DS 小12 再补 pypirc/cargo/gh/azure/gcloud/cursor，DS 硬2 补 /proc（Linux
# 的 /proc/self/environ 是 NUL 分隔的环境变量文件，能整份读走 MIMO_API_KEY）。
# 口径：这是尽力而为的高价值名单，不是穷举（第十七轮定界，别再往「还漏 X」方向
# 无限加长——任意路径读取口的根治是白名单化，现按用户可用性保留黑名单设计）。
_SENSITIVE_PATHS = [
    os.path.expanduser("~/.config/mimo-tts"),
    os.path.expanduser("~/.ssh"),
    os.path.expanduser("~/.aws"),
    os.path.expanduser("~/.gnupg"),
    os.path.expanduser("~/.claude"),
    os.path.expanduser("~/.claude.json"),
    os.path.expanduser("~/.codex"),
    os.path.expanduser("~/.gemini"),
    os.path.expanduser("~/.git-credentials"),
    os.path.expanduser("~/.netrc"),
    os.path.expanduser("~/.npmrc"),
    os.path.expanduser("~/.docker/config.json"),
    os.path.expanduser("~/.kube/config"),
    os.path.expanduser("~/.pypirc"),
    os.path.expanduser("~/.cargo/credentials"),
    os.path.expanduser("~/.config/gh/hosts.yml"),
    os.path.expanduser("~/.azure"),
    os.path.expanduser("~/.config/gcloud"),
    os.path.expanduser("~/.cursor"),
    "/proc",  # POSIX 内核接口（environ/cmdline 等），expanduser 原样保留
]


def _strip_extended_prefix(p):
    """剥 Windows 扩展路径前缀：\\?\\UNC\\s\\x → \\\\s\\x；\\?\\C:\\x → C:\\x。
    ntpath.realpath 对自带 \\?\\ 前缀的入参会保留前缀，不剥直接比对会逃逸出
    拒读名单（第九轮 Neon 硬3 实测：realpath 保留前缀、startswith 全 False）。"""
    if p[:8].lower() == "\\\\?\\unc\\":
        # 大小写不敏感：POSIX 下 normcase 不转小写，直接调用也可能带大写 UNC
        return "\\\\" + p[8:]
    if p.startswith("\\\\?\\"):
        return p[4:]
    return p


def _is_unc(p):
    """UNC 形态（\\\\host\\share\\...）？任意 UNC 一律拒（第十七轮 DS 硬1）：
    打回本机管理共享的别名形态枚举不完（\\\\[0:0:0:0:0:0:0:1]\\、\\\\localhost.\\、
    FQDN、LAN IP…），远程共享还会把 NTLM 凭据喂给对方机器——从「只拦打回本机」
    升级为全类拒，fail-safe。本地盘符形态（C:\\、\\\\?\\C:\\ 剥前缀后）不受影响。
    前身 _local_host_share（第十三轮 Neon 小8/第十五轮 DS 小2）只枚举本机别名，
    被这条全类规则取代后删除。"""
    return p.startswith("\\\\")


def _covered(rp, rd):
    """rp 等于敏感目录 rd 或落在它里面？比较前统一 casefold——macOS 大小写不敏感
    卷上 realpath 不还原目录项真实大小写、normcase 在 POSIX 是恒等，~/.SSH/id_rsa
    会漏过 ~/.ssh 名单（第十二轮 DS 硬1）；Linux 上会把 ~/.SSH 这类近名一并拒掉，
    方向是 fail-safe。Windows normcase 已小写化，这里 casefold 是幂等的。
    分隔符 / 与 \\ 都当目录分界（生产双方同 sep；混认是 fail-safe，POSIX 文件名
    里的字面 \\ 会被多拒，方向安全）。比较前再做 NFC 归一（第十九轮 DS 小7，存疑
    档防御性落地）：macOS 文件系统视 NFD/NFC 为同名、realpath 保留输入形式，home
    带合成字符（如 Jose◌́）时分解形式能绕过合成形式登记的名单；归一后比对只会
    多拒不少拒（方向 fail-safe），Windows/Linux 上对已是 NFC 的路径是恒等。"""
    rp_c, rd_c = (unicodedata.normalize("NFC", rp).casefold(),
                  unicodedata.normalize("NFC", rd).casefold())
    return (rp_c == rd_c
            or rp_c.startswith(rd_c + "\\") or rp_c.startswith(rd_c + "/")
            # NTFS 备用数据流后缀（~/.claude.json::$DATA）读的是原文件内容，
            # realpath 不剥 ::$DATA 时只比 == 和分隔符会漏（第十七轮 Neon 小4，
            # fail-safe：POSIX 上文件名里的字面 "路径:" 会被多拒，方向安全）
            or rp_c.startswith(rd_c + ":"))


def _ext_ns_non_drive(s_low):
    r"""s_low（已 normcase 小写）落在 \\?\ 扩展命名空间但不是 \\?\X:\ 盘符形态 → True。
    \\?\GLOBAL\UNC\host\share、\\?\GLOBAL\GLOBALROOT\…、\\?\HarddiskVolume1\… 之类
    剥掉 \\?\ 后不落在盘符/UNC 形态，会绕过 UNC 判定掉进 realpath（可能触发 SMB/NTLM
    凭据外送）；GLOBALROOT/Volume{ 更是直接通磁盘敏感文件（第十一轮 Neon 小2、
    第十九轮 Neon 小1 概括）。盘符形态放行后由 realpath+敏感名单比对兜底。
    realpath 前后都要查（Neon 复审7）：本地符号链接解析后可能落进 \\?\GLOBAL\… 等
    非常规扩展命名空间，只查原串会漏。"""
    return s_low.startswith("\\\\?\\") and not (
        len(s_low) >= 7 and s_low[4].isalpha() and s_low[5:7] == ":\\")


def denied_path(path):
    """path 落在敏感目录/敏感文件里返回 True（speak_bg/tts/asr 的 --file 共用）。
    realpath+normcase 比对，防 ..、符号链接、大小写、\\?\\ 扩展前缀绕过；
    设备命名空间路径（\\\\.\\NUL 等）与扩展命名空间的卷/GLOBALROOT 通道直接拒。
    realpath 失败按敏感处理。"""
    # NUL 字节直接拒（12-09 回归测试实测）：注释承诺「含 NUL 按敏感处理」，
    # 但本机 realpath("a\x00b") 不抛 ValueError 时兜底分支落空返回 False——
    # 显式前置判定把承诺钉死，别赌 realpath 的行为
    if "\x00" in str(path):
        return True
    # 设备命名空间先看原串：realpath 可能洗掉/改写 \\\\.\\ 前缀，洗完再查就漏了
    if os.path.normcase(str(path)).startswith("\\\\.\\"):
        return True
    # UNC 全类拒要在 realpath 之前看原串（第十七轮 DS 硬1）：realpath 可能触发
    # 网络访问（NTLM 外泄），能拦在解析前就拦
    if _is_unc(_strip_extended_prefix(os.path.normcase(str(path)))):
        return True
    if _ext_ns_non_drive(os.path.normcase(str(path)).lower()):
        return True
    try:
        rp = os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        # ValueError：含 NUL 字节的路径 realpath 直接炸（第十五轮 Neon 小3），
        # 与 OSError 同按敏感处理（fail-safe），别让异常漏给调用方
        return True
    if rp.startswith("\\\\.\\"):
        return True
    # realpath 后再查一次扩展命名空间白名单（Neon 复审7）：符号链接解析结果落进
    # \\?\GLOBAL\…/\\?\HarddiskVolume… 时原串检查拦不到；须在 _strip_extended_prefix
    # 之前看原形态（剥了前缀 GLOBAL\… 只剩黑名单残留兜底）
    if _ext_ns_non_drive(rp):
        return True
    rp = _strip_extended_prefix(rp)
    if rp.lower().startswith("globalroot\\") or rp.lower().startswith("volume{"):
        return True  # 前缀被 realpath/剥前缀洗掉后的残留形态也拒（fail-safe）
    if _is_unc(rp):
        return True  # realpath 后仍是 UNC 形态同样拒（第十三轮 Neon 小8，第十七轮 DS 硬1 全类化）
    for d in _SENSITIVE_PATHS:
        try:
            rd = _strip_extended_prefix(os.path.normcase(os.path.realpath(d)))
        except OSError:
            continue
        if _covered(rp, rd):
            return True
    return False


class ConfigError(Exception):
    pass


_warned = set()  # 同一次进程里同一句坏配置告警只打一遍（第八轮 Neon 小4：一次合成 4 次读配置）


def _warn_once(msg):
    if msg not in _warned:
        _warned.add(msg)
        print(msg, file=sys.stderr)


def _load_config_file():
    try:
        # utf-8-sig：Windows 记事本保存的 BOM 不能混进解析（也防 BOM 拼进 Key/URL）
        with open(CONFIG_FILE, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return {}
    except OSError as e:
        _warn_once(f"⚠️ 读取 {CONFIG_FILE} 失败（{e}），本次按空配置处理")
        return {}
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # 坏 JSON 静默当空配置会让 api_base 悄悄回落默认网关，用户只看到 401 查不到原因
        # （第七轮 DS 意见：回落行为保留，但要留一行痕迹）；文件不存在不算坏
        _warn_once(f"⚠️ {CONFIG_FILE} 解析失败（{e}），本次按空配置处理"
                   "（api_base 回落默认网关、Key 回落 mimo_key.txt）。"
                   "请先备份并手动修复或删除损坏的 config.json，再运行 setup.py 重配"
                   "（setup 拒绝覆盖坏文件，直接重跑不会自愈）")
        return {}
    if not isinstance(cfg, dict):
        # 合法但非对象的 JSON（null/[]/"x"）不能当配置用，否则下游 cfg.get 直接炸；
        # 但静默回落和坏 JSON 的失败面一样（api_base 悄悄回默认网关、用户只看到 401）
        # ——第七轮选静默只覆盖了「别炸」，没覆盖「要留痕」（第十二轮 MiMo 小3）
        _warn_once(f"⚠️ {CONFIG_FILE} 不是 JSON 对象（顶层是 {type(cfg).__name__}），"
                   "本次按空配置处理（api_base 回落默认网关、Key 回落 mimo_key.txt），"
                   "请检查文件内容")
        return {}
    return cfg


def _check_key(key):
    """Key 含换行/空字符时别送出去：http.client 会把整个 Bearer 值写进 ValueError
    报错文本，调用方拼 {e} 就把 Key 打到屏幕/日志了（第七轮 DS 意见，禁止打印 Key）。"""
    if any(c in key for c in "\r\n\x00"):
        raise ConfigError(
            "❌ API Key 含换行/空字符（疑似多行粘贴或文件写坏），已拒绝使用。\n"
            "   请重跑 setup.py 重新录入单行 Key。"
        )
    return key


def get_api_key():
    key = os.environ.get("MIMO_API_KEY", "").strip()
    if key:
        return _check_key(key)
    cfg = _load_config_file()
    cfg_key = cfg.get("api_key")
    if isinstance(cfg_key, str) and cfg_key.strip():
        return _check_key(cfg_key.strip())
    try:
        with open(KEY_FILE, encoding="utf-8-sig") as f:
            key = f.read().strip()
        if key:
            return _check_key(key)
    except (OSError, UnicodeDecodeError):
        pass
    raise ConfigError(
        "❌ 找不到 API Key。\n"
        "   首次使用请运行 setup.py 完成配置，或设置环境变量 MIMO_API_KEY。"
    )


def get_api_base():
    base = os.environ.get("MIMO_API_BASE", "").strip()
    if base:
        return base.rstrip("/")
    cfg = _load_config_file()
    cfg_base = cfg.get("api_base")
    if isinstance(cfg_base, str) and cfg_base.strip():
        return cfg_base.strip().rstrip("/")
    return DEFAULT_API_BASE


def get_pref(name, default=None):
    return _load_config_file().get(name, default)
