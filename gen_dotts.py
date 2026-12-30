# -*- coding: utf-8 -*-
"""
DotTTS SOAR 分段生成脚本（可断点续跑）
====================================================================
用途：用 DotTTS SOAR q8_0 + Vulkan 把一段中文文本按自然段安全切块并逐段生成 WAV。
      支持中断后继续；会检测缺失/损坏文件（包括中间缺段），只补缺失的段。
      合并整篇请使用独立脚本 merge_dotts.py。

快速用法（PowerShell / CMD 均可，推荐 UTF-8 终端）：
  python gen_dotts.py ^
    --text "D:\\path\\输入文本.txt" ^
    --out-dir "D:\\path\\输出目录" ^
    --ref-wav "D:\\录屏\\声音\\小驴鹅\\小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav" ^
    --ref-txt "D:\\录屏\\声音\\小驴鹅\\小驴鹅声音-1_四句清洗_文本.txt" ^
    --name "迷雾之子-卷一-楔子" ^
    --guidance 1.0 --speaker 3.0 --max-tokens 256

必须填写的参数（无默认值）：
  --text       目标文本文件（UTF-8），按空行划分自然段
  --out-dir    输出目录
  --ref-wav    参考音频 WAV
  --ref-txt    参考音频逐字文本
  （以下参数默认值为 None，但脚本内部有自动兜底，可不填：
    --name 不填取 --text 文件名去扩展名；
    --seed 不填则每段随机；
    --plan 不填自动查 out-dir/plan.json 或唯一 *_segments.json；
    --log-dir 不填用 <out-dir>/logs ）

常用参数：
  --text       目标文本文件（UTF-8），按空行划分自然段
  --out-dir    输出目录（不存在会自动创建）
  --ref-wav    参考音频 WAV
  --ref-txt    参考音频逐字文本（必须与参考音频内容一致，启用 prompt prefill）
  --name       输出文件名前缀（手动指定），文件名格式：
               NNNN-<name>-NN.wav，例如 0001-迷雾之子-卷一-楔子-01.wav
               （不传则默认使用 --text 文件名去扩展名）
  --guidance   默认 1.0；对应 DotTTS 的 guidance_scale
  --speaker    默认 3.0；对应 DotTTS 的 speaker_scale
  --max-tokens 默认 256；自动 max_tokens 的上限（cap）；
               每段实际值 = min(cap, prompt_patches + max(24, ceil(字数*1.9)))，其中
               prompt_patches = ceil(参考音频时长/0.16)（当前参考约 71）
  --reference-cache-slots 默认 1；传给 DotTTS 的 reference_cache_slots，可改大/设为 0
  --transport 默认 server；server=自动启动常驻 audiocpp_server.exe 逐段请求；
               cli=保持逐段启动 audiocpp_cli.exe 的旧方式
  --server-exe  server 可执行文件路径，默认取 --exe 同目录的 audiocpp_server.exe
  --seed       默认不传 = 每次请求随机取 0~2147483647 并写入计划记录；
               传了整数则所有段固定使用该 seed
  --target-chars 默认 110；自然段内切块目标字数
  --max-chars    默认 130；单块最大字数（完整句子优先，不拆句）
  --plan       直接指定已有计划/清单 JSON（例如 楔子_segments.json）用于精确续跑；
               不传时会自动查找 out-dir/plan.json 或唯一的 *_segments.json，
               都找不到时会按 B 方案自动切块并保存 out-dir/plan.json
  --force      强制重新生成所有段（默认跳过已有有效 WAV）
  --dry-run    只打印切块/缺失情况，不真正调用模型、不修改计划
  --progress   进度显示方式：auto（默认，终端下单行原地刷新）/ single（强制单行）/ lines（按行输出）
               单行模式下全程只在底部一行刷新，不打印每段完成行；仅在全部结束/失败后输出最终汇总
  --log-dir    失败日志目录（正常成功不保存），默认 <out-dir>/logs
  --exe / --model / --backend / --device 可覆盖默认运行环境

切块规则（B 方案）：
  1) 不同自然段绝不放在同一块；
  2) 完整句子不拆（句号/问号/感叹号/省略号及后随引号视为句末）；
  3) 自然段内用 DP 分组，尽量接近 --target-chars，且单块不超过 --max-chars；
  4) 短自然段保持独立成块，不与相邻自然段合并。

max_tokens 自动计算：
  DotTTS 的 max_tokens 包含参考音频 prompt 的 patch 开销（当前参考约 70~71 patches）；
  prompt_patches = ceil(参考音频时长 / 0.16)。
  每段 payload = max(24, ceil(字数 * 1.9))，实际值 = min(--max-tokens, prompt_patches + payload)。
  --max-tokens 仍作为硬上限；若上限本身不大于 prompt_patches，会直接报错提示。

断点续跑/缺失识别：
  - 已存在且能正常解析、数据非空的 WAV 会跳过；
  - 不存在、0 字节、损坏或无法读取的 WAV 会被列出并重新生成（中间缺段也会准确识别）；
  - 每成功生成一段都会立即更新计划文件中的 seed/参数记录；中断后重跑同一命令即可继续。

实时进度显示：
  - 默认 auto：在真实终端/PowerShell 下为单行原地刷新（\r 覆盖同一行，每秒更新）；
    --progress single 可强制单行；--progress lines 兼容重定向/日志环境。
  - 单行模式按控制台实际列宽（中文按2列）截断/填充，行宽不超过终端宽度-1，避免自动换行。
  - 单行模式下实时进度保持一行原地刷新；每完成一段会清除进度行并打印一行 [ok] 摘要（向上滚动）。

运行汇总日志：
  - 脚本正常完成（或失败/中断）后，会在输出目录写一份 run_YYYYMMDD_HHMMSS.log，
    只记录运行结束时的汇总信息（状态、参数、总段数、已生成/缺失统计、总耗时等），
    不包含执行过程中的实时进度行；实时进度只显示在终端/控制台。
  - 正常成功的段不再保存 chunkNNNN.log；仅当某段失败时保存 <out-dir>/logs/chunkNNNN.fail.log。

默认运行设置：
  - 模型：models/DotTTS-SOAR-GGUF/dots-tts-soar-q8_0.gguf（相对 exe 所在目录）
  - 后端：--backend vulkan --device 0
  - 不主动设置或清除 GGML_VK_* 环境变量，按系统默认环境运行
  - 不做任何后处理；输出 48k 单声道 16-bit WAV
  - 其余 DotTTS 请求参数保持默认（template_name=tts、num_inference_steps=10、
    sampler_mode=euler、text_chunk_size=320、seed 随机或指定、max_tokens 自定义等）
"""

