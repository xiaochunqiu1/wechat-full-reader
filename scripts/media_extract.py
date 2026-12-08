#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""media_extract.py - 微信本地媒体提取工具（图片dat解密 / 语音silk转wav / 媒体路径解析 / 归档）

用法:
  python media_extract.py decode-dat <dat文件> [-a 1|2] -o <输出图片路径>
      解密微信4.0 V2格式dat（AES-128-ECB + XOR）,WXGF自动经ffmpeg转PNG。
      解密编号自动从kvcomm statistic文件收集并逐个验证; 指定 -a 可只试单个账号。

  python media_extract.py decode-silk <silk文件> -o <输出wav路径>
      SILK_V3 转 WAV（调用 silk-tool/silk2wav.js）。

  python media_extract.py resolve-msg <account:1|2> <chat_username> <create_time>
      解析该时间(±2s)消息的媒体落盘路径。输出JSON:
      图片(原图dat/缩略图dat)、文件(路径)、视频(路径)、语音提示。

  python media_extract.py list-media <account:1|2> <chat_username> <since> [--limit 50]
      列出该聊天从 since 起的媒体消息(图片/语音/视频/文件/链接): 精确时间、发送者、媒体位置。
      聊天记录只显示到分钟, 而定位媒体需要精确到秒, 所以先用这条命令拿到每条消息的精确时间。

  python media_extract.py voice-export <account:1|2> <chat_username> <create_time> -o <wav路径>
      导出指定语音并转为WAV。

  python media_extract.py archive <account:1|2> <聊天对象名> <源文件>
      将已解出的文件归档到 <归档目录>/wechatN/{聊天对象}/ 下,
      文件名 = 源文件内容hash前8位+扩展名, 已存在同名文件跳过(不重复处理)。

账号配置: 账号1读 ~/.wechat-cli/config.json, 账号2读 ~/.wechat-cli/config-wechat2.json。
  账号标识(wxid)取自配置里 db_dir 上一级目录名去掉末尾的 _四位十六进制后缀。
  归档目录取配置里的 archive_dir, 没写则是配置文件所在目录下的 archive。
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wx_boot  # noqa: E402  把工具还原到运行目录并加入模块搜索路径
import wechat_cli  # noqa: F401,E402  把运行依赖目录加进模块搜索路径，再导入第三方库
import zstandard as zstd  # noqa: E402
from Crypto.Cipher import AES  # noqa: E402

from wechat_cli.core.config import load_config  # noqa: E402
from wechat_cli.core.contacts import get_contact_names  # noqa: E402
from wechat_cli.core.db_cache import DBCache  # noqa: E402

# ---- 常量 ----
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SILK_TOOL = os.path.join(wx_boot.TOOLS, "silk-tool")
KVCOMM_DIRS = [
    os.path.join(os.environ.get("APPDATA", ""), r"Tencent\xwechat\net\kvcomm"),
    os.path.join(os.environ.get("APPDATA", ""), r"Tencent\xwechat\net_1\kvcomm"),
    os.path.join(os.environ.get("APPDATA", ""), r"Tencent\xwechat\net_2\kvcomm"),
    os.path.join(os.environ.get("APPDATA", ""), r"Tencent\xwechat\net_3\kvcomm"),
    os.path.join(os.environ.get("APPDATA", ""), r"Tencent\xwechat\ilink\kvcomm"),
]

ACCOUNT_CONFIG = {"1": os.path.expanduser("~/.wechat-cli/config.json"),
                  "2": os.path.expanduser("~/.wechat-cli/config-wechat2.json")}


def _account(account):
    """账号1、账号2各用一份配置文件（与 wechat_ext.py 相同），从这里推出本工具要用的路径。"""
    cfg = load_config(ACCOUNT_CONFIG[account])
    data_dir = os.path.basename(os.path.dirname(cfg["db_dir"]))    # 形如 wxid_xxxxxxxx_210b
    return {
        "keys_file": cfg["keys_file"],
        "db_dir": cfg["db_dir"],
        "dir": os.path.dirname(cfg["db_dir"]),                     # 账号目录，图片/文件/视频都在它的 msg\ 下
        "wxid": re.sub(r"_[0-9A-Fa-f]{4}$", "", data_dir),
    }


