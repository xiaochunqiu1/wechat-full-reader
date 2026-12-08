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
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wx_boot  # noqa: E402  把工具还原到运行目录并加入模块搜索路径
import wechat_cli  # noqa: F401,E402  把运行依赖目录加进模块搜索路径

OFFICIAL = "https://huggingface.co"
MIRROR = "https://hf-mirror.com"


def _reachable(url):
    try:
        urllib.request.urlopen(url, timeout=8)
        return True
    except Exception:
        return False


DOWNLOAD_TIMEOUT = 30 * 60        # 联网下载或补齐识别模型时，最多等待的秒数


def _wait(func, seconds):
    """执行 func 并等待结果。超过 seconds 秒还没有结束时不再等待，直接报错。"""
    import threading

    box = {}

    def worker():
        try:
            box["result"] = func()
        except Exception as e:
            box["error"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise RuntimeError("等待超过 %d 分钟，网络可能太慢或中途断开" % (seconds // 60))
    if "error" in box:
        raise box["error"]
    return box["result"]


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

    from faster_whisper import WhisperModel

    def load(offline):
        return WhisperModel(a.model, device="cpu", compute_type="int8", download_root=a.model_dir,
                            local_files_only=offline)

    repo_dir = os.path.join(a.model_dir, "models--Systran--faster-whisper-" + a.model)
    user_set = "HF_ENDPOINT" in os.environ        # 运行环境自己指定了下载地址时照用，不再切换
    try:
        model = None
        if os.path.isdir(repo_dir):
            try:
                model = load(True)
            except Exception:
                sys.stderr.write("本地的识别模型不完整，联网补齐\n")
        if model is None:
            endpoint = os.environ.get("HF_ENDPOINT")
            if endpoint is None:
                endpoint = OFFICIAL if _reachable(OFFICIAL) else MIRROR
                if endpoint == MIRROR:
                    sys.stderr.write("官方下载地址连不上，改用国内镜像下载识别模型\n")
                os.environ["HF_ENDPOINT"] = endpoint       # 必须在加载识别库之前设置
            if not _reachable(endpoint):
                raise RuntimeError("连不上下载地址 " + endpoint)
            model = _wait(lambda: load(False), DOWNLOAD_TIMEOUT)
    except Exception as e:
        if not user_set and "WX_TRANSCRIBE_RETRY" not in os.environ:
            # 这个地址没有成功：换另一个地址，在新进程里从头再试一次
            os.environ["HF_ENDPOINT"] = MIRROR if os.environ.get("HF_ENDPOINT") == OFFICIAL else OFFICIAL
            os.environ["WX_TRANSCRIBE_RETRY"] = "1"
            sys.exit(subprocess.call([sys.executable] + sys.argv))
        sys.stderr.write("识别模型加载失败，请检查网络后重试。\n  %s\n" % str(e).strip()[:300])
        if os.path.isdir(repo_dir):
            sys.stderr.write("模型可能没有下载完整，可以删除这个文件夹后重试: %s\n" % repo_dir)
        return 3
    segments, _info = model.transcribe(load_wav_16k(a.audio), language=None if a.language == "auto" else a.language,
                                       beam_size=5, initial_prompt="以下是普通话的句子。")
    print("\n".join(s.text.strip() for s in segments if s.text.strip()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
