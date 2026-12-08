# 可选：语音简报（每轮回答自动语音总结）

开启后，Claude 每次回答会在**文字回复之后**追加一段语音摘要（时长不限；先文字后语音，避免长对话里等待收尾的"卡住"感）。默认**不启用**。

## 启用

0. **偷懒方式**：运行 `setup.py`，第 8 步选 y，钩子和开关会自动配好（下面手动步骤可跳过）

1. 确保 `mimo-voice` skill 已安装（`~/.claude/skills/mimo-voice/`）
2. 在 `~/.claude/settings.json` 顶层合并以下配置（注意保留你已有的内容；`SessionStart`/`Stop` 两个事件并进现有 `hooks` 对象，还没有 `"hooks"` 键才新建，别把外层 `"hooks"` 重复粘进去）：

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/mimo-voice/voice_reply_hook.py", "timeout": 20}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/mimo-voice/voice_stop_guard.py", "timeout": 20}]}]
  },
  "permissions": {
    "allow": [
      "Bash(python3 ~/.claude/skills/mimo-voice/tts.py *)",
      "Bash(python3 ~/.claude/skills/mimo-voice/tts.py)",
      "Bash(python3 ~/.claude/skills/mimo-voice/asr.py *)",
      "Bash(python3 ~/.claude/skills/mimo-voice/asr.py)",
      "Bash(python3 ~/.claude/skills/mimo-voice/speak_bg.py *)",
      "Bash(python3 ~/.claude/skills/mimo-voice/speak_bg.py)",
      "Bash(python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py *)",
      "Bash(python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py)"
    ]
  }
}
```

> 示例为可直接粘贴的合法 JSON，请勿在其中加注释。`allow` 默认 `tts.py`/`asr.py`/`speak_bg.py`/`voice_reply_switch.py` 四组都要，**尤其别漏 `speak_bg.py`**——每轮播报跑的就是它；每个脚本「带参数」（`… *`）和「无参数」两种形态都要（`xxx *` 不匹配裸命令）。Windows 再把每条的命令名换成 `python` 与 `py -3` 各来一份（共 24 条，`setup.py` 第 7 步会自动写全）。安全上可选择不写 `tts.py`/`asr.py` 两组（代价是「读给我听」「听」会弹确认），但 `speak_bg.py` 不能删，否则每轮播报都弹确认。

> **Windows 钩子命令写法**：把 `command` 里的 `python3 ~/.claude/...` 换成展开后的正斜杠路径加 `-X utf8`，如 `python -X utf8 "C:/Users/你/.claude/skills/mimo-voice/voice_reply_hook.py"`（`~` 在钩子里不展开；中文路径下不加 `-X utf8` 会撞 cp936）。

> **为什么是 SessionStart 而不是 UserPromptSubmit**：SessionStart 只在会话开始注入一次指令（进缓存前缀，此后每轮近乎零成本）；UserPromptSubmit 每轮注入 ~140 字，全部作为新输入计费，长会话多花 3000+ token。`Stop` 钩子是收尾守卫：每轮结束核对真的执行过播报，没跑就催补。

> **生效时机分两半**：`SessionStart` 注入的「每轮播报」指令**下次会话**才进上下文；`Stop` 守卫的拦截/放行在钩子加载后**即刻**生效（`on` 后本轮就守，`off` 后本轮就停）——首次配置要走完第 4 步重载钩子，守卫才存在。

3. 开启开关（默认关闭）：

```bash
python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py on   # Windows 用 python 或 py -3
```

4. 重启 Claude Code 或在会话里敲一次 `/hooks` 重载配置。

## 关闭 / 切换

```bash
python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py off     # 关
python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py toggle  # 切换
python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py status  # 查看
# Windows：把 python3 换成 python（或 py -3）；一次只接受一个命令
```

开关关掉后钩子静默不动作，不用改 settings.json。收尾拦截即刻停；本会话已注入的播报指令可能仍让模型继续播，下次会话彻底静音。