import argparse
import datetime
import json
import math
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import wave

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_EXE = os.path.join(BASE_DIR, "audio.cpp工具", "audiocpp_cli.exe")
DEFAULT_MODEL = os.path.join(BASE_DIR, "models", "DotTTS-SOAR-GGUF", "dots-tts-soar-q8_0.gguf")
DEFAULT_BACKEND = "vulkan"
DEFAULT_DEVICE = "0"
DEFAULT_REF_WAV = os.path.join(BASE_DIR, "参考文件夹", "小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav")
DEFAULT_REF_TXT = os.path.join(BASE_DIR, "参考文件夹", "小驴鹅声音-1_四句清洗_文本.txt")
END_CHARS = set("。！？!?…")
CLOSE_CHARS = set("”’」』）》】")


def sentence_split(text):
    """按中文句末标点切句，保留句末标点和后随引号/括号。"""
    out = []
    cur = ""
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        cur += c
        i += 1
        if c in END_CHARS:
            while i < n and (text[i] in END_CHARS or text[i] in CLOSE_CHARS):
                cur += text[i]
                i += 1
            s = cur.strip()
            if s:
                out.append(s)
            cur = ""
    s = cur.strip()
    if s:
        out.append(s)
    return out


def split_text_to_segments(text, target_chars=110, max_chars=130):
    """按 B 方案切块：段落不混合，完整句不拆，段内 DP 平衡字数。"""
    if target_chars <= 0 or max_chars < target_chars:
        raise ValueError("require 0 < target_chars <= max_chars")
    raw = text.replace("\r\n", "\n").replace("\r", "\n")
    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    if not paras:
        raise ValueError("目标文本为空或不包含自然段")
    segments = []
    for pi, para in enumerate(paras):
        sents = sentence_split(para)
        if not sents:
            continue
        m = len(sents)

        def tlen(i, j):
            return len("".join(sents[i:j]))

        inf = float("inf")
        dp = [inf] * (m + 1)
        prev = [-1] * (m + 1)
        dp[0] = 0.0
        for j in range(1, m + 1):
            for i in range(j - 1, -1, -1):
                length = tlen(i, j)
                # 单个句子即使超过 max_chars 也保留整句；多句组合不能超 max_chars
                if length > max_chars and i < j - 1:
                    break
                cost = (length - target_chars) ** 2
                if dp[i] + cost < dp[j]:
                    dp[j] = dp[i] + cost
                    prev[j] = i
        if prev[m] < 0:
            # 理论上不会发生（单句允许超限），兜底：整段一块
            parts = [(0, m)]
        else:
            parts = []
            j = m
            while j > 0:
                i = prev[j]
                parts.append((i, j))
                j = i
            parts.reverse()
        for k, (i, j) in enumerate(parts, 1):
            seg_text = "".join(sents[i:j])
            segments.append(
                {
                    "index": len(segments) + 1,
                    "chars": len(seg_text),
                    "text": seg_text,
                    "para_index": pi + 1,
                    "para_part": k,
                    "para_parts": len(parts),
                }
            )
    return segments, len(paras)


def make_filename(index, name):
    return f"{index:04d}-{name}-{index:02d}.wav"


def load_manifest(path):
    """支持 {"meta":...,"segments":[...]} 或纯数组 [{...}]。"""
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


