# -*- coding: utf-8 -*-
"""
DotTTS 分段音频拼接脚本（轻量逐段增益版）
====================================================================
文件名沿用 merge_dotts_lufs.py 以兼容 batch_dots.py 和已有流程。

当前版本行为：
  - 已移除尖峰检测/清洗；
  - 已移除 K加权 LUFS 统一和全局 true peak 限制；
  - 拼接前对每段做轻量语音 RMS 增益对齐（默认开启，目标 -20 dBFS，
    最大调整 ±12 dB，并做 -1 dBTP 峰值保护）；
  - 整篇最终响度由 normalize_audio.py 用两遍 loudnorm 统一到目标响度。

注意：manifest 中的 meta 只作记录用途；合并参数只由命令行参数和默认值决定。
      原分段文件不删除、不修改。

必须参数：
  --dir             分段 WAV 所在目录
  --out             输出完整 WAV 路径

可选参数：
  --manifest        计划/清单 JSON 路径；不传时自动在 --dir 中查找
  --intra-gap       同一自然段内相邻块之间的静音秒数（0.36）
  --inter-gap       不同自然段之间的静音秒数（1.0）
  --lead-silence-s  最终音频开头额外静音秒数（2.0）
  --tail-silence-s  最终音频结尾额外静音秒数（2.0）
  --fade-ms         每段首尾升余弦淡入/淡出毫秒（10.0）
  --trim-db         裁掉每段首尾低于该 dBFS 的静音（-55.0）
  --trim-margin-ms  裁切时语音边界外保留余量毫秒（20.0）
  --segment-gain / --no-segment-gain  是否开启逐段语音 RMS 增益（默认开启）
  --segment-rms-target  逐段语音 RMS 目标 dBFS（-20.0）
  --segment-max-gain-db 逐段最大调整 dB（12.0，即 ±12 dB）
  --segment-peak-ceiling 逐段峰值保护上限 dBTP（-1.0，4x 过采样）
  --segment-gate-db 语音帧相对最大帧的能量门限 dB（30.0）
  --dry-run         只检查/测量/统计，不写输出文件

拼接/处理规则：
  1) 按 manifest 的 index 升序处理；
  2) 每段裁首尾低于 --trim-db 的静音（保留 margin）；
  3) 每段测量语音 RMS（20ms 帧、10ms 步长，相对门限过滤静音帧），
     计算线性增益对齐到目标；超过最大范围则截断，若预测 true peak 超过
     峰值保护则降低该段增益；静音段跳过增益；
  4) 每段应用增益并做 --fade-ms 升余弦淡入淡出；
  5) 按自然段规则插入段内/段间间隔；
  6) 最终输出首尾各加 --lead-silence-s / --tail-silence-s 静音；
  7) 输出 48k 单声道 16-bit WAV，不改变原始分段文件。
"""

import argparse
import json
import math
import os
import sys
import wave

import numpy as np

# ITU-R BS.1770-4 K-weighting (48 kHz) biquad coefficients
K_STAGE1_B = (1.53512485958697, -2.69169618940638, 1.19839281085285)
K_STAGE1_A = (1.0, -1.69065929318241, 0.73248077421585)
K_STAGE2_B = (1.0, -2.0, 1.0)
K_STAGE2_A = (1.0, -1.99004745483398, 0.99007225036621)


def find_manifest(seg_dir):
    plan = os.path.join(seg_dir, "plan.json")
    if os.path.isfile(plan):
        return plan
    try:
        cands = sorted(
            f for f in os.listdir(seg_dir)
            if f.lower().endswith(".json") and os.path.isfile(os.path.join(seg_dir, f))
        )
    except Exception as e:
        raise SystemExit(f"[error] 无法扫描目录 {seg_dir}: {e}")
    if len(cands) == 1:
        return os.path.join(seg_dir, cands[0])
    segcands = [f for f in cands if f.endswith("_segments.json")]
    if len(segcands) == 1:
        return os.path.join(seg_dir, segcands[0])
    if not cands:
        raise SystemExit(f"[error] 目录下未找到 .json 清单，请用 --manifest 指定: {seg_dir}")
    raise SystemExit(
        "[error] 目录下有多个 JSON 文件，无法自动确定清单: "
        + ", ".join(cands)
        + "\n  请用 --manifest 指定其中一个。"
    )


