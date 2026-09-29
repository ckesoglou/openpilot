import hashlib
import os
from pathlib import Path
import subprocess

from test_dashboard_stats import utilities


def _segment(parent, with_qcamera=True):
  segment = parent / "0000006a--9f0a7bdf9c--0"
  segment.mkdir(parents=True)
  (segment / "fcamera.hevc").write_bytes(b"hevc")
  if with_qcamera:
    (segment / "qcamera.ts").write_bytes(b"ts")
  return segment


def _record_runs(monkeypatch, fail_first=0):
  commands = []

  def run(command, check, timeout):
    commands.append(command)
    if len(commands) <= fail_first:
      raise subprocess.CalledProcessError(1, command)
    Path(command[-1]).write_bytes(b"mp4")

  monkeypatch.setattr(utilities.subprocess, "run", run)
  return commands


def test_segment_remux_copies_mic_audio_from_qcamera(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")

  command = commands[0]
  assert command[command.index("-i", command.index("-i") + 1) + 1] == str(segment / "qcamera.ts")
  assert ["-map", "0:v:0", "-map", "1:a:0?", "-bsf:a", "aac_adtstoasc"] == command[command.index("-map"):command.index("-map") + 6]
  assert command[command.index("-c") + 1] == "copy"


def test_segment_remux_audio_cache_is_separate_from_old_silent_remuxes(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  _record_runs(monkeypatch)
  silent = _segment(tmp_path / "silent", with_qcamera=False)

  with_audio = utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")
  without_audio = utilities.ffmpeg_mp4_wrap_to_path(silent / "fcamera.hevc")

  assert with_audio.name != without_audio.name


def test_segment_remux_redoes_the_cache_when_qcamera_is_newer(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch)
  os.utime(segment / "fcamera.hevc", (1000, 1000))
  os.utime(segment / "qcamera.ts", (1000, 1000))

  cached = utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")
  os.utime(cached, (2000, 2000))
  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")
  os.utime(segment / "qcamera.ts", (3000, 3000))
  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")

  assert len(commands) == 2


def test_segment_remux_keeps_the_video_when_qcamera_audio_is_unusable(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch, fail_first=2)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")

  assert len(commands) == 3
  assert str(segment / "qcamera.ts") not in commands[2]
  assert commands[2][commands[2].index("-c") + 1] == "copy"


def test_segment_remux_without_qcamera_is_video_only(monkeypatch, tmp_path):
  segment = _segment(tmp_path, with_qcamera=False)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")

  assert len(commands) == 1 and "-map" not in commands[0]


def test_qcamera_preview_is_not_given_itself_as_a_second_audio_input(tmp_path):
  segment = _segment(tmp_path)

  assert utilities.segment_audio_source(segment / "qcamera.ts") is None
  assert utilities.segment_audio_source(segment / "dcamera.hevc") == segment / "qcamera.ts"


def test_qcamera_preview_is_stream_copied_without_the_hevc_tag(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "qcamera.ts")

  # One cheap copy keeps both the H.264 video and its AAC track; tagging H.264 hvc1 fails.
  assert len(commands) == 1
  assert commands[0][commands[0].index("-c") + 1] == "copy"
  assert "-tag:v" not in commands[0] and "libx264" not in commands[0]


def test_hevc_segments_keep_the_hvc1_tag_for_safari(monkeypatch, tmp_path):
  segment = _segment(tmp_path, with_qcamera=False)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "fcamera.hevc")

  assert commands[0][commands[0].index("-tag:v") + 1] == "hvc1"


def test_qcamera_preview_still_falls_back_to_libx264(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  commands = _record_runs(monkeypatch, fail_first=1)

  utilities.ffmpeg_mp4_wrap_to_path(segment / "qcamera.ts")

  assert len(commands) == 2
  assert commands[1][commands[1].index("-c:v") + 1] == "libx264"


def test_qcamera_preview_cache_replaces_old_re_encodes(monkeypatch, tmp_path):
  segment = _segment(tmp_path)
  cache = tmp_path / "cache"
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", cache)
  _record_runs(monkeypatch)
  preview = segment / "qcamera.ts"
  old_re_encode = cache / f"{hashlib.md5(f'hvc1|{preview}'.encode()).hexdigest()}.mp4"
  old_hevc_remux = cache / f"{hashlib.md5(f'hvc1|{segment / "dcamera.hevc"}'.encode()).hexdigest()}.mp4"
  (segment / "dcamera.hevc").write_bytes(b"hevc")

  assert utilities.ffmpeg_mp4_wrap_to_path(preview) != old_re_encode
  # Full-resolution remuxes were always stream copies, so their cache stays valid.
  (segment / "qcamera.ts").unlink()
  assert utilities.ffmpeg_mp4_wrap_to_path(segment / "dcamera.hevc") == old_hevc_remux


def _capture_stream(monkeypatch):
  captured = {}

  class FakeStdout:
    def __init__(self):
      self.chunks = [b"video"]

    def read(self, _):
      return self.chunks.pop(0) if self.chunks else b""

    def close(self):
      pass

  class FakeProcess:
    def __init__(self):
      self.stdout = FakeStdout()
      self.returncode = None

    def wait(self, timeout=None):
      self.returncode = 0
      return 0

    def poll(self):
      return self.returncode

  def popen(command, **kwargs):
    captured["command"] = command
    inputs = [Path(command[i + 1]) for i, arg in enumerate(command) if arg == "-i"]
    captured["lists"] = [path.read_text() for path in inputs]
    captured["list_paths"] = inputs
    return FakeProcess()

  monkeypatch.setattr(utilities.subprocess, "Popen", popen)
  return captured


def test_combined_download_concats_qcamera_audio_alongside_the_video(monkeypatch, tmp_path):
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  first = _segment(tmp_path / "a")
  second = _segment(tmp_path / "b")
  captured = _capture_stream(monkeypatch)

  assert b"".join(utilities.ffmpeg_stream_concatenated_mp4([first / "fcamera.hevc", second / "fcamera.hevc"])) == b"video"

  assert captured["lists"][1] == f"file '{first / 'qcamera.ts'}'\nfile '{second / 'qcamera.ts'}'\n"
  assert "1:a:0?" in captured["command"] and "aac_adtstoasc" in captured["command"]
  assert not any(path.exists() for path in captured["list_paths"])


def test_combined_download_drops_audio_when_a_segment_has_none(monkeypatch, tmp_path):
  monkeypatch.setattr(utilities, "VIDEO_CACHE_PATH", tmp_path / "cache")
  first = _segment(tmp_path / "a")
  second = _segment(tmp_path / "b", with_qcamera=False)
  captured = _capture_stream(monkeypatch)

  b"".join(utilities.ffmpeg_stream_concatenated_mp4([first / "fcamera.hevc", second / "fcamera.hevc"]))

  assert len(captured["lists"]) == 1 and "-map" not in captured["command"]