def out_json(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def fail(msg):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    sys.exit(1)


# ---- 图片 dat 解密 ----

def _collect_codes():
    """从 kvcomm statistic 文件名收集全部候选 code。"""
    codes = set()
    for d in KVCOMM_DIRS:
        for f in glob.glob(os.path.join(d, "key_*.statistic")):
            m = re.match(r"key_(\d+)_", os.path.basename(f))
            if m:
                codes.add(int(m.group(1)))
    return sorted(codes)


def _decrypt_v2(data, code, wxid):
    """微信4.0 V2 dat: 15字节头 + AES-128-ECB段(aes_size+16, PKCS7) + XOR尾段。"""
    aes_size = struct.unpack("<I", data[6:10])[0]
    aes_key = hashlib.md5((str(code) + wxid).encode()).hexdigest()[:16].encode()
    xor_key = code & 0xFF
    seg = data[15:15 + aes_size + 16]
    if len(seg) < aes_size + 16:
        return None
    dec = AES.new(aes_key, AES.MODE_ECB).decrypt(seg)
    pad = dec[-1]
    if 0 < pad <= 16:
        dec = dec[:-pad]
    tail = bytes(b ^ xor_key for b in data[15 + aes_size + 16:])
    return dec + tail


def _decrypt_v1_xor(data):
    """旧版纯XOR: 用已知图片头逐字节猜key。"""
    for magic, name in [(b"\xff\xd8\xff", "jpg"), (b"\x89PNG", "png"), (b"GIF8", "gif")]:
        key = data[0] ^ magic[0]
        if all(data[i] ^ key == magic[i] for i in range(len(magic))):
            return bytes(b ^ key for b in data)
    return None


def _detect_format(b):
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:4] == b"\x89PNG":
        return "png"
    if b[:3] == b"GIF":
        return "gif"
    if b[:2] == b"BM":
        return "bmp"
    if b[:4] == b"wxgf":
        return "wxgf"
    return None


def _ffmpeg_exe():
    # 优先环境变量,其次 imageio_ffmpeg 自带二进制,最后 PATH
    if os.environ.get("FFMPEG_PATH") and os.path.exists(os.environ["FFMPEG_PATH"]):
        return os.environ["FFMPEG_PATH"]
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    return "ffmpeg"


def _wxgf_to_png(wxgf_data, out_path):
    """WXGF(微信私有格式,内含HEVC): 找起始码,ffmpeg取首帧转PNG。"""
    idx4 = wxgf_data.find(b"\x00\x00\x00\x01")
    idx3 = wxgf_data.find(b"\x00\x00\x01")
    start = -1
    if idx4 >= 0 and (idx3 < 0 or idx4 <= idx3):
        start = idx4
    elif idx3 >= 0:
        start = idx3
    if start < 0:
        return False, "wxgf中未找到HEVC起始码"
    hevc_path = out_path + ".hevc"
    with open(hevc_path, "wb") as f:
        f.write(wxgf_data[start:])
    exe = _ffmpeg_exe()
    if not (os.path.isfile(exe) or shutil.which(exe)):
        return False, "未找到ffmpeg: 请安装 imageio-ffmpeg, 或把 ffmpeg 加入 PATH"
    try:
        r = subprocess.run(
            [exe, "-y", "-loglevel", "error", "-f", "hevc",
             "-i", hevc_path, "-frames:v", "1", out_path],
            capture_output=True, timeout=30)
        if r.returncode == 0 and os.path.exists(out_path):
            os.remove(hevc_path)
            return True, None
        return False, "ffmpeg转码失败: " + r.stderr.decode("utf-8", "replace")[:200]
    finally:
        if os.path.exists(hevc_path) and os.path.exists(out_path):
            os.remove(hevc_path)


