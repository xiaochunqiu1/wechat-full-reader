"""把装在工具目录旁 pydeps/ 里的第三方依赖加进模块搜索路径。

依赖不装进 Python 自身：WorkBuddy 升级会换掉内置 Python，装在里面的依赖会一起丢失。
"""
import os as _os
import sys as _sys

_DEPS = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))), "pydeps")
if _os.path.isdir(_DEPS) and _DEPS not in _sys.path:
    _sys.path.append(_DEPS)

try:
    import click  # noqa: F401
    import zstandard  # noqa: F401
    import Crypto  # noqa: F401
except ImportError:
    raise SystemExit(
        "微信工具缺少运行依赖 click / pycryptodome / zstandard，或依赖与当前 Python 版本不匹配。\n"
        "在技能的 scripts 目录下运行 python wx.py setup 安装运行依赖（安装位置：" + _DEPS + "）"
    )
