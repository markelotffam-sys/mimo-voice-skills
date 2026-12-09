#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mimo-voice-skills 回归测试（标准库 unittest）。"""
import base64
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = ROOT / "skills" / "mimo-voice"
VIDEO_DIR = ROOT / "skills" / "video-render"
sys.path.insert(0, str(VOICE_DIR))

import asr
import config
import tts


class TestConfigNullSafe(unittest.TestCase):
    def test_null_api_key_and_base_do_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            key_path = os.path.join(td, "mimo_key.txt")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump({"api_key": None, "api_base": None}, f)
            with mock.patch.object(config, "CONFIG_FILE", cfg_path), \
                 mock.patch.object(config, "KEY_FILE", key_path), \
                 mock.patch.dict(os.environ, {"MIMO_API_KEY": "", "MIMO_API_BASE": ""}, clear=False):
                self.assertEqual(config.get_api_base(), config.DEFAULT_API_BASE)
                with self.assertRaises(config.ConfigError):
                    config.get_api_key()


class TestTtsFixes(unittest.TestCase):
    def _make_wav(self, path):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 1600)

    def test_windows_soundplayer_passes_path_via_env(self):
        """Windows 兜底播放通过环境变量 MIMO_PLAY_WAV 传递含空格/中文路径，不依赖坏掉的 $args[0]。"""
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "测试 音频.wav")
            self._make_wav(wav_path)
            captured = {}

            def fake_popen(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["env"] = kwargs.get("env") or {}
                return mock.Mock()

            with mock.patch.object(sys, "platform", "win32"), \
                 mock.patch.object(tts, "_find_ffplay", return_value=None), \
                 mock.patch.object(tts.subprocess, "Popen", side_effect=fake_popen):
                tts.play(wav_path)

            self.assertIn("$env:MIMO_PLAY_WAV", captured["cmd"][-1])
            self.assertNotIn("$args[0]", captured["cmd"][-1])
            self.assertEqual(captured["env"].get("MIMO_PLAY_WAV"), os.path.abspath(wav_path))

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell 实测")
    def test_powershell_reads_env_path_with_spaces_and_cjk(self):
        target = r"C:\测试 目录\a b'c.wav"
        env = os.environ.copy()
        env["MIMO_PLAY_WAV"] = target
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output $env:MIMO_PLAY_WAV"],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), target)

    def test_prune_old_keeps_active_file(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, "old.wav")
            p2 = os.path.join(td, "keep.wav")
            self._make_wav(p1)
            self._make_wav(p2)
            with mock.patch.object(tts, "OUT_DIR", td), \
                 mock.patch.object(tts, "PRUNE_MAX_FILES", 0):
                removed = tts.prune_old(keep=p2)
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(p1))
            self.assertTrue(os.path.exists(p2))