def decode_dat(dat_path, out_path=None, account=None):
    """解密dat。解密编号自动从kvcomm收集并逐个验证; account=None时对已配置的账号都试。"""
    data = open(dat_path, "rb").read()
    if len(data) < 32:
        return {"ok": False, "error": "文件过短"}

    magic = data[:4]
    tried = []
    plain = None
    if magic[:4] == b"\x07\x08\x56\x32" or data[:6] == b"\x07\x08\x56\x32\x08\x07":
        # V2: AES + XOR
        if account:
            accounts = [_account(account)]
        else:
            accounts = [_account(a) for a in ("1", "2") if os.path.exists(ACCOUNT_CONFIG[a])]
        # 候选code × 各账号wxid 逐个试，解出合法图片头的即为该账号的固定密钥
        combos = [(c, a["wxid"]) for c in _collect_codes() for a in accounts]
        for code, wxid in combos:
            if (code, wxid) in tried:
                continue
            tried.append((code, wxid))
            plain = _decrypt_v2(data, code, wxid)
            if plain and _detect_format(plain):
                break
            plain = None
    elif magic[:4] == b"\x07\x08\x56\x31" or data[:6] == b"\x07\x08\x56\x31\x08\x07":
        plain = _decrypt_v1_xor(data)
    else:
        # 无V头: 可能是明文图片或纯XOR
        if _detect_format(data):
            plain = data
        else:
            plain = _decrypt_v1_xor(data)

    if plain is None:
        return {"ok": False, "error": "解密失败(密钥候选共%d个均不匹配)" % len(tried)}

    fmt = _detect_format(plain)
    if not fmt:
        return {"ok": False, "error": "解密成功但格式未识别",
                "head": plain[:16].hex()}

    if out_path is None:
        out_path = os.path.splitext(dat_path)[0] + (".png" if fmt == "wxgf" else "." + fmt)
    else:
        # 扩展名与实际格式不符时纠正
        want_ext = ".png" if fmt == "wxgf" else "." + fmt
        if os.path.splitext(out_path)[1].lower() != want_ext:
            out_path = os.path.splitext(out_path)[0] + want_ext

    if fmt == "wxgf":
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        ok, err = _wxgf_to_png(plain, out_path)
        if not ok:
            return {"ok": False, "error": err}
        return {"ok": True, "format": "png", "from": "wxgf", "path": out_path,
                "size": os.path.getsize(out_path)}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(plain)
    return {"ok": True, "format": fmt, "path": out_path, "size": len(plain)}


# ---- SILK 语音 ----

def decode_silk(silk_path, wav_path):
    script = os.path.join(SILK_TOOL, "silk2wav.js")
    if not os.path.exists(script):
        return {"ok": False, "error": "silk2wav.js不存在: " + script}
    if shutil.which("node") is None:
        return {"ok": False, "error": "没有找到 node 命令。导出语音需要电脑上安装 Node.js"
                                      "（https://nodejs.org），不影响其他功能"}
    r = subprocess.run(["node", script, silk_path, wav_path],
                       capture_output=True, timeout=60)
    txt = (r.stdout or b"").decode("utf-8", "replace").strip()
    if r.returncode == 0 and txt:
        try:
            return json.loads(txt)
        except json.JSONDecodeError:
            pass
    return {"ok": False, "error": "silk解码失败: " + (txt or (r.stderr or b"").decode("utf-8", "replace")[:200])}


# ---- 数据库访问 ----

def _get_cache(account):
    acct = _account(account)
    with open(acct["keys_file"], encoding="utf-8") as f:
        keys = json.load(f)
    return acct, DBCache(keys, acct["db_dir"])


def _find_msg_table(cache, all_keys_json, chat_username):
    tname = "Msg_" + hashlib.md5(chat_username.encode()).hexdigest()
    results = []
    for k in all_keys_json:
        if not re.search(r"message_\d+\.db$", k):
            continue
        p = cache.get(k)
        if not p:
            continue
        conn = sqlite3.connect(p)
        try:
            hit = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (tname,)).fetchone()
            if hit:
                results.append((conn, tname))
            else:
                conn.close()
        except Exception:
            conn.close()
    return results


def _safe_name(name):
    return re.sub(r'[\\/:*?"<>|\r\n]', "_", name).strip() or "未命名"


