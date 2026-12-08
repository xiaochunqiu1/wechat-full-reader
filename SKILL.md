---
name: wechat-full-reader
description: "读取用户本人电脑上自己登录的微信的本地数据，并把内容完整交付：文字、语音转文字、解密后的图片、文件、链接、订阅号推送、朋友圈、待回复检查，工具随技能自带。全程只读：不发送任何消息，不修改或删除微信的文件，不影响聊天里的其他人；技能自带的脚本都在本机运行，不向其他服务器发送数据。用户提到微信或 WeChat 的聊天记录、消息、联系人、会话、未读、语音、图片、搜聊天、最近消息、朋友圈、待回复、谁@我、漏看、漏回、未接来电、群成员、群统计、收藏、搜文件名、搜链接标题、公众号、订阅号、公众号文章时使用。不要改用即时通讯类的连接器或云服务代替。Reads the user's own local WeChat data on Windows (chats, voice messages, images, files, official account pushes) and delivers the full content."
license: Apache-2.0
compatibility: "Requires Windows 10 or later with WeChat 4.x installed and logged in, Python 3.10+, and Node.js for voice export. Tested with WeChat 4.2.0.53."
metadata:
  author: "笑春秋"
  version: "1.0.0"
---

# 微信全量读取（wechat-full-reader）

## 用途

读取用户本人电脑上、由用户自己登录的微信所产生的本地数据，交付**提取完整的信息**：文字、语音（转成文字）、图片（解密后可查看）、文件、链接、视频、订阅号推送。不要用「有一条语音 / 有张图片」这类占位答复交付，那等于让用户自己回去打开微信看。

全程只读：不发送任何消息，不修改或删除微信的文件。技能自带的脚本都在本机运行，不向其他服务器发送数据；读出的内容交给当前处理任务的 AI 来阅读和整理。只处理用户本人登录的微信，不用于读取他人的聊天数据。

## 路径约定

