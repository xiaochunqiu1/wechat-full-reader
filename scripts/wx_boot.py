#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把技能包里平铺存放的工具源码还原成正常的目录结构。

开放平台要求技能包最多两层目录，所以工具的源码以平铺的方式放在 scripts/ 下，
文件名用「--」代替原来的目录分隔，例如
wechat-cli--wechat_cli--core--config.py 对应 wechat-cli/wechat_cli/core/config.py。

运行文件统一放在技能目录下的 .runtime/ 里：首次运行时把源码复制到这里，
运行依赖也装在这里。技能目录不可写时，改用用户目录下的 ~/.wechat-cli/tools/。
各入口脚本先 import wx_boot，再导入工具。两个工具的目录都会加入模块搜索路径。
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _runtime():
    """优先用技能目录下的 .runtime；写不进去时改用用户目录。"""
    local = os.path.join(os.path.dirname(HERE), ".runtime")
    try:
        os.makedirs(local, exist_ok=True)
        probe = os.path.join(local, ".write-test")
        with open(probe, "w"):
            pass
        os.remove(probe)
        return local
    except OSError:
        return os.path.join(os.path.expanduser("~"), ".wechat-cli", "tools")


TOOLS = _runtime()


def _target(flat):
    """把平铺的文件名还原成（顶层目录, 下面的相对路径）。"""
    parts = flat.split("--")
    return parts[0], "/".join(parts[1:])


def _same(a, b):
    """两个文件内容是否相同。"""
    import hashlib
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return hashlib.md5(fa.read()).digest() == hashlib.md5(fb.read()).digest()
    except OSError:
        return False


def prepare():
    """按需把源码复制到运行目录，再把两个工具的目录加入模块搜索路径。"""
    for flat in sorted(os.listdir(HERE)):
        if "--" not in flat or not os.path.isfile(os.path.join(HERE, flat)):
            continue
        top, rel = _target(flat)
        src = os.path.join(HERE, flat)
        dst = os.path.join(TOOLS, top, *rel.split("/"))
        if _same(src, dst):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst + ".tmp")
        os.replace(dst + ".tmp", dst)
    for tool in ("wechat-cli", "wcdb-key-tool"):      # 两个工具的目录都加入模块搜索路径
        path = os.path.join(TOOLS, tool)
        if path not in sys.path:
            sys.path.insert(0, path)


prepare()
