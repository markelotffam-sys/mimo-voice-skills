# MiMo 语音工具箱（mimo-voice-skills）

把「听」和「说」交给 AI 助手：**语音输入**（说话变文字）+ **语音合成**（文字变声音），附带可选的**语音简报**和**代码渲染视频**能力。为 Claude Code 设计的本地 Skill 集合，Windows / macOS 通用。

## 功能一览

| 能力 | 触发方式 | 底层模型 |
|---|---|---|
| 语音输入（听写） | 说「听」/「听写」/「语音输入」 | `mimo-v2.5-asr` |
| 语音合成（朗读/配音） | 说「读给我听」/「合成语音」 | `mimo-v2.5-tts` |
| 语音简报（可选装） | 每轮回答自动语音总结 | `mimo-v2.5-tts` |
| 代码渲染视频（可选） | 说「做个介绍视频」 | 画帧 + ffmpeg + TTS 旁白 |

## 适用对象（重要）

本工具调用 **小米 MiMo 开放平台** 的语音模型，需要自备 API Key：

1. **MiMo Token Plan 订阅用户**：套餐内含 `mimo-v2.5-tts`（含 voicedesign / voiceclone）、`mimo-v2.5-asr`、`mimo-v2.5` / `mimo-v2.6` 系列模型——本工具开箱即用
2. **其他用户**：需自行到 [platform.xiaomimimo.com](https://platform.xiaomimimo.com) 注册并开通对应模型的 API 调用权限

> 计费以官网为准（语音模型曾限时免费）。Token Plan 用户注意：你的 Key 需使用 Token Plan 专属网关，配置时在 `setup.py` 里选择对应项即可。

## 安全声明

- **本仓库不含任何密钥、账号、个人信息**，可放心 fork / 分发
- 你的 API Key 只保存在**本机** `~/.config/mimo-tts/`（`setup.py` 写入），不会进入 skill 文件、不会被上传
- 请勿把 `~/.config/mimo-tts/` 目录打包外传

## 安装

```bash
# 1. 把两个 skill 复制到 Claude Code 的技能目录
cp -r skills/* ~/.claude/skills/

# 2. 首次配置（交互式向导：装依赖 → 输入 Key → 选网关 → 连通测试 → 写权限白名单）
python3 ~/.claude/skills/mimo-voice/setup.py

# 3. 重启 Claude Code（或新开会话）
```

> 本文命令中的 `python3` 是 macOS/Linux 写法；**Windows 用 `python`（或 `py -3`）**，下同。

> `setup.py` 默认会把 `tts.py` 播报、`asr.py` 语音输入、`speak_bg.py` 后台播报与 `voice_reply_switch.py` 开关四组命令写进 `~/.claude/settings.json` 的 `permissions.allow` 免确认白名单，否则每次语音播报都会弹权限确认（介意录音/转写免确认可删 `tts.py`/`asr.py` 两组，见 SKILL.md「安全规则」）。

依赖：Python ≥ 3.8；`sounddevice` + `numpy`（录音，setup.py 会装）；`Pillow`（视频画帧，`pip install Pillow`）；播放用 `ffplay`/`afplay`（Mac 自带 afplay；找不到 ffplay 时 Windows 用系统 SoundPlayer 兜底、Linux 用 `aplay` 兜底）。

## 使用

- **语音输入**：对 AI 说「听」（或「听写」），弹出「MiMo 听写」对话框，说完点「停止录音」，内容变成你的消息（macOS / Windows 体验一致）
- **语音合成**：说「读给我听：……」，后台无窗口播放；「给这几句做配音」生成 wav 文件
- **视频**：说「做个 XX 的介绍视频」，自动生成分镜 + 旁白 + 1080p MP4（依赖 ffmpeg）
- 命令行直用：`python3 ~/.claude/skills/mimo-voice/tts.py --help` / `asr.py --help`

## 可选：语音简报

开启后 AI 每轮回答附带语音总结（时长不限）。默认关闭，`setup.py` 第 8 步可一键开启，或见 [optional/voice-reply.md](optional/voice-reply.md)。播报走 `speak_bg.py`（后台拉起、0.1 秒返回不卡回合）；`voice_stop_guard.py` 收尾守卫（Stop 钩子）发现本轮没真出声会提示补播。

> 实现为 SessionStart（注入播报指令）＋ Stop（收尾守卫）两个钩子：指令只在会话开始注入一次（进缓存前缀，每轮 token 开销≈0）。开关切换时**收尾拦截即刻生效**，「每轮播报」指令下次会话才注入。

## 存储与清理

语音文件统一在 `~/tts-output/`，自动三层清理：**3 天**过期 + 最多 **30 个** + 合计 **100MB** 封顶，无需手动维护。

## 兼容性

已在 **macOS（Python 3.9）** 与 **Windows 11（Python 3.13 / PowerShell 5.1）** 双端实测通过：TTS / ASR / 听写弹窗 / 语音简报 / 播放 / 视频渲染全链路。

## FAQ

| 问题 | 解决 |
|---|---|
| 提示找不到 API Key | 运行 `setup.py`；或设环境变量 `MIMO_API_KEY` |
| 401 认证失败 | Key 与网关不匹配：Token Plan 的 Key 要选 Token Plan 网关 |
| 录音报缺 sounddevice / numpy | `pip install sounddevice numpy` |
| 播放没声音但 wav 已生成 | 装 ffmpeg（Mac: `brew install ffmpeg`；Win: `winget install Gyan.FFmpeg`；Linux: `sudo apt install ffmpeg`）。注意 `imageio-ffmpeg` 只带 ffmpeg 不带 ffplay，别用它 |
| 中文乱码 | 脚本已强制 UTF-8 输出；乱码根因是控制台代码页（cp936），`PYTHONUTF8=1` 不改代码页——Windows 在该窗口先跑 `chcp 65001`，或改用 Windows Terminal |
| 录不到音 / 麦克风没反应 | macOS：系统设置 → 隐私与安全性 → 麦克风，允许调用方（Code/终端/Python）；Windows：设置 → 隐私 → 麦克风打开 |
| 听写对话框没弹出来 | 看输出里的报错，会自动回退方案（Windows 回退控制台按回车）；或用 `--seconds 8` 定时录 |

## 许可证

[MIT](LICENSE)