- `<SKILL_DIR>` 指本技能所在的目录，也就是包含 `SKILL.md` 的那一层（`scripts` 文件夹的上一级）。加载技能时环境会给出这个路径（通常标为 Base directory）；没有给出时，在 AI 助手的技能目录里找名为 `wechat-full-reader` 的文件夹。
- 脚本都在 `<SKILL_DIR>/scripts`，运行前先 `cd` 到这个目录。查询用 `python wx.py`，提取密钥用 `python key_tool.py`。
- 随技能自带的三个开源工具，源码平铺在 `scripts/` 下，文件名里的 `--` 对应原来的目录。脚本运行时会自动把它们还原到技能目录下的 `.runtime/` 文件夹，不用手动处理。运行依赖和识别模型也都放在这个文件夹里，它可以随时删除，删除后会自动重建。技能目录无法写入时（例如技能由某个平台代为安装、目录只读），运行文件改放 `~/.wechat-cli/tools/`。
- 用户目录下的 `~/.wechat-cli/`（即 `C:\Users\<用户名>\.wechat-cli\`）存放配置、密钥和归档，Windows 路径是 `%USERPROFILE%\.wechat-cli\`。
- 查询工具解密后的数据库副本保存在系统临时文件夹的 `wechat_cli_cache` 目录里，是明文，属于用户的隐私数据。
- 账号1 用 `~/.wechat-cli/config.json`，账号2 用 `~/.wechat-cli/config-wechat2.json`。下文账号参数 `-a 1` / `--account 1` 指定查账号1，`2` 指定查账号2。

## 首次使用：安装与配置

按顺序做。已经在用的机器从第 2 步开始，验证通过就直接进入「日常查询」。

下文的 `python` 指 Python 3.10 或更高版本。`python` 命令不存在时换成 `py`；两个命令都没有时，请用户先安装 Python（安装时勾选 pip），然后停下。

开始前先检查环境。下面的命令会逐项说明 Python 版本、运行依赖、Node.js、微信是否在运行、数据目录在哪里、哪些账号已经配置，不读取密钥和聊天内容：

```bash
cd "<SKILL_DIR>/scripts"
python wx.py doctor
```

「微信」一项不是正在运行，或者找不到微信数据目录时，请用户先打开微信并登录。电脑上没有安装微信时，告诉用户需要先安装，然后停下，不要继续往下做。

### 1. 安装运行依赖

依赖装在技能目录下的 `.runtime/pydeps`，不要装进 AI 助手自带的 Python：它升级时会换掉自带的 Python，装在里面的依赖会一起丢失。工具启动时会自动加载这个目录。

```bash
cd "<SKILL_DIR>/scripts"
python wx.py setup
```

验证：

```bash
python wx.py --version
```

如果提示「微信工具缺少运行依赖」，说明依赖没装上或与当前 Python 版本不匹配，重新执行 `python wx.py setup`。有些 AI 助手在命令失败时会附带「被安全策略拦截」之类的提示。先看输出里程序自己的报错：有报错就是程序自身失败，照常排查。

### 2. 判断是否已经配置

```bash
cd "<SKILL_DIR>/scripts"
python wx.py sessions --limit 5
```

能输出真实会话，说明已经配置好，跳过第 3 到 5 步。如果提示运行 `wechat-cli init`，说明这台电脑还没配置，继续往下做，不要运行 `init`。

### 3. 找到微信数据目录

微信的数据目录是 `<数据根目录>\xwechat_files\<账号目录>\db_storage`，一个账号一个 `db_storage`。按下面的顺序找：

1. 读 `%APPDATA%\Tencent\xwechat\config\` 下每个 `.ini` 文件的内容，内容是一个路径时，它就是数据根目录。
2. 内容是 `MyDocument:`，或写的路径不存在时，数据根目录是 `C:\Users\<用户名>\Documents`。
3. 还找不到，请用户打开微信的「设置 → 文件管理」查看存储位置，不要猜。

查看第 1 步里每个配置文件写的数据根目录：

```bash
python -c "import glob,os;d=os.path.join(os.environ['APPDATA'],'Tencent','xwechat','config');[print(os.path.basename(p),'->',open(p,encoding='utf-8',errors='replace').read().strip()) for p in glob.glob(os.path.join(d,'*.ini'))]"
```

列出某个数据根目录下的账号目录，把最后的参数换成上一步得到的数据根目录：

```bash
python -c "import glob,sys;[print(p) for p in glob.glob(sys.argv[1]+'/xwechat_files/*/db_storage')]" "<数据根目录>"
```

`MyDocument:` 这种情况两个上游工具的自动检测都识别不了，所以必须按上面的规则手动确定，再用 `--db-dir` 明确指定。

### 4. 提取密钥

微信必须处于登录并运行的状态。**只用 wcdb-key-tool 提取，不要运行 `wechat-cli init`**：它自带的提取方法在新版微信（4.1 及以后）上提取不到密钥，而且会覆盖用户目录下的配置文件。

存放密钥的文件夹不存在时会自动创建：

```bash
python "<SKILL_DIR>/scripts/key_tool.py" extract --db-dir "<账号的 db_storage 目录>" --output "~/.wechat-cli/keys/wechat1.json"
```

先直接运行。输出「找到 N 个数据库」，并且 `message`、`contact`、`session` 等核心库都是 OK，就成功了。个别不重要的库显示 MISSING 不影响使用。

如果输出里出现「无法打开进程」或提示以管理员身份运行，再请用户用管理员身份重新运行 AI 助手后重试。不要一开始就要求用户这么做。

第 3 步列出了几个账号目录，就说明这台电脑上登录过几个微信。第二个账号重复这一步，输出到 `~/.wechat-cli/keys/wechat2.json`。本技能最多支持两个账号。

### 5. 写配置并验证

创建 `~/.wechat-cli/config.json`。路径统一写正斜杠，避免反斜杠转义出错：

```json
{
  "db_dir": "<数据根目录>/xwechat_files/<账号目录>/db_storage",
  "keys_file": "C:/Users/<用户名>/.wechat-cli/keys/wechat1.json",
  "decrypted_dir": "C:/Users/<用户名>/.wechat-cli/decrypted/wechat1",
  "decoded_image_dir": "C:/Users/<用户名>/.wechat-cli/decoded_images/wechat1"
}
```

第二个账号另建 `~/.wechat-cli/config-wechat2.json`，`keys_file`、`decrypted_dir`、`decoded_image_dir` 末尾的 `wechat1` 换成 `wechat2`，两个账号各用各的目录。本技能的脚本支持两个账号。

解密出来的图片、语音默认归档到 `~/.wechat-cli/archive/wechat<账号>/`。想放到别的盘，在配置文件里加一行 `"archive_dir": "D:/某个目录"`。

验证：

```bash
cd "<SKILL_DIR>/scripts"
python wx.py sessions --limit 10
```

能输出真实联系人和最近消息就配置完成。

## 日常查询

```bash
cd "<SKILL_DIR>/scripts"

