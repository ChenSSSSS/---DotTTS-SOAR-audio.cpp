# -*- coding: utf-8 -*-
"""
DotTTS 分段音频合并脚本（K加权 LUFS 版）
====================================================================
用途：读取分段 WAV 与 manifest/plan JSON，按自然段规则拼接

注意：manifest 中的 meta 只作记录用途；合并参数（间隔/淡入淡出/裁剪/响度/峰值）
      只由本脚本命令行参数与默认值决定，不读取 meta 中的任何剪切/响度设置。完整 WAV；
      响度统一改用 ITU-R BS.1770 的 K 加权 integrated LUFS（带绝对/相对语音门限），
      峰值保护改用 true peak（dBTP）。原分段文件不删除、不修改。
      本脚本是独立新版本；旧的 merge_dotts.py 保持不变。

典型用法：
  python merge_dotts_lufs.py ^
    --dir "D:\\AI\\小说转录\\迷雾之子\\迷雾之子_音频\\dots-tts\\楔子" ^
    --out "D:\\AI\\小说转录\\迷雾之子\\迷雾之子_音频\\dots-tts\\楔子\\楔子_完整.wav"

  （可选：--manifest "显式指定 JSON 清单"；不传时自动在 --dir 中查找）

必须填写的参数（无默认值）：
  --dir             分段 WAV 所在目录
  --out             输出完整 WAV 路径

可选参数（无默认值）：
  --manifest        计划/清单 JSON 路径；不传时自动在 --dir 中查找：
                    1) 优先 plan.json
                    2) 其次唯一的 *.json（多个时若只有一个 *_segments.json 用它）
                    3) 无法唯一确定时报错，请用 --manifest 指定

可调参数（括号内为默认值）：
  --intra-gap       同一自然段内相邻块之间的静音秒数（0.36）
  --inter-gap       不同自然段之间的静音秒数（1.0）
  --lead-silence-s  最终音频开头额外静音秒数（2.0）
  --tail-silence-s  最终音频结尾额外静音秒数（2.0）
  --fade-ms         每段首尾升余弦淡入/淡出毫秒（10.0）
  --trim-db         裁掉每段首尾低于该 dBFS 的静音（-55.0）；设很低如 -120 近似关闭
  --trim-margin-ms  裁切时语音边界外保留余量毫秒（20.0）
  --loudness-target 统一响度目标：K 加权有效语音 integrated LUFS（-22.8）
  --peak-ceiling    峰值上限：true peak dBTP（-1.0），4 倍过采样测量
  --speech-gate-lu  相对语音门限：低于最大块响度该 LU 数的块不参与统计（30.0）
  --clean-spikes / --no-clean-spikes  是否开启极短尖峰/孤立爆点局部衰减清洗（默认开启）
  --spike-threshold-db  尖峰相对局部RMS的超出阈值 dB（24.0）
  --spike-max-width-ms  尖峰最大宽度毫秒（1.0）
  --spike-window-ms     局部RMS/孤立判断窗口毫秒（25.0）
  --spike-atten-ms      局部衰减窗口总时长毫秒（3.0）
  --no-loudness     不统一响度（仍做淡入淡出/静音裁剪/间隔拼接；不做峰值限制）
  --dry-run         只做检查/测量/统计，不写出输出文件

极短尖峰/孤立爆点分析与清洗（默认只分析，不改变音频）：
  - 用 4x 过采样波形检测：局部 25ms RMS 为基准，峰值超出局部 RMS >= 阈值(默认12dB)、
    过阈值区域宽度 <= --spike-max-width-ms(默认1ms)、且与其它候选相距足够远（孤立）的瞬态；
  - 报告：输出候选总数、涉及段、每段最大超出/位置/宽度、以及“因 true peak 受限段中
    有多少属于检测到尖峰的段”；
  - 清理默认开启（可用 --no-clean-spikes 关闭）：对每个候选在峰值附近 ±(--spike-atten-ms/2) 做升余弦局部短衰减，
    把局部峰值压到 阈值-2dB（相对局部RMS）以下；不改原分段，只作用于合并输出；
  - 清洗在 LUFS / true peak 测量之前执行，清洗后会重新测量并应用响度增益。

响度算法（A 标准 LUFS + B 相对语音门）：
  1) K 加权：ITU-R BS.1770-4 双二阶滤波器（high-shelf + RLB high-pass，48k 系数）；
     用零填充 FFT 频域响应实现，仅用于测量，不改变输出音频；
  2) 分块：400ms 块、75% 重叠（100ms hop）；
     块响度 L_i = -0.691 + 10*log10(mean_square_i)；
  3) 门限：
     - 绝对门：L_i > -70 LUFS；
     - 相对语音门（B）：L_i > max(L_i) - --speech-gate-lu（默认 30 LU）；
     - 相对门（BS.1770）：L_i > 绝对/语音门后平均响度 - 10 LU；
  4) integrated LUFS = -0.691 + 10*log10(通过所有门限块的平均功率)；
  5) 每段只应用一个线性增益使该段 LUFS 对齐 --loudness-target；
     若线性增益后 true peak 超过 --peak-ceiling，则降低该段增益；
     不做压缩、限幅失真、EQ、降噪。

拼接/处理规则：
  1) 按 manifest 的 index 升序处理；所有文件必须存在且可读；
  2) 每段裁首尾低于 --trim-db 的静音（保留 margin）；段内语音/停顿不动；
  3) 每段首尾做 --fade-ms 升余弦淡入淡出；
  4) 段内/段间间隔判断与 merge_dotts.py 一致（支持 legacy para_start/para_end 与
     新 para_index/para_part/para_parts）；
  5) 输出格式：48k 单声道 16-bit WAV（K 加权标准系数仅支持 48k；采样率不符会报错）。

注意：
  - 本脚本不依赖 scipy / ffmpeg，只用 numpy 实现测量；
  - 峰值 --peak-ceiling 是 true peak（峰值附近局部 4x Lanczos 插值，不是 sample peak）；
    尖峰检测同样先原始采样率粗筛，再对候选点局部 4x 验证，避免整段 4x FFT。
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


def main():
    ap = argparse.ArgumentParser(
        description="DotTTS 分段音频合并（K加权 LUFS 响度版）。详细说明见脚本顶部注释。",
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
    ap.add_argument("--loudness-target", type=float, default=-22.8,
                    help="K加权有效语音 integrated LUFS 目标，默认 -22.8")
    ap.add_argument("--peak-ceiling", type=float, default=-1.0,
                    help="true peak 峰值上限 dBTP，默认 -1.0")
    ap.add_argument("--speech-gate-lu", type=float, default=30.0,
                    help="相对语音门：低于最大块响度该 LU 的块排除，默认 30.0")
    ap.add_argument("--clean-spikes", action=argparse.BooleanOptionalAction, default=True,
                    help="极短尖峰/孤立爆点局部衰减清洗（默认开启，可用 --no-clean-spikes 关闭）")
    ap.add_argument("--spike-threshold-db", type=float, default=24.0,
                    help="尖峰超出局部RMS阈值 dB，默认 24.0")
    ap.add_argument("--spike-max-width-ms", type=float, default=1.0,
                    help="候选尖峰最大宽度毫秒，默认 1.0")
    ap.add_argument("--spike-window-ms", type=float, default=25.0,
                    help="局部RMS/孤立判断窗口毫秒，默认 25.0")
    ap.add_argument("--spike-atten-ms", type=float, default=3.0,
                    help="局部衰减窗口总时长毫秒，默认 3.0")
    ap.add_argument("--no-loudness", action="store_true", help="关闭响度统一")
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
        raise SystemExit(f"[error] K加权标准系数要求 48k 输入，当前首段为 {first_sr}Hz")
    sr_out = first_sr

    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    ceiling_lin = 10.0 ** (args.peak_ceiling / 20.0)
    zero_cache = {}
    gains = []
    capped_count = 0
    total_samples = 0
    intra_count = 0
    inter_count = 0
    prev = None
    max_true_peak_db = -200.0
    max_sample_peak = 0.0
    spike_segments = {}
    total_spikes = 0
    cleaned_spikes = 0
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
            spikes = detect_spikes(
                x, sr,
                threshold_db=args.spike_threshold_db,
                max_width_ms=args.spike_max_width_ms,
                window_ms=args.spike_window_ms,
            )
            if spikes:
                total_spikes += len(spikes)
                max_ex = max(c["excess_db"] for c in spikes)
                max_w = max(c["width_ms"] for c in spikes)
                first_t = min(c["time_s"] for c in spikes)
                spike_segments[idx] = {
                    "count": len(spikes), "max_excess_db": max_ex,
                    "max_width_ms": max_w, "first_time_s": first_t,
                }
                print(
                    f"[spike] 段{idx:04d}: 候选={len(spikes)} 最大超出={max_ex:.1f}dB "
                    f"@{first_t:.2f}s 宽度<={max_w:.2f}ms",
                    flush=True,
                )
                if args.clean_spikes:
                    x_clean, changed = attenuate_spikes(
                        x, sr, spikes,
                        threshold_db=args.spike_threshold_db,
                        atten_ms=args.spike_atten_ms,
                    )
                    if changed > 0:
                        x = x_clean
                        cleaned_spikes += changed
                        print(f"[spike] 段{idx:04d}: 已局部衰减 {changed} 个候选", flush=True)
            tp_before = true_peak_linear(x, sr, 4)
            lufs_before = integrated_lufs(x, sr, args.speech_gate_lu)
            if args.no_loudness:
                gain_db = 0.0
                capped = False
            else:
                gain_db = args.loudness_target - lufs_before
                max_gain_db = db(ceiling_lin / max(tp_before, 1e-12))
                capped = gain_db > max_gain_db
                if capped:
                    gain_db = max_gain_db
            gain = 10.0 ** (gain_db / 20.0)
            if len(x):
                x = x * gain
                x = fade_edges(x, sr, args.fade_ms)
            tp_out = tp_before * gain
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
            gains.append((idx, lufs_before, gain_db, capped, tp_out))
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
    if args.no_loudness:
        print("[merge] 响度：未统一（--no-loudness）", flush=True)
    else:
        gs = [g[2] for g in gains]
        print(
            f"[merge] 响度：K加权BS.1770 integrated LUFS 目标={args.loudness_target} LUFS，"
            f"相对语音门={args.speech_gate_lu} LU，相对门=-10 LU；"
            f"增益范围={min(gs):+.2f}~{max(gs):+.2f}dB，因true peak受限段数={capped_count}",
            flush=True,
        )
    print(
        f"[merge] 峰值：true peak 上限={args.peak_ceiling} dBTP(4x过采样)，"
        f"最大预测true peak={max_true_peak_db:.2f} dBTP，输出sample peak={db(max_sample_peak):.2f} dBFS",
        flush=True,
    )
    spike_ids = set(spike_segments.keys())
    overlap = sorted(set(capped_ids) & spike_ids)
    if args.clean_spikes:
        clean_msg = f"已开启局部衰减清洗，实际处理 {cleaned_spikes} 个候选"
    else:
        clean_msg = "未开启清洗（--clean-spikes 未传入，仅分析报告）"
    print(
        f"[merge] 尖峰分析：极短孤立候选={total_spikes} 个，涉及 {len(spike_ids)} 段；{clean_msg}",
        flush=True,
    )
    if spike_ids:
        det = []
        for i in sorted(spike_ids):
            si = spike_segments[i]
            det.append(f"{i:04d}({si['count']}个,{si['max_excess_db']:.1f}dB,{si['max_width_ms']:.2f}ms)")
        print("[merge] 尖峰涉及段详情: " + ", ".join(det), flush=True)
    print(
        f"[merge] 尖峰与峰值限制：受限段={len(capped_ids)}，"
        f"其中检测到尖峰的受限段={len(overlap)}"
        + (f"（{', '.join(f'{i:04d}' for i in overlap)}）" if overlap else ""),
        flush=True,
    )
    # 可选：如果系统 PATH 中有 ffmpeg，则用它复测整篇 integrated LUFS 作为对照
    if not args.dry_run:
        try:
            import shutil, subprocess
            ff = shutil.which("ffmpeg")
            if ff:
                r = subprocess.run(
                    [ff, "-hide_banner", "-nostats", "-i", out_path,
                     "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace"
                )
                lines = r.stderr.splitlines()
                integ = [ln for ln in lines if "I:" in ln and "LUFS" in ln and "Integrated" not in ln]
                # 取最后 Summary 中的 I / Peak
                summary_i = None
                summary_tp = None
                for j, ln in enumerate(lines):
                    if "Integrated loudness" in ln and j + 1 < len(lines):
                        m = __import__("re").search(r"I:\s*([-0-9.]+)\s*LUFS", lines[j + 1])
                        if m:
                            summary_i = m.group(1)
                    if "True peak" in ln and j + 1 < len(lines):
                        m = __import__("re").search(r"Peak:\s*([-0-9.]+)\s*dBFS", lines[j + 1])
                        if m:
                            summary_tp = m.group(1)
                if summary_i or summary_tp:
                    print(
                        f"[merge] ffmpeg ebur128 复测：integrated={summary_i or '?'} LUFS，"
                        f"true peak={summary_tp or '?'} dBTP",
                        flush=True,
                    )
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
