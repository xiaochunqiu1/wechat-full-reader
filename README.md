<img src="assets/icon-512.png" alt="微信全量读取" width="120" align="right" />

# wechat-full-reader（微信全量读取）

这是一个 Agent 技能。装上之后，可以让 AI 助手读取这台电脑上你自己的微信数据，并把消息里的内容完整提取出来，不用再回到微信里一条条翻。

*English: An Agent Skill that reads your own local WeChat data on Windows and delivers the full content through your AI assistant.*

## 能做什么

- 查聊天记录、会话列表、联系人，按时间或关键词搜索，查看群成员和聊天统计，导出对话
- 把语音消息转成文字
- 把图片解密成可以查看的文件
- 找到消息里的文件和链接，定位视频在本机的缓存文件
- 读取订阅号的推送和文章全文
- 查看朋友圈，检查有哪些消息还没回、谁提到了你、有没有未接来电

## 和同类工具的区别

已有的微信读取方案多基于开源工具 wechat-cli。这个技能和它们的区别主要在三点：

- **工具随技能自带。** 需要的工具都打包在内，装好技能就能用，不用再另外寻找和安装命令行工具。
- **能处理文字以外的内容。** 图片解密、语音转文字、订阅号推送读取、朋友圈和待回复检查都包括在内。
- **密钥提取适配新版微信。** 微信 4.1 以后，wechat-cli 自带的密钥提取方法已经提取不到密钥。这个技能改用开源工具 wcdb-key-tool 提取，在微信 4.2.0.53 上验证可用。

## 适用环境

- Windows 10 或 11
- 微信 4.x，已登录并保持运行（在微信 4.2.0.53 上验证）
- Python 3.10 或更高版本（在 3.12 和 3.13 上验证过）。`python` 命令不可用时，把命令里的 `python` 换成 `py`
- 语音转文字需要电脑上有 Node.js，没有时不影响其他功能。AI 助手没有自带转写功能时，首次转写还要下载识别模型（约 460MB）

## 安装

1. 下载技能文件夹。从 [Releases](https://github.com/xiaochunqiu1/wechat-full-reader/releases) 下载 zip 并解压，得到 `wechat-full-reader` 文件夹；或者执行：

   ```bash
   git clone https://github.com/xiaochunqiu1/wechat-full-reader.git
   ```

   如果是在仓库首页点「Code → Download ZIP」下载的，解压后的文件夹名是 `wechat-full-reader-main`，先改名为 `wechat-full-reader`。文件夹名要和技能名一致。

2. 把 `wechat-full-reader` 文件夹放进你所用的 AI 助手的技能目录：

   | AI 助手 | 技能目录 |
   |---|---|
   | Codex | `~/.agents/skills/` |
   | Claude Code | `~/.claude/skills/` |
   | WorkBuddy | `~/.workbuddy/skills/`。也可以在技能页通过「添加技能 → 上传技能」选择 zip，上传没有成功时改用手动放入的方式 |

   其他支持 Agent Skills 格式的 AI 助手，放进它文档里写明的技能目录即可。

3. 新开一个对话。Codex 和 Claude Code 会自动识别新放的技能，WorkBuddy 需要重新打开。

## 第一次使用

对 AI 助手说：

> 读取我的微信最近的消息

AI 助手会按技能里的说明完成首次配置：安装运行依赖、找到微信数据目录、提取数据库密钥、写入配置。配置只需要做一次，之后直接提问即可，例如：

- 微信最近 24 小时有什么需要我回复和办理的
- 把某某最近发来的语音转成文字
- 看看某个人今天发来的图片是什么内容
- 最近的公众号文章有哪些

首次配置时提取密钥需要微信处于登录状态。个别电脑上这一步需要用管理员身份运行 AI 助手，遇到时 AI 助手会提示你。

## 隐私说明

- 所有读取都在本机完成，不向微信发送任何请求。技能自带的脚本不向其他服务器发送数据。
- 读出的内容会交给你正在使用的 AI 来阅读和整理，这一点和让 AI 处理其他本地资料相同。
- 这个技能只读取数据，不发送消息，不修改或删除微信的数据文件。
- 提取出的数据库密钥保存在你电脑的 `~/.wechat-cli/keys/` 下。密钥等同于你微信聊天记录的访问权限，不要外传。
- 查询时解密出的数据库副本保存在系统临时文件夹的 `wechat_cli_cache` 目录里，之后再次查询会直接复用。这些副本是明文，不再使用时可以删除这个文件夹。
- 解密出来的图片、语音和导出的聊天内容都属于你的私人数据。

## 目录结构

```text
wechat-full-reader/
├── SKILL.md               技能说明，AI 按它执行
├── scripts/               入口脚本和随技能自带的工具源码
│   ├── wx.py              查询入口，也负责安装运行依赖
│   ├── key_tool.py        提取数据库密钥
│   ├── media_extract.py   图片解密、语音导出、媒体定位、归档
│   ├── transcribe.py      本地语音转文字
│   ├── wechat_ext.py      待回复检查、增强搜索，以及朋友圈功能的入口
│   ├── moments_ext.py     朋友圈
│   ├── sub_mem.py         订阅号推送读取
│   └── 其余文件           开源工具的源码，文件名里的 -- 表示原来的目录
├── references/            原理与排错参考
├── assets/                图标
├── LICENSE
└── THIRD-PARTY-NOTICES.md
```

首次使用后，技能目录下会多出一个 `.runtime/` 文件夹，存放还原出来的工具和下载的运行依赖，可以随时删除，之后会自动重建。

## 许可与第三方组件

本技能以 Apache License 2.0 发布。技能内包含以下开源组件，各自的许可声明保留在对应目录中：

| 组件 | 用途 | 许可 |
|---|---|---|
| [wechat-cli](https://github.com/huohuoer/wechat-cli) | 解密本地数据库并查询 | Apache-2.0 |
| [wcdb-key-tool](https://github.com/TANGandXUE/wcdb-key-tool) | 提取数据库密钥 | MIT |
| [silk-wasm](https://www.npmjs.com/package/silk-wasm) | 语音解码 | MIT |

详见 `THIRD-PARTY-NOTICES.md`。

## 已知限制

- 只支持 Windows。
- 最多配置两个微信账号。
- 没有点开过的图片只有缩略图，没有点开或下载过的视频和文件不在本机。
- 订阅号推送只存在于微信程序的内存里，会被微信回收。工具会保存每次读到的推送，但保存是从第一次使用才开始。
- 微信升级后，订阅号推送的读取方式可能需要跟着更新。
