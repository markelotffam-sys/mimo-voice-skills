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
            with mock.patch.object(asr, "OUT_DIR", td), \
                 mock.patch.object(asr, "LAST_TXT", os.path.join(td, "asr_last.txt")), \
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
