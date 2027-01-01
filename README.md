# 基于audio.cpp-vulkan与 DotTTS 模型的有声书生成与拼接工具包

本工具包用 [audio.cpp原仓库的镜像](https://modelscope.cn/models/audio-cpp/audio.cpp-gguf/tree/master/DotTTS-SOAR-GGUF) 中下载的 DotTTS-SOAR-q8_0 与高于但不包括 [v0.9.10-preview](https://github.com/0xShug0/audio.cpp/releases/tag/v0.9.10-preview) 版本的audio.cpp-vulkan 将文本切成分段音频，拼接为最终 WAV，再按需统一响度和合成视频。实测 RX6600 可跑,大概20秒的音频生成时间是50-60秒左右.


**仅测试过这个 Dots-tts-SOAR 模型与高于但不包括 [v0.9.10-preview](https://github.com/0xShug0/audio.cpp/releases/tag/v0.9.10-preview) 的vulkan版本.**

**其他环境没试过,换模型的话,应该只要改改参数就能用.**

release中不包含模型文件,需单独下载.  

需要额外准备的有:模型文件,参考音频与参考文本.

环境需要:Python3 , numpy .

可选:ffmpeg

当前(2026-12-29)的原版audio.cpp无法在不重新加载模型的情况下批量处理音频(显存占用释放有问题导致爆显存).如果不用本release包的话,务必用高于0.9.10-preview的版本

## 目录结构

```text
根文件夹\
  audio.cpp工具\              # audio.cpp 可执行文件、DLL、model_specs、tools（不含模型）
  models\                     # 模型目录（不随包附带，需自行放置）
    DotTTS-SOAR-GGUF      
      dots-tts-soar-q8_0.gguf
  文本文件夹\                 # 待生成文本（当前为示例 txt）
  参考文件夹\                 # 参考音频与参考文本,已有文件只做为示例
  输出文件夹\                 # 最终音频与 _work 中间文件
  gen_dotts.py                # 分段生成脚本
  merge_dotts_lufs.py         # 拼接脚本（numpy 逐段 K加权 LUFS 均衡，不做尖峰清洗）
  normalize_audio.py          # 整篇 loudnorm 响度归一化脚本
  make_video.py               # 静态图 + 已归一化音频合成 MP4 脚本
  batch_dots.py               # 批量自动生成+拼接脚本
  批量总脚本.bat              # 双击入口
  README.md
  gen_dotts说明.txt
  merge_dotts_lufs说明.txt
  normalize_audio说明.txt
  batch_dots说明.txt
```

## 环境要求

- 64 位 Windows；
- 支持 Vulkan 的显卡驱动（`vulkan-1.dll` 由显卡驱动提供）；
- `audio.cpp工具` 已包含程序所需 VC++ 运行库和 ggml DLL，无需再安装 VC 运行库；
- ~~audio.cpp要用我的,原仓库的会爆显存.~~
- Python 3；
- `numpy`（拼接脚本的逐段 K加权 LUFS/峰值测量/裁剪需要，可执行 `pip install numpy`）；
- 模型文件（需自行下载放到 `models\DotTTS-SOAR-GGUF\dots-tts-soar-q8_0.gguf`，或运行时用 `--model` 指定）；
- `ffmpeg`：默认批量流程（含调响度）以及 `--video-only` 时需要；只单独运行 gen/merge 生成拼接 WAV 不要求 ffmpeg；
- `ffprobe`：`make_video.py` / `--video-only` 获取音频时长时需要（随 ffmpeg 一起安装）。

## 快速开始

0. 放好参考音频和参考文本(建议10秒左右,当前已有参考文件只做示例占位,无实际功能),根据实际名字修改在batch_dots.py里的几个DEFAULT参数,或作为参数直接放到总脚本里.

1. 确认模型在：
   ```text
   打包\models\DotTTS-SOAR-GGUF\dots-tts-soar-q8_0.gguf
   ```
2. 将正式文本编好序号号放入 `文本文件夹`（当前为示例文本）；
3. 先查看将处理哪些文本：
   ```bat
   python batch_dots.py --dry-run
   ```
4. 运行全部缺失文本（默认流程：生成 → 拼接 → 调响度）：
   ```bat
   python batch_dots.py
   ```
   或直接双击 `批量总脚本.bat`。
5. 输出在 `输出文件夹` 根目录下：最终 WAV `*-lufs.wav` 和归一化音频 `*-lufs_normalized.m4a`。
6. 需要合成视频时，准备好图片后运行：
   ```bat
   python batch_dots.py --video-only --image "迷雾与山-720P.png"
   ```
   生成 `输出文件夹\<编号-名称>.mp4`；不会重新生成/拼接/归一化音频。

## 输出命名规则

最终音频文件名由文本文件名开头的编号补足 4 位，并加 `-lufs.wav`：

```text
01-示例.txt                    -> 0001-示例-lufs.wav
01-迷雾之子-卷一-楔子.txt      -> 0001-迷雾之子-卷一-楔子-lufs.wav
09-迷雾之子-卷一-第1章-第08节.txt -> 0009-迷雾之子-卷一-第1章-第08节-lufs.wav
40-迷雾之子-卷一-尾声.txt      -> 0040-迷雾之子-卷一-尾声-lufs.wav
```

兼容旧命名：如果输出目录已有有效的无编号 `<名称>-lufs.wav` 或 `<名称>.wav`，也会视为已完成并跳过。

## 中间文件结构

生成后自己听有没有问题,有问题就去_work里找出问题的文件,删掉,并删掉对应的拼接后的音频文件.然后重跑.

没有问题的话记得删掉中间文件.

```text
输出文件夹  
  0001-示例-lufs.wav
  _work    
    01-示例      
      segments\      # 分段短音频、plan.json、运行汇总
      logs\          # server 日志、失败日志
    logs      batch_YYYYMMDD_HHMMSS.log
```

## 常用参数

### batch_dots.py

```bat
python batch_dots.py --dry-run
python batch_dots.py --limit 1
python batch_dots.py --continue-on-error
python batch_dots.py --force
```

- `--dry-run`：只列出每篇将执行的阶段（完整流程/仅归一化/跳过），不生成不修改；
- `--limit N`：只处理后 N 个缺失文本；
- `--continue-on-error`：某个文本失败后继续后续文本；
- `--force`：忽略已有归一化音频/最终 WAV/视频重新处理（已有有效分段仍会断点复用）；
- `--verbose`：显示脚本命令和子脚本完整终端输出（默认底部单行刷新当前段/文本耗时，详细输出保存在各文本 logs\gen.log、logs\merge.log、logs\normalize.log、logs\video.log）；
- `--video-only`：只批量调用 `make_video.py`，把已有 `*_lufs_normalized.m4a` 合成 `NNNN-名称.mp4`；
- `--image`：`--video-only` 使用的图片，默认 `迷雾与山-720P.png`；
- `--transport server|cli`：默认 `server`；
- `--max-tokens`：自动 max_tokens 上限，默认 256；
- `--reference-cache-slots`：默认 1。

### gen_dotts.py

- 默认通过 `audio.cpp工具udiocpp_server.exe` 常驻逐段生成；
- 支持 `--transport cli` 回退到逐段 CLI；
- 每段实际 `max_tokens = min(cap, prompt_patches + max(24, ceil(字数*1.9)))`，
  其中 `prompt_patches = ceil(参考音频时长/0.16)`（当前参考约 71）；
- 已完成分段和 `plan.json` 可用于断点续跑。

### merge_dotts_lufs.py

- 默认段内间隔 0.36s、段间间隔 1.0s；
- 最终音频开头和结尾各加 2.0s 静音；
- 淡入淡出 10ms，首尾裁剪 -55dB 静音；
- 拼接前逐段 K加权 BS.1770 integrated LUFS 统一：默认目标 `-22.8 LUFS`；
- true peak 上限 `-1.0 dBTP`（4x 局部插值测量，超限则降低该段增益）；
- 逐段只应用线性增益，不做压缩/EQ/降噪/局部限幅；
- 已暂时移除尖峰清洗；不做整篇 LUFS 统一；
- 拼接输出 WAV 后，由 `normalize_audio.py` 用 ffmpeg loudnorm 做整篇最终 `-14 LUFS` 归一化；
- 输出文件名仍为 `*-lufs.wav`；
- 需要 Python + numpy，不需要 ffmpeg；没有 ffmpeg 时 `batch_dots.py` 会自动跳过归一化但保留此逐段均衡拼接结果。

### normalize_audio.py

两遍 `loudnorm` 把整篇音频统一到目标响度并输出 AAC m4a：

```bat
python normalize_audio.py --audio "输出文件夹\0002-迷雾之子-卷一-第1章-第01节-lufs.wav"
python normalize_audio.py --audio 输入.wav --output 输出_normalized.m4a --target-i -14 --target-tp -1 --target-lra 11
```

默认目标：`I=-14 LUFS / TP=-1 dBTP / LRA=11 LU`，48k，AAC 128k。

### make_video.py

把静态图片和**已经归一化好的 m4a** 合成 H.265 MP4（音频直接 copy，不再调响度）：

```bat
python make_video.py --image 迷雾与山-720P.png --audio 输入_normalized.m4a --output out.mp4
```

默认音频名 `0002-迷雾之子-卷一-第1章-第01节-lufs_normalized.m4a`，默认输出 `output_hevc_001fps.mp4`。

推荐完整流程：

```text
gen → merge（WAV，numpy 逐段统一到 -22.8 LUFS）
    → normalize_audio.py（整篇 -14 LUFS，输出 m4a）
    → make_video.py（静态图 + m4a → mp4）
```

## 注意事项

- 模型未随包附带，必须放到 `models\DotTTS-SOAR-GGUF\` 或使用 `--model` 指定；
- 没有 Vulkan 驱动时默认后端不能运行；
- 当前 `输出文件夹` 中已有示例测试输出，实际生成时可按需清理。

更多细节见根目录三个 `*说明.txt`。