python wx.py sessions --limit 20                   # 最近会话
python wx.py history "联系人昵称" --limit 20        # 某人的消息
python wx.py history "群名" --start-time "2026-11-19" --end-time "2026-11-19"   # 按日期
python wx.py search "关键词"                       # 全局搜索
python wx.py contacts --query "联系人"              # 搜联系人
python wx.py members "群名"                        # 群成员
python wx.py stats "群名或联系人"                  # 消息总数、类型分布、发言排行
python wx.py export "群名" --format markdown --output 聊天.md   # 导出
python wx.py unread                               # 未读会话
python wx.py favorites                            # 收藏
python wx.py history "联系人" --type file          # 按类型过滤：text/image/voice/video/sticker/location/link/file/call/system
```

查账号2 时在子命令前加 `--config "C:/Users/<用户名>/.wechat-cli/config-wechat2.json"`。

先确定查哪些账号：用户点名了账号，就只查那个账号；没说明时，已配置的账号全部查一遍（只配置了账号1 的电脑就只查账号1）。多个账号的结果按账号分开列出，标明是哪个账号的；同一个联系人在两个账号里都有时，两边的内容都给出。同一个账号的命令连续做完再换下一个账号，切换账号后的第一次查询会慢一些。

## 媒体提取

```bash
cd "<SKILL_DIR>/scripts"

# 1. 在全部聊天里找最新的几条媒体消息。「最新的一条语音」「最近谁发了图片」这类问题用它，
#    不要逐个聊天去查，也不要自己写代码查数据库
python media_extract.py latest-media <1|2> [--kind voice] [--since 2026-12-01] [--limit 10]
#    输出按时间从新到旧排列，每条带有聊天、发送者、精确时间和媒体位置

# 2. 列出某个聊天从某天起的媒体消息：每条的精确时间、发送者、媒体位置
python media_extract.py list-media <1|2> <chat_username> "2026-12-06" [--kind image,voice] [--limit 50]
#    类型：image 图片、voice 语音、video 视频、file 文件、link 链接；
#          quote 引用回复、pat 拍一拍、chat-record 转发的聊天记录、app 其他

# 3. 解密图片（用前面给出的原图或缩略图的路径）
python media_extract.py decode-dat <dat路径> -a <1|2> -o <输出路径>

# 4. 导出语音并转成 WAV（用前面给出的 chat 和 create_time）
python media_extract.py voice-export <1|2> <chat_username> <create_time> -o <wav路径>