class TestAsrFixes(unittest.TestCase):
    def test_finish_exits_nonzero_on_transcribe_error(self):
        with tempfile.TemporaryDirectory() as td:
            # tts.OUT_DIR / asr.ASR_LAST 也要 patch（Neon 复审10）：finish() 会调
            # tts.prune_old() 清理真实 ~/tts-output/，缺 patch 时单测有真实目录副作用
            with mock.patch.object(asr, "OUT_DIR", td), \
                 mock.patch.object(asr, "LAST_TXT", os.path.join(td, "asr_last.txt")), \
                 mock.patch.object(asr, "ASR_LAST", os.path.join(td, "asr_last_default.txt")), \
                 mock.patch.object(tts, "OUT_DIR", td), \
                 mock.patch.object(asr, "transcribe", side_effect=RuntimeError("boom")):
                with self.assertRaises(SystemExit) as cm:
                    asr.finish("dummy.wav", "zh")
            self.assertEqual(cm.exception.code, 1)

    def test_seconds_must_be_positive(self):
        # 隔离 HOME/USERPROFILE 同 test_seconds_cap_300（12-09 全量复审）：值校验路径
        # 不该碰真实 ~/tts-output，钉死「校验先于建目录」的顺序
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["HOME"] = td
            env["USERPROFILE"] = td
            r = subprocess.run(
                [sys.executable, str(VOICE_DIR / "asr.py"), "--seconds", "0"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse(os.path.exists(os.path.join(td, "tts-output")))

    def test_file_and_seconds_mutually_exclusive(self):
        """结构互斥先于值校验（Neon 复审2）：`--file x.wav --seconds 8` 不得静默丢 --seconds。"""
        r = subprocess.run(
            [sys.executable, str(VOICE_DIR / "asr.py"), "--file", "x.wav", "--seconds", "8"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("二选一", r.stderr)

    def test_seconds_cap_300(self):
        """上限 300 秒（Neon 复审5）：16kHz/16bit 32000 B/s，10MB 转写上限约装 327 秒。
        隔离 HOME（DS 复核意见）：值校验路径不得污染真实 ~/tts-output。"""
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["HOME"] = td
            env["USERPROFILE"] = td
            r = subprocess.run(
                [sys.executable, str(VOICE_DIR / "asr.py"), "--seconds", "301"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("300", r.stderr)
            self.assertFalse(os.path.exists(os.path.join(td, "tts-output")))

    def test_file_mode_not_blocked_by_outdir_failure(self):
        """--file 转写不被输出目录问题掀桌（12-09 全量复审回归钉）：~/tts-output 被
        文件占位时 finish() 警告式容错、照样打印转写结果；旧版 main() 开头的无条件
        makedirs 会在这里炸 traceback。"""
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["HOME"] = td
            env["USERPROFILE"] = td
            with open(os.path.join(td, "tts-output"), "w", encoding="utf-8") as f:
                f.write("占位")
            r = subprocess.run(
                [sys.executable, str(VOICE_DIR / "asr.py"), "--file",
                 os.path.join(td, "no_such.wav")],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                env=env,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("ERROR", r.stdout)
            self.assertNotIn("Traceback", r.stderr)


def _run_speak_bg(args):
    """隔离 HOME/USERPROFILE/MIMO_API_KEY 跑 speak_bg：缺 Key 会在合成前退 1，
    不触发真实 TTS 网关调用；stderr 用于断言互斥文案。"""
    with tempfile.TemporaryDirectory() as td:
        env = os.environ.copy()
        env["HOME"] = td
        env["USERPROFILE"] = td
        env["MIMO_API_KEY"] = ""
        return subprocess.run(
            [sys.executable, str(VOICE_DIR / "speak_bg.py")] + args,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env,
        )


class TestSpeakBgFixes(unittest.TestCase):
    def test_positional_text_with_file_flag_rejected(self):
        """位置文本写在 --file 前面也算互斥（Neon 复审1），不得把 `--file a.txt` 当正文念。"""
        r = _run_speak_bg(["补充说明", "--file", "a.txt"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("二选一", r.stderr)

    def test_empty_text_with_file_flag_rejected(self):
        r = _run_speak_bg(["", "--file", "a.txt"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("二选一", r.stderr)

    def test_file_flag_after_dash_dash_is_literal(self):
        """`-- --file foo.txt` 的 --file 是选项终止符后的字面文本，不得按互斥拒；
        断言走到文本合成路径（隔离 HOME 下以缺 Key 停），不是文件模式报错（DS 复核意见）。"""
        r = _run_speak_bg(["--", "--file", "no_such_speak_bg_test.txt"])
        self.assertNotIn("二选一", r.stderr)
        self.assertIn("API Key", r.stderr)

    def test_text_containing_file_flag_substring_not_rejected(self):
        """整句含 '--file' 子串是单个 argv 元素，不触发互斥；同样以缺 Key 证明走文本路径。"""
        r = _run_speak_bg(["修复 --file 冲突"])
        self.assertNotIn("二选一", r.stderr)
        self.assertIn("API Key", r.stderr)


class TestGuardTextArg(unittest.TestCase):
    def test_file_flag_with_option_shaped_filename_counts_as_played(self):
        """`--file -summary`：-summary 是文件名不是选项（Neon 复审8），守卫不得判「没播」催补。"""
        import voice_stop_guard as vsg
        self.assertTrue(vsg._has_text_arg([("--file", "--file"), ("-summary", "-summary")]))

    def test_bare_file_flag_without_path_not_counted(self):
        """裸 `--file` 无路径：speak_bg 退 1，守卫判「没播」才对称。"""
        import voice_stop_guard as vsg
        self.assertFalse(vsg._has_text_arg([("--file", "--file")]))


class TestSwitchFixes(unittest.TestCase):
    def test_extra_args_rejected(self):
        """多余参数显式报错（Neon 复审9）：`status off` 不得静默丢 argv[2:] 退 0。"""
        r = subprocess.run(
            [sys.executable, str(VOICE_DIR / "voice_reply_switch.py"), "status", "off"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertNotEqual(r.returncode, 0)


class TestVideoTemplateFixes(unittest.TestCase):
    def test_no_negative_line_drawn_before_appear(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow 未安装")
        spec = importlib.util.spec_from_file_location(
            "template_make_video", str(VIDEO_DIR / "template_make_video.py")
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # problem 场景第 0 秒（appear=0.3，a < 0）：坐标 x=80, y=280 必须是背景色 BG，不得被向左画上 ACCENT 蓝线
        problem_scene = next(s for s in mod.SCENES if s["kind"] == "problem")
        img = mod.render_frame(problem_scene, t=0.0, gtime=0.0, gtotal=10.0)
        self.assertEqual(img.getpixel((80, 280)), mod.BG)


class TestDeniedPath(unittest.TestCase):
    def test_sensitive_files_and_dirs_denied(self):
        for p in (os.path.expanduser("~/.claude/settings.json"),
                  os.path.expanduser("~/.claude"),
                  os.path.expanduser("~/.ssh/id_rsa"),
                  os.path.expanduser("~/.config/mimo-tts/mimo_key.txt")):
            self.assertTrue(config.denied_path(p), p)

    def test_normal_file_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertFalse(config.denied_path(os.path.join(td, "摘要.txt")))

    def test_device_unc_and_ext_namespace_denied(self):
        for p in (r"\\.\NUL", r"\\server\share\x.txt",
                  r"\\?\GLOBALROOT\Device\HarddiskVolume1\x"):
            self.assertTrue(config.denied_path(p), p)

    def test_nul_path_fail_safe(self):
        self.assertTrue(config.denied_path("a\x00b"))


class TestResultPathOk(unittest.TestCase):
    def test_result_path_must_stay_inside_outdir(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(asr, "OUT_DIR", td):
            self.assertTrue(asr._result_path_ok(os.path.join(td, "r.txt")))
            self.assertFalse(asr._result_path_ok(td))
            self.assertFalse(asr._result_path_ok(""))
            self.assertFalse(asr._result_path_ok("a\x00b"))
            self.assertFalse(asr._result_path_ok(
                os.path.join(os.path.dirname(td), "elsewhere", "r.txt")))
            self.assertFalse(asr._result_path_ok(r"\\server\share\r.txt"))
            self.assertFalse(asr._result_path_ok(
                os.path.expanduser("~/.claude/settings.json")))


class TestGuardVoiceCmd(unittest.TestCase):
    def test_speak_bg_with_text_is_voice(self):
        import voice_stop_guard as vsg
        self.assertTrue(vsg._is_voice_cmd(
            "python3 ~/.claude/skills/mimo-voice/speak_bg.py '完成了'"))

    def test_tts_play_is_voice(self):
        import voice_stop_guard as vsg
        self.assertTrue(vsg._is_voice_cmd(
            "python3 ~/.claude/skills/mimo-voice/tts.py --play '读给我听'"))

    def test_tts_list_not_voice(self):
        import voice_stop_guard as vsg
        self.assertFalse(vsg._is_voice_cmd(
            "python3 ~/.claude/skills/mimo-voice/tts.py --list"))

    def test_echo_mention_not_voice(self):
        import voice_stop_guard as vsg
        self.assertFalse(vsg._is_voice_cmd("echo python3 speak_bg.py 'x'"))

    def test_speak_bg_without_text_not_voice(self):
        import voice_stop_guard as vsg
        self.assertFalse(vsg._is_voice_cmd(
            "python3 ~/.claude/skills/mimo-voice/speak_bg.py 2>/dev/null"))

    def test_bash_c_dash_dash_recognized(self):
        """`bash -c -- '…'` 的 -- 是选项终止符不是命令串（12-09 全量复审回归钉）：
        旧版拿 -- 递归判定即断链，漏认真播报误催补（双音轨）。"""
        import voice_stop_guard as vsg
        self.assertTrue(vsg._is_voice_cmd(
            "bash -c -- \"python3 ~/.claude/skills/mimo-voice/speak_bg.py '完成了'\""))
        self.assertFalse(vsg._is_voice_cmd("bash -c -- 'echo hi'"))


class TestGuardFileFlagRedirect(unittest.TestCase):
    def test_file_flag_with_redirect_only_not_played(self):
        """`--file 2>/dev/null`/`--file >out.log` 的重定向不是文件名（12-09 回归钉）：
        shell 剥掉后 speak_bg 收到裸 --file 退 1，守卫判「没播」才对称。
        `&>`/`>|`/`<<<`/`<<` 同类形态一并钉（DeepSeek L2）：真 shell 同样剥掉、
        不给 speak_bg 传文件名，旧正则漏了就是同一类漏催补。"""
        import voice_stop_guard as vsg
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("2>/dev/null", "2>/dev/null")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), (">out.log", ">out.log")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), (">", ">"), ("out.log", "out.log")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("&>/dev/null", "&>/dev/null")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), (">|out.log", ">|out.log")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("<<<", "<<<"), ("here", "here")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("<<", "<<"), ("EOF", "EOF")]))

    def test_file_flag_with_filename_still_played(self):
        """真文件名算已播；未引号 # 到行尾是注释（DeepSeek L1）：其后的"摘要.txt"
        在注释里根本不存在，shell 只交裸 --file——旧版 continue 会当正文误判已播。"""
        import voice_stop_guard as vsg
        self.assertTrue(vsg._has_text_arg(
            [("--file", "--file"), ("摘要.txt", "摘要.txt")]))
        self.assertTrue(vsg._has_text_arg(
            [("--file", "--file"), ("摘要.txt", "摘要.txt"), ("#注释", "#注释")]))
        # 引号包住的 '#注释' 是真文件名（quoted 豁免），照常算已播
        self.assertTrue(vsg._has_text_arg(
            [("--file", "--file"), ("#注释", "'#注释'")]))
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("#注释", "#注释"), ("摘要.txt", "摘要.txt")]))

    def test_file_flag_comment_only_not_played(self):
        import voice_stop_guard as vsg
        self.assertFalse(vsg._has_text_arg(
            [("--file", "--file"), ("#注释", "#注释")]))


class TestGuardReadLinesCarry(unittest.TestCase):
    def _content(self, n, width):
        return "".join("r%03d" % i + "x" * (width - 6) + "\n"
                       for i in range(n)).encode("utf-8")

    def test_cross_block_lines_intact(self):
        """跨块行不丢不重（carry 交接）：小 TAIL_BYTES 下
        全文件回扫拼回必须与原文逐字节一致（_split_keep 去行尾 \\n，拼回要补）。
        行为钉（旧重读实现在此宽度也过）；零重读的真回归钉见
        test_no_reread_bytes_read_equals_file_size。"""
        import voice_stop_guard as vsg
        for width in (20, 55):
            content = self._content(15, width)
            with tempfile.TemporaryDirectory() as td:
                p = os.path.join(td, "t.jsonl")
                with open(p, "wb") as f:
                    f.write(content)
                with mock.patch.object(vsg, "TAIL_BYTES", 64), \
                     mock.patch.object(vsg, "MAX_SCAN_BYTES", 10 ** 6):
                    got = vsg._read_lines(p)
            self.assertEqual(("\n".join(got) + "\n").encode("utf-8"), content,
                             f"width={width} 跨块行丢失/重复")

    def test_budget_returns_whole_line_suffix(self):
        """预算截断必须落在整行边界、覆盖预算同量级的尾部。
        行为钉（60B 行宽下旧口径同过）；记账归位的真回归钉见
        test_budget_stops_later_than_old_reread_accounting。"""
        import voice_stop_guard as vsg
        content = self._content(15, 60)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            with open(p, "wb") as f:
                f.write(content)
            with mock.patch.object(vsg, "TAIL_BYTES", 64), \
                 mock.patch.object(vsg, "MAX_SCAN_BYTES", 200):
                got = vsg._read_lines(p)
        joined = ("\n".join(got) + "\n").encode("utf-8")
        self.assertTrue(content.endswith(joined))
        self.assertGreaterEqual(len(joined), 200)

    def test_no_reread_bytes_read_equals_file_size(self):
        """零重读回归钉（DeepSeek M2）：回扫读入字节总量恰等于文件大小——旧重读
        实现每块把 TAIL 重叠段再读再记账，总量必超 990。1 字节读是行首哨兵窥探
        （start-1 处），不计。33B/行 × 30 行、TAIL=64 下 carry 横跨块边界拼接。"""
        import voice_stop_guard as vsg
        content = self._content(30, 34)  # r%03d + 28×x + \n = 33B/行，共 990B
        reads = []

        class _Count:
            def __init__(self, f):
                self._f = f

            def read(self, n=-1):
                data = self._f.read(n)
                reads.append(len(data))
                return data

            def seek(self, *a):
                return self._f.seek(*a)

            def __enter__(self):
                self._f.__enter__()
                return self

            def __exit__(self, *a):
                return self._f.__exit__(*a)

        real_open = open
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            with real_open(p, "wb") as f:
                f.write(content)
            with mock.patch.object(vsg, "TAIL_BYTES", 64), \
                 mock.patch.object(vsg, "MAX_SCAN_BYTES", 10 ** 6), \
                 mock.patch("builtins.open",
                            lambda *a, **kw: _Count(real_open(*a, **kw))):
                got = vsg._read_lines(p)
        self.assertEqual(sum(n for n in reads if n > 1), len(content))
        self.assertEqual(("\n".join(got) + "\n").encode("utf-8"), content)

    def test_budget_stops_later_than_old_reread_accounting(self):
        """记账归位回归钉（DeepSeek M2）：33B/行、TAIL=64、MAX_SCAN=200 下新口径
        scanned=实际读入（64、97、130、163、196、229）连跑 6 轮返回 6 行；旧口径
        把重叠段重复记账（每轮记满 64：64、128、192、256）4 轮即止返回 4 行——
        len(got) >= 5 在旧实现必红，预算虚增烧穿丢锚点就是这条钉的靶子。"""
        import voice_stop_guard as vsg
        content = self._content(30, 34)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            with open(p, "wb") as f:
                f.write(content)
            with mock.patch.object(vsg, "TAIL_BYTES", 64), \
                 mock.patch.object(vsg, "MAX_SCAN_BYTES", 200):
                got = vsg._read_lines(p)
        joined = ("\n".join(got) + "\n").encode("utf-8")
        self.assertTrue(content.endswith(joined))
        self.assertGreaterEqual(len(got), 5)

    def test_anchor_line_found_within_budget(self):
        """锚点（真用户消息）跨块拼回后必须被找到——预算烧穿丢锚点会静默放行。
        TAIL_BYTES 取 128 大于锚点行，避开「块首非行首+块尾恰 \\n」的既定降级边
        （半行尾段丢弃，锚点只剩头段会断成半个 JSON）。"""
        import voice_stop_guard as vsg
        anchor = json.dumps({
            "type": "user", "isMeta": False, "isSidechain": False,
            "message": {"content": "用户真实消息"},
        }, ensure_ascii=False) + "\n"
        tail = "".join("t%03d" % i + "y" * 54 + "\n" for i in range(2)).encode("utf-8")
        content = anchor.encode("utf-8") + tail
        self.assertGreater(len(anchor.encode("utf-8")), 90)  # 锚点行横跨块边界
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.jsonl")
            with open(p, "wb") as f:
                f.write(content)
            with mock.patch.object(vsg, "TAIL_BYTES", 128), \
                 mock.patch.object(vsg, "MAX_SCAN_BYTES", 10 ** 6):
                got = vsg._read_lines(p)
        self.assertEqual(got[0], anchor.rstrip("\n"))


class TestPruneOldQuota(unittest.TestCase):
    @staticmethod
    def _make_wav(path):
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 1600)

    def test_keep_file_counts_toward_quota(self):
        """keep 跳过删除但额度照计（12-09 全量复审回归钉）：PRUNE_MAX_FILES=1 时
        keep 文件占 1 个名额，其余旧文件要被清掉；旧版只 continue 不记账会稳定
        超额一个。"""
        with tempfile.TemporaryDirectory() as td:
            p_keep = os.path.join(td, "keep.wav")
            p_old = os.path.join(td, "old.wav")
            self._make_wav(p_keep)
            self._make_wav(p_old)
            with mock.patch.object(tts, "OUT_DIR", td), \
                 mock.patch.object(tts, "PRUNE_MAX_FILES", 1):
                removed = tts.prune_old(keep=p_keep)
            self.assertEqual(removed, 1)
            self.assertTrue(os.path.exists(p_keep))
            self.assertFalse(os.path.exists(p_old))


class TestTtsSynth(unittest.TestCase):
    @staticmethod
    def _wav_bytes():
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 1600)
        return buf.getvalue()

    def test_synth_writes_wav_and_returns_duration(self):
        payload = json.dumps({"choices": [{"message": {"audio": {
            "data": base64.b64encode(self._wav_bytes()).decode()}}}]}).encode("utf-8")

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return payload

        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "x.wav")
            with mock.patch.object(tts, "get_api_base",
                                   return_value="https://example.invalid/v1"), \
                 mock.patch.object(tts, "get_api_key", return_value="k-test"), \
                 mock.patch.object(tts.urllib.request, "urlopen", return_value=_Resp()):
                dur = tts.synth("测试", out)
            self.assertAlmostEqual(dur, 0.1, places=2)
            self.assertTrue(os.path.exists(out))

    def test_synth_errors_never_leak_key(self):
        """报错路径禁止打印 Key（仓库安全规则）：异常详情疑似含 Key 时必须收掉。"""
        def boom(req, timeout=None):
            raise ValueError("Invalid header value 'Bearer k-secret-123'")

        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "x.wav")
            with mock.patch.object(tts, "get_api_base",
                                   return_value="https://example.invalid/v1"), \
                 mock.patch.object(tts, "get_api_key", return_value="k-secret-123"), \
                 mock.patch.object(tts.urllib.request, "urlopen", side_effect=boom):
                with self.assertRaises(SystemExit) as cm:
                    tts.synth("测试", out)
        self.assertNotIn("k-secret-123", str(cm.exception))


class TestSpeakBgDispatch(unittest.TestCase):
    def _dispatch(self, args):
        import speak_bg
        captured = {}

        def fake_popen(cmd, **kwargs):
            captured["argv"] = cmd
            return mock.Mock()

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(speak_bg, "ERR_LOG", os.path.join(td, "speak_bg.err")), \
                 mock.patch.object(speak_bg, "get_api_key", return_value="k-test"), \
                 mock.patch.object(speak_bg.subprocess, "Popen", side_effect=fake_popen):
                rc = speak_bg.main(args)
        return rc, captured.get("argv")

    def test_short_text_inlined(self):
        import speak_bg
        rc, argv = self._dispatch(["完成了"])
        self.assertEqual(rc, 0)
        # 直传形态钉死整条 argv：-- 终止选项解析（摘要以 "-" 开头不被 argparse 吞）
        self.assertEqual(argv, [sys.executable, speak_bg.TTS, "--play", "--", "完成了"])

    def test_long_text_dispatched_by_file(self):
        """超长判定按拼好的命令行实测（12-09 待复核点②）：32K 码元上限下
        长文本走 --file= 路径形态，不把全文塞进命令行。
        行为钉（旧 24K 阈值也走文件分支）；阈值改判的真回归钉见
        test_emoji_text_dispatched_by_file / test_25k_ascii_inlined。"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "长文本.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("长" * 40000)  # 4 万汉字 = 4 万 UTF-16 码元（1 码点 1 码元）
            rc, argv = self._dispatch(["--file", p])
        self.assertEqual(rc, 0)
        self.assertIn("--file=" + os.path.abspath(p), argv)

    def test_emoji_text_dispatched_by_file(self):
        """真阈值回归钉（DeepSeek L3）：15000 个 emoji（U+1F600，1 码点 2 码元）
        实际命令行 3 万+ 码元走 --file=；旧 24K 码点阈值会直传、顶穿 CreateProcessW
        上限（WinError 206）。"""
        emoji = "\U0001F600" * 15000
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "emoji.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write(emoji)
            rc, argv = self._dispatch(["--file", p])
        self.assertEqual(rc, 0)
        self.assertIn("--file=" + os.path.abspath(p), argv)
        self.assertFalse(any(a == emoji for a in argv))

    def test_25k_ascii_inlined(self):
        """真阈值回归钉（DeepSeek L3）：25000 个 ASCII 码元实测 < 3 万照样直传；
        旧 24K 码点阈值会误走 --file=（多出临时文件存活窗口，白走文件分支）。"""
        txt = "x" * 25000
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "x.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write(txt)
            rc, argv = self._dispatch(["--file", p])
        self.assertEqual(rc, 0)
        self.assertEqual(argv[-1], txt)
        self.assertFalse(any(a.startswith("--file=") for a in argv))


class TestSetupAllowRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location(
            "mimo_setup", str(VOICE_DIR / "setup.py"))
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def test_fresh_install_adds_all_24_without_asking(self):
        asks = []
        added = self.mod._plan_allow_rules([], ask_fn=lambda p: asks.append(p) or "y")
        self.assertEqual(len(added), 24)
        self.assertEqual(asks, [])

    def test_rerun_is_idempotent(self):
        added = self.mod._plan_allow_rules([], ask_fn=lambda p: "y")
        again = self.mod._plan_allow_rules(
            list(added), ask_fn=lambda p: self.fail("全部已存在时不该提问"))
        self.assertEqual(again, [])

    def test_missing_asr_only_asks_about_asr(self):
        """逐脚本判定（12-09 全量复审回归钉）：tts 还剩规则、asr 整组被删时，
        问句只能点名 asr；旧版混判会问「没有 tts/asr 规则」与现实矛盾。"""
        rules = self.mod._plan_allow_rules([], ask_fn=lambda p: "y")
        allow = ([r for r in rules if "tts.py" in r][:1]
                 + [r for r in rules if "speak_bg.py" in r])
        asks = []
        added = self.mod._plan_allow_rules(allow, ask_fn=lambda p: asks.append(p) or "y")
        self.assertEqual(len(asks), 1)
        self.assertIn("asr", asks[0])
        self.assertNotIn("tts", asks[0])
        self.assertTrue(any("asr.py" in r for r in added))

    def test_skip_asr_only_keeps_tts_gaps(self):
        rules = self.mod._plan_allow_rules([], ask_fn=lambda p: "y")
        allow = ([r for r in rules if "tts.py" in r][:1]
                 + [r for r in rules if "speak_bg.py" in r])
        asks = []
        added = self.mod._plan_allow_rules(allow, ask_fn=lambda p: asks.append(p) or "n")
        self.assertEqual(len(asks), 1)
        self.assertFalse(any("asr.py" in r for r in added))
        self.assertTrue(any("tts.py" in r for r in added))  # tts 缺口照补不问

    def test_register_hook_idempotent(self):
        conf = {}
        self.assertTrue(self.mod._register_hook(conf, "SessionStart", "voice_reply_hook.py"))
        self.assertFalse(self.mod._register_hook(conf, "SessionStart", "voice_reply_hook.py"))
        groups = conf["hooks"]["SessionStart"]
        self.assertEqual(sum(len(g.get("hooks", [])) for g in groups), 1)


class TestVoiceReplyHookImport(unittest.TestCase):
    def test_import_prints_nothing(self):
        """import 时不打印 JSON（12-09 全量复审回归钉）：收敛到 main() + __main__ 守卫。
        flag 预建在临时 HOME 下再加载（DeepSeek M1）：旧模块级实现此刻会打印 JSON，
        本测必红——不预建 flag 时新旧实现都沉默，钉不住旧错。"""
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, ".config", "mimo-tts")
            os.makedirs(cfg)
            with open(os.path.join(cfg, "voice_reply.on"), "w", encoding="utf-8"):
                pass
            spec = importlib.util.spec_from_file_location(
                "mimo_voice_reply_hook_probe", str(VOICE_DIR / "voice_reply_hook.py"))
            mod = importlib.util.module_from_spec(spec)
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"HOME": td, "USERPROFILE": td},
                                 clear=False), \
                 mock.patch.object(sys, "stdout", buf_out), \
                 mock.patch.object(sys, "stderr", buf_err):
                os.environ.pop("MIMO_VOICE_REPLY", None)
                spec.loader.exec_module(mod)
            self.assertEqual(buf_out.getvalue(), "")
            self.assertEqual(buf_err.getvalue(), "")
            self.assertTrue(callable(mod.main))

    def test_main_prints_hook_json_when_flag_on(self):
        """功能路径钉（DeepSeek M1）：子进程真跑 __main__ 入口——flag 在且未屏蔽时
        stdout 是含 hookSpecificOutput.additionalContext 的 JSON；MIMO_VOICE_REPLY=0
        时静默空输出。__main__ 守卫写歪/条件写反，47 测全绿而语音简报静默关闭，
        只有这条会红。"""
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, ".config", "mimo-tts")
            os.makedirs(cfg)
            with open(os.path.join(cfg, "voice_reply.on"), "w", encoding="utf-8"):
                pass
            env = dict(os.environ, HOME=td, USERPROFILE=td, PYTHONUTF8="1")
            env.pop("MIMO_VOICE_REPLY", None)
            script = str(VOICE_DIR / "voice_reply_hook.py")
            r = subprocess.run([sys.executable, script],
                               capture_output=True, text=True,
                               encoding="utf-8", env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["hookSpecificOutput"]["hookEventName"],
                             "SessionStart")
            self.assertIn("speak_bg.py",
                          data["hookSpecificOutput"]["additionalContext"])
            env["MIMO_VOICE_REPLY"] = "0"
            r0 = subprocess.run([sys.executable, script],
                                capture_output=True, text=True,
                                encoding="utf-8", env=env, timeout=60)
            self.assertEqual(r0.returncode, 0, r0.stderr)
            self.assertEqual(r0.stdout, "")


class TestVideoTemplateHardening(unittest.TestCase):
    def _load(self, td):
        """把模板复制到临时目录再加载：FRAME_DIR 跟随模板位置，别在仓库里造 frames/。"""
        dst = os.path.join(td, "template_make_video.py")
        shutil.copy(str(VIDEO_DIR / "template_make_video.py"), dst)
        spec = importlib.util.spec_from_file_location("tmpl_probe", dst)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    @staticmethod
    def _skip_without_pil():
        try:
            import PIL  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("Pillow 未安装")

    def test_import_creates_no_frames_dir(self):
        """模块导入无副作用（12-09 全量复审回归钉）：frames/ 只在 main() 里建。"""
        self._skip_without_pil()
        with tempfile.TemporaryDirectory() as td:
            mod = self._load(td)
            self.assertFalse(os.path.isdir(mod.FRAME_DIR))

    def test_api_conf_hardening(self):
        self._skip_without_pil()
        with tempfile.TemporaryDirectory() as td:
            mod = self._load(td)
            cfgdir = os.path.join(td, ".config", "mimo-tts")
            os.makedirs(cfgdir)
            env = {"HOME": td, "USERPROFILE": td,
                   "MIMO_API_KEY": "", "MIMO_API_BASE": ""}
            # config.json 顶层是数组：不掀桌，按没配处理（缺 Key 走统一报错）
            with open(os.path.join(cfgdir, "config.json"), "w", encoding="utf-8") as f:
                json.dump(["not", "a", "dict"], f)
            with mock.patch.dict(os.environ, env, clear=False):
                with self.assertRaises(SystemExit):
                    mod._api_conf()
            # Key 带 CRLF/NUL 是头注入，源头拦下
            with open(os.path.join(cfgdir, "config.json"), "w", encoding="utf-8-sig") as f:
                json.dump({"api_key": "k-line1\r\nX: y"}, f)
            with mock.patch.dict(os.environ, env, clear=False):
                with self.assertRaises(SystemExit) as cm:
                    mod._api_conf()
            self.assertIn("换行", str(cm.exception))
            # 正常 Key 从带 BOM 的 mimo_key.txt 读出
            os.remove(os.path.join(cfgdir, "config.json"))
            with open(os.path.join(cfgdir, "mimo_key.txt"), "w", encoding="utf-8-sig") as f:
                f.write("k-normal-123\n")
            with mock.patch.dict(os.environ, env, clear=False):
                url, key = mod._api_conf()
            self.assertEqual(key, "k-normal-123")
            self.assertTrue(url.endswith("/chat/completions"))


if __name__ == "__main__":
    unittest.main()
