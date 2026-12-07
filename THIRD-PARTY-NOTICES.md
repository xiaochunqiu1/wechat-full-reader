# 第三方组件声明

本技能包含以下开源组件。它们的许可全文随技能一起分发。

为了满足技能包最多两层目录的要求，这些组件的源码以平铺的文件名放在 `scripts/` 下，文件名里的 `--` 对应原来的目录分隔，例如 `wechat-cli--wechat_cli--core--config.py` 对应 `wechat-cli/wechat_cli/core/config.py`。运行时由 `scripts/wx_boot.py` 还原成原来的目录结构。

## wechat-cli

- 来源：https://github.com/huohuoer/wechat-cli
- 用途：解密本地微信数据库，查询聊天记录、联系人、会话等
- 许可：Apache License 2.0
- 许可全文：`scripts/wechat-cli--LICENSE`
- 说明：该项目基于 wechat-decrypt（https://github.com/ylytdeng/wechat-decrypt）开发。本技能在其源码基础上只改了一处（`wechat_cli/__init__.py` 增加了运行依赖目录的自动加载），并在 `scripts/` 下加入了 `media_extract.py`、`wechat_ext.py`、`sub_mem.py`、`transcribe.py`、`test_wechat_ext.py` 五个脚本。

## wcdb-key-tool

- 来源：https://github.com/TANGandXUE/wcdb-key-tool
- 用途：从运行中的微信进程里提取数据库密钥
- 许可：MIT License
- 许可全文：`scripts/wcdb-key-tool--LICENSE`
- 使用的版本：commit `79f1b5b92e12c66aa281b4a60a3c478b5f547dfa`，未作修改

## silk-wasm

- 来源：https://www.npmjs.com/package/silk-wasm
- 用途：微信语音（SILK 格式）解码
- 许可：MIT License
- 许可全文：`scripts/silk-tool--node_modules--silk-wasm--LICENSE`
- 使用的版本：3.7.1，未作修改

## 运行时另行安装的组件

以下组件不随技能分发，由使用者在本机首次使用时通过 `python wx.py setup` 自行安装：

| 组件 | 用途 | 许可 |
|---|---|---|
| click | 查询工具运行依赖 | BSD-3-Clause |
| pycryptodome | 查询工具运行依赖 | BSD-2-Clause AND Unlicense AND MIT |
| zstandard | 查询工具运行依赖 | BSD-3-Clause |
| imageio-ffmpeg | 微信私有图片格式转 PNG，自带 ffmpeg 程序 | BSD-2-Clause |
| faster-whisper | 本地语音转文字，仅在没有自带转写工具时安装 | MIT |
