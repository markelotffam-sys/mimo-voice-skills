---
name: mimo-voice
description: 语音合成/朗读/配音/语音输入：文本转语音（MiMo-V2.5-TTS）和语音转文字（MiMo-V2.5-ASR）。当用户要"读给我听"、"朗读这段"、"合成语音"、"生成配音/旁白"、"做音频"、"TTS"、"给视频配音"，或者"语音输入"、"听写"、"我说你写"、"用说的"，或消息仅为单独一个「听」字时使用（句中的"听"不算）。输出 wav 并可直接播放，或录音转文字。不负责视频画面生成（那是 video-render）。
---

# mimo-voice —— MiMo 语音工具箱（听 + 说）

文本↔语音双向：`tts.py` 说话，`asr.py` 听写。配置由 `config.py` 统一解析（首次使用先跑 `setup.py`）。

## 语音合成（tts.py）

PowerShell/cmd 都用 `python`。示例路径的 `~` 只在 Git Bash/macOS/Linux 里展开；PowerShell/cmd 不展开 `~`：cmd 把 `~/.claude` 换成 `%USERPROFILE%\.claude`，PowerShell 用 `$env:USERPROFILE\.claude`（PowerShell 也不展开 `%USERPROFILE%`）；脚本自己的 `--file`/`-o` 参数拿到带引号的 `~` 路径会展开。

```bash
python3 ~/.claude/skills/mimo-voice/tts.py '文本' -o ~/tts-output/out.wav --play
python3 ~/.claude/skills/mimo-voice/tts.py --file 长文本.txt -o ~/tts-output/out.wav
python3 ~/.claude/skills/mimo-voice/tts.py '文本' --voice 苏打 --style 沉稳
python3 ~/.claude/skills/mimo-voice/tts.py --list
```

`~/.claude`、`~/.config/mimo-tts`、`~/.ssh` 等拒读路径里的文件会被拒读退 1

| 用户意图 | 做法 |
|---|---|
| "读给我听 / 朗读" | 合成后加 `--play`，告知文件路径与时长 |
| "配音 / 旁白" | 生成 wav 交给后续流程；多段旁白每段一个文件 |
| 长文本（>500 字） | 用 `--file`（先写 UTF-8 临时 txt） |
| 用户描述想要的感觉 | 自由描述直接传 `--style`（优先于预设） |

- 音色 `--voice`：冰糖（默认女）/ 茉莉（女）/ 苏打（男）/ 白桦（男）
- 风格预设 `--style`：解说（默认）/ 沉稳 / 温柔 / 活泼 / 新闻
- 输出 24kHz 单声道 wav；拼接混音交给 ffmpeg（见 video-render）

### 后台播报（speak_bg.py）

回答末尾的语音简报用这个，不要直接跑 `tts.py --play`：

```bash
python3 ~/.claude/skills/mimo-voice/speak_bg.py '摘要'
python3 ~/.claude/skills/mimo-voice/speak_bg.py --file 摘要.txt   # 摘要含单引号/$/反引号时走文件
```

它只负责拉起分离进程，0.1 秒内返回，合成和播放都在后台完成，界面不会卡在"思考"。摘要文本**单引号**包；含单引号、`$`、反引号时写临时 txt 传 `--file`（别用双引号，shell 会展开 `$` 和反引号）。超长文本（>24K 字符）的 `--file` 走后台重读，临时文件别在命令返回后立刻删（24K 字符以下直传文本，无此顾忌）。
合成失败写 `~/tts-output/speak_bg.err`；参数/文件/缺 Key 问题（敏感路径、空文件、读失败、未配 Key）退 1 并在 stderr 说明原因。用户明确说"读给我听"时仍用 `tts.py --play`，因为需要拿到时长和文件路径。**二选一**：本轮已经用 `tts.py --play` 朗读过用户要求的全文，那就是本轮的语音播报，不要再另跑 `speak_bg.py`（会双音轨）；守卫两种都认。

