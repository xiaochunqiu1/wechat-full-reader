#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""查询工具的入口。

用法:
  python wx.py doctor              检查运行环境：Python、运行依赖、Node.js、微信、数据目录、账号配置
  python wx.py setup               安装运行依赖，只做一次
  python wx.py setup --transcribe  额外安装本地语音转文字需要的组件
  python wx.py <查询子命令> ...
例如:
  python wx.py sessions --limit 20
  python wx.py history "联系人昵称" --limit 20
  python wx.py search "关键词"
"""
import glob
import importlib.util
import json
import os
import runpy
import shutil
import subprocess
import sys

import wx_boot  # noqa: F401  检查运行环境，把工具还原到运行目录并加入模块搜索路径

# （pip 里的包名，导入时用的名字）
PACKAGES = [("click", "click"), ("pycryptodome", "Crypto"), ("zstandard", "zstandard"),
            ("imageio-ffmpeg", "imageio_ffmpeg")]
TRANSCRIBE_PACKAGE = ("faster-whisper", "faster_whisper")
MIRROR = "https://mirrors.aliyun.com/pypi/simple"
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".wechat-cli")


def _missing(deps, names):
    """这些依赖里，哪些在当前 Python 下导入不了。Python 升级后旧的依赖目录还在，但导入会失败。"""
    code = ("import sys\nsys.path.insert(0, sys.argv[1])\n"
            "for name in sys.argv[2:]:\n    try:\n        __import__(name)\n    except Exception:\n        print(name)\n")
    if not os.path.isdir(deps):
        return list(names)
    r = subprocess.run([sys.executable, "-c", code, deps, *names], capture_output=True, text=True)
    return r.stdout.split()


def setup(transcribe):
    """安装运行依赖。先从国内镜像装，没有成功时改用官方下载源再试一次。"""
    want = PACKAGES + ([TRANSCRIBE_PACKAGE] if transcribe else [])
    deps = os.path.join(wx_boot.TOOLS, "pydeps")
    todo = [pkg for pkg, name in want if name in set(_missing(deps, [name for _, name in want]))]
    if not todo:
        print("运行依赖已经装好，位置: " + deps)
        return 0
    if importlib.util.find_spec("pip") is None:
        print("这台电脑的 Python 没有带 pip，先补装 pip")
        subprocess.call([sys.executable, "-m", "ensurepip", "--upgrade"])
    os.makedirs(deps, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir",
           "--upgrade", "--target", deps]
    for index in (MIRROR, None):
        if subprocess.call(cmd + ([] if index is None else ["--index-url", index]) + todo) == 0 \
                and not _missing(deps, [name for _, name in want]):
            print("运行依赖已装好，位置: " + deps)
            return 0
        if index is not None:
            print("从镜像站安装没有成功，改用官方下载源再试一次")
    print("运行依赖没有装上。请检查网络后重新运行，或者手动执行：")
    print("  " + subprocess.list2cmdline(cmd + todo))
    return 1


def _data_roots():
    """按 SKILL.md「找到微信数据目录」的规则，找出微信的数据根目录。"""
    config_dir = os.path.join(os.environ.get("APPDATA", ""), "Tencent", "xwechat", "config")
    names = glob.glob(os.path.join(config_dir, "*.ini")) if os.path.isdir(config_dir) else []
    roots = []
    for name in sorted(names):
        try:
            value = open(name, encoding="utf-8", errors="replace").read().strip()
        except OSError:
            continue
        if os.path.isabs(value) and os.path.isdir(value):
            root = value
        else:
            root = os.path.join(os.path.expanduser("~"), "Documents")
        if root not in roots:
            roots.append(root)
    return roots


def doctor():
    """逐项检查运行环境。只输出检查结果，不读取密钥和聊天内容。"""
    print("Python %d.%d.%d" % sys.version_info[:3])
    deps = os.path.join(wx_boot.TOOLS, "pydeps")
    missing = _missing(deps, [name for _, name in PACKAGES])
    print("运行依赖: " + ("已安装" if not missing else "未安装，运行 python wx.py setup"))
    node = shutil.which("node")
    if node:
        version = subprocess.run([node, "--version"], capture_output=True).stdout.decode("ascii", "replace").strip()
        print("Node.js: 已安装 " + version)
    else:
        print("Node.js: 未安装（只在导出语音时需要，不影响其他功能）")
    # tasklist 的输出不是 UTF-8 编码，这里按字节比较，不解码
    listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Weixin.exe"], capture_output=True)
    print("微信: " + ("正在运行" if b"Weixin.exe" in (listing.stdout or b"")
                    else "没有运行（提取密钥、读取订阅号推送之前要先打开并登录微信）"))
    roots = _data_roots()
    if not roots:
        print("微信数据目录: 没有找到（这台电脑上可能没有安装微信 4.x，或者还没有登录过）")
    for root in roots:
        print("微信数据根目录: " + root)
        for db_dir in sorted(glob.glob(os.path.join(root, "xwechat_files", "*", "db_storage"))):
            print("  账号目录: " + db_dir)
    for number, name in ((1, "config.json"), (2, "config-wechat2.json")):
        path = os.path.join(CONFIG_DIR, name)
        state = "未配置"
        if os.path.isfile(path):
            try:
                cfg = json.load(open(path, encoding="utf-8"))
                keys_file, db_dir = cfg.get("keys_file", ""), cfg.get("db_dir", "")
                if os.path.isfile(keys_file) and os.path.isdir(db_dir):
                    state = "已配置"
                else:
                    state = "配置文件已写入，但密钥文件或数据目录不存在，需要重新配置"
            except (OSError, ValueError):
                state = "配置文件读不出来，需要重新配置"
        print("账号 %d: %s（%s）" % (number, state, path))
    return 0


if len(sys.argv) > 1 and sys.argv[1] == "doctor":
    sys.exit(doctor())
if len(sys.argv) > 1 and sys.argv[1] == "setup":
    sys.exit(setup("--transcribe" in sys.argv[2:]))

runpy.run_module("wechat_cli.main", run_name="__main__")
