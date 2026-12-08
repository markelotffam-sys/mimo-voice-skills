#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
语音简报开关 —— 控制"每次回答是否附带语音摘要"

用法：python voice_reply_switch.py on|off|toggle|status
"""
import os
import sys
import tempfile

# stdout+stderr 都强制 UTF-8（全平台，照 config.py）：cp936/LC_ALL=C 下 _die 打
# ❌ 到 stderr 会 UnicodeEncodeError 裸崩、status 打中文也会炸（第八轮 Neon 硬1）
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

FLAG = os.path.expanduser("~/.config/mimo-tts/voice_reply.on")


def _die(e):
    """开关路径被目录占位/权限挡下时给一句人话再退 1，别裸 traceback（第七轮 DS 意见）"""
    print(f"❌ 开关操作失败：{e}\n   检查 {FLAG} 是否被目录占位或不可写", file=sys.stderr)
    sys.exit(1)


def _rm_flag():
    """删开关目录项。POSIX 的 os.remove 对符号链接（含指向目录的）就是 unlink
    摘链接；win32 上 os.remove 对「指向目录的符号链接」拒（WinError 5），要用
    os.rmdir 摘链接本体（第二十二轮 Neon 小6：不然 symlink-to-dir 占位时 status
    报「关」可 on/toggle/off 全失败，动作与状态口径不一致）。悬空的目录符号链接
    同样拒（第二十三轮 Neon 小2/MiMo 小1：isdir 跟随悬空链接为 False，不能拿
    isdir 当判据，islink 即摘）。真目录仍会抛回给调用方走 _die 报人话，不会被误删。"""
    try:
        os.remove(FLAG)
    except (IsADirectoryError, PermissionError):
        if os.path.islink(FLAG):
            os.rmdir(FLAG)
        else:
            raise


def _touch_flag():
    """创建开关文件；目标目录可能还不存在（全新机器），先建目录。
    mkstemp+os.replace（第十四轮 DS 小1/MiMo 小2）：FLAG 被预置成符号/硬链接时
    open("w") 会把链接目标截成 0 字节（如清掉 settings.json），rename 只换目录项、
    不碰链接目标；失败删临时件不留残留。"""
    os.makedirs(os.path.dirname(FLAG), exist_ok=True)
    if sys.platform == "win32" and os.path.islink(FLAG):
        # win32 的 os.replace 换不掉指向目录的符号链接（WinError 5，第二十二轮
        # Neon 小6）：先摘链接本体再原子建文件；POSIX 的 rename 可直接换不走这
        _rm_flag()
    fd, tmp = tempfile.mkstemp(prefix="voice_reply.on.", suffix=".tmp",
                               dir=os.path.dirname(FLAG))
    os.close(fd)
    try:
        os.replace(tmp, FLAG)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def state():
    if os.path.isdir(FLAG) and not os.path.islink(FLAG):
        # 真目录才算「异常」（第二十一轮 DS 小8）：指向目录的符号链接按钩子的
        # isfile 口径归「关」，on/toggle 真翻到「开」（win32 先 _rm_flag 摘链
        # 再原子建文件，第二十二轮 Neon 小6）——状态与动作必须一致
        return "异常（voice_reply.on 被目录占位，on/off 都会失败）"
    # isfile 与钩子判定同口径（第十六轮 Neon 小3）：exists 会把 FIFO/socket 占位
    # 报成「开」而钩子按 isfile 当「关」，状态与实际生效对不上
    return "开" if os.path.isfile(FLAG) else "关"


def main():
    # CLI 包进 main()+__main__ 守卫（第十九轮 MiMo 小3）：与家族其余脚本对齐，
    # import 本模块不再顺带执行开关逻辑/未知子命令 sys.exit(1)（潜伏问题，测试
    # 全走子进程不受影响，但别让 import 侧效应埋着）
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if len(sys.argv) > 2:
        # 多余参数显式报错（Neon 复审9）：`status off`/`on off` 旧版静默丢 argv[2:]
        # 退 0，用户输错命令毫无察觉
        print(f"❌ 一次只接受一个命令，多余的参数被拒绝：{' '.join(sys.argv[2:])}\n"
              f"   用法：{sys.argv[0] if len(sys.argv) > 0 else 'voice_reply_switch.py'} "
              "on|off|toggle|status", file=sys.stderr)
        return 1
    if cmd == "on":
        try:
            _touch_flag()
        except OSError as e:
            _die(e)
    elif cmd == "off":
        # lexists 认失效符号链接（第十六轮 Neon 小3）：exists 对悬空链接是 False，
        # off 会静默不动、残留链接占着「开」位清不掉
        if os.path.lexists(FLAG):
            try:
                _rm_flag()
            except OSError as e:
                _die(e)
    elif cmd == "toggle":
        if os.path.isdir(FLAG) and not os.path.islink(FLAG):
            # 真目录才挡（第二十一轮 DS 小8，与 state() 同口径）：symlink-to-dir
            # 不是占位障碍（win32 先 _rm_flag 摘链再建文件，第二十二轮 Neon 小6）
            _die(f"{FLAG} 是目录，无法切换")
        # 与 state()/两个钩子同口径按 isfile 判（第十七轮 Neon 小1）：lexists 会把悬空
        # 链接/FIFO 当「开」删掉却不建新档，「关 → toggle → 仍是关」。isfile 为假时
        # _touch_flag() 的 os.replace 原子换掉悬空目录项、真正翻到「开」
        if os.path.isfile(FLAG):
            try:
                _rm_flag()
            except OSError as e:
                _die(e)
        else:
            try:
                _touch_flag()
            except OSError as e:
                _die(e)
    elif cmd != "status":
        print(__doc__)
        return 1

    print(f"语音简报：{state()}")
    if cmd == "on":
        print("（收尾拦截从本轮起即刻生效；「每轮播报」指令下次会话才注入）")
    elif cmd == "off":
        print("（收尾拦截即刻停；本会话已注入的播报指令可能仍让模型继续播，下次会话彻底静音）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
