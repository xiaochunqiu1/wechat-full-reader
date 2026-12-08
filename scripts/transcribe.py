#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地语音转文字（离线识别，音频不出本机）。

用法:
  python transcribe.py <音频文件> [--model small] [--language zh] [--model-dir <目录>]

依赖 faster-whisper，安装命令见 SKILL.md「语音转文字」。首次使用会下载识别模型，
默认存到运行目录下的 models/（运行目录的确定方式见 wx_boot.py），之后离线可用。
"""
import argparse
import importlib.util
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wx_boot  # noqa: E402  把工具还原到运行目录并加入模块搜索路径
import wechat_cli  # noqa: F401,E402  把运行依赖目录加进模块搜索路径

OFFICIAL = "https://huggingface.co"
MIRROR = "https://hf-mirror.com"
DOWNLOAD_TIMEOUT = 3 * 60 * 60     # 联网下载或补齐识别模型时，最多等待的秒数
STALL_TIMEOUT = 180                # 模型文件夹的大小连续这么多秒没有增长，就认为下载停滞了


def _reachable(url):
    try:
        urllib.request.urlopen(url, timeout=8)
        return True
    except Exception:
        return False


def _folder_size(path):
    total = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _load(a, offline):
    from faster_whisper import WhisperModel
    return WhisperModel(a.model, device="cpu", compute_type="int8", download_root=a.model_dir,
                        local_files_only=offline)


def _supervise(a, endpoint):
    """让子进程从 endpoint 下载识别模型，本进程盯着进度。返回 (是否成功, 失败原因)。

    下载放在子进程里做，是因为下载地址必须在识别库加载之前指定，同一个进程里改了不生效；
    这样做之后，发现下载停滞也可以直接结束子进程，换一个地址重来。
    """
    env = dict(os.environ, HF_ENDPOINT=endpoint)
    child = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), a.audio, "--model", a.model, "--language", a.language,
         "--model-dir", a.model_dir, "--download-only"], env=env)
    started = time.time()
    last, grew_at = _folder_size(a.model_dir), started
    while True:
        try:
            code = child.wait(timeout=10)
            return code == 0, ("" if code == 0 else "下载没有完成，原因见上面的报错")
        except subprocess.TimeoutExpired:
            pass
        now = time.time()
        if now - started >= DOWNLOAD_TIMEOUT:
            child.kill()
            child.wait()
            return False, "下载用时超过 %d 小时" % (DOWNLOAD_TIMEOUT // 3600)
        size = _folder_size(a.model_dir)
        if size > last:
            last, grew_at = size, now
        elif now - grew_at >= STALL_TIMEOUT:
            child.kill()
            child.wait()
            return False, "下载停滞，%d 分钟内没有收到新的数据" % (STALL_TIMEOUT // 60)


def _download(a, repo_dir):
    """下载或补齐识别模型。按顺序尝试下载地址，一个地址失败或停滞就换下一个。成功返回 0。"""
    if "HF_ENDPOINT" in os.environ:                 # 运行环境自己指定了下载地址时照用，不再切换
        endpoints = [os.environ["HF_ENDPOINT"]]
    elif _reachable(OFFICIAL):
        endpoints = [OFFICIAL, MIRROR]
    else:
        sys.stderr.write("官方下载地址连不上，改用国内镜像下载识别模型\n")
        endpoints = [MIRROR, OFFICIAL]
    errors = []
    for endpoint in endpoints:
        if not _reachable(endpoint):
            errors.append("连不上下载地址 " + endpoint)
            continue
        sys.stderr.write("开始下载识别模型，只需要下载这一次\n")
        ok, reason = _supervise(a, endpoint)
        if ok:
            return 0
        errors.append("%s：%s" % (endpoint, reason))
        sys.stderr.write("这个地址没有下载成功，换一个地址再试\n")
    sys.stderr.write("识别模型下载失败，请检查网络后重试。\n")
    for item in errors:
        sys.stderr.write("  " + item + "\n")
    if os.path.isdir(repo_dir):
        sys.stderr.write("模型可能没有下载完整，可以删除这个文件夹后重试: %s\n" % repo_dir)
    return 3


def load_wav_16k(path):
    """读取 WAV，转成单声道、16kHz 的采样值，交给识别库。"""
    import wave
    import numpy as np
    with wave.open(path, "rb") as w:
        frames, channels, width, rate = w.getnframes(), w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(frames)
    x = np.frombuffer(raw, dtype={1: "i1", 2: "<i2", 4: "<i4"}[width]).astype(np.float32)
    x = (x - 128) / 128 if width == 1 else x / (1 << (8 * width - 1))
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    if rate == 16000:
        return x
    # 变速重采样：在频域上截取或补零，等价于限带插值
    n_out = int(round(len(x) * 16000 / rate))
    spec = np.fft.rfft(x)
    out = np.zeros(n_out // 2 + 1, dtype=spec.dtype)
    keep = min(len(spec), len(out))
    out[:keep] = spec[:keep]
    if keep == len(out) and len(out) < len(spec):
        out[-1] = 0
    return (np.fft.irfft(out, n_out) * (n_out / len(x))).astype(np.float32)


def main():
    ap = argparse.ArgumentParser(description="本地语音转文字")
    ap.add_argument("audio", help="音频文件，如 voice-export 导出的 WAV")
    ap.add_argument("--model", default="small",
                    help="识别模型：tiny、base、small、medium、large-v3，越大越准也越慢，默认 small")
    ap.add_argument("--language", default="zh", help="语言，默认 zh（普通话），写 auto 为自动识别")
    ap.add_argument("--model-dir", default=os.path.join(wx_boot.TOOLS, "models"),
                    help="识别模型的存放目录，默认在运行目录下的 models/")
    ap.add_argument("--download-only", action="store_true", help=argparse.SUPPRESS)   # 内部使用
    a = ap.parse_args()
    if not os.path.isfile(a.audio):
        sys.stderr.write("找不到音频文件: %s\n" % a.audio)
        return 1
    if not a.audio.lower().endswith(".wav"):
        sys.stderr.write("只支持 WAV 格式的音频\n")
        return 1
    if importlib.util.find_spec("faster_whisper") is None:
        sys.stderr.write("缺少语音识别组件 faster-whisper，按 SKILL.md「语音转文字」一节的命令安装\n")
        return 2

    if a.download_only:                             # 子进程：只负责下载，出错时只报告原因，不打印整段报错
        try:
            _load(a, offline=False)
        except Exception as e:
            sys.stderr.write("下载出错了：%s\n" % str(e).strip()[:300])
            return 1
        return 0

    repo_dir = os.path.join(a.model_dir, "models--Systran--faster-whisper-" + a.model)
    model = None
    if os.path.isdir(repo_dir):                     # 模型已经在本地：先按离线方式加载，不联网
        try:
            model = _load(a, offline=True)
        except Exception:
            sys.stderr.write("本地的识别模型不完整，联网补齐\n")
    if model is None:
        code = _download(a, repo_dir)
        if code:
            return code
        try:
            model = _load(a, offline=True)
        except Exception as e:
            sys.stderr.write("识别模型加载失败：%s\n" % str(e).strip()[:300])
            sys.stderr.write("模型可能没有下载完整，可以删除这个文件夹后重试: %s\n" % repo_dir)
            return 3
    segments, _info = model.transcribe(load_wav_16k(a.audio), language=None if a.language == "auto" else a.language,
                                       beam_size=5, initial_prompt="以下是普通话的句子。")
    print("\n".join(s.text.strip() for s in segments if s.text.strip()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