def load_manifest(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        meta = data.get("meta", {}) if isinstance(data.get("meta"), dict) else {}
        segs = data.get("segments")
        if not isinstance(segs, list):
            raise ValueError(f"清单缺少 segments 数组: {path}")
        return meta, segs
    if isinstance(data, list):
        return {}, data
    raise ValueError(f"无法识别的清单格式: {path}")


def normalize_segments(segs):
    out = []
    for s in segs:
        idx = s.get("index", s.get("idx"))
        if idx is None:
            raise ValueError(f"段记录缺少 index/idx: {s}")
        if not s.get("file"):
            raise ValueError(f"段 {idx} 缺少 file 字段")
        out.append(s)
    out.sort(key=lambda s: int(s.get("index", s.get("idx"))))
    return out


def read_wav_mono(path):
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError(f"{os.path.basename(path)} 不是 16-bit PCM (sampwidth={sw})")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return sr, x


def trim_edges(x, sr, trim_db, margin_ms):
    thr = 10.0 ** (trim_db / 20.0)
    fl = int(0.01 * sr)
    hop = int(0.005 * sr)
    if len(x) < fl:
        return x
    n = (len(x) - fl) // hop + 1
    idx = np.arange(n)[:, None] * hop + np.arange(fl)[None, :]
    fr = x[idx]
    frms = np.sqrt(np.mean(fr * fr, axis=1) + 1e-20)
    act = np.where(frms > thr)[0]
    if len(act) == 0:
        return x
    margin = int(round(margin_ms / 1000.0 * sr))
    a = max(0, int(act[0]) * hop - margin)
    b = min(len(x), int(act[-1]) * hop + fl + margin)
    return x[a:b]


def fade_edges(x, sr, fade_ms):
    if fade_ms <= 0 or len(x) == 0:
        return x
    f = int(round(fade_ms / 1000.0 * sr))
    f = min(f, len(x) // 2)
    if f <= 0:
        return x
    w_in = 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, f, endpoint=False))
    w_out = 0.5 + 0.5 * np.cos(np.linspace(0, math.pi, f, endpoint=False))
    x[:f] *= w_in
    x[-f:] *= w_out
    return x


def same_paragraph(prev, cur):
    if prev is None:
        return False
    prev_leg = bool(prev.get("legacy", False))
    cur_leg = bool(cur.get("legacy", False))
    if prev_leg:
        p_end = prev.get("para_end", prev.get("para_index"))
        if cur_leg:
            return p_end is not None and p_end == cur.get("para_start", cur.get("para_index"))
        return p_end is not None and p_end == cur.get("para_index")
    if cur_leg:
        return False
    if "para_index" in prev and "para_index" in cur:
        return prev["para_index"] == cur["para_index"]
    return False


def k_weight_fft(x, sr):
    """48k ITU-R BS.1770 K加权（频域等效实现，零填充避免循环卷积）。"""
    if sr != 48000:
        raise ValueError(f"K加权标准系数仅支持 48k，当前采样率 {sr}Hz")
    if len(x) == 0:
        return x.copy()
    pad = int(0.5 * sr)
    xp = np.concatenate([np.zeros(pad, dtype=np.float64), x, np.zeros(pad, dtype=np.float64)])
    n = len(xp)
    nfft = 1
    while nfft < n:
        nfft <<= 1
    X = np.fft.rfft(xp, nfft)
    f = np.fft.rfftfreq(nfft, 1.0 / sr)
    z = np.exp(-2j * np.pi * f / sr)

    def H(b, a):
        return (b[0] + b[1] * z + b[2] * (z ** 2)) / (a[0] + a[1] * z + a[2] * (z ** 2))

    Y = X * H(K_STAGE1_B, K_STAGE1_A) * H(K_STAGE2_B, K_STAGE2_A)
    y = np.fft.irfft(Y, nfft)[pad:pad + len(x)]
    return y