def save_manifest(path, meta, segments):
    payload = {"meta": meta, "segments": segments}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def normalize_segment(seg):
    idx = seg.get("index", seg.get("idx"))
    if idx is None:
        raise ValueError("段记录缺少 index/idx 字段")
    seg["index"] = int(idx)
    if "chars" not in seg and isinstance(seg.get("text"), str):
        seg["chars"] = len(seg["text"])
    return seg


def valid_wav(path):
    """返回 (ok, reason, duration_s)。"""
    if not os.path.exists(path):
        return False, "不存在", 0.0
    try:
        if os.path.getsize(path) < 2000:
            return False, "文件过小(可能是0字节/截断)", 0.0
        w = wave.open(path, "rb")
        nch = w.getnchannels()
        sw = w.getsampwidth()
        fr = w.getframerate()
        nf = w.getnframes()
        w.close()
        if nch < 1 or sw < 1 or fr < 1 or nf < 1:
            return False, "WAV头/帧数异常", 0.0
        return True, "", nf / float(fr)
    except Exception as e:
        return False, f"WAV损坏: {e}", 0.0


def stdout_is_console():
    """尽量准确判断 stdout 是否连接到真实交互控制台（兼容 Windows PowerShell/cmd）。"""
    try:
        if sys.stdout.isatty():
            return True
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            import msvcrt
            handle = msvcrt.get_osfhandle(sys.stdout.fileno())
            mode = ctypes.c_uint()
            if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                return True
        except Exception:
            pass
    return False


def terminal_columns(default=80):
    try:
        cols = shutil.get_terminal_size((default, 20)).columns
    except Exception:
        cols = default
    return max(20, min(300, int(cols)))


def _char_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def fit_progress_line(text, cols):
    """按显示宽度截断并补齐到 cols-1 列，避免在控制台自动换行。"""
    maxw = max(10, cols - 1)
    out = []
    w = 0
    truncated = False
    for ch in text:
        cw = _char_width(ch)
        if w + cw > maxw:
            truncated = True
            break
        out.append(ch)
        w += cw
    if truncated and maxw - w >= 1:
        out.append("…")
        w += 1
    if w < maxw:
        out.append(" " * (maxw - w))
    return "".join(out)


def clear_progress_line():
    cols = terminal_columns()
    sys.stdout.write("\r" + " " * max(10, cols - 1) + "\r")
    sys.stdout.flush()