def _resolve_msg(account, chat_username, create_time, ctx=None, exact=False):
    """解析指定时间消息的媒体路径。exact=True 时时间必须完全相等，否则允许 ±2 秒。"""
    acct, cache = ctx or _get_cache(account)
    keys = json.load(open(acct["keys_file"], encoding="utf-8"))
    ts = int(create_time)
    tables = _find_msg_table(cache, keys, chat_username)
    if not tables:
        fail("未找到聊天表: " + chat_username)
    from datetime import datetime
    dt = datetime.fromtimestamp(ts)
    month_dir = dt.strftime("%Y-%m")
    stamp = dt.strftime("%Y%m%d_%H%M%S")

    result = {"ok": True, "chat": chat_username, "create_time": ts, "media": None}
    for conn, tname in tables:
        rows = conn.execute(
            f"SELECT local_id, local_type, message_content, WCDB_CT_message_content, "
            f"packed_info_data, create_time "
            f"FROM [{tname}] WHERE create_time " + ("= ?" if exact else "BETWEEN ? AND ?") + " ORDER BY create_time",
            (ts,) if exact else (ts - 2, ts + 2)).fetchall()
        for local_id, ltype, content, wcdb_ct, packed, ct in rows:
            base = ltype & 0xFFFFFFFF
            entry = {"local_id": local_id, "type": base,
                     "create_time": ct, "msg_time": datetime.fromtimestamp(ct).strftime("%Y-%m-%d %H:%M:%S")}
            # 从 packed_info_data 提取 32位hex hash (dat文件名)
            hashes = re.findall(rb"[0-9a-f]{32}", packed or b"")
            if base == 3:  # 图片
                attach_root = os.path.join(acct["dir"], "msg", "attach")
                chat_md5 = hashlib.md5(chat_username.encode()).hexdigest()
                img = None
                if hashes:
                    h = hashes[-1].decode()
                    for sub in [chat_md5] + [d for d in os.listdir(attach_root)
                                              if os.path.isdir(os.path.join(attach_root, d))] \
                            if os.path.isdir(attach_root) else []:
                        base_dir = os.path.join(attach_root, sub, month_dir, "Img")
                        if os.path.isdir(base_dir):
                            orig = os.path.join(base_dir, h + ".dat")
                            thumb = os.path.join(base_dir, h + "_t.dat")
                            if os.path.isfile(orig) or os.path.isfile(thumb):
                                img = {"hash": h,
                                       "orig": orig if os.path.isfile(orig) else None,
                                       "thumb": thumb if os.path.isfile(thumb) else None}
                                break
                entry["image"] = img or {"hash": hashes[-1].decode() if hashes else None,
                                         "orig": None, "thumb": None,
                                         "note": "本地未缓存(可用hash在hardlink库反查)"}
                result["media"] = entry
            elif base == 34:  # 语音
                entry["voice"] = {"hint": "用 voice-export 导出", "create_time": ct}
                result["media"] = entry
            elif base == 43:  # 视频
                video_info = {"paths": []}
                if hashes:
                    h = hashes[-1].decode()
                    for pat in [
                        os.path.join(acct["dir"], "msg", "attach", "*",
                                     month_dir, "Video", h + "*"),
                        os.path.join(acct["dir"], "msg", "video",
                                     month_dir, h + "*"),
                        os.path.join(acct["dir"], "msg", "video",
                                     month_dir, "*"),
                    ]:
                        video_info["paths"].extend(glob.glob(pat))
                entry["video"] = video_info
                result["media"] = entry
            elif base == 49:  # 链接/文件/小程序等
                import zstandard as zstd
                text = content
                if wcdb_ct == 4 and isinstance(content, bytes) and content[:4] == b"\x28\xb5\x2f\xfd":
                    # zstd frame 可能不带内容大小, 用流式解压
                    try:
                        text = zstd.ZstdDecompressor().decompressobj().decompress(content)
                    except Exception:
                        text = None
                if isinstance(text, bytes):
                    text = text.decode("utf-8", "replace")
                info = {"raw_len": len(text or "")}
                try:
                    import xml.etree.ElementTree as ET
                    # 群聊消息带 "wxid_xxx:\n" 发送者前缀, 截到XML起点
                    m = re.search(r"<\?xml|<msg", text or "")
                    safe = text[m.start():] if m else (text or "")
                    safe = re.sub(r"<!DOCTYPE|<!ENTITY", "", safe, flags=re.IGNORECASE)
                    root = ET.fromstring(safe)
                    appmsg = root.find(".//appmsg")
                    if appmsg is not None:
                        app_type = (appmsg.findtext("type") or "").strip()
                        info["app_type"] = app_type
                        info["title"] = (appmsg.findtext("title") or "").strip()
                        if app_type == "6":  # 文件
                            title = info["title"]
                            file_dir = os.path.join(acct["dir"], "msg", "file", month_dir)
                            found = None
                            if os.path.isdir(file_dir):
                                for f in os.listdir(file_dir):
                                    if f == title or title in f:
                                        found = os.path.join(file_dir, f)
                                        break
                            info["file"] = found
                        else:  # 链接/小程序
                            info["url"] = (root.findtext(".//url") or "").strip()
                            info["des"] = (root.findtext(".//des") or "").strip()
                    else:
                        info["note"] = "非appmsg结构"
                except Exception as e:
                    info["parse_error"] = str(e)[:120]
                entry["appmsg"] = info
                result["media"] = entry
            if result["media"]:
                break
        conn.close()
        if result["media"]:
            break
    if not result["media"]:
        result["note"] = "该时间点没有消息，或该消息不是媒体类型"
    return result


