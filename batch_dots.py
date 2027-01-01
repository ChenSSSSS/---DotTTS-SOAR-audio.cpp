# -*- coding: utf-8 -*-
"""
自动批量生成、拼接、调响度 DotTTS 有声书音频
====================================================================
默认流程
--------
扫描文本目录中的所有 .txt（按文件名前缀编号排序），逐个执行：
  1) gen_dotts.py         生成该文本的分段 WAV
  2) merge_dotts_lufs.py  拼接为 <4位编号-名称>-lufs.wav（numpy 逐段 -22.8 LUFS 均衡）
  3) normalize_audio.py   两遍 loudnorm 调响度，输出 <编号-名称>-lufs_normalized.m4a

默认路径（相对本脚本所在目录，可用命令行参数覆盖）：
  文本目录：文本文件夹
  输出目录：输出文件夹
  参考音频：参考文件夹\小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav
  参考文本：参考文件夹\小驴鹅声音-1_四句清洗_文本.txt

完成判断与断点复用
------------------
- 输出目录根目录已有有效 <编号-名称>-lufs_normalized.m4a（或兼容旧命名）：
  整篇跳过；
- 只有有效 WAV（<编号-名称>-lufs.wav 等）但没有归一化 m4a：
  跳过生成和拼接，只补跑 normalize_audio.py；
- 两者都没有：完整执行 生成→拼接→调响度；
- --force 忽略已有归一化音频/最终 WAV/视频，重新执行对应阶段；
- --dry-run 只列出每篇将执行的阶段，不创建目录/不写文件。

--video-only 模式
------------------
只批量调用 make_video.py，把已有的 *_lufs_normalized.m4a 与静态图片合成
<输出目录>/<编号-名称>.mp4；不调用 gen_dotts.py / merge_dotts_lufs.py /
normalize_audio.py。
- 找不到对应归一化 m4a 的文本跳过并统计数量；
- 已有同名 MP4 默认跳过，--force 覆盖；
- 图片默认 打包\迷雾与山-720P.png，可用 --image 覆盖；
- 需要 PATH 中有 ffmpeg 和 ffprobe；

最终音频命名
------------
文本编号补足 4 位：
  01-迷雾之子-卷一-楔子.txt -> 0001-迷雾之子-卷一-楔子-lufs.wav / ..._normalized.m4a
  09-迷雾之子-卷一-第1章-第08节.txt -> 0009-...-lufs.wav / ..._normalized.m4a
WAV 命名兼容旧无编号 <名称>-lufs.wav / <名称>.wav。

日志与中间目录
--------------
<输出目录>/_work/<文本名>/segments/   分段 WAV、plan.json、运行汇总
<输出目录>/_work/<文本名>/logs/       gen.log / merge.log / normalize.log / video.log 等
<输出目录>/_work/logs/batch_*.log     默认流程批量总日志
<输出目录>/_work/logs/batch_video_*.log  --video-only 批量总日志

终端显示（默认精简）
--------------------
每篇开始显示文本头、plan 和 server 启动信息；生成时底部单行刷新当前段/总段数/
当前段耗时/当前文本耗时；完成段向上显示编号/时长/用时；拼接与归一化显示单行
阶段进度；完成后显示文本名、最终时长、总用时和输出 m4a。完整子脚本输出保存在
各文本 logs\gen.log、merge.log、normalize.log（视频模式 video.log），--verbose
可在终端展开。

参数默认值
----------
  --text-dir 文本文件夹；--output-dir 输出文件夹
  --max-tokens 256；--reference-cache-slots 1；--transport server；--progress single
  --limit 0（不限制）；--force false；--continue-on-error false；--dry-run false
  --video-only false；--image 打包\迷雾与山-720P.png
"""

import argparse
import datetime
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import wave

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEXT_DIR = os.path.join(SCRIPTS_DIR, "文本文件夹")
DEFAULT_OUTPUT_DIR = os.path.join(SCRIPTS_DIR, "输出文件夹")
DEFAULT_REF_WAV = os.path.join(SCRIPTS_DIR, "参考文件夹", "小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav")
DEFAULT_REF_TXT = os.path.join(SCRIPTS_DIR, "参考文件夹", "小驴鹅声音-1_四句清洗_文本.txt")
DEFAULT_IMAGE = os.path.join(SCRIPTS_DIR, "迷雾与山-720P.png")


