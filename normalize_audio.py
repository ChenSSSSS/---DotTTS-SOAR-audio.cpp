#!/usr/bin/env python3
"""
音频响度归一化脚本（只负责调响度，不合成视频）
================================================
两遍 FFmpeg loudnorm：
  1) 第一遍分析 -> 解析 input_i / input_tp / input_lra / input_thresh
  2) 第二遍用实测值 linear=true 线性归一化 -> AAC 128k .m4a

默认目标：I=-14 LUFS, TP=-1 dBTP, LRA=11 LU, 采样率 48000 Hz
用法：
  python normalize_audio.py --audio 输入.wav
  python normalize_audio.py --audio 输入.wav --output 输出_normalized.m4a
  python normalize_audio.py --audio 输入.wav --output 输出.m4a --target-i -14 --target-tp -1 --target-lra 11
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_TARGET_I = -14.0
DEFAULT_TARGET_TP = -1.0
DEFAULT_TARGET_LRA = 11.0
DEFAULT_SAMPLE_RATE = 48000
DEFAULT_BITRATE = "128k"


def require(tool: str):
    if shutil.which(tool) is None:
        sys.exit(f"找不到 {tool}，请确认已安装 FFmpeg 并加入 PATH")


def run(cmd, capture=False):
    printable = " ".join(str(c) for c in cmd)
    print(f"$ {printable}")
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode != 0:
        sys.stderr.write(p.stderr or "")
        sys.exit(p.returncode)
    return p


def parse_loudnorm_json(stderr: str) -> dict:
    """从 ffmpeg stderr 中提取最后一个包含 input_i 的 JSON 块。"""
    blocks = re.findall(r"\{[^{}]*\}", stderr, flags=re.S)
    for b in reversed(blocks):
        try:
            d = json.loads(b)
            if "input_i" in d:
                return d
        except json.JSONDecodeError:
            continue
    sys.exit("未能从 ffmpeg 输出中解析 loudnorm JSON")


def fmt(v) -> str:
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError
    return f"{f:.2f}"


def analyze(audio: Path, target_i, target_tp, target_lra) -> dict:
    print("[1/2] 分析响度 ...")
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats",
        "-i", str(audio),
        "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
        "-f", "null", "-",
    ]
    p = run(cmd, capture=True)
    m = parse_loudnorm_json(p.stderr)
    print("测量值:", {k: m.get(k) for k in
                     ("input_i", "input_tp", "input_lra", "input_thresh")})
    return m


def normalize(audio: Path, output: Path, measured: dict,
              target_i, target_tp, target_lra, sample_rate, bitrate) -> dict:
    print("[2/2] 线性归一化 ->", output)
    try:
        m_i = fmt(measured["input_i"])
        m_tp = fmt(measured["input_tp"])
        m_lra = fmt(measured["input_lra"])
        m_th = fmt(measured["input_thresh"])
    except Exception:
        sys.exit("测量值无效（可能是静音或极短音频），无法归一化")

    af = (
        f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:"
        f"measured_I={m_i}:measured_TP={m_tp}:"
        f"measured_LRA={m_lra}:measured_thresh={m_th}:"
        f"linear=true:print_format=json,"
        f"aresample={sample_rate}"
    )
    cmd = [
        "ffmpeg", "-hide_banner", "-nostats", "-y",
        "-i", str(audio),
        "-af", af,
        "-ar", str(sample_rate),
        "-c:a", "aac", "-b:a", bitrate,
        str(output),
    ]
    p = run(cmd, capture=True)
    info = parse_loudnorm_json(p.stderr)
    nt = info.get("normalization_type")
    print("normalization_type =", nt)
    if nt and nt != "linear":
        print(f"⚠ 警告：loudnorm 回退到 {nt} 模式（动态压缩）。"
              f"可尝试提高 LRA（当前 {target_lra}，实测 {info.get('input_lra')}）"
              f"或降低目标 I。")
    return info


def default_output_for(audio: Path) -> Path:
    return audio.with_name(audio.stem + "_normalized.m4a")


def main():
    ap = argparse.ArgumentParser(description="两遍 loudnorm 音频响度归一化（输出 AAC m4a）")
    ap.add_argument("--audio", required=True, help="输入音频文件（WAV/M4A 等）")
    ap.add_argument("--output", "--norm-audio", dest="output", default=None,
                    help="输出 m4a 路径；默认 <输入文件名>_normalized.m4a")
    ap.add_argument("--target-i", type=float, default=DEFAULT_TARGET_I,
                    help=f"目标综合响度 LUFS，默认 {DEFAULT_TARGET_I}")
    ap.add_argument("--target-tp", type=float, default=DEFAULT_TARGET_TP,
                    help=f"目标真峰值 dBTP，默认 {DEFAULT_TARGET_TP}")
    ap.add_argument("--target-lra", type=float, default=DEFAULT_TARGET_LRA,
                    help=f"目标动态范围 LU，默认 {DEFAULT_TARGET_LRA}")
    ap.add_argument("--sample-rate", type=int, default=DEFAULT_SAMPLE_RATE,
                    help=f"输出采样率，默认 {DEFAULT_SAMPLE_RATE}")
    ap.add_argument("--bitrate", default=DEFAULT_BITRATE,
                    help=f"AAC 码率，默认 {DEFAULT_BITRATE}")
    args = ap.parse_args()

    require("ffmpeg")
    audio = Path(args.audio)
    if not audio.exists():
        sys.exit(f"文件不存在: {audio}")
    output = Path(args.output) if args.output else default_output_for(audio)
    output.parent.mkdir(parents=True, exist_ok=True)

    measured = analyze(audio, args.target_i, args.target_tp, args.target_lra)
    normalize(audio, output, measured, args.target_i, args.target_tp,
              args.target_lra, args.sample_rate, args.bitrate)
    print("完成:", output)


if __name__ == "__main__":
    main()