## 语音输入（asr.py）

```bash
python3 ~/.claude/skills/mimo-voice/asr.py                # 语音输入：macOS/Windows 弹「MiMo 听写」对话框；Linux 终端录音按回车结束
python3 ~/.claude/skills/mimo-voice/asr.py --seconds 8    # 定时录 8 秒（不弹窗，全平台一致）
python3 ~/.claude/skills/mimo-voice/asr.py --file x.wav   # 转写已有音频（限 wav/mp3/m4a/flac/ogg/webm 后缀）
python3 ~/.claude/skills/mimo-voice/asr.py --lang en      # zh/en/auto，默认 zh
```

| 用户意图 | 做法 |
|---|---|
| 消息是单独一个「听」字（可带标点） | 立即启动语音输入流程（弹窗或终端）；**句中"听"（听起来/听你的）不算** |
| "语音输入 / 听写 / 我说你写" | 跑 `asr.py`，拿到文字**当作用户消息**继续处理 |
| 转写会议录音等已有文件 | `--file`（音频后缀白名单，其他拒绝）；超 10MB 先用 ffmpeg 压 16kHz 单声道 |
| 方言/中英混说 | 默认 zh 即可；混说用 `--lang auto` |

录音模式：macOS/Windows 弹「MiMo 听写」系统对话框（macOS 用 osascript、Windows 用 WinForms），说完点「停止录音」（或关窗 / 5 分钟超时）即结束并返回文字；Windows 对话框启动失败会自动回退「控制台窗口按回车」。**Linux 不弹窗**：终端录音，说完按回车结束。**跑弹窗命令的这次 Bash 调用把 `timeout` 参数设为 ≥540000（毫秒）**——对话框可等 5 分钟（超时自动停）＋最长 2 分钟转写，控制台兜底上限约 8 分钟；Bash 默认 2 分钟超时会把弹窗流程中途打断，9 分钟给足余量。

## 语音简报（voice_reply_switch.py + 两个钩子）

每轮回答自动附带语音摘要。管理开关：

```bash
python3 ~/.claude/skills/mimo-voice/voice_reply_switch.py on|off|toggle|status
```

