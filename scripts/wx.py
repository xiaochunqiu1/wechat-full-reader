#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""查询工具的入口。

用法:
  python wx.py setup                 安装运行依赖，只做一次
  python wx.py setup --transcribe    额外安装本地语音转文字需要的组件
  python wx.py <查询子命令> ...
例如:
  python wx.py sessions --limit 20
  python wx.py history "联系人昵称" --limit 20
  python wx.py search "关键词"
"""
import os
import runpy
import subprocess
import sys

import wx_boot  # noqa: F401  把工具还原到运行目录并加入模块搜索路径

PACKAGES = ["click", "pycryptodome", "zstandard", "imageio-ffmpeg"]
MIRROR = "https://mirrors.aliyun.com/pypi/simple"

if len(sys.argv) > 1 and sys.argv[1] == "setup":
    deps = os.path.join(wx_boot.TOOLS, "pydeps")
    os.makedirs(deps, exist_ok=True)
    extra = ["faster-whisper"] if "--transcribe" in sys.argv[2:] else []
    have = all(os.path.isdir(os.path.join(deps, p)) for p in ("click", "Crypto", "zstandard"))
    sys.exit(subprocess.call([
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--target", deps,
        "--index-url", MIRROR, "--trusted-host", "mirrors.aliyun.com", *([] if have else PACKAGES), *extra]))

runpy.run_module("wechat_cli.main", run_name="__main__")
