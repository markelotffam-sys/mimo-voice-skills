#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SessionStart 钩子：语音简报开关开着时，会话开始时注入一次"每轮出语音摘要"的指令。
harness 级注入：指令进缓存前缀，每轮不再重复计费（UserPromptSubmit 逐轮注入已弃用）。
开关：~/.config/mimo-tts/voice_reply.on（是普通文件=开，与 isfile 判定同口径，第十七轮 DS 小5）
注意生效时机：off 后本会话已注入的指令仍在上下文（下次会话彻底静音）；
on 后收尾拦截（Stop 钩子）从本轮起即刻生效，播报指令则下次会话才注入。
输出兼容 Claude Code hooks 的 hookSpecificOutput.additionalContext。"""
import json
import os
import sys

FLAG = os.path.expanduser("~/.config/mimo-tts/voice_reply.on")


def main():
    # MIMO_VOICE_REPLY=0 时静默：给 claude -p 派活子进程用，别把语音简报注入 worker 会话
    # isfile 不用 exists：voice_reply.on 被目录占位时开关是「异常」不是「开」，别注入（第八轮 Neon 小3）
    if os.path.isfile(FLAG) and os.environ.get("MIMO_VOICE_REPLY") != "0":
        py = "python" if sys.platform == "win32" else "python3"  # 原生 Windows 没有 python3 命令名
        msg = (
            "语音简报已开启（本会话全程有效）：每次回答先输出完整文字回复，"
            "然后把语音摘要交给后台播报——运行 "
            f"{py} ~/.claude/skills/mimo-voice/speak_bg.py '摘要'。"
            "该命令 0.1 秒返回，不要等待合成；调用后直接结束本轮，不要再追加解释。"
            "摘要文本用单引号包；含单引号/美元符/反引号时改写临时 txt 后传 "
            "speak_bg.py --file 临时.txt（别用双引号，shell 会展开 $ 和反引号）。"
            "临时 txt 统一放 ~/tts-output/（cwd 可能就在 ~/.claude 里，当前工作目录里的"
            "文件照样会被拒读），且别在命令返回后立刻删。"
            "摘要概括本次回复的核心结论或下一步，长度按内容需要（通常 20–40 秒），不复述全文。"
            "二选一：本轮已用 tts.py --play 朗读用户要求的全文（读给我听）时，"
            "那就是本轮播报，不再另跑 speak_bg.py。"
        )
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": msg,
            }
        }, ensure_ascii=True))


if __name__ == "__main__":
    # 收敛到 main() + __main__ 守卫（12-09 全量复审）：import 时不打印 JSON，
    # 与同目录其余脚本同形
    main()