def integrated_lufs(x, sr, speech_gate_lu=30.0):
    """
    返回 K加权 integrated LUFS：
    BS.1770 400ms块/75%重叠 + 绝对门-70 + 相对语音门(低于最大块 speech_gate_lu) + 相对门-10LU。
    """
    if len(x) == 0:
        return -100.0
    y = k_weight_fft(x, sr)
    block = int(0.4 * sr)
    hop = int(0.1 * sr)
    if len(y) < block:
        y = np.pad(y, (0, block - len(y)))
    nblocks = (len(y) - block) // hop + 1
    if nblocks <= 0:
        nblocks = 1
    # 用平方前缀和一次性计算所有 400ms 块功率，避免 Python 循环逐块切片
    y2 = y * y
    cs = np.concatenate([[0.0], np.cumsum(y2)])
    starts = np.arange(nblocks, dtype=np.int64) * hop
    ends = starts + block
    powers = (cs[ends] - cs[starts]) / float(block)
    # block loudness
    with np.errstate(divide="ignore"):
        L = -0.691 + 10.0 * np.log10(powers + 1e-20)
    # absolute gate
    keep = L > -70.0
    if not np.any(keep):
        # 极安静/全静音段：退回全部块
        keep = np.ones(nblocks, dtype=bool)
    # 相对语音门（B）：低于最大块响度 speech_gate_lu 的排除
    max_L = float(np.max(L[keep]))
    keep &= (L > (max_L - float(speech_gate_lu)))
    if not np.any(keep):
        keep = np.ones(nblocks, dtype=bool)
    # 相对门 -10 LU（以当前保留块的平均响度为基准）
    mean_power = float(np.mean(powers[keep]))
    rel_threshold = -0.691 + 10.0 * math.log10(mean_power + 1e-20) - 10.0
    keep2 = keep & (L > rel_threshold)
    if not np.any(keep2):
        keep2 = keep
    mean_power2 = float(np.mean(powers[keep2]))
    return -0.691 + 10.0 * math.log10(mean_power2 + 1e-20)


def _lanczos_interp(x, pos, taps=24):
    """在任意小数位置 pos 用 Lanczos 窗 sinc 插值。"""
    n = len(x)
    i0 = int(math.floor(pos))
    k0 = i0 - taps // 2 + 1
    ks = np.arange(k0, k0 + taps)
    valid = (ks >= 0) & (ks < n)
    if not np.any(valid):
        return 0.0
    kv = ks[valid]
    t = pos - kv.astype(np.float64)
    w = np.sinc(t) * np.sinc(t / float(taps))
    den = float(np.sum(w))
    if abs(den) < 1e-12:
        return 0.0
    return float(np.sum(x[kv] * w) / den)


def _local_true_peak_at(x, center, oversample=4, taps=24):
    """在采样点 center 附近用 4x 相位插值估算局部 true peak。"""
    best = abs(float(x[center])) if 0 <= center < len(x) else 0.0
    half = oversample // 2
    for p in range(-half, half + 1):
        if p == 0:
            continue
        pos = center + p / float(oversample)
        v = abs(_lanczos_interp(x, pos, taps=taps))
        if v > best:
            best = v
    return best


