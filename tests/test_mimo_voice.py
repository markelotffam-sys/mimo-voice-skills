#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mimo-voice-skills 回归测试（标准库 unittest）。"""
import importlib.util
import io
import json
import os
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
        r = subprocess.run(
            [sys.executable, str(VOICE_DIR / "asr.py"), "--seconds", "0"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertNotEqual(r.returncode, 0)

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
        隔离 HOME（DS 复核意见）：main() 在上限校验前会 makedirs(OUT_DIR)。"""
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


if __name__ == "__main__":
    unittest.main()