# 5. 归档解密出来的文件（按内容去重）
python media_extract.py archive <1|2> "<聊天对象名>" <源文件>
```

`<chat_username>` 是 `history` 或 `contacts` 输出里的 `username` 字段。聊天记录的输出只显示到分钟，而定位媒体需要精确到秒，所以提取媒体时先用 `list-media` 拿到每条消息的精确时间和文件位置，再做后面的步骤。

提取媒体一律以 `list-media` 给出的路径为准。上游命令 `history --media` 给出的图片路径不可靠，同一个聊天里的多张图会指向同一个缩略图。图片的解密编号由工具自动获取，不用人工查找。原图没有缓存时，改用 `list-media` 给出的缩略图路径解密，并告诉用户这是缩略图。

媒体文件在磁盘上的存放规则、图片解密编号的来历等原理见 @references/guide.md。

## 语音转文字

- 语音一律转成文字交付，不要只报告「有一条语音」。
- 按运行环境选择转写方式，优先用现成的：
  1. 当前 Agent 自带语音转写工具时，用它处理导出的 WAV（例如 WorkBuddy 的 AudioTranscribe）。
  2. 没有自带工具时，用技能自带的本地转写脚本。它在本机离线运行，依赖只装一次，首次运行会下载识别模型（约 460MB，存到 `.runtime/models/`）：

     ```bash
     python "<SKILL_DIR>/scripts/wx.py" setup --transcribe
     python "<SKILL_DIR>/scripts/transcribe.py" <wav路径>
     ```

     默认用 `small` 模型（约 460MB）。网速慢、下载太费时间时，可以加 `--model base`（约 145MB，识别准确度略低）；想更准可以加 `--model medium`（模型约 1.5GB，更慢）。下载停滞时脚本会自动换一个下载地址重试。
- 自带的转写工具如果按次消耗积分，运行前通常会弹出确认。用户拒绝时不要跳过这条语音：改用上面的本地转写脚本，并先告诉用户需要下载约 285MB 的组件和约 460MB 的识别模型，用户同意后再安装。
- 转写结果出现大量同音错字、不通顺的句子时，多半是方言（例如闽南语）。这时标注「疑似方言，转写仅供参考」，并附上 WAV 文件让用户直接听，不要装作转写准确。用户需要准确的文字时，可以建议在微信里右键这条语音选「转文字」，微信自带的识别对部分方言效果更好，再把结果贴回来。
- 语音解码需要电脑上有 Node.js。没有 `node` 命令时语音导出不可用，其余功能不受影响，如实告诉用户。

## 看图

- 回答综合问题时，用当前 Agent 的看图工具查看解密后的图片（例如 WorkBuddy 的 ViewImage）。主模型本身不支持看图时，看图工具通常会改用支持看图的模型给出文字描述，照样能读到图片内容；确实读不到时如实告诉用户，不要猜测图片内容，改为把图片文件发给用户。
- 用户点名要看某张图时，把解密后的图片文件原件发给用户。发文件只是文件操作，与模型能不能看图无关。
- 很长的图（约 2MB 以上）看图工具可能无法处理（例如 ViewImage 会报 Image too large），先缩小并分段另存，再逐段查看。

## 订阅号推送

先分清两种账号，查询方式不同，不要混用：

| 类型 | 是否写入本地数据库 | 查询方式 |
|---|---|---|
| 服务号（银行、运营商、问卷星、得到等） | 写入 | `history` |
| 订阅号（刘润、36氪这类） | 微信 4.2 起不写入 | 读微信进程内存，用 `sub_mem.py` |

用 `history` 查订阅号得到的是旧数据，不能当作最新推送。

```bash
cd "<SKILL_DIR>/scripts"

# 订阅号推送列表（--account 1|2|all，默认 all）
python sub_mem.py latest --account all --since 2026-11-20     # 某日期起的推送
python sub_mem.py latest --account all --name 刘润             # 只看某个号，支持部分匹配
python sub_mem.py latest --account all --json out.json        # 需要按号或按时间段统计时存 JSON 再筛

# 文章全文（正文存成 .md；文内 [图N] 对应文末图片链接）
python sub_mem.py fulltext "<文章链接>" --out 文章.md
```

- 用户说「公众号最新消息」「最近公众号文章」时，默认指订阅号，只走 `sub_mem.py`，不要把服务号混进结果。用户点名了某个服务号的名字，才用 `history` 单独查它。
- 「某段时间某号发了几篇」：用 `--json` 的结果按账号名和时间筛选。**推送次数**是该号的条目数，一次群发算一次；**文章篇数**是各条目 `totalCnt` 的和。`articles` 可能只有头条，不能拿它的长度当篇数。
- 「把全文发我」：对头条链接执行 `fulltext`。

下面这些限制不必每次都讲。结果明显偏少、查不到，或者用户追问原因时，才说明相关的那一条：

- 推送只存在于微信进程的内存里，会被微信不断回收，重启微信后基本清空，**没有固定的可回溯天数**。
- 工具每次读取都会把结果并入本地留存 `~/.wechat-cli/sub_mem_store.json`，查询结果是留存和当前内存的合并。读到过一次的之后都查得到，微信没开时也能查。留存从这台电脑第一次运行才开始积累，之前的查不到。
- 需要微信正在运行。
- 微信升级后内存结构可能变化。结果明显少于用户在微信里看到的数量时，如实说明读取可能已失效。

## 朋友圈、待回复检查、增强搜索

```bash
cd "<SKILL_DIR>/scripts"