def true_peak_linear(x, sr=None, oversample=4, top_peaks=64):
    """局部 sinc 插值估算 true peak（只检查最高的若干局部峰，避免整段 4x FFT）。"""
    if len(x) == 0:
        return 0.0
    x = np.asarray(x, dtype=np.float64)
    absx = np.abs(x)
    n = len(x)
    # 局部极大值（向量化，含端点）
    if n == 1:
        return float(absx[0])
    left_ge = np.empty(n, dtype=bool)
    right_ge = np.empty(n, dtype=bool)
    left_ge[0] = True
    left_ge[1:] = absx[1:] >= absx[:-1]
    right_ge[-1] = True
    right_ge[:-1] = absx[:-1] >= absx[1:]
    cand = np.where(left_ge & right_ge & (absx > 0))[0].tolist()
    if not cand:
        return float(np.max(absx))
    if len(cand) > top_peaks:
        vals = np.array([absx[i] for i in cand])
        sel = np.argpartition(vals, -top_peaks)[-top_peaks:]
        cand = [cand[int(k)] for k in sel]
    best = float(np.max(absx))
    for i in cand:
        v = _local_true_peak_at(x, i, oversample=oversample)
        if v > best:
            best = v
    return best


def detect_spikes(x, sr, threshold_db=24.0, max_width_ms=1.0,
                  window_ms=25.0, oversample=4):
    """检测极短、孤立、超出局部RMS的高峰；先在原始采样率粗筛，再局部插值确认。"""
    if len(x) == 0:
        return []
    n = len(x)
    win = max(8, int(round(window_ms / 1000.0 * sr)))
    x2 = x * x
    cs = np.concatenate([[0.0], np.cumsum(x2)])
    idx = np.arange(n)
    a = np.maximum(0, idx - win // 2)
    b = np.minimum(n, idx + win // 2 + 1)
    local_rms = np.sqrt((cs[b] - cs[a]) / np.maximum(b - a, 1) + 1e-20)
    # 粗筛阈值放宽 3dB，避免漏掉落在采样点之间的尖峰；后续用局部插值精确判断
    coarse_factor = 10.0 ** ((threshold_db - 3.0) / 20.0)
    above = np.abs(x) > local_rms * coarse_factor
    if not np.any(above):
        return []
    d = np.diff(above.astype(np.int8))
    starts = np.where(d == 1)[0] + 1
    ends = np.where(d == -1)[0] + 1
    if above[0]:
        starts = np.r_[0, starts]
    if above[-1]:
        ends = np.r_[ends, n]
    max_width_samples = max(1, int(round(max_width_ms / 1000.0 * sr)))
    raw = []
    for st, en in zip(starts, ends):
        width_samples = int(en - st)
        if width_samples <= 0 or width_samples > max_width_samples:
            continue
        seg = np.abs(x[st:en])
        k = int(np.argmax(seg))
        pk_i = int(st + k)
        peak = _local_true_peak_at(x, pk_i, oversample=oversample)
        lr = float(local_rms[pk_i])
        excess = 20.0 * math.log10(max(peak, 1e-12) / max(lr, 1e-12))
        if excess < threshold_db:
            continue
        raw.append({
            "time_s": pk_i / float(sr),
            "peak": peak,
            "local_rms": lr,
            "excess_db": excess,
            "width_ms": width_samples / float(sr) * 1000.0,
        })
    if not raw:
        return []
    iso = (window_ms / 2.0) / 1000.0
    times = np.array([c["time_s"] for c in raw])
    isolated = []
    for i, c in enumerate(raw):
        dt = np.abs(times - times[i])
        if int(np.sum((dt > 0) & (dt < iso))) == 0:
            isolated.append(c)
    return isolated


def attenuate_spikes(x, sr, spikes, threshold_db=12.0, atten_ms=3.0):
    """对候选尖峰做局部升余弦短衰减；返回 (新音频, 实际处理个数)。原数组不修改。"""
    if not spikes or len(x) == 0:
        return x, 0
    y = x.copy()
    n = len(x)
    half = max(1, int(round(atten_ms / 1000.0 * sr / 2.0)))
    changed = 0
    for c in spikes:
        center = int(round(c["time_s"] * sr))
        a = max(0, center - half)
        b = min(n, center + half + 1)
        if b <= a:
            continue
        lr = max(float(c["local_rms"]), 1e-12)
        # 压到 阈值-2dB 以下（相对局部RMS）
        target = lr * (10.0 ** ((threshold_db - 2.0) / 20.0))
        peak_os = float(c.get("peak", 0.0))
        if peak_os <= target or peak_os <= 0:
            continue
        # 检测峰值来自 4x 过采样；施加额外 0.85 安全系数确保采样后峰值也压下去
        g = (target / peak_os) * 0.85
        g = max(g, 1e-4)
        idxs = np.arange(a, b)
        dist = np.abs(idxs - center) / float(max(half, 1))
        w = 0.5 * (1.0 + np.cos(np.pi * np.clip(dist, 0.0, 1.0)))
        env = 1.0 - (1.0 - g) * w
        y[a:b] = y[a:b] * env
        changed += 1
    return y, changed


def db(v):
    return 20.0 * math.log10(max(float(v), 1e-12))


def speech_rms_db(x, sr, gate_db=30.0, frame_ms=20.0, hop_ms=10.0):
    """估算语音 RMS 电平（dBFS）：20ms 帧，相对最大帧功率门限过滤静音帧。"""
    if x is None or len(x) == 0:
        return None
    x = np.asarray(x, dtype=np.float64)
    fl = max(1, int(round(sr * frame_ms / 1000.0)))
    hl = max(1, int(round(sr * hop_ms / 1000.0)))
    if len(x) < fl:
        ms = float(np.mean(x * x))
        if ms <= 0.0:
            return None
        return 10.0 * math.log10(ms)
    cs = np.concatenate(([0.0], np.cumsum(x * x)))
    starts = np.arange(0, len(x) - fl + 1, hl)
    if len(starts) == 0:
        return None
    energy = (cs[starts + fl] - cs[starts]) / float(fl)
    peak_e = float(np.max(energy))
    if peak_e <= 0.0:
        return None
    thr = peak_e * (10.0 ** (-gate_db / 10.0))
    sel = energy[energy >= thr]
    if len(sel) == 0:
        return None
    mean_ms = float(np.mean(sel))
    if mean_ms <= 0.0:
        return None
    return 10.0 * math.log10(mean_ms)


def main():
    ap = argparse.ArgumentParser(
        description="DotTTS 分段音频合并（轻量逐段语音RMS增益版）。详细说明见脚本顶部注释。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--dir", required=True, help="分段 WAV 目录")
    ap.add_argument("--manifest", default=None,
                    help="manifest/plan JSON 路径；不传则在 --dir 中自动查找")
    ap.add_argument("--out", required=True, help="输出完整 WAV 路径")
    ap.add_argument("--intra-gap", type=float, default=0.36, help="自然段内块间静音秒数，默认 0.36")
    ap.add_argument("--inter-gap", type=float, default=1.0, help="自然段间静音秒数，默认 1.0")
    ap.add_argument("--lead-silence-s", type=float, default=2.0,
                    help="最终音频开头额外静音秒数，默认 2.0")
    ap.add_argument("--tail-silence-s", type=float, default=2.0,
                    help="最终音频结尾额外静音秒数，默认 2.0")
    ap.add_argument("--fade-ms", type=float, default=10.0, help="首尾淡入淡出毫秒，默认 10")
    ap.add_argument("--trim-db", type=float, default=-55.0, help="首尾静音裁剪阈值 dBFS，默认 -55")
    ap.add_argument("--trim-margin-ms", type=float, default=20.0, help="静音裁剪保留余量毫秒，默认 20")
    ap.add_argument("--segment-gain", action=argparse.BooleanOptionalAction, default=True,
                    help="逐段语音 RMS 轻量增益对齐（默认开启，可用 --no-segment-gain 关闭）")
    ap.add_argument("--segment-rms-target", type=float, default=-20.0,
                    help="逐段语音 RMS 目标 dBFS，默认 -20.0")
    ap.add_argument("--segment-max-gain-db", type=float, default=12.0,
                    help="逐段最大调整范围 dB，默认 12.0（即 ±12 dB）")
    ap.add_argument("--segment-peak-ceiling", type=float, default=-1.0,
                    help="逐段峰值保护上限 dBTP，默认 -1.0")
    ap.add_argument("--segment-gate-db", type=float, default=30.0,
                    help="语音帧相对最大帧的能量门限 dB，默认 30.0")
    ap.add_argument("--dry-run", action="store_true", help="只检查/测量/统计，不写输出文件")
    args = ap.parse_args()

    seg_dir = os.path.abspath(args.dir)
    out_path = os.path.abspath(args.out)
    if not os.path.isdir(seg_dir):
        raise SystemExit(f"[error] 分段目录不存在: {seg_dir}")
    if args.manifest:
        manifest_path = os.path.abspath(args.manifest)
        if not os.path.isfile(manifest_path):
            raise SystemExit(f"[error] manifest 不存在: {manifest_path}")
    else:
        manifest_path = find_manifest(seg_dir)
        print(f"[manifest] 自动使用: {manifest_path}", flush=True)
    if args.intra_gap < 0 or args.inter_gap < 0 or args.fade_ms < 0 or args.lead_silence_s < 0 or args.tail_silence_s < 0:
        raise SystemExit("[error] 间隔/淡入淡出/首尾静音参数不能为负")
    if args.segment_max_gain_db < 0:
        raise SystemExit("[error] --segment-max-gain-db 不能为负")
    if args.segment_gate_db < 0:
        raise SystemExit("[error] --segment-gate-db 不能为负")

    _meta, segs = load_manifest(manifest_path)  # meta 不参与合并参数，只读取 segments
    segs = normalize_segments(segs)
    if not segs:
        raise SystemExit("[error] manifest 中没有段")

    missing = []
    for s in segs:
        p = os.path.join(seg_dir, s["file"])
        if not os.path.isfile(p) or os.path.getsize(p) < 2000:
            missing.append(f"{s.get('index', s.get('idx')):04d} {s['file']}")
    if missing:
        print(f"[error] 有 {len(missing)} 个分段文件缺失/过小，无法合并:", flush=True)
        for m in missing:
            print("  " + m, flush=True)
        return 1

    first_sr, _ = read_wav_mono(os.path.join(seg_dir, segs[0]["file"]))
    if first_sr != 48000:
        raise SystemExit(f"[error] 拼接要求 48k 输入，当前首段为 {first_sr}Hz")
    sr_out = first_sr

    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    ceiling_lin = 10.0 ** (args.segment_peak_ceiling / 20.0)
    zero_cache = {}
    gains = []
    capped_count = 0
    total_samples = 0
    intra_count = 0
    inter_count = 0
    prev = None
    max_true_peak_db = -200.0
    max_sample_peak = 0.0
    capped_ids = []
    wo = None
    tmp_out = out_path + ".tmp"
    if not args.dry_run:
        wo = wave.open(tmp_out, "wb")
        wo.setnchannels(1)
        wo.setsampwidth(2)
        wo.setframerate(sr_out)

    lead_samples = int(round(args.lead_silence_s * sr_out))
    tail_samples = int(round(args.tail_silence_s * sr_out))
    try:
        if wo is not None and lead_samples > 0:
            wo.writeframes(b"\x00\x00" * lead_samples)
        total_samples += lead_samples
        for s in segs:
            idx = int(s.get("index", s.get("idx")))
            p = os.path.join(seg_dir, s["file"])
            sr, x = read_wav_mono(p)
            if sr != sr_out:
                raise SystemExit(f"[error] 采样率不一致: 段 {idx:04d} 为 {sr}Hz，首段为 {sr_out}Hz")
            x = trim_edges(x, sr, args.trim_db, args.trim_margin_ms)
            measured_db = None
            gain_db = 0.0
            capped = False
            tp_before = true_peak_linear(x, sr, 4) if len(x) else 0.0
            if args.segment_gain and len(x):
                measured_db = speech_rms_db(x, sr, args.segment_gate_db)
                if measured_db is not None and math.isfinite(measured_db):
                    gain_db = args.segment_rms_target - measured_db
                    gain_db = max(-args.segment_max_gain_db,
                                  min(args.segment_max_gain_db, gain_db))
                    max_gain_peak = db(ceiling_lin / max(tp_before, 1e-12)) if tp_before > 0 else 999.0
                    if gain_db > max_gain_peak:
                        gain_db = max_gain_peak
                        capped = True
                    gain_db = max(-args.segment_max_gain_db, gain_db)
                else:
                    measured_db = None
            gain = 10.0 ** (gain_db / 20.0)
            if len(x):
                x = x * gain
                x = fade_edges(x, sr, args.fade_ms)
            tp_out = tp_before * gain
            if args.segment_gain and len(x):
                max_true_peak_db = max(max_true_peak_db, db(tp_out))
            y = np.clip(x * 32767.0, -32768, 32767).astype(np.int16)
            if len(y):
                max_sample_peak = max(max_sample_peak, float(np.max(np.abs(y))) / 32768.0)
            if prev is not None:
                same = same_paragraph(prev, s)
                gap_s = args.intra_gap if same else args.inter_gap
                if same:
                    intra_count += 1
                else:
                    inter_count += 1
                gap = int(round(gap_s * sr_out))
                if gap > 0:
                    if gap not in zero_cache:
                        zero_cache[gap] = b"\x00\x00" * gap
                    if wo is not None:
                        wo.writeframes(zero_cache[gap])
                    total_samples += gap
            if wo is not None:
                wo.writeframes(y.tobytes())
            total_samples += len(y)
            gains.append((idx, measured_db, gain_db, capped, tp_out))
            if capped:
                capped_count += 1
                capped_ids.append(idx)
            prev = s
        if wo is not None and tail_samples > 0:
            wo.writeframes(b"\x00\x00" * tail_samples)
        total_samples += tail_samples
        if wo is not None:
            wo.close()
            wo = None
            os.replace(tmp_out, out_path)
    finally:
        if wo is not None:
            try:
                wo.close()
            except Exception:
                pass

    dur_s = total_samples / float(sr_out)
    print(f"[merge] 段数={len(segs)} 输出={out_path if not args.dry_run else '(dry-run 未写文件)'}", flush=True)
    print(f"[merge] 采样率={sr_out}Hz 单声道 总时长={dur_s:.2f}s ({dur_s/60:.2f}分)", flush=True)
    print(f"[merge] 间隔：段内={args.intra_gap}s ({intra_count}处)，段间={args.inter_gap}s ({inter_count}处)，首尾静音={args.lead_silence_s}s/{args.tail_silence_s}s", flush=True)
    print(f"[merge] 淡入淡出={args.fade_ms}ms，首尾静音裁剪阈值={args.trim_db}dBFS，余量={args.trim_margin_ms}ms", flush=True)
    if args.segment_gain:
        gs = [g[2] for g in gains]
        active = [g for g in gains if g[1] is not None]
        if active:
            print(
                f"[merge] 逐段增益：语音RMS目标={args.segment_rms_target} dBFS，"
                f"门限={args.segment_gate_db} dB，最大调整=±{args.segment_max_gain_db} dB，"
                f"峰值保护={args.segment_peak_ceiling} dBTP；"
                f"参与段={len(active)}/{len(gains)}，增益范围={min(gs):+.2f}~{max(gs):+.2f} dB，"
                f"峰值受限段数={capped_count}",
                flush=True,
            )
        else:
            print(f"[merge] 逐段增益：无有效语音段，全部保持原音量；峰值受限段数={capped_count}", flush=True)
        print(
            f"[merge] 输出峰值参考：最大预测true peak={max_true_peak_db:.2f} dBTP，"
            f"sample peak={db(max_sample_peak):.2f} dBFS",
            flush=True,
        )
    else:
        print("[merge] 逐段增益：已关闭（--no-segment-gain）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