def write_run_summary(out_dir, run_stamp, lines):
    try:
        path = os.path.join(out_dir, f"run_{run_stamp}.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"[run-log] {path}", flush=True)
        return path
    except Exception as e:
        print(f"[warn] 无法写入运行汇总日志: {e}", flush=True)
        return None


def fmt_seconds(sec):
    sec_i = int(round(float(sec)))
    h = sec_i // 3600
    m = (sec_i % 3600) // 60
    s = sec_i % 60
    if h > 0:
        return f"{h}h{m:02d}m{s:02d}s"
    return f"{m}m{s:02d}s"


def find_auto_plan(out_dir):
    p = os.path.join(out_dir, "plan.json")
    if os.path.exists(p):
        return p
    cands = sorted(
        f for f in os.listdir(out_dir)
        if f.endswith("_segments.json") and os.path.isfile(os.path.join(out_dir, f))
    )
    if len(cands) == 1:
        return os.path.join(out_dir, cands[0])
    if len(cands) > 1:
        raise SystemExit(
            f"[error] {out_dir} 中有多个 *_segments.json: {cands}，请用 --plan 明确指定。"
        )
    return None


def wav_duration_seconds(path):
    try:
        w = wave.open(path, "rb")
        nf = w.getnframes()
        fr = w.getframerate()
        w.close()
        if nf <= 0 or fr <= 0:
            raise ValueError("empty wav")
        return nf / float(fr)
    except Exception as e:
        raise SystemExit(f"[error] 无法读取参考音频时长: {path}: {e}")


def calc_prompt_patches(ref_wav):
    # 与 DotTTS 日志 prompt.patch_count 对应：patch 时长约 0.16s
    dur = wav_duration_seconds(ref_wav)
    return max(1, int(math.ceil(dur / 0.16)))


def calc_auto_max_tokens(text, cap, prompt_patches):
    payload = max(24, int(math.ceil(len(text) * 1.9)))
    return min(int(cap), int(prompt_patches) + payload)


def pick_free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def tail_lines(path, n=20):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return "".join(lines[-n:])
    except Exception:
        return ""


def start_dots_server(server_exe, model_abs, backend, device, cache_slots, log_dir, run_stamp):
    os.makedirs(log_dir, exist_ok=True)
    cfg_path = os.path.join(log_dir, "server_config.json")
    log_path = os.path.join(log_dir, f"server_{run_stamp}.log")
    stdout_path = os.path.join(log_dir, f"server_{run_stamp}.stdout.log")
    cfg = {
        "models": [
            {"id": "dots_tts", "path": model_abs, "family": "dots_tts", "task": "tts", "mode": "offline"}
        ],
        "max_loaded_models": 1,
    }
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    port = pick_free_port()
    cmd = [
        server_exe,
        "--config", cfg_path,
        "--no-ui",
        "--backend", backend,
        "--device", str(device),
        "--host", "127.0.0.1",
        "--port", str(port),
        "--session-option", f"reference_cache_slots={cache_slots}",
        "--log",
        "--log-file", log_path,
    ]
    out_f = open(stdout_path, "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=os.path.dirname(server_exe), stdout=out_f, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        ok = False
        for _ in range(240):
            if proc.poll() is not None:
                raise RuntimeError(
                    f"server 提前退出 rc={proc.returncode}\n{tail_lines(stdout_path)}\n{tail_lines(log_path)}"
                )
            try:
                with urllib.request.urlopen(url + "/health", timeout=1) as r:
                    if r.status == 200:
                        ok = True
                        break
            except Exception:
                time.sleep(0.5)
        if not ok:
            raise RuntimeError(f"server 健康检查超时: {url}\n{tail_lines(stdout_path)}\n{tail_lines(log_path)}")
    except Exception:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            out_f.close()
        except Exception:
            pass
        raise
    return {"proc": proc, "url": url, "log": log_path, "stdout": stdout_path, "out_f": out_f, "port": port}


def stop_dots_server(srv):
    if not srv:
        return
    proc = srv.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    out_f = srv.get("out_f")
    if out_f is not None:
        try:
            out_f.close()
        except Exception:
            pass


def post_server_speech(base_url, payload, timeout=1800):
    req = urllib.request.Request(
        base_url + "/v1/audio/speech",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {e.code}: {body[:2000]}")
    except Exception as e:
        raise RuntimeError(str(e))


def main():
    ap = argparse.ArgumentParser(
        description="DotTTS SOAR 分段生成（可断点续跑）。详细说明见脚本顶部注释。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--text", required=True, help="目标文本文件（UTF-8，空行分段）")
    ap.add_argument("--out-dir", required=True, help="输出目录")
    ap.add_argument("--ref-wav", default=DEFAULT_REF_WAV, help="参考音频 WAV（默认 参考文件夹/...）")
    ap.add_argument("--ref-txt", default=DEFAULT_REF_TXT, help="参考文本 TXT（默认 参考文件夹/...）")
    ap.add_argument("--name", default=None, help="文件名前缀（默认取目标文本文件名）")
    ap.add_argument("--guidance", type=float, default=1.0, help="guidance_scale，默认 1.0")
    ap.add_argument("--speaker", type=float, default=3.0, help="speaker_scale，默认 3.0")
    ap.add_argument("--max-tokens", type=int, default=256, help="自动 max_tokens 的上限，默认 256")
    ap.add_argument("--reference-cache-slots", type=int, default=1,
                    help="传给 DotTTS 的 reference_cache_slots，默认 1，可改大或设为 0")
    ap.add_argument("--transport", choices=["server", "cli"], default="server",
                    help="生成方式：server=常驻 server 逐段请求（默认）；cli=逐段启动 CLI")
    ap.add_argument("--server-exe", default=None,
                    help="audiocpp_server.exe 路径；默认取 --exe 同目录的 audiocpp_server.exe")
    ap.add_argument("--seed", type=int, default=None, help="固定 seed；不传则每段随机")
    ap.add_argument("--target-chars", type=int, default=110, help="目标字数/段，默认 110")
    ap.add_argument("--max-chars", type=int, default=130, help="单块最大字数，默认 130")
    ap.add_argument("--plan", default=None, help="已有计划/清单 JSON（如 楔子_segments.json）")
    ap.add_argument("--force", action="store_true", help="强制重新生成所有段")
    ap.add_argument("--dry-run", action="store_true", help="只检查/显示缺失，不生成、不修改")
    ap.add_argument("--progress", choices=["auto", "single", "lines"], default="auto",
                    help="进度显示：auto 终端下单行原地刷新(默认)；single 强制单行；lines 按行输出")
    ap.add_argument("--log-dir", default=None, help="失败日志目录（正常成功不保存），默认 <out-dir>/logs")
    ap.add_argument("--exe", default=DEFAULT_EXE, help="audiocpp_cli.exe 路径")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="模型路径，默认 打包目录/models/DotTTS-SOAR-GGUF/dots-tts-soar-q8_0.gguf")
    ap.add_argument("--backend", default=DEFAULT_BACKEND, help="后端，默认 vulkan")
    ap.add_argument("--device", default=DEFAULT_DEVICE, help="设备号，默认 0")
    args = ap.parse_args()
    script_t0 = time.time()
    run_start_dt = datetime.datetime.now()
    run_stamp = run_start_dt.strftime("%Y%m%d_%H%M%S")

    if not os.path.isfile(args.text):
        raise SystemExit(f"[error] 目标文本不存在: {args.text}")
    if not os.path.isfile(args.ref_wav):
        raise SystemExit(f"[error] 参考音频不存在: {args.ref_wav}")
    if not os.path.isfile(args.ref_txt):
        raise SystemExit(f"[error] 参考文本不存在: {args.ref_txt}")
    if not os.path.isfile(args.exe):
        raise SystemExit(f"[error] 可执行文件不存在: {args.exe}")
    if args.max_tokens < 1:
        raise SystemExit("[error] --max-tokens 必须 >= 1")
    if args.reference_cache_slots < 0:
        raise SystemExit("[error] --reference-cache-slots 必须 >= 0")
    if args.seed is not None and args.seed < 0:
        raise SystemExit("[error] --seed 必须是非负整数；随机 seed 请不要传 --seed")
    prompt_patches = calc_prompt_patches(args.ref_wav)
    if args.max_tokens <= prompt_patches:
        raise SystemExit(
            f"[error] --max-tokens 上限({args.max_tokens})必须大于参考音频 prompt 开销({prompt_patches} patches)；"
            f"请把 --max-tokens 设为至少 {prompt_patches + 25}"
        )

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    name = args.name or os.path.splitext(os.path.basename(args.text))[0]
    ref_text = open(args.ref_txt, "r", encoding="utf-8").read().strip()
    if not ref_text:
        raise SystemExit("[error] 参考文本为空")

    # -------- 加载或生成计划 --------
    plan_path = os.path.abspath(args.plan) if args.plan else find_auto_plan(out_dir)
    if plan_path is not None and not os.path.isfile(plan_path):
        raise SystemExit(f"[error] 计划文件不存在: {plan_path}")

    if plan_path is not None:
        meta, segments = load_manifest(plan_path)
        if not segments:
            raise SystemExit(f"[error] 计划文件没有段: {plan_path}")
        segments = [normalize_segment(dict(s)) for s in segments]
        # 按 index 排序，保证拼接/续跑顺序
        segments.sort(key=lambda s: s["index"])
        print(f"[plan] 使用已有计划: {plan_path} ({len(segments)} 段)", flush=True)
        # 如果旧清单缺 file 字段，按规则补齐（通常已有）
        for s in segments:
            if not s.get("file"):
                s["file"] = make_filename(s["index"], name)
    else:
        # 若输出目录已有 WAV 但没有计划，拒绝自动重切，避免与已有文件边界不一致
        existing_wavs = [f for f in os.listdir(out_dir) if f.lower().endswith(".wav")]
        if existing_wavs and not args.dry_run:
            raise SystemExit(
                f"[error] 输出目录已有 {len(existing_wavs)} 个 WAV 但没有找到计划文件。\n"
                f"  续跑请用 --plan 指定已有清单（如 楔子_segments.json）；\n"
                f"  新项目请换空目录，或确认后手动移走旧文件。"
            )
        raw_text = open(args.text, "r", encoding="utf-8").read()
        segments, nparas = split_text_to_segments(raw_text, args.target_chars, args.max_chars)
        for s in segments:
            s["file"] = make_filename(s["index"], name)
        meta = {
            "title": name,
            "source_text": os.path.basename(args.text),
            "sample_rate": 48000,
            "channels": 1,
            "bit_depth": 16,
            "name": name,
            "target_chars": args.target_chars,
            "max_chars": args.max_chars,
            "model": os.path.basename(args.model),
            "reference_audio": os.path.basename(args.ref_wav),
        }
        plan_path = os.path.join(out_dir, "plan.json")
        print(
            f"[plan] 新建计划: {len(segments)} 段 / {nparas} 自然段 "
            f"(target={args.target_chars}, max={args.max_chars}) -> {plan_path}",
            flush=True,
        )
        if not args.dry_run:
            save_manifest(plan_path, meta, segments)

    # -------- 扫描缺失/损坏 --------
    def scan_missing(force=False):
        missing = []
        for s in segments:
            path = os.path.join(out_dir, s["file"])
            ok, reason, dur = valid_wav(path)
            if force or not ok:
                missing.append((s, reason if not ok else "强制重做", dur))
        return missing

    missing = scan_missing(force=args.force)
    valid_existing = 0
    for s in segments:
        ok0, _, _ = valid_wav(os.path.join(out_dir, s["file"]))
        if ok0:
            valid_existing += 1
    total_chars = sum(int(s.get("chars") or len(s.get("text") or "")) for s in segments)
    est_audio_s = total_chars / 6.0 if total_chars > 0 else 0.0
    generated_count = 0
    total_missing = len(missing)

    def build_summary(status, final_missing_list, extra=None):
        end_dt = datetime.datetime.now()
        elapsed = time.time() - script_t0
        lines = [
            f"[run] 开始时间: {run_start_dt:%Y-%m-%d %H:%M:%S}",
            f"[run] 结束时间: {end_dt:%Y-%m-%d %H:%M:%S}",
            f"状态: {status}",
            f"计划: {plan_path}",
            f"输出目录: {out_dir}",
            f"参考音频: {os.path.abspath(args.ref_wav)}",
            f"参考文本: {os.path.abspath(args.ref_txt)}",
            f"模型: {args.model}",
            f"参数: guidance={args.guidance} speaker={args.speaker} transport={args.transport} "
            f"max_tokens_cap={args.max_tokens} reference_cache_slots={args.reference_cache_slots} "
            f"seed={'random' if args.seed is None else args.seed} target_chars={args.target_chars} max_chars={args.max_chars}",
            f"自动max_tokens: prompt_patches={prompt_patches}，payload=max(24,ceil(字数*1.9))，cap={args.max_tokens}",
            f"总段数: {len(segments)}，已有有效: {valid_existing}，本次待生成: {total_missing}，"
            f"本次已生成: {generated_count}，最终缺失/无效: {len(final_missing_list)}",
            f"预计总音频: {fmt_seconds(est_audio_s)} ({est_audio_s:.0f}s)，总字数: {total_chars}",
            f"脚本总耗时: {elapsed:.0f}s ({fmt_seconds(elapsed)})",
        ]
        if final_missing_list:
            lines.append("缺失/无效段: " + ", ".join(f"{s['index']:04d}" for s, _, _ in final_missing_list))
        if extra:
            lines.extend(extra)
        return lines

    print(
        f"[plan] 总段数={len(segments)}，已有有效={valid_existing}，待生成/重做={len(missing)}，"
        f"预计总音频={fmt_seconds(est_audio_s)} ({est_audio_s:.0f}s，按约6字/秒估算，共{total_chars}字)",
        flush=True,
    )
    if missing:
        print(f"[missing] 待生成/重做 {len(missing)} 段:", flush=True)
        for s, reason, dur in missing:
            txt = s.get("text") or ""
            if txt:
                print(
                    f"  {s['index']:04d} {s['file']} 原因={reason} tokens={calc_auto_max_tokens(txt, args.max_tokens, prompt_patches)}",
                    flush=True,
                )
            else:
                print(f"  {s['index']:04d} {s['file']} 原因={reason}", flush=True)
    else:
        print("[complete] 所有计划中的 WAV 都存在且有效，无需生成。", flush=True)

    if args.dry_run:
        print("[dry-run] 未生成任何文件，未修改计划。", flush=True)
        return 0

    if not missing:
        total_elapsed = time.time() - script_t0
        print(
            f"[done] 所有 {len(segments)} 段已完整有效，脚本总耗时={total_elapsed:.0f}s ({fmt_seconds(total_elapsed)})",
            flush=True,
        )
        write_run_summary(out_dir, run_stamp, build_summary("DONE_NO_MISSING", []))
        return 0

    # -------- 生成缺失段 --------
    exe = os.path.abspath(args.exe)
    wd = os.path.dirname(exe)
    model = args.model
    log_dir = os.path.abspath(args.log_dir) if args.log_dir else os.path.join(out_dir, "logs")
    print(
        f"[run] transport={args.transport} guidance={args.guidance} speaker={args.speaker} "
        f"max_tokens_cap={args.max_tokens} prompt_patches={prompt_patches} "
        f"reference_cache_slots={args.reference_cache_slots} "
        f"seed={'random' if args.seed is None else args.seed}",
        flush=True,
    )

    single_mode = (
        args.progress == "single"
        or (args.progress == "auto" and stdout_is_console())
    )
    if args.progress == "lines":
        single_mode = False

    server_srv = None
    try:
        if args.transport == "server":
            server_exe = os.path.abspath(args.server_exe) if args.server_exe else os.path.join(wd, "audiocpp_server.exe")
            if not os.path.isfile(server_exe):
                raise SystemExit(f"[error] audiocpp_server.exe 不存在: {server_exe}")
            model_abs = args.model if os.path.isabs(args.model) else os.path.abspath(os.path.join(wd, args.model))
            if not os.path.isfile(model_abs):
                raise SystemExit(f"[error] 模型文件不存在: {model_abs}")
            print(f"[server] 启动中: {server_exe}", flush=True)
            try:
                server_srv = start_dots_server(
                    server_exe, model_abs, args.backend, args.device,
                    args.reference_cache_slots, log_dir, run_stamp,
                )
            except Exception as e:
                if single_mode:
                    clear_progress_line()
                print(f"[FAIL] server 启动失败: {e}", flush=True)
                write_run_summary(
                    out_dir, run_stamp,
                    build_summary("FAILED", scan_missing(force=False), extra=[f"server 启动失败: {e}"])
                )
                return 1
            print(
                f"[server] 已启动 url={server_srv['url']} log={server_srv['log']}",
                flush=True,
            )

        for mi, (s, _reason, _dur) in enumerate(missing, 1):
            idx = s["index"]
            seg_text = s.get("text")
            if not seg_text:
                raise SystemExit(
                    f"[error] 段 {idx:04d} 在计划中缺少 text 字段，无法重新生成；"
                    f"请使用包含 text 的计划/清单。"
                )
            out_path = os.path.join(out_dir, s["file"])
            seed = args.seed if args.seed is not None else random.randint(0, 2147483647)
            actual_tokens = calc_auto_max_tokens(seg_text, args.max_tokens, prompt_patches)
            seg_warns = 0
            if args.transport == "server":
                payload = {
                    "model": "dots_tts",
                    "input": seg_text,
                    "voice_ref": os.path.abspath(args.ref_wav),
                    "reference_text": ref_text,
                    "response_format": "wav",
                    "seed": seed,
                    "max_tokens": actual_tokens,
                    "options": {
                        "template_name": "tts",
                        "guidance_scale": args.guidance,
                        "speaker_scale": args.speaker,
                    },
                }
                result = {}
                done = threading.Event()

                def _worker(payload=payload):
                    try:
                        result["data"] = post_server_speech(server_srv["url"], payload)
                    except Exception as exc:
                        result["error"] = exc
                    finally:
                        done.set()

                th = threading.Thread(target=_worker, daemon=True)
                t0 = time.time()
                th.start()
                next_live = 0.0
                try:
                    while not done.wait(0.1):
                        now = time.time()
                        if now >= next_live:
                            cur_s = now - t0
                            tot_s = now - script_t0
                            line = (
                                f"[run {mi}/{total_missing} 段{idx:04d}] 当前段已跑 {cur_s:.0f}s | "
                                f"脚本累计 {tot_s:.0f}s ({fmt_seconds(tot_s)}) | {s['file']}"
                            )
                            if single_mode:
                                cols = terminal_columns()
                                sys.stdout.write("\r" + fit_progress_line(line, cols))
                                sys.stdout.flush()
                            else:
                                print(line, flush=True)
                            next_live = now + (1.0 if single_mode else 5.0)
                except KeyboardInterrupt:
                    if single_mode:
                        clear_progress_line()
                    tot_s = time.time() - script_t0
                    print(
                        f"\n[interrupted] 当前段 {idx:04d} 已中止，脚本累计 {tot_s:.0f}s ({fmt_seconds(tot_s)})",
                        flush=True,
                    )
                    write_run_summary(
                        out_dir, run_stamp,
                        build_summary("INTERRUPTED", scan_missing(force=False), extra=[f"中止于段: {idx:04d}"])
                    )
                    return 130
                th.join(timeout=2)
                elapsed = time.time() - t0
                tot_s = time.time() - script_t0
                if "error" in result or not result.get("data"):
                    if single_mode:
                        clear_progress_line()
                    err = result.get("error", "server 返回空音频")
                    os.makedirs(log_dir, exist_ok=True)
                    fail_log_path = os.path.join(log_dir, f"chunk{idx:04d}.fail.log")
                    fail_text = (
                        f"segment={idx:04d} seed={seed} max_tokens={actual_tokens}\n"
                        f"error={err}\nserver_log={server_srv['log']}\n"
                        f"{tail_lines(server_srv['log'])}"
                    )
                    try:
                        with open(fail_log_path, "w", encoding="utf-8") as fl:
                            fl.write(fail_text)
                    except Exception:
                        fail_log_path = "(失败日志写入失败)"
                    print(
                        f"[FAIL] {mi}/{total_missing} 段{idx:04d} reason=server请求失败 "
                        f"本段耗时={elapsed:.1f}s 脚本累计={tot_s:.0f}s ({fmt_seconds(tot_s)}) log={fail_log_path}\n"
                        f"{err}",
                        flush=True,
                    )
                    write_run_summary(
                        out_dir, run_stamp,
                        build_summary("FAILED", scan_missing(force=False),
                                      extra=[f"失败段: {idx:04d} reason=server请求失败"])
                    )
                    return 1
                with open(out_path, "wb") as wf:
                    wf.write(result["data"])
                ok, reason, dur = valid_wav(out_path)
                if not ok:
                    if single_mode:
                        clear_progress_line()
                    os.makedirs(log_dir, exist_ok=True)
                    fail_log_path = os.path.join(log_dir, f"chunk{idx:04d}.fail.log")
                    try:
                        with open(fail_log_path, "w", encoding="utf-8") as fl:
                            fl.write(f"segment={idx:04d} seed={seed} max_tokens={actual_tokens}\nreason={reason}\n")
                    except Exception:
                        fail_log_path = "(失败日志写入失败)"
                    print(
                        f"[FAIL] {mi}/{total_missing} 段{idx:04d} reason={reason} "
                        f"本段耗时={elapsed:.1f}s 脚本累计={tot_s:.0f}s ({fmt_seconds(tot_s)}) log={fail_log_path}",
                        flush=True,
                    )
                    write_run_summary(
                        out_dir, run_stamp,
                        build_summary("FAILED", scan_missing(force=False),
                                      extra=[f"失败段: {idx:04d} reason={reason}"])
                    )
                    return 1
            else:
                cmd = [
                    exe,
                    "--task", "tts",
                    "--family", "dots_tts",
                    "--model", model,
                    "--backend", args.backend,
                    "--device", str(args.device),
                    "--voice-ref", os.path.abspath(args.ref_wav),
                    "--reference-text", ref_text,
                    "--text", seg_text,
                    "--seed", str(seed),
                    "--request-option", f"max_tokens={actual_tokens}",
                    "--request-option", f"guidance_scale={args.guidance}",
                    "--request-option", f"speaker_scale={args.speaker}",
                    "--session-option", f"reference_cache_slots={args.reference_cache_slots}",
                    "--out", out_path,
                    "--metrics",
                    "--log",
                ]
                t0 = time.time()
                out_lines = []
                p = subprocess.Popen(
                    cmd, cwd=wd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace"
                )

                def _drain_output(p=p, out_lines=out_lines):
                    try:
                        for ln in p.stdout:
                            out_lines.append(ln)
                    except Exception:
                        pass

                reader = threading.Thread(target=_drain_output, daemon=True)
                reader.start()
                next_live = 0.0
                try:
                    while p.poll() is None:
                        now = time.time()
                        if now >= next_live:
                            cur_s = now - t0
                            tot_s = now - script_t0
                            line = (
                                f"[run {mi}/{total_missing} 段{idx:04d}] 当前段已跑 {cur_s:.0f}s | "
                                f"脚本累计 {tot_s:.0f}s ({fmt_seconds(tot_s)}) | {s['file']}"
                            )
                            if single_mode:
                                cols = terminal_columns()
                                sys.stdout.write("\r" + fit_progress_line(line, cols))
                                sys.stdout.flush()
                            else:
                                print(line, flush=True)
                            next_live = now + (1.0 if single_mode else 5.0)
                        time.sleep(0.1 if single_mode else 0.2)
                    p.wait()
                    reader.join(timeout=2)
                except KeyboardInterrupt:
                    try:
                        p.terminate()
                        p.wait(timeout=5)
                    except Exception:
                        pass
                    try:
                        reader.join(timeout=1)
                    except Exception:
                        pass
                    if single_mode:
                        clear_progress_line()
                    tot_s = time.time() - script_t0
                    print(
                        f"\n[interrupted] 当前段 {idx:04d} 已中止，脚本累计 {tot_s:.0f}s ({fmt_seconds(tot_s)})",
                        flush=True,
                    )
                    write_run_summary(
                        out_dir, run_stamp,
                        build_summary("INTERRUPTED", scan_missing(force=False), extra=[f"中止于段: {idx:04d}"])
                    )
                    return 130
                lg = "".join(out_lines)
                ok, reason, dur = valid_wav(out_path)
                elapsed = time.time() - t0
                tot_s = time.time() - script_t0
                if p.returncode != 0 or not ok:
                    if single_mode:
                        clear_progress_line()
                    os.makedirs(log_dir, exist_ok=True)
                    fail_log_path = os.path.join(log_dir, f"chunk{idx:04d}.fail.log")
                    try:
                        with open(fail_log_path, "w", encoding="utf-8") as fl:
                            fl.write(lg)
                    except Exception:
                        fail_log_path = "(失败日志写入失败)"
                    tail = "\n".join(lg.splitlines()[-15:])
                    print(
                        f"[FAIL] {mi}/{total_missing} 段{idx:04d} rc={p.returncode} reason={reason} "
                        f"本段耗时={elapsed:.1f}s 脚本累计={tot_s:.0f}s ({fmt_seconds(tot_s)}) log={fail_log_path}\n{tail}",
                        flush=True,
                    )
                    write_run_summary(
                        out_dir, run_stamp,
                        build_summary("FAILED", scan_missing(force=False),
                                      extra=[f"失败段: {idx:04d} rc={p.returncode} reason={reason}"])
                    )
                    return 1
                seg_warns = lg.count("resample.soxr")
            # 更新计划中的生成参数/seed 并立即落盘，方便断点恢复和追溯
            s["seed"] = seed
            s["guidance_scale"] = args.guidance
            s["speaker_scale"] = args.speaker
            s["max_tokens"] = actual_tokens
            save_manifest(plan_path, meta, segments)
            generated_count += 1
            para = ""
            if "para_index" in s:
                para = f" para={s.get('para_index')}({s.get('para_part','?')}/{s.get('para_parts','?')})"
            if single_mode:
                clear_progress_line()
            print(
                f"[ok] {mi}/{total_missing} 段{idx:04d} 本段耗时={elapsed:.1f}s 音频时长={dur:.2f}s "
                f"chars={s.get('chars','?')}{para} tokens={actual_tokens} seed={seed} warns={seg_warns} "
                f"脚本累计={tot_s:.0f}s ({fmt_seconds(tot_s)})",
                flush=True,
            )
    finally:
        stop_dots_server(server_srv)

    # -------- 最终复查 --------
    final_missing = scan_missing(force=False)
    total_elapsed = time.time() - script_t0
    if single_mode:
        clear_progress_line()
    if final_missing:
        print(
            "[warn] 生成后仍有缺失/无效段: "
            + ", ".join(f"{s['index']:04d}" for s, _, _ in final_missing)
            + f" | 脚本总耗时={total_elapsed:.0f}s ({fmt_seconds(total_elapsed)})",
            flush=True,
        )
        write_run_summary(out_dir, run_stamp, build_summary("DONE_WITH_MISSING", final_missing))
        return 1
    print(
        f"[done] 全部 {len(segments)} 段完整有效，脚本总耗时={total_elapsed:.0f}s ({fmt_seconds(total_elapsed)})",
        flush=True,
    )
    write_run_summary(out_dir, run_stamp, build_summary("DONE", []))
    return 0


if __name__ == "__main__":
    sys.exit(main())
