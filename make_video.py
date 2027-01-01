#!/usr/bin/env python3
"""
静态图片 + 已归一化音频 -> H.265 MP4（只负责合成视频）
====================================================
前提：音频已由 normalize_audio.py 处理成目标响度的 AAC/m4a；
本脚本不执行 loudnorm，不修改音频响度，直接 copy 音频流。

用法：
  python make_video.py
  python make_video.py --image 迷雾与山-720P.png --audio 输入_normalized.m4a --output out.mp4
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

# ===== 默认参数 =====
DEFAULT_IMAGE = "迷雾与山-720P.png"
DEFAULT_AUDIO = "0002-迷雾之子-卷一-第1章-第01节-lufs_normalized.m4a"
DEFAULT_OUTPUT = "output_hevc_001fps.mp4"

FPS = 1
CRF = 30


def require(tool: str):
    if shutil.which(tool) is None:
        sys.exit(f"找不到 {tool}，请确认已安装 FFmpeg 并加入 PATH")


def run(cmd):
    printable = " ".join(str(c) for c in cmd)
    print(f"$ {printable}")
    p = subprocess.run(cmd)
    if p.returncode != 0:
        sys.exit(p.returncode)


def duration(path: Path) -> float:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
           "-of", "csv=p=0", str(path)]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        sys.exit(p.stderr)
    return float(p.stdout.strip())


def make_video(image: Path, audio: Path, output: Path, dur: float):
    print("[合成视频] ->", output)
    print(f"音频时长: {dur:.3f} s，预计生成约 {int(dur)} 帧 @ {FPS}fps")
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-y",
        "-loop", "1", "-framerate", str(FPS), "-i", str(image),
        "-i", str(audio),
        "-c:v", "libx265", "-crf", str(CRF),
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-t", f"{dur:.3f}",
        "-movflags", "+faststart",
        str(output),
    ]
    run(cmd)


def main():
    ap = argparse.ArgumentParser(description="静态图 + 已归一化音频合成 H.265 MP4")
    ap.add_argument("--image", default=DEFAULT_IMAGE, help="静态图片路径")
    ap.add_argument("--audio", default=DEFAULT_AUDIO,
                    help="已归一化的音频路径（建议 AAC m4a，音频流直接 copy）")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="输出 MP4 路径")
    args = ap.parse_args()

    require("ffmpeg")
    require("ffprobe")

    image = Path(args.image)
    audio = Path(args.audio)
    output = Path(args.output)

    for p in (image, audio):
        if not p.exists():
            sys.exit(f"文件不存在: {p}")
    if audio.suffix.lower() not in (".m4a", ".mp4", ".aac"):
        print(f"⚠ 警告：输入音频扩展名为 {audio.suffix}，通常应为 normalize_audio.py 生成的 .m4a；"
              f"-c:a copy 可能失败。")

    dur = duration(audio)
    make_video(image, audio, output, dur)
    print("完成:", output)


if __name__ == "__main__":
    main()