- 开关文件 `~/.config/mimo-tts/voice_reply.on`（是普通文件=开；被目录/FIFO/悬空链接占位时钩子按「关」处理，与 isfile 判定同口径——`voice_reply_switch.py status` 对真目录占位单独报「异常」，FIFO/悬空链接/指向目录的符号链接报「关」，与钩子判定一致）
- 生效时机：`on` 后收尾拦截（Stop 钩子）**本轮即刻生效**，「每轮播报」指令（SessionStart 注入）下次会话才进上下文；`off` 后拦截即刻停，但本会话已注入的指令可能仍让模型继续播，下次会话彻底静音
- `voice_reply_hook.py`（SessionStart）：开关开时会话开始注入一次播报指令
- `voice_stop_guard.py`（Stop）：开关开时每轮收尾核对真的执行过 `speak_bg.py` 或 `tts.py --play`（写成文字/执行报错都不算），没跑就 block 催补
- 派活子进程硬关：命令前缀 `MIMO_VOICE_REPLY=0`（两个钩子都认它，注入和拦截全部静默）——`claude -p` 副进程必须带，否则 worker 会话也会被催播报
- 钩子注册用 `setup.py` 第 8 步（两个都注册）。手动注册（按脚本文件名判重，别重复注册）：下面片段自带外层 `"hooks"` 键只是示意结构——**不要拿整段覆盖 `settings.json`**（会把 `permissions` 等其他键冲掉）；把 `SessionStart`/`Stop` 两个事件名下的数组并进现有 `hooks` 对象（还没有 `"hooks"` 键就新建一个；也别把外层 `"hooks"` 重复粘进去，会嵌套成 `hooks.hooks` 不生效）。只有全新的空 `settings.json` 才可以整段粘贴：

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "python -X utf8 \"C:/Users/你/.claude/skills/mimo-voice/voice_reply_hook.py\"", "timeout": 20}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "python -X utf8 \"C:/Users/你/.claude/skills/mimo-voice/voice_stop_guard.py\"", "timeout": 20}]}]
  }
}
```

Windows 用 `python -X utf8`＋正斜杠路径（防 cp936 炸中文路径）；macOS/Linux 换 `python3 ~/.claude/skills/mimo-voice/脚本名`。
- 回归测试：`python3 ~/.claude/skills/mimo-voice/voice_stop_guard_test.py`（macOS/Linux；Windows 在 cmd 用 `python %USERPROFILE%\.claude\skills\mimo-voice\voice_stop_guard_test.py`，PowerShell 用 `python $env:USERPROFILE\.claude\skills\mimo-voice\voice_stop_guard_test.py`。改钩子后跑一遍，全 PASS 即绿）

## 缓存清理（自动）

`~/tts-output/` 的音频缓存满 3 天自动清，且总量封顶 30 个 / 100MB（wav/mp3/m4a/flac/ogg/webm 同规则，超限先删最旧的）。合成/转写残件（.tmppart/.tmp/.fail/_asr_stop_dialog_*.ps1）与临时 `.txt` 同样满 3 天自动清理，`asr_last.txt` 长期保留——临时 txt 别指望长存，要留请移到别处。`tts.py --clean` 可手动清一次并报数。`asr.py --file` 的原文件只在当次清理里跳过，之后仍按上述规则清

## 安全规则（重要）

- API Key 只存 `~/.config/mimo-tts/`（setup.py 写入），**禁止**打印 Key、写入 skill 文件、上传或提交仓库
- Key 获取：platform.xiaomimimo.com 控制台创建（Token Plan 的 Key 只认 Token Plan 网关）
- 401 → 提示检查 Key 与网关是否匹配（Token Plan 的 Key 只认 Token Plan 网关）
- 摘要/文本参数禁用双引号包：shell 会先展开 `$()`、反引号再传给脚本，文本里夹带的命令会被执行。一律单引号；含单引号的文本写临时 txt 走 `speak_bg.py --file` / `tts.py --file`
- 其他 API 错误 → 给用户看 HTTP 状态和错误体前 300 字
- setup.py 第 7 步会把 tts/asr/speak_bg/开关四个脚本写进 allow 免确认：意味着模型可不经确认把任意文本送 TTS 网关、或开麦录音上传、或把本地音频文件送网关转写。如介意，从 `settings.json` 的 allow 删掉 `tts.py`/`asr.py` 两组，只留 `speak_bg.py`/`voice_reply_switch.py`（代价是「读给我听」「听」会弹确认）；之后重跑 setup 检测到删过会先问一句，不会静默加回。注意这样删只少了三处数据外送面：`tts.py --file` 读本地文本送网关、`asr.py` 开麦录音上传、`asr.py --file` 读本地音频上传转写；`speak_bg.py` 本身仍可把任意文本送 TTS 网关播报——它不能从 allow 删掉，否则每轮语音简报都要弹确认。allow 规则是命令前缀通配：复合命令（`;`/`&&`）在权限系统里理论应拆开逐段检查，但 2026 年初出过前缀规则整条命中复合命令的漏洞（claude-code#4956），别把 allow 当安全边界；如介意可把四组全删、接受「读给我听」「听」逐次确认
- 文件读取面：`speak_bg.py --file` 与 `tts.py --file` 都会把读到的内容送 TTS 网关（出声=音频外泄通道），统一内置拒读敏感路径（`~/.config/mimo-tts`、`~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.claude` 与 `~/.claude.json`、`~/.codex`、`~/.gemini`、`~/.git-credentials`、`~/.netrc`、`~/.npmrc`、`~/.docker/config.json`、`~/.kube/config`、`~/.pypirc`、`~/.cargo/credentials`、`~/.config/gh/hosts.yml`、`~/.azure`、`~/.config/gcloud`、`~/.cursor`、`/proc` 等高价值凭据/配置路径，完整名单见 config.py `_SENSITIVE_PATHS`；realpath+normcase 比对防 `..`/符号链接/大小写/`\\?\` 扩展前缀/`::$DATA` 备用数据流绕过），**UNC/网络共享（`\\host\share` 形态）一律拒绝**——本机管理共享的别名枚举不完，远程共享还会把 NTLM 凭据送给对方机器；非普通文件（FIFO/目录/设备）与超大文本（>2MB，长文请分段）同样拒读，`asr.py --file` 先卡音频后缀白名单（wav/mp3/m4a/flac/ogg/webm）再卡同一套拒读名单（外加 10MB 音频上限），其他文件拒绝送网关；硬链接（同一文件有多条目录项）一律拒读——realpath 解不出硬链接，非敏感目录的链接名指向凭据文件会绕过名单、内容经播报/转写送网关外泄。名单是尽力而为的高价值封堵、不是穷举，拿不准的路径别喂给 `--file`
- 文件写入面：`tts.py -o` 只接受 `.wav` 后缀、拒绝符号链接/非普通文件目标，且与读面同一套敏感/UNC 名单拒写（`-o \\host\share\x.wav` 会在碰文件系统前被拒，防 NTLM 凭据外送）；音频先内存校验合法性，再写临时文件原子替换——坏 wav 不落盘，已有目标文件（含被链接指向的文件）不会被截断或覆盖成坏字节
- 开关文件 `voice_reply.on` 用 isfile 判定：被目录占位时视为「关」（钩子不注入不拦截），`on/off` 会报人话错误而不是裸 traceback

## 故障速查

| 现象 | 处理 |
|---|---|
| 找不到 API Key | 运行 `setup.py`，或设 `MIMO_API_KEY` 环境变量 |
| 401 | Key 错/网关不匹配，重跑 `setup.py` 第 5 步选对网关 |
| 录音报缺 sounddevice / numpy | `pip install sounddevice numpy`（numpy 是 sounddevice 录音的隐式依赖） |
| 播放没声音 | 播放优先 `ffplay`（macOS 无 ffplay 时 `afplay` 兜底、Windows 无 ffplay 时 SoundPlayer 兜底、Linux 无 ffplay 时 `aplay` 兜底）；装 ffmpeg 恢复（Mac: `brew install ffmpeg`；Win: `winget install Gyan.FFmpeg`；Linux: `sudo apt install ffmpeg`）。注意 `imageio-ffmpeg` 只带 ffmpeg 不带 ffplay，别用它；wav 仍会生成 |
| `--play` 报「未找到可用播放器」 | wav 已生成但没出声，退出码非 0；收尾守卫会当「没播」催补。装播放器后重播；若你确认本轮确实出过声（如别的播放器已播），忽略守卫提示即可 |
| 日志提示 config.json 解析失败 | 配置文件写坏（语法错误/编码损坏），脚本回落默认配置（api_base/api_key 等偏好丢失）并在 stderr 提示；先备份并手动修复或删除损坏的 `config.json`，再重跑 `setup.py`（setup 拒绝覆盖坏文件，直接重跑不会自愈），别手工把坏文件当空配置覆盖 |
| 控制台中文乱码 | 脚本已强制 UTF-8 输出；乱码根因是控制台代码页（cp936），`PYTHONUTF8=1` 不改代码页——Windows 在该窗口先跑 `chcp 65001`，或改用 Windows Terminal |
| 录不到音 | 检查系统麦克风权限（macOS：隐私与安全性→麦克风；Windows：隐私→麦克风）；可用 `--seconds 3` 自测 |
