# -*- coding: utf-8 -*-
"""
自动批量生成并拼接 DotTTS 有声书音频
====================================================================
用途
----
扫描文本目录中的所有 .txt 文本，根据输出目录中已有的最终音频判断哪些文本
还没有生成，按文本文件名前面的编号顺序逐个执行：
  1) gen_dotts.py        生成该文本的分段 WAV（默认常驻 server 模式）
  2) merge_dotts_lufs.py 将分段 WAV 拼接为最终 -lufs.wav（响度统一到约 -22.8 LUFS）
适合无人值守地补齐整本书中尚未生成的章节。

默认路径（均相对于本脚本所在目录）
--------
文本目录：文本文件夹
输出目录：输出文件夹
参考音频：参考文件夹\小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav
参考文本：参考文件夹\小驴鹅声音-1_四句清洗_文本.txt
以上路径均可通过命令行参数覆盖。

文本与最终音频的对应规则
------------------------
文本目录中的文件按文件名开头的数字编号排序，例如：
  01-迷雾之子-卷一-楔子.txt
  02-迷雾之子-卷一-第1章-第01节.txt
  09-迷雾之子-卷一-第1章-第08节.txt
  40-迷雾之子-卷一-尾声.txt
最终音频名称 = 4 位补零编号 + "-" + 去掉前缀编号后的名称 + "-lufs.wav"：
  01-迷雾之子-卷一-楔子.txt
    -> <输出目录>/0001-迷雾之子-卷一-楔子-lufs.wav
  09-迷雾之子-卷一-第1章-第08节.txt
    -> <输出目录>/0009-迷雾之子-卷一-第1章-第08节-lufs.wav
检测最终音频时，以下任一文件存在且 WAV 头有效，就视为该文本已生成并跳过：
  <输出目录>/<4位编号-名称>-lufs.wav
  <输出目录>/<4位编号-名称>.wav
  <输出目录>/<旧无编号名称>-lufs.wav   （兼容旧命名）
  <输出目录>/<旧无编号名称>.wav
注意：脚本只检查“输出目录”根目录下的最终音频；其他旧目录（例如
dots-tts\楔子\楔子_完整.wav、dots-tts\第1章\第xx节）不会被自动识别。
如需跳过某个文本，请把对应最终音频按上述命名放到输出目录根目录。

处理流程
--------
对每个待处理文本：
  1. 在输出目录下创建独立的工作目录：
       <输出目录>/_work/<文本文件名去扩展名>/
         segments/   短音频 WAV、plan.json、gen_dotts 运行汇总等
         logs/       server 日志、失败日志等
  2. 调用 gen_dotts.py：
       --text          该文本文件
       --out-dir       .../segments
       --log-dir       .../logs
       --ref-wav       参考音频
       --ref-txt       参考文本
       --max-tokens    默认 256（作为自动 max_tokens 的上限）
       --reference-cache-slots 默认 1
       --transport     server（默认）或 cli
       --progress      single（默认）
     每一段成功生成后会立即更新 segments/plan.json 中的 seed/max_tokens 记录；
     中途中断后再次运行同一命令，会利用已有有效分段继续，不会丢弃已完成分段。
  3. 调用 merge_dotts_lufs.py：
       --dir  .../segments
       --out  <输出目录>/<4位编号-名称>-lufs.wav
     拼接所需的 manifest/plan 会自动从 segments 目录读取。
  4. 拼接完成后再次验证最终 WAV 是否有效；有效则记录成功并继续下一个文本。
  5. 每次批量运行会在 <输出目录>/_work/logs/ 下写一份 batch_YYYYMMDD_HHMMSS.log
     汇总日志，包含跳过/待处理数量、每个文本的耗时、失败原因和总退出码。

中间文件目录结构示例
--------------------
合并/
  0009-迷雾之子-卷一-第1章-第08节-lufs.wav   最终拼接音频
  _work/
    09-迷雾之子-卷一-第1章-第08节/
      segments/
        0001-09-迷雾之子-卷一-第1章-第08节-01.wav
        ...
        plan.json
        run_YYYYMMDD_HHMMSS.log
      logs/
        server_YYYYMMDD_HHMMSS.log
        server_YYYYMMDD_HHMMSS.stdout.log
        server_config.json
        chunkNNNN.fail.log（仅失败时）
    logs/
      batch_YYYYMMDD_HHMMSS.log

失败与中断处理
--------------
- gen_dotts.py 或 merge_dotts_lufs.py 返回非 0、或最终 WAV 校验失败时，
  脚本记录 [FAIL]；默认立刻停止后续文本并返回非 0。
- 加 --continue-on-error 后，某个文本失败会继续处理后续文本，最终仍返回非 0。
- 按 Ctrl+C 中断时记录 [interrupted]，返回退出码 130；再次运行可继续补齐。
- --force 只忽略“输出目录已有最终音频”的跳过判断；segments 中已有的有效短音频
  仍会被 gen_dotts.py 复用；拼接会覆盖对应最终音频。
- --dry-run 只列出跳过与待处理文本，不创建目录、不调用模型、不改动任何文件。
- --limit N 只处理待处理列表中的前 N 个文本，方便先试跑少量章节。

参数默认值
----------
  --text-dir            文本文件夹
  --output-dir          输出文件夹
  --ref-wav             参考文件夹\小驴鹅声音-1_四句清洗_只清洗不降噪_44k_间隔0.36s.wav
  --ref-txt             参考文件夹\小驴鹅声音-1_四句清洗_文本.txt
  --max-tokens          256
  --reference-cache-slots 1
  --transport           server
  --progress            single
  --limit               0（0 表示不限制，处理全部缺失文本）
  --force               false
  --continue-on-error   false
  --dry-run             false

运行依赖
--------
- Python 3（脚本本身仅使用标准库）
- 同目录下的 gen_dotts.py 和 merge_dotts_lufs.py
- 便携版目录中的 audiocpp_server.exe / audiocpp_cli.exe（由 gen_dotts.py 调用）
- dot-tts 模型文件与参考音频/文本（默认路径需存在）
- merge_dotts_lufs.py 复测响度时可能需要 ffmpeg（PATH 中可用）

使用示例
--------
  # 先查看当前会跳过哪些、还要处理哪些
  python batch_dots.py --dry-run

  # 只试跑第一个缺失文本
  python batch_dots.py --limit 1

  # 按默认目录处理全部缺失文本
  python batch_dots.py

  # 某个文本失败后仍继续处理其余文本
  python batch_dots.py --continue-on-error

  # 忽略已有最终音频，重新生成/重新拼接
  python batch_dots.py --force

  # 通过批处理入口运行（默认参数）
  批量总脚本.bat
  批量总脚本.bat --dry-run
  批量总脚本.bat --limit 1

退出码
------
  0    全部处理成功，或没有待处理文本
  1    至少一个文本生成/拼接/校验失败
  130  用户按 Ctrl+C 中断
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


def main():
    ap = argparse.ArgumentParser(
        description="从文本目录挑出输出目录中还没有最终音频的文本，逐个生成并拼接。",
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
    ap.add_argument("--force", action="store_true", help="忽略已有最终音频，重新拼接/生成")
    ap.add_argument("--continue-on-error", action="store_true", help="某个文本失败后继续处理后续文本")
    ap.add_argument("--dry-run", action="store_true", help="只列出待处理文本，不生成不修改")
    ap.add_argument("--verbose", action="store_true", help="显示脚本命令和子脚本完整终端输出")
    args = ap.parse_args()

    text_dir = os.path.abspath(args.text_dir)
    output_dir = os.path.abspath(args.output_dir)
    if not os.path.isdir(text_dir):
        raise SystemExit(f"[error] 文本目录不存在: {text_dir}")
    if not os.path.isfile(args.ref_wav):
        raise SystemExit(f"[error] 参考音频不存在: {args.ref_wav}")
    if not os.path.isfile(args.ref_txt):
        raise SystemExit(f"[error] 参考文本不存在: {args.ref_txt}")
    gen_script = os.path.join(SCRIPTS_DIR, "gen_dotts.py")
    merge_script = os.path.join(SCRIPTS_DIR, "merge_dotts_lufs.py")
    if not os.path.isfile(gen_script):
        raise SystemExit(f"[error] 找不到生成脚本: {gen_script}")
    if not os.path.isfile(merge_script):
        raise SystemExit(f"[error] 找不到拼接脚本: {merge_script}")

    texts = list_texts(text_dir)
    pending = []
    skipped = []
    for pos, txt in enumerate(texts, 1):
        numbered, display = output_names_for_text(txt, pos)
        existing = None if args.force else find_existing_final(output_dir, numbered, display)
        if existing:
            skipped.append((txt, numbered, display, existing))
        else:
            pending.append((txt, numbered, display))
    if args.limit and args.limit > 0:
        pending = pending[:args.limit]

    print(f"文本: {len(texts)} 篇 | 跳过: {len(skipped)} | 待处理: {len(pending)} | 输出: {output_dir}", flush=True)
    if args.verbose or args.dry_run:
        for txt, numbered, display, existing in skipped:
            print(f"  [skip] {os.path.basename(txt)} -> {os.path.basename(existing)}", flush=True)
        for i, (txt, numbered, display) in enumerate(pending, 1):
            print(f"  [{i}/{len(pending)}] {os.path.basename(txt)} -> {numbered}-lufs.wav", flush=True)

    if args.dry_run:
        print("[dry-run] 未执行生成或拼接。", flush=True)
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
    log_line(f"待处理: {len(pending)}，跳过: {len(skipped)}，transport={args.transport} "
             f"max_tokens={args.max_tokens} cache_slots={args.reference_cache_slots}")

    try:
        for i, (txt, numbered, display) in enumerate(pending, 1):
            stem = os.path.splitext(os.path.basename(txt))[0]
            work_case = os.path.join(work_root, stem)
            seg_dir = os.path.join(work_case, "segments")
            log_dir = os.path.join(work_case, "logs")
            os.makedirs(seg_dir, exist_ok=True)
            os.makedirs(log_dir, exist_ok=True)
            final_path = os.path.join(output_dir, f"{numbered}-lufs.wav")

            gen_log = os.path.join(log_dir, "gen.log")
            merge_log = os.path.join(log_dir, "merge.log")
            log_line("")
            log_line(f"===== [{i}/{len(pending)}] {os.path.basename(txt)} =====")
            log_line(f"分段目录: {seg_dir}")
            log_line(f"日志目录: {log_dir}")
            log_line(f"最终音频: {final_path}")
            if not args.verbose:
                emit_above(f"[文本 {i}/{len(pending)}] {os.path.basename(txt)}")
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
                    f"当前段 {seg_s:.0f}s | 当前文本 {text_s:.0f}s | {state['name']}"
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
                    m = re.search(r"总段数=(\d+)", t)
                    if m:
                        state["total_segs"] = int(m.group(1))
                    m = re.search(r"新建计划: (\d+) 段", t)
                    if m:
                        state["total_segs"] = int(m.group(1))
                    return
                if t.startswith("[missing]") or t.startswith("[server]"):
                    emit_above(t)
                    return
                m = re.match(r"^\[run (\d+)/(\d+) 段(\d+)\] 当前段已跑 (\d+)s", t)
                if m:
                    state["total_segs"] = int(m.group(2))
                    seg_no = int(m.group(3))
                    cur_s = float(m.group(4))
                    if state["seg"] != seg_no:
                        state["seg"] = seg_no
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
            t0 = time.time()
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
            ok_count += 1
            msg = (
                f"[OK] {os.path.basename(txt)} -> {os.path.basename(final_path)} "
                f"生成={time.time()-t0:.1f}s 拼接={time.time()-t1:.1f}s"
            )
            log_line(msg)
            if not args.verbose:
                final_dur = wav_duration_s(final_path)
                emit_above(
                    f"[文本完成] {os.path.basename(txt)} 时长={final_dur:.2f}s "
                    f"用时={time.time()-text_start_wall:.1f}s"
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
