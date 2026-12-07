#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""密钥提取的入口，调用随技能自带的 wcdb-key-tool。

用法:
  python key_tool.py extract --db-dir "<账号的 db_storage 目录>" --output "<密钥文件>"

路径里的 ~ 会展开成用户目录；密钥文件所在的文件夹不存在时会自动创建。
"""
import os
import sys

import wx_boot  # noqa: F401  把工具还原到运行目录

args = [os.path.expanduser(a) for a in sys.argv[1:]]
if "--output" in args:
    out = args[args.index("--output") + 1]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
sys.argv = [sys.argv[0]] + args

sys.path.insert(0, os.path.join(wx_boot.TOOLS, "wcdb-key-tool"))
import wcdb_key_tool_windows  # noqa: E402

wcdb_key_tool_windows.main()