# 朋友圈：作者、时间、文字、图片或视频、文章链接、评论、点赞
python wechat_ext.py moments --account 1 [--name 昵称] [--since 2026-11-01] [--until 2026-11-20] [--query 关键词] [--limit 30]

# 待回复检查（用户问「有什么要回复的」「谁@我」「有没有漏看」「有没有未接来电」时用，只看未读会漏掉大部分）
python wechat_ext.py pending --account 1 [--since 48h|7d|2026-11-01] [--pending-days 7]
#    unreplied：私聊里对方发完、用户还没回的（courtesy=true 表示对方最后发的是表情或客套话，可以后排）
#    mentions：群里 @用户、引用用户、@所有人（@所有人 每个群只列最新 2 条）
#    missed_calls：对方打来而用户没接的

# 增强搜索：能搜到压缩存储的内容、文件名、链接标题与摘要、被引用的原消息
python wechat_ext.py search-ext "关键词" --account 1 [--chat 名称] [--type file|link|text] [--since 2026-11-01] [--limit 20]
```

`--format json|text`，默认 json。`pending` 的结果是线索，不是结论，交付时按「需要回复 / 需要办理 / 仅需了解」分组，只引用判断所需的一两句。

改过 `wechat_ext.py` 之后运行 `python test_wechat_ext.py` 做回归。真实数据里有些情况样本很少，结果是 0 看不出问题，所以测试用构造的假消息逐个情况验证。

## 交付规则

先判断用户要的是什么：

| 用户的问题 | 交付方式 |
|---|---|
| 点名要看具体内容，如「最近 5 条消息」「某人最后发了什么」 | **发原件**：解密后的图片文件、语音转成的文字（疑似方言时附 WAV）、文件和视频原件、链接地址 |
| 问整体情况，如「今天有什么消息需要我关注和回复」 | **全部看完再回答**：读图、转写语音、归纳文件和链接，然后综合作答，不附原件，用户要再发 |

用户一次要处理大量内容时（例如「把这个月的语音都转成文字」），先报出数量，等用户确认范围再开始。

## 如实说明，不要猜测

| 情况 | 做法 |
|---|---|
| 图片、视频、文件在本地没有缓存（用户没点开过） | 明确说「原件没有缓存」。图片解密缩略图交付并注明是缩略图。不要编造内容 |
| 方言语音转写不准 | 标注疑似方言，附 WAV |
| 小程序的内部页面 | 只能拿到标题和描述，说明内部页面需要登录状态 |
| 订阅号推送查不到或偏少 | 说明推送只在内存里、留存从何时开始，不要猜测内容 |
| 最新的几条消息查不到 | 微信正在写入时会有一点延迟，重新查一次 |
| 用户想在语音功能上做更多但电脑没有 Node.js | 说明语音导出需要 Node.js，其余功能照常 |

## 安全规则

- 全程只在本机读取。不发送消息，不修改或删除微信数据目录里的任何文件。技能自带的脚本不向其他服务器发送数据。
- 密钥文件（`~/.wechat-cli/keys/` 下的 `.json`）是敏感信息：不外发，不上传网盘，不写进任何代码仓库或技能包。
- 导出的聊天内容、解密出的图片和语音、解密后的数据库副本都属于用户的隐私，只交付给用户本人。
- `sub_mem.py` 只读取微信进程的内存，不写入、不挂起进程、不操作微信界面、不向微信发送请求。保持只读，不要用界面自动化代替。
- 技能的脚本都以当前权限运行，自己不提升权限。提取密钥时如果 Windows 拒绝读取微信进程，才需要用户以管理员身份重新打开 AI 助手后重试；能直接运行成功就不要要求管理员权限。