def valid_wav(path):
    if not os.path.isfile(path) or os.path.getsize(path) < 2000:
        return False
    try:
        w = wave.open(path, "rb")
        nch = w.getnchannels()
        sw = w.getsampwidth()
        fr = w.getframerate()
        nf = w.getnframes()
        w.close()
        return nch >= 1 and sw >= 1 and fr >= 1 and nf >= 1
    except Exception:
        return False


def wav_duration_s(path):
    try:
        w = wave.open(path, "rb")
        nf = w.getnframes()
        fr = w.getframerate()
        w.close()
        return nf / float(fr) if fr > 0 else 0.0
    except Exception:
        return 0.0


def _char_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def fit_line(text, cols):
    maxw = max(10, cols - 1)
    out = []
    w = 0
    for ch in text:
        cw = _char_width(ch)
        if w + cw > maxw:
            break
        out.append(ch)
        w += cw
    if w < maxw:
        out.append(" " * (maxw - w))
    return "".join(out)


def format_duration(seconds, decimals=1):
    seconds = max(0.0, float(seconds))
    total = int(round(seconds))
    mm, ss = divmod(total, 60)
    return f"{seconds:.{decimals}f}s ({mm:02d}:{ss:02d})"


def text_sort_key(name):
    m = re.match(r"^(\d+)", name)
    return (0, int(m.group(1)), name) if m else (1, 0, name)


def output_names_for_text(text_path, ordinal):
    stem = os.path.splitext(os.path.basename(text_path))[0]
    m = re.match(r"^(\d+)-(.+)$", stem)
    if m:
        number = int(m.group(1))
        display = m.group(2)
    else:
        number = ordinal
        display = stem
    numbered = f"{number:04d}-{display}"
    return numbered, display


def final_candidates(output_dir, numbered_name, legacy_name):
    names = [
        f"{numbered_name}-lufs.wav",
        f"{numbered_name}.wav",
        f"{legacy_name}-lufs.wav",
        f"{legacy_name}.wav",
    ]
    out = []
    for name in names:
        p = os.path.join(output_dir, name)
        if p not in out:
            out.append(p)
    return out


def find_existing_final(output_dir, numbered_name, legacy_name):
    for path in final_candidates(output_dir, numbered_name, legacy_name):
        if valid_wav(path):
            return path
    return None


def valid_media_file(path, min_size=1024):
    return os.path.isfile(path) and os.path.getsize(path) >= min_size


def normalized_for_final(final_path):
    return os.path.splitext(final_path)[0] + "_normalized.m4a"


def normalized_candidates(output_dir, numbered_name, legacy_name):
    names = [
        f"{numbered_name}-lufs_normalized.m4a",
        f"{numbered_name}_normalized.m4a",
        f"{legacy_name}-lufs_normalized.m4a",
        f"{legacy_name}_normalized.m4a",
    ]
    out = []
    for name in names:
        p = os.path.join(output_dir, name)
        if p not in out:
            out.append(p)
    return out


def find_existing_normalized(output_dir, numbered_name, legacy_name):
    for path in normalized_candidates(output_dir, numbered_name, legacy_name):
        if valid_media_file(path):
            return path
    return None


def video_output_path(output_dir, numbered_name):
    return os.path.join(output_dir, f"{numbered_name}.mp4")


def list_texts(text_dir):
    files = []
    for name in os.listdir(text_dir):
        if not name.lower().endswith(".txt"):
            continue
        path = os.path.join(text_dir, name)
        if os.path.isfile(path):
            files.append(path)
    files.sort(key=lambda p: text_sort_key(os.path.basename(p)))
    return files