def resolve_msg(account, chat_username, create_time):
    out_json(_resolve_msg(account, chat_username, create_time))


def _group_sender(content):
    """群消息的发送者写在内容开头的「账号:」前缀里；内容可能是 zstd 压缩的。"""
    if not isinstance(content, (bytes, bytearray)):
        return None
    content = bytes(content)
    if content[:4] == b"\x28\xb5\x2f\xfd":
        try:
            content = zstd.ZstdDecompressor().decompressobj().decompress(content)
        except Exception:
            return None
    s = content.decode("utf-8", "replace")
    return s.split(":\n", 1)[0] if s[:1] != "<" and ":\n" in s else None


def list_media(account, chat_username, since, kinds=None, limit=50):
    """列出某个聊天从 since 起的媒体消息，给出精确时间和媒体位置。kinds 是要保留的类型，None 表示全部。"""
    ctx = _get_cache(account)
    keys = json.load(open(ctx[0]["keys_file"], encoding="utf-8"))
    tables = _find_msg_table(ctx[1], keys, chat_username)
    if not tables:
        fail("未找到聊天表: " + chat_username)
    names = get_contact_names(ctx[1], load_config(ACCOUNT_CONFIG[account])["decrypted_dir"])
    from datetime import datetime
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            ts = int(datetime.strptime(since, fmt).timestamp())
            break
        except ValueError:
            continue
    else:
        fail("时间格式应为 2026-12-06 或 2026-12-06 19:41")
    # 图片、语音、视频按消息类型判断；文件和链接等按 appmsg 的子类型判断
    kind_of = {3: "image", 34: "voice", 43: "video", 5: "link", 6: "file", 19: "chat-record", 57: "quote", 62: "pat"}
    items = []
    for conn, tname in tables:
        rows = conn.execute(
            f"SELECT create_time, message_content FROM [{tname}] "
            f"WHERE create_time >= ? AND (local_type & 0xFFFFFFFF) IN (3, 34, 43, 49) ORDER BY create_time",
            (ts,)).fetchall()
        for ct, content in rows:
            media = _resolve_msg(account, chat_username, ct, ctx, exact=True)["media"]
            if not media:
                continue
            appmsg = media.get("appmsg")
            sub = int(appmsg["app_type"]) if appmsg and str(appmsg.get("app_type", "")).isdigit() else media["type"]
            media["kind"] = kind_of.get(sub, "app")
            if kinds and media["kind"] not in kinds:
                continue
            sender = _group_sender(content)
            media["sender"] = names.get(sender, sender) if sender else None
            items.append(media)
        conn.close()
    out_json({"ok": True, "chat": chat_username, "count": len(items), "items": items[-limit:]})


def latest_media(account, since=None, kinds=None, limit=10):
    """在全部聊天里找出最新的几条媒体消息，按时间从新到旧排列。kinds 是要保留的类型，None 表示全部。"""
    ctx = _get_cache(account)
    keys = json.load(open(ctx[0]["keys_file"], encoding="utf-8"))
    names = get_contact_names(ctx[1], load_config(ACCOUNT_CONFIG[account])["decrypted_dir"])
    table_of = {"Msg_" + hashlib.md5(u.encode()).hexdigest(): u for u in names}
    ts = 0
    if since:
        from datetime import datetime
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                ts = int(datetime.strptime(since, fmt).timestamp())
                break
            except ValueError:
                continue
        else:
            fail("时间格式应为 2026-12-06 或 2026-12-06 19:41")
    # 图片、语音、视频按消息类型直接筛；文件、链接等要先取出消息再看 appmsg 的子类型
    types = set()
    if not kinds or "image" in kinds:
        types.add(3)
    if not kinds or "voice" in kinds:
        types.add(34)
    if not kinds or "video" in kinds:
        types.add(43)
    if not kinds or kinds & {"file", "link", "quote", "chat-record", "pat", "app"}:
        types.add(49)
    found = []
    for k in keys:
        if not re.search(r"message_\d+\.db$", k):
            continue
        p = ctx[1].get(k)
        if not p:
            continue
        conn = sqlite3.connect(p)
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'Msg_*'")]
            for t in tables:
                if t not in table_of:
                    continue
                rows = conn.execute(
                    f"SELECT create_time, message_content FROM [{t}] WHERE create_time >= ? "
                    f"AND (local_type & 0xFFFFFFFF) IN ({','.join(map(str, sorted(types)))}) "
                    f"ORDER BY create_time DESC LIMIT ?", (ts, limit)).fetchall()
                found.extend((ct, t, content) for ct, content in rows)
        finally:
            conn.close()
    found.sort(key=lambda x: -x[0])
    kind_of = {3: "image", 34: "voice", 43: "video", 5: "link", 6: "file", 19: "chat-record", 57: "quote", 62: "pat"}
    items = []
    for ct, t, content in found:
        if len(items) >= limit:
            break
        u = table_of[t]
        media = _resolve_msg(account, u, ct, ctx, exact=True)["media"]
        if not media:
            continue
        appmsg = media.get("appmsg")
        sub = int(appmsg["app_type"]) if appmsg and str(appmsg.get("app_type", "")).isdigit() else media["type"]
        media["kind"] = kind_of.get(sub, "app")
        if kinds and media["kind"] not in kinds:
            continue
        sender = _group_sender(content)
        media["sender"] = names.get(sender, sender) if sender else None
        media["chat"] = u
        media["chat_name"] = names.get(u, u)
        items.append(media)
    out_json({"ok": True, "account": account, "count": len(items), "items": items})


def voice_export(account, chat_username, create_time, wav_path):
    acct, cache = _get_cache(account)
    mp = cache.get("message\\media_0.db")
    if not mp:
        fail("media_0.db 解密失败")
    conn = sqlite3.connect(mp)
    try:
        name2id = {r[1]: r[0] for r in conn.execute("SELECT rowid, user_name FROM Name2Id")}
        chat_id = name2id.get(chat_username)
        if chat_id is None:
            # 群聊场景: chat_name_id 对应的可能是群id本身
            chat_id = name2id.get(chat_username)
            if chat_id is None:
                rows = conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall()
                fail("Name2Id中无此聊天对象, 现有%d条" % len(rows))
        ts = int(create_time)
        rows = conn.execute(
            "SELECT voice_data, create_time, local_id FROM VoiceInfo "
            "WHERE chat_name_id=? AND create_time BETWEEN ? AND ? ORDER BY create_time",
            (chat_id, ts - 2, ts + 2)).fetchall()
        if not rows:
            fail("VoiceInfo中未找到该时间语音(chat_id=%s)" % chat_id)
        vd, ct, local_id = rows[0]
        # silk可能是多段(data_index), 取全部段
        all_segs = conn.execute(
            "SELECT voice_data FROM VoiceInfo WHERE chat_name_id=? AND create_time=? ORDER BY data_index",
            (chat_id, ct)).fetchall()
        silk = b"".join(r[0] for r in all_segs)
        os.makedirs(os.path.dirname(os.path.abspath(wav_path)), exist_ok=True)
        tmp_silk = wav_path + ".silk"
        with open(tmp_silk, "wb") as f:
            f.write(silk)
        res = decode_silk(tmp_silk, wav_path)
        if os.path.exists(tmp_silk):
            os.remove(tmp_silk)
        if not res.get("ok"):
            fail(res.get("error", "silk解码失败"))
        out_json({"ok": True, "wav": wav_path, "duration_ms": res.get("duration_ms", 0),
                  "create_time": ct, "local_id": local_id})
    finally:
        conn.close()