def run_cmd(cmd, cwd):
    print("[cmd] " + " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd).returncode


def run_cmd_logged(cmd, cwd, log_path, label):
    with open(log_path, "w", encoding="utf-8") as lf:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=lf, stderr=subprocess.STDOUT)
        t0 = time.time()
        try:
            if sys.stdout.isatty():
                while p.poll() is None:
                    sys.stdout.write("\r" + (label + f" {time.time()-t0:.0f}s")[:119])
                    sys.stdout.flush()
                    time.sleep(0.5)
                sys.stdout.write("\r" + " " * 120 + "\r")
                sys.stdout.flush()
            else:
                p.wait()
        except KeyboardInterrupt:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            try:
                sys.stdout.write("\r" + " " * 120 + "\r")
                sys.stdout.flush()
            except Exception:
                pass
            raise
        return p.wait()


def run_cmd_streaming(cmd, cwd, log_path, on_line, on_tick):
    with open(log_path, "w", encoding="utf-8") as lf:
        p = subprocess.Popen(
            cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        q = queue.Queue()

        def reader():
            try:
                for line in p.stdout:
                    lf.write(line)
                    lf.flush()
                    q.put(line)
            except Exception:
                pass
            finally:
                q.put(None)

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        try:
            while True:
                try:
                    line = q.get(timeout=0.2)
                except queue.Empty:
                    on_tick()
                    continue
                if line is None:
                    break
                on_line(line)
                on_tick()
            p.wait()
            th.join(timeout=2)
        except KeyboardInterrupt:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            raise
        on_tick()
        return p.wait()


def run_video_only(args, texts, output_dir):
    """--video-only：只批量调用 make_video.py，不生成/拼接/归一化。"""
    video_script = os.path.join(SCRIPTS_DIR, "make_video.py")
    if not os.path.isfile(video_script):
        raise SystemExit(f"[error] 找不到视频合成脚本: {video_script}")
    image_path = args.image if os.path.isabs(args.image) else os.path.join(SCRIPTS_DIR, args.image)
    if not args.dry_run:
        missing_tools = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
        if missing_tools:
            print(f"[warn] 找不到 {'/'.join(missing_tools)}，跳过视频合成。", flush=True)
            return 0
        if not os.path.isfile(image_path):
            raise SystemExit(f"[error] 图片不存在: {image_path}")

    pending = []
    skipped = []
    missing_audio = []
    for pos, txt in enumerate(texts, 1):
        numbered, display = output_names_for_text(txt, pos)
        norm = find_existing_normalized(output_dir, numbered, display)
        if not norm:
            missing_audio.append((txt, numbered, display))
            continue
        out_video = video_output_path(output_dir, numbered)
        if not args.force and valid_media_file(out_video):
            skipped.append((txt, numbered, display, norm, out_video))
        else:
            pending.append((txt, numbered, display, norm, out_video))
    if args.limit and args.limit > 0:
        pending = pending[:args.limit]

    print(
        f"[video-only] 文本: {len(texts)} 篇 | 跳过已有视频: {len(skipped)} | "
        f"缺归一化音频: {len(missing_audio)} | 待合成: {len(pending)} | 输出: {output_dir}",
        flush=True,
    )
    if args.verbose or args.dry_run:
        for txt, numbered, display, norm, out_video in skipped:
            print(f"  [skip] {os.path.basename(txt)} -> {os.path.basename(out_video)}", flush=True)
        for txt, numbered, display in missing_audio[:20]:
            print(f"  [no-audio] {os.path.basename(txt)}", flush=True)
        if len(missing_audio) > 20:
            print(f"  [no-audio] ... 另有 {len(missing_audio) - 20} 篇", flush=True)
        for i, (txt, numbered, display, norm, out_video) in enumerate(pending, 1):
            print(f"  [{i}/{len(pending)}] {os.path.basename(txt)} -> {os.path.basename(out_video)}", flush=True)
    if args.dry_run:
        print("[dry-run] 未执行视频合成。", flush=True)
        return 0
    if not pending:
        print("[complete] 没有需要合成视频的文本。", flush=True)
        return 0

    os.makedirs(output_dir, exist_ok=True)
    work_root = os.path.join(output_dir, "_work")
    batch_log_dir = os.path.join(work_root, "logs")
    os.makedirs(batch_log_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_log_path = os.path.join(batch_log_dir, f"batch_video_{stamp}.log")
    summary = []
    overall_rc = 0
    ok_count = 0
    t_all = time.time()

    def log_line(msg):
        summary.append(msg)
        if args.verbose:
            print(msg, flush=True)

    log_line(f"开始时间: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    log_line(f"模式: video-only")
    log_line(f"文本目录: {os.path.abspath(args.text_dir)}")
    log_line(f"输出目录: {output_dir}")
    log_line(f"图片: {image_path}")
    log_line(f"待合成: {len(pending)}，跳过: {len(skipped)}，缺归一化音频: {len(missing_audio)}")

    try:
        for i, (txt, numbered, display, norm, out_video) in enumerate(pending, 1):
            stem = os.path.splitext(os.path.basename(txt))[0]
            log_dir = os.path.join(work_root, stem, "logs")
            os.makedirs(log_dir, exist_ok=True)
            video_log = os.path.join(log_dir, "video.log")
            log_line("")
            log_line(f"===== [video {i}/{len(pending)}] {os.path.basename(txt)} =====")
            log_line(f"输入音频: {norm}")
            log_line(f"输出视频: {out_video}")
            log_line(f"日志: {video_log}")
            if not args.verbose:
                print(f"[视频 {i}/{len(pending)}] {os.path.basename(txt)}", flush=True)
            video_cmd = [
                sys.executable, video_script,
                "--image", image_path,
                "--audio", norm,
                "--output", out_video,
            ]
            t0 = time.time()
            if args.verbose:
                rc = run_cmd(video_cmd, SCRIPTS_DIR)
            else:
                rc = run_cmd_logged(video_cmd, SCRIPTS_DIR, video_log,
                                    f"[{i}/{len(pending)}] {os.path.basename(txt)} 视频合成中")
            if rc != 0:
                overall_rc = 1
                msg = f"[FAIL] 视频合成失败: {os.path.basename(txt)} rc={rc} 耗时={time.time()-t0:.1f}s log={video_log}"
                log_line(msg)
                if not args.verbose:
                    print(msg, flush=True)
                if not args.continue_on_error:
                    break
                continue
            if not valid_media_file(out_video):
                overall_rc = 1
                msg = f"[FAIL] 视频合成完成但输出无效: {out_video}"
                log_line(msg)
                if not args.verbose:
                    print(msg, flush=True)
                if not args.continue_on_error:
                    break
                continue
            ok_count += 1
            msg = f"[OK] {os.path.basename(txt)} -> {os.path.basename(out_video)} 视频用时={time.time()-t0:.1f}s"
            log_line(msg)
            if not args.verbose:
                print(f"[视频完成] {os.path.basename(txt)} 用时={format_duration(time.time()-t0, 1)} 输出={os.path.basename(out_video)}", flush=True)
    except KeyboardInterrupt:
        overall_rc = 130
        log_line("[interrupted] 用户中断")
        if not args.verbose:
            print("[interrupted] 用户中断", flush=True)

    total_s = time.time() - t_all
    log_line("")
    log_line(f"结束时间: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    log_line(f"总耗时: {total_s:.0f}s，退出码: {overall_rc}")
    if not args.verbose:
        print(f"[done] 完成 {ok_count}/{len(pending)}，失败 {len(pending)-ok_count}，耗时 {total_s:.0f}s", flush=True)
    try:
        with open(batch_log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(summary) + "\n")
        print(f"[batch-log] {batch_log_path}", flush=True)
    except Exception as e:
        print(f"[warn] 无法写入批量日志: {e}", flush=True)
    return overall_rc


def main():

    ap = argparse.ArgumentParser(
        description="批量生成有声书音频：默认逐篇 生成→拼接→调响度；--video-only 只批量合成视频。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--text-dir", default=DEFAULT_TEXT_DIR, help="文本目录")
    ap.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="最终音频与中间文件输出目录")
    ap.add_argument("--ref-wav", default=DEFAULT_REF_WAV, help="参考音频 WAV")
    ap.add_argument("--ref-txt", default=DEFAULT_REF_TXT, help="参考文本 TXT")
    ap.add_argument("--max-tokens", type=int, default=256, help="传给 gen_dotts.py 的 max_tokens 上限")
    ap.add_argument("--reference-cache-slots", type=int, default=1, help="reference_cache_slots，默认 1")
    ap.add_argument("--transport", choices=["server", "cli"], default="server", help="生成方式，默认 server")
    ap.add_argument("--progress", choices=["auto", "single", "lines"], default="single",
                    help="传给 gen_dotts.py 的进度显示方式，默认 single")
    ap.add_argument("--limit", type=int, default=0, help="最多处理前 N 个缺失文本；0 表示全部")
    ap.add_argument("--video-only", action="store_true",
                    help="只批量调用 make_video.py 合成视频，不生成/拼接/归一化")
    ap.add_argument("--image", default=DEFAULT_IMAGE,
                    help="--video-only 使用的静态图片，默认 迷雾与山-720P.png")
    ap.add_argument("--force", action="store_true", help="忽略已有最终音频/视频，重新运行对应阶段")
    ap.add_argument("--continue-on-error", action="store_true", help="某个文本失败后继续处理后续文本")
    ap.add_argument("--dry-run", action="store_true", help="只列出待处理文本，不生成不修改")
    ap.add_argument("--verbose", action="store_true", help="显示脚本命令和子脚本完整终端输出")
    args = ap.parse_args()

    text_dir = os.path.abspath(args.text_dir)
    output_dir = os.path.abspath(args.output_dir)
    if not os.path.isdir(text_dir):
        raise SystemExit(f"[error] 文本目录不存在: {text_dir}")
    texts = list_texts(text_dir)
    if args.video_only:
        return run_video_only(args, texts, output_dir)
    if not os.path.isfile(args.ref_wav):
        raise SystemExit(f"[error] 参考音频不存在: {args.ref_wav}")
    if not os.path.isfile(args.ref_txt):
        raise SystemExit(f"[error] 参考文本不存在: {args.ref_txt}")
    gen_script = os.path.join(SCRIPTS_DIR, "gen_dotts.py")
    merge_script = os.path.join(SCRIPTS_DIR, "merge_dotts_lufs.py")
    normalize_script = os.path.join(SCRIPTS_DIR, "normalize_audio.py")
    if not os.path.isfile(gen_script):
        raise SystemExit(f"[error] 找不到生成脚本: {gen_script}")
    if not os.path.isfile(merge_script):
        raise SystemExit(f"[error] 找不到拼接脚本: {merge_script}")
    if not os.path.isfile(normalize_script):
        raise SystemExit(f"[error] 找不到归一化脚本: {normalize_script}")

    ffmpeg_available = shutil.which("ffmpeg") is not None
    if not ffmpeg_available:
        print("[warn] 未找到 ffmpeg：仅生成并拼接 WAV，跳过归一化和视频合成。", flush=True)
    pending = []
    skipped = []
    for pos, txt in enumerate(texts, 1):
        numbered, display = output_names_for_text(txt, pos)
        existing_norm = None if args.force else find_existing_normalized(output_dir, numbered, display)
        if existing_norm:
            skipped.append((txt, numbered, display, existing_norm, existing_norm))
            continue
        existing_final = None if args.force else find_existing_final(output_dir, numbered, display)
        if not ffmpeg_available:
            if existing_final:
                skipped.append((txt, numbered, display, existing_final, existing_final))
            else:
                final_path = os.path.join(output_dir, f"{numbered}-lufs.wav")
                norm_path = normalized_for_final(final_path)
                pending.append((txt, numbered, display, final_path, norm_path, False))
            continue
        final_path = existing_final or os.path.join(output_dir, f"{numbered}-lufs.wav")
        norm_path = normalized_for_final(final_path)
        skip_gen_merge = existing_final is not None
        pending.append((txt, numbered, display, final_path, norm_path, skip_gen_merge))
    if args.limit and args.limit > 0:
        pending = pending[:args.limit]
    only_norm_count = sum(1 for item in pending if item[5])

    print(
        f"文本: {len(texts)} 篇 | 跳过: {len(skipped)} | 仅归一化: {only_norm_count} | "
        f"完整流程: {len(pending) - only_norm_count} | 待处理: {len(pending)} | "
        f"ffmpeg: {'有' if ffmpeg_available else '无(跳过归一化)'} | 输出: {output_dir}",
        flush=True,
    )
    if args.verbose or args.dry_run:
        for txt, numbered, display, norm, existing in skipped:
            print(f"  [skip] {os.path.basename(txt)} -> {os.path.basename(norm)}", flush=True)
        for i, (txt, numbered, display, final_path, norm_path, skip_gen_merge) in enumerate(pending, 1):
            if not ffmpeg_available:
                action = "生成+拼接（无ffmpeg跳过归一化）"
                target_name = os.path.basename(final_path)
            else:
                action = "仅归一化" if skip_gen_merge else "生成+拼接+归一化"
                target_name = os.path.basename(norm_path)
            print(f"  [{i}/{len(pending)}] {os.path.basename(txt)} -> {target_name} ({action})", flush=True)

    if args.dry_run:
        print("[dry-run] 未执行生成、拼接或归一化。", flush=True)
        return 0
    if not pending:
        print("[complete] 没有需要处理的文本。", flush=True)
        return 0

    os.makedirs(output_dir, exist_ok=True)
    work_root = os.path.join(output_dir, "_work")
    batch_log_dir = os.path.join(work_root, "logs")
    os.makedirs(batch_log_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    batch_log_path = os.path.join(batch_log_dir, f"batch_{stamp}.log")
    summary = []
    overall_rc = 0
    ok_count = 0
    t_all = time.time()
    is_tty = sys.stdout.isatty()
    bottom_active = False

    def clear_bottom():
        nonlocal bottom_active
        if not is_tty or not bottom_active:
            return
        cols = max(20, min(300, shutil.get_terminal_size((120, 20)).columns))
        sys.stdout.write("\r" + " " * (cols - 1) + "\r")
        sys.stdout.flush()
        bottom_active = False

    def emit_above(text):
        if not is_tty:
            print(text, flush=True)
            return
        clear_bottom()
        sys.stdout.write(text + "\n")
        sys.stdout.flush()

    def log_line(msg):
        summary.append(msg)
        if args.verbose:
            print(msg, flush=True)

    log_line(f"开始时间: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    log_line(f"文本目录: {text_dir}")
    log_line(f"输出目录: {output_dir}")
    log_line(f"待处理: {len(pending)}（仅归一化={only_norm_count}），跳过: {len(skipped)}，"
             f"ffmpeg={'有' if ffmpeg_available else '无'}，"
             f"transport={args.transport} max_tokens={args.max_tokens} "
             f"cache_slots={args.reference_cache_slots}")

    try:
        for i, (txt, numbered, display, final_path, norm_path, skip_gen_merge) in enumerate(pending, 1):
            stem = os.path.splitext(os.path.basename(txt))[0]
            work_case = os.path.join(work_root, stem)
            seg_dir = os.path.join(work_case, "segments")
            log_dir = os.path.join(work_case, "logs")
            if not skip_gen_merge:
                os.makedirs(seg_dir, exist_ok=True)
            os.makedirs(log_dir, exist_ok=True)

            gen_log = os.path.join(log_dir, "gen.log")
            merge_log = os.path.join(log_dir, "merge.log")
            norm_log = os.path.join(log_dir, "normalize.log")
            log_line("")
            log_line(f"===== [{i}/{len(pending)}] {os.path.basename(txt)} =====")
            log_line(f"分段目录: {seg_dir}")
            log_line(f"日志目录: {log_dir}")
            log_line(f"最终 WAV: {final_path}")
            log_line(f"归一化音频: {norm_path}")
            if not args.verbose:
                suffix = " [仅归一化]" if skip_gen_merge else ""
                emit_above(f"[文本 {i}/{len(pending)}] {os.path.basename(txt)}{suffix}")
            text_start_wall = time.time()
            state = {
                "text_idx": i, "total_texts": len(pending),
                "name": os.path.basename(txt), "seg": 0, "total_segs": 0,
                "seg_start": 0.0,
            }

            def redraw_bottom():
                nonlocal bottom_active
                if not is_tty:
                    return
                now = time.time()
                seg_s = max(0.0, now - state["seg_start"]) if state["seg_start"] else 0.0
                text_s = max(0.0, now - text_start_wall)
                total_segs = state["total_segs"] if state["total_segs"] else "?"
                line = (
                    f"[文本 {state['text_idx']}/{state['total_texts']} | "
                    f"段 {state['seg']}/{total_segs}] "
                    f"当前段 {seg_s:.0f}s | 当前文本 {format_duration(text_s, 0)} | {state['name']}"
                )
                cols = max(20, min(300, shutil.get_terminal_size((120, 20)).columns))
                sys.stdout.write("\r" + fit_line(line, cols))
                sys.stdout.flush()
                bottom_active = True

            def handle_gen_line(line):
                t = line.strip()
                if not t:
                    return
                if t.startswith("[plan]"):
                    emit_above(t)
                    m = re.search(r"待生成/重做=(\d+)", t)
                    if m:
                        state["total_segs"] = int(m.group(1))
                    return
                if t.startswith("[missing]") or t.startswith("[server]"):
                    emit_above(t)
                    return
                m = re.match(r"^\[run (\d+)/(\d+) 段(\d+)\] 当前段已跑 (\d+)s", t)
                if m:
                    seg_seq = int(m.group(1))
                    total_todo = int(m.group(2))
                    cur_s = float(m.group(4))
                    state["total_segs"] = total_todo
                    if state["seg"] != seg_seq:
                        state["seg"] = seg_seq
                        state["seg_start"] = time.time() - cur_s
                    return
                m = re.match(
                    r"^\[ok\] \d+/\d+ 段(\d+) 本段耗时=([\d.]+)s 音频时长=([\d.]+)s",
                    t,
                )
                if m:
                    emit_above(
                        f"[段完成] {m.group(1)} 时长={float(m.group(3)):.2f}s "
                        f"用时={float(m.group(2)):.1f}s"
                    )
                    return
                if t.startswith("[FAIL]") or t.startswith("[interrupted]"):
                    emit_above(t)
                    return

            t0 = time.time()
            t1 = t0
            if not skip_gen_merge:
                gen_progress = args.progress if args.verbose else "lines"
                gen_cmd = [
                    sys.executable, gen_script,
                    "--text", txt,
                    "--out-dir", seg_dir,
                    "--log-dir", log_dir,
                    "--ref-wav", args.ref_wav,
                    "--ref-txt", args.ref_txt,
                    "--max-tokens", str(args.max_tokens),
                    "--reference-cache-slots", str(args.reference_cache_slots),
                    "--transport", args.transport,
                    "--progress", gen_progress,
                ]
                if args.verbose:
                    rc = run_cmd(gen_cmd, SCRIPTS_DIR)
                else:
                    rc = run_cmd_streaming(gen_cmd, SCRIPTS_DIR, gen_log, handle_gen_line, redraw_bottom)
                if rc != 0:
                    overall_rc = 1
                    msg = f"[FAIL] 生成失败: {os.path.basename(txt)} rc={rc} 耗时={time.time()-t0:.1f}s log={gen_log}"
                    log_line(msg)
                    if not args.verbose:
                        emit_above(msg)
                    if not args.continue_on_error:
                        break
                    continue

                merge_cmd = [
                    sys.executable, merge_script,
                    "--dir", seg_dir,
                    "--out", final_path,
                ]
                if not args.verbose:
                    clear_bottom()
                t1 = time.time()
                if args.verbose:
                    rc = run_cmd(merge_cmd, SCRIPTS_DIR)
                else:
                    rc = run_cmd_logged(merge_cmd, SCRIPTS_DIR, merge_log,
                                        f"[{i}/{len(pending)}] {os.path.basename(txt)} 拼接中")
                if not args.verbose:
                    clear_bottom()
                if rc != 0:
                    overall_rc = 1
                    msg = f"[FAIL] 拼接失败: {os.path.basename(txt)} rc={rc} 耗时={time.time()-t1:.1f}s log={merge_log}"
                    log_line(msg)
                    if not args.verbose:
                        emit_above(msg)
                    if not args.continue_on_error:
                        break
                    continue
                if not valid_wav(final_path):
                    overall_rc = 1
                    msg = f"[FAIL] 拼接完成但最终音频无效: {final_path}"
                    log_line(msg)
                    if not args.verbose:
                        emit_above(msg)
                    if not args.continue_on_error:
                        break
                    continue

            if not ffmpeg_available:
                ok_count += 1
                if skip_gen_merge:
                    msg = (
                        f"[OK] {os.path.basename(txt)} -> {os.path.basename(final_path)} "
                        f"复用WAV，跳过归一化(无ffmpeg)"
                    )
                else:
                    msg = (
                        f"[OK] {os.path.basename(txt)} -> {os.path.basename(final_path)} "
                        f"生成={time.time()-t0:.1f}s 拼接={time.time()-t1:.1f}s "
                        f"归一化=跳过(无ffmpeg)"
                    )
                log_line(msg)
                if not args.verbose:
                    final_dur = wav_duration_s(final_path)
                    emit_above(
                        f"[文本完成] {os.path.basename(txt)} 时长={format_duration(final_dur, 2)} "
                        f"用时={format_duration(time.time()-text_start_wall, 1)} "
                        f"输出={os.path.basename(final_path)} (跳过归一化:无ffmpeg)"
                    )
                continue

            normalize_cmd = [
                sys.executable, normalize_script,
                "--audio", final_path,
                "--output", norm_path,
            ]
            if not args.verbose:
                clear_bottom()
            t2 = time.time()
            if args.verbose:
                rc = run_cmd(normalize_cmd, SCRIPTS_DIR)
            else:
                rc = run_cmd_logged(normalize_cmd, SCRIPTS_DIR, norm_log,
                                    f"[{i}/{len(pending)}] {os.path.basename(txt)} 归一化中")
            if not args.verbose:
                clear_bottom()
            if rc != 0:
                overall_rc = 1
                msg = f"[FAIL] 归一化失败: {os.path.basename(txt)} rc={rc} 耗时={time.time()-t2:.1f}s log={norm_log}"
                log_line(msg)
                if not args.verbose:
                    emit_above(msg)
                if not args.continue_on_error:
                    break
                continue
            if not valid_media_file(norm_path):
                overall_rc = 1
                msg = f"[FAIL] 归一化完成但输出无效: {norm_path}"
                log_line(msg)
                if not args.verbose:
                    emit_above(msg)
                if not args.continue_on_error:
                    break
                continue

            ok_count += 1
            if skip_gen_merge:
                msg = (
                    f"[OK] {os.path.basename(txt)} -> {os.path.basename(norm_path)} "
                    f"复用WAV={os.path.basename(final_path)} 归一化={time.time()-t2:.1f}s"
                )
            else:
                msg = (
                    f"[OK] {os.path.basename(txt)} -> {os.path.basename(norm_path)} "
                    f"生成={time.time()-t0:.1f}s 拼接={time.time()-t1:.1f}s 归一化={time.time()-t2:.1f}s"
                )
            log_line(msg)
            if not args.verbose:
                final_dur = wav_duration_s(final_path)
                emit_above(
                    f"[文本完成] {os.path.basename(txt)} 时长={format_duration(final_dur, 2)} "
                    f"用时={format_duration(time.time()-text_start_wall, 1)} "
                    f"输出={os.path.basename(norm_path)}"
                )
    except KeyboardInterrupt:
        overall_rc = 130
        clear_bottom()
        log_line("[interrupted] 用户中断")
        if not args.verbose:
            print("[interrupted] 用户中断", flush=True)

    total_s = time.time() - t_all
    log_line("")
    log_line(f"结束时间: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    log_line(f"总耗时: {total_s:.0f}s，退出码: {overall_rc}")
    if not args.verbose:
        print(f"[done] 完成 {ok_count}/{len(pending)}，失败 {len(pending)-ok_count}，耗时 {total_s:.0f}s", flush=True)
    try:
        with open(batch_log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(summary) + "\n")
        print(f"[batch-log] {batch_log_path}", flush=True)
    except Exception as e:
        print(f"[warn] 无法写入批量日志: {e}", flush=True)
    return overall_rc


if __name__ == "__main__":
    sys.exit(main())