def archive(account, chat_display, src_path):
    cfg = load_config(ACCOUNT_CONFIG[account])
    archive_root = cfg.get("archive_dir") or os.path.join(os.path.dirname(ACCOUNT_CONFIG[account]), "archive")
    dest_dir = os.path.join(archive_root, "wechat" + account, _safe_name(chat_display))
    os.makedirs(dest_dir, exist_ok=True)
    ext = os.path.splitext(src_path)[1] or ".bin"
    with open(src_path, "rb") as f:
        h = hashlib.md5(f.read()).hexdigest()[:8]
    dest = os.path.join(dest_dir, h + ext)
    if os.path.exists(dest):
        return {"ok": True, "path": dest, "dedup": True}
    import shutil
    shutil.copy2(src_path, dest)
    return {"ok": True, "path": dest, "dedup": False}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("decode-dat")
    p.add_argument("dat")
    p.add_argument("-o", "--out")
    p.add_argument("-a", "--account", choices=["1", "2"])

    p = sub.add_parser("decode-silk")
    p.add_argument("silk")
    p.add_argument("-o", "--out", required=True)

    p = sub.add_parser("resolve-msg")
    p.add_argument("account", choices=["1", "2"])
    p.add_argument("chat_username")
    p.add_argument("create_time")

    p = sub.add_parser("list-media")
    p.add_argument("account", choices=["1", "2"])
    p.add_argument("chat_username")
    p.add_argument("since", help="起始时间，如 2026-12-06 或 \"2026-12-06 19:41\"")
    p.add_argument("--kind", help="只要这些类型，逗号分隔：image,voice,video,file,link")
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("latest-media")
    p.add_argument("account", choices=["1", "2"])
    p.add_argument("--since", help="起始时间，如 2026-12-06；不写表示不限")
    p.add_argument("--kind", help="只要这些类型，逗号分隔：image,voice,video,file,link")
    p.add_argument("--limit", type=int, default=10)

    p = sub.add_parser("voice-export")
    p.add_argument("account", choices=["1", "2"])
    p.add_argument("chat_username")
    p.add_argument("create_time")
    p.add_argument("-o", "--out", required=True)

    p = sub.add_parser("archive")
    p.add_argument("account", choices=["1", "2"])
    p.add_argument("chat_display")
    p.add_argument("src")

    args = ap.parse_args()
    if args.cmd == "decode-dat":
        out_json(decode_dat(args.dat, args.out, args.account))
    elif args.cmd == "decode-silk":
        out_json(decode_silk(args.silk, args.out))
    elif args.cmd == "resolve-msg":
        resolve_msg(args.account, args.chat_username, args.create_time)
    elif args.cmd == "list-media":
        list_media(args.account, args.chat_username, args.since,
                   set(args.kind.split(",")) if args.kind else None, args.limit)
    elif args.cmd == "latest-media":
        latest_media(args.account, args.since, set(args.kind.split(",")) if args.kind else None, args.limit)
    elif args.cmd == "voice-export":
        voice_export(args.account, args.chat_username, args.create_time, args.out)
    elif args.cmd == "archive":
        out_json(archive(args.account, args.chat_display, args.src))


if __name__ == "__main__":
    main()
