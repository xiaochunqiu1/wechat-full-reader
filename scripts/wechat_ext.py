"""微信本地数据扩展查询（只读）：待回复检查 / 增强搜索，朋友圈在 moments_ext.py 里。

只读取使用者本人登录的微信在这台电脑上产生的数据，不发送消息，不改动微信的文件。

补 wechat-cli 上游没有的功能：
  pending     待回复检查：对方发完我没回、群里 @我 / 引用我 / @所有人、未接来电
  search-ext  增强搜索：能搜到压缩存储的内容、文件名、链接标题与摘要
              （上游 search 直接对库里的原始内容做匹配，压缩存储的长文本、文件名、链接标题都匹配不到）
  moments     朋友圈，实现在 moments_ext.py；技能包不带那个文件时，这个子命令只给出提示

用法（在 wechat-cli 目录下）：
  python wechat_ext.py pending --account 1 [--since 48h] [--pending-days 7]
  python wechat_ext.py search-ext "关键词" --account 1 [--chat 名称] [--type file|link|text|...] [--since 2026-11-01] [--limit 20]
  python wechat_ext.py moments --account 1 [--name 昵称] [--since 2026-11-01] [--until 2026-11-20] [--query 关键词] [--limit 30]
--format json|text（默认 json）；--account 1|2（默认 1）。
"""
import argparse, hashlib, json, os, re, sqlite3, sys, time
import xml.etree.ElementTree as ET
from datetime import datetime

import wx_boot  # noqa: E402  把工具还原到运行目录并加入模块搜索路径
import wechat_cli  # noqa: F401,E402  把运行依赖目录加进模块搜索路径，再导入第三方库
import zstandard as zstd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wechat_cli.core.context import AppContext
from wechat_cli.core.contacts import get_self_username, get_contact_names, get_group_members, resolve_username
from wechat_cli.core.messages import (MSG_TYPE_FILTERS, MSG_TYPE_NAMES, format_msg_type, parse_time_value, parse_time_range,
                                      _XML_UNSAFE_RE)

ACCOUNT_CONFIG = {"1": os.path.expanduser("~/.wechat-cli/config.json"),
                  "2": os.path.expanduser("~/.wechat-cli/config-wechat2.json")}
# 不算「有人在等我回」的会话：系统号；公众号/服务号发来的是单向通知，不算有人在等回复
NON_PERSON_PREFIX = ("gh_",)
NON_PERSON = {"brandsessionholder", "brandsessionholder", "newsapp", "weixin", "filehelper", "fmessage", "medianote", "floatbottle",
              "qmessage", "tmessage", "qqmail", "massivehelper", "weixinreminder", "officialaccounts", "subscribe_broadcast",
              "exmail_tool", "notifymessage", "wxfilehelper", "mphelper", "system"}
AT_MARK = "\u2005"          # 群消息里「@某人」后面跟的特殊分隔符
_dctx = zstd.ZstdDecompressor()
COLS = "local_id, local_type, create_time, real_sender_id, message_content, WCDB_CT_message_content"


# ---------- 基础 ----------

def _text(b):
    """库里的内容转成文本；兼容 zstd 压缩（有的 frame 不带内容长度，一次性解压会失败，这里用流式）"""
    if b is None:
        return ""
    if not isinstance(b, (bytes, bytearray)):
        return b
    b = bytes(b)
    if b[:4] == b"\x28\xb5\x2f\xfd":
        try:
            return _dctx.decompressobj().decompress(b).decode("utf-8", "replace")
        except Exception:
            return ""
    return b.decode("utf-8", "replace")


def _xml(s):
    if not s or _XML_UNSAFE_RE.search(s):
        return None
    try:
        return ET.fromstring(s)
    except ET.ParseError:
        return None


def _since(value, default_hours):
    """--since：支持 48h / 7d / YYYY-MM-DD[ HH:MM]，返回时间戳"""
    v = (value or "").strip()
    if not v:
        return int(time.time()) - default_hours * 3600
    m = re.fullmatch(r"(\d+)([hd])", v)
    if m:
        return int(time.time()) - int(m.group(1)) * (3600 if m.group(2) == "h" else 86400)
    return parse_time_value(v, "--since")


def _str(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _non_person(chat, biz):
    """系统号，或公众号/服务号登记表（biz_info）里的号；它们的会话是推送，不算「有人在等我回」"""
    return chat in NON_PERSON or chat.startswith(NON_PERSON_PREFIX) or chat in biz


def _call_status(s):
    m = re.search(r"<msg><!\[CDATA\[(.*?)\]\]></msg>", s, re.S)
    return (m.group(1).strip() if m else "")


def _courtesy(base, summary):
    """对方最后发的是纯表情或客套话：不算真正在等回复。语音、图片、文件等一律不算客套"""
    s = summary.strip()
    if base != 1:
        return False
    return bool(re.fullmatch(r"(\[[^\[\]]{1,8}\])+", s)) or (len(s) <= 3 and s in {"好", "好的", "好嘞", "嗯", "OK", "ok", "行", "收到", "谢谢", "感谢", "不客气"})


def _body(s):
    """群消息的发送者写在内容开头的「xxx:」前缀里；解析正文前先去掉，否则整段解析不了"""
    return s.split(":\n", 1)[1] if s[:1] != "<" and ":\n" in s else s


def _appmsg(s):
    """链接/文件类消息里的 标题、摘要、引用的原消息"""
    root = _xml(_body(s))
    app = root.find(".//appmsg") if root is not None else None
    if app is None:
        return "", "", "", ""
    ref = app.find(".//refermsg")
    ref_text = (ref.findtext("content") or "").strip() if ref is not None else ""
    try:
        app_type = int((app.findtext("type") or "0").strip() or 0)
    except ValueError:
        app_type = 0
    kind = {6: "file", 5: "link", 57: "quote", 33: "mini", 36: "mini", 44: "mini"}.get(app_type, "link")
    return ((app.findtext("title") or "").strip(), (app.findtext("des") or "").strip(), ref_text, kind)


def _summary(base, s):
    """一行可读摘要"""
    if base == 1:
        return re.sub(r"\s+", " ", re.sub(AT_MARK, "", s.split(":\n", 1)[-1])).strip()
    if base == 49:
        title, _, _, kind = _appmsg(s)
        return {"file": "[文件] ", "quote": "[引用] ", "mini": "[小程序] "}.get(kind, "[链接] ") + title
    if base == 50:
        m = re.search(r"<!\[CDATA\[(.*?)\]\]>", s, re.S)
        return "[通话] " + (m.group(1).strip() if m else "")
    return "[" + format_msg_type(base) + "]"


def _tables(conn):
    """[(表名, 该聊天 username)]；表名是 Msg_ + md5(username)"""
    id2u = {rid: _text(u) for rid, u in conn.execute("SELECT rowid, user_name FROM Name2Id")}
    by_hash = {"Msg_" + hashlib.md5(u.encode()).hexdigest(): u for u in id2u.values() if u}
    return id2u, [(_text(t), by_hash.get(_text(t), "")) for (t,) in
                  conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'").fetchall()]


# ---------- 朋友圈 ----------

def cmd_moments(app, a):
    """朋友圈功能的实现在 moments_ext.py 里；技能包不带那个文件时，这个子命令只给出提示。"""
    try:
        import moments_ext
    except ImportError:
        raise SystemExit("这个版本的技能不含朋友圈功能")
    moments_ext.cmd_moments(app, a)


# ---------- 待回复检查 ----------

def cmd_pending(app, a):
    since = _since(a.since, 48)
    p_since = int(time.time()) - a.pending_days * 86400
    me = get_self_username(app.db_dir, app.cache, app.decrypted_dir)
    if not me:
        raise SystemExit("无法确定本账号的 username；待回复检查需要知道「我是谁」")
    names = get_contact_names(app.cache, app.decrypted_dir)
    biz = set()
    cpath = app.cache.get(os.path.join("contact", "contact.db"))
    # 我可能被 @ 的名字：账号、通讯录里的显示名、昵称（names 是 {账号: 显示名}）
    my_nick = ""
    if cpath:
        try:
            c = sqlite3.connect(cpath)
            biz = {u for (u,) in c.execute("SELECT username FROM biz_info") if u}
            row = c.execute("SELECT nick_name FROM contact WHERE username = ?", (me,)).fetchone()
            my_nick = (row[0] or "") if row else ""
            c.close()
        except Exception:
            pass
    mine = {me, my_nick} | {n for u, n in names.items() if u == me}
    mine.discard("")
    member_cache = {}

    def called_in(group):
        """我在这个群里可能被 @ 的名字：全局昵称 + 我在该群的群昵称"""
        if group not in member_cache:
            s = set(mine)
            try:
                s |= {m["nick_name"] for m in get_group_members(group, app.cache, app.decrypted_dir)["members"]
                      if m["username"] == me and m["nick_name"]}
            except Exception:
                pass
            member_cache[group] = s
        return member_cache[group]

    def disp(u):
        return names.get(u, u)

    unreplied, mentions, calls = [], [], []
    for rel in app.msg_db_keys:
        path = app.cache.get(rel)
        if not path:
            continue
        conn = sqlite3.connect(path); conn.text_factory = bytes
        id2u, tables = _tables(conn)
        for t, chat in tables:
            if not chat or chat == me or _non_person(chat, biz):
                continue
            is_group = "@chatroom" in chat
            hit_all = 0
            for local_id, lt, ct, rs, mc, tag in conn.execute(f"SELECT {COLS} FROM [{t}] WHERE create_time >= ? ORDER BY create_time DESC", (since,)):
                base = lt & 0xFFFFFFFF
                s = _text(mc)
                sender_u = id2u.get(rs, "")
                if is_group and _body(s) != s:
                    sender_u = s.split(":\n", 1)[0]     # 群消息的发送者写在内容开头的「xxx:」前缀里
                if sender_u == me:
                    continue
                # 未接来电：对方打来、我没接（文案是「对方已取消」「未应答」）；已接听、已通过的不算
                status = _call_status(s)
                if base == 50 and any(k in status for k in ("取消", "应答")):
                    calls.append({"chat": disp(chat), "time": ct, "time_str": _str(ct), "caller": disp(sender_u), "status": status})
                if not is_group:
                    continue
                if base == 1 and AT_MARK in s:
                    at = re.findall(r"@([^\u2005\n]+)\u2005", s.split(":\n", 1)[-1])
                    if "所有人" in at:
                        hit_all += 1
                        if hit_all > 2:       # @所有人 每群只列最新两条，免得刷屏
                            continue
                        kind = "@所有人"
                    elif set(at) & called_in(chat):
                        kind = "@我"
                    else:
                        continue
                elif base == 49 and "<refermsg" in s:
                    root = _xml(_body(s)); ref = root.find(".//refermsg") if root is not None else None
                    # fromusr 是被引用那条消息的发送者
                    if ref is None or not ((ref.findtext("fromusr") or "") == me or (ref.findtext("displayname") or "") in called_in(chat)):
                        continue
                    kind = "引用我"
                else:
                    continue
                mentions.append({"chat": disp(chat), "time": ct, "time_str": _str(ct), "sender": disp(sender_u), "kind": kind, "message": _summary(base, s)[:120]})
            if is_group:
                continue
            # 私聊：对方发完、我没回——最近一条有效消息是对方发的（系统提示和撤回不算发言）
            for row in conn.execute(f"SELECT {COLS} FROM [{t}] WHERE create_time >= ? ORDER BY create_time DESC LIMIT 50", (p_since,)):
                base = row[1] & 0xFFFFFFFF
                if base in (10000, 10002):
                    continue
                if id2u.get(row[3]) and id2u.get(row[3]) != me:
                    summary = _summary(base, _text(row[4]))[:120]
                    unreplied.append({"chat": disp(chat), "time": row[2], "time_str": _str(row[2]), "message": summary,
                                      "courtesy": _courtesy(base, summary)})
                break
        conn.close()
    unreplied.sort(key=lambda x: -x["time"]); mentions.sort(key=lambda x: -x["time"]); calls.sort(key=lambda x: -x["time"])
    data = {"account": a.account, "generated_at": _str(int(time.time())), "since": _str(since), "unreplied_days": a.pending_days,
            "counts": {"unreplied": len(unreplied), "mentions": len(mentions), "missed_calls": len(calls)},
            "unreplied": unreplied, "mentions": mentions, "missed_calls": calls}
    serious = [x for x in unreplied if not x["courtesy"]]
    if a.format == "text":
        L = ["待回复检查（微信%s）｜@我/引用我/未接来电 看 %s 之后｜私聊未回看 %d 天内" % (a.account, data["since"], a.pending_days), ""]
        L.append("【私聊：对方发完我没回】%d 个，其中对方最后发的是表情或客套话的 %d 个" % (len(unreplied), len(unreplied) - len(serious)))
        L += ["  %s  %s%s：%s" % (x["time_str"][5:], x["chat"], "（客套/表情）" if x["courtesy"] else "", x["message"][:70]) for x in unreplied]
        L.append("\n【群里 @我 / 引用我 / @所有人】%d 条" % len(mentions))
        L += ["  %s  %s｜%s｜%s：%s" % (x["time_str"][5:], x["chat"], x["kind"], x["sender"], x["message"][:50]) for x in mentions]
        L.append("\n【未接来电】%d 个" % len(calls))
        L += ["  %s  %s 打来（%s）" % (x["time_str"][5:], x["caller"], x["status"]) for x in calls]
        print("\n".join(L))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=1))


# ---------- 增强搜索 ----------

def cmd_search_ext(app, a):
    start, end = parse_time_range(a.since or "", a.end or "")
    kw = a.keyword.lower()
    names = get_contact_names(app.cache, app.decrypted_dir)
    me = get_self_username(app.db_dir, app.cache, app.decrypted_dir)
    chat_u = resolve_username(a.chat, app.cache, app.decrypted_dir) if a.chat else None
    if a.chat and not chat_u:
        raise SystemExit("找不到这个聊天对象: %s" % a.chat)
    tf = MSG_TYPE_FILTERS[a.type] if a.type else None
    dbs = list(app.msg_db_keys)      # 上游的匹配规则已把 biz_message_N.db（公众号/服务号消息）包含在内
    where, params = [], []
    if start is not None:
        where.append("create_time >= ?"); params.append(start)
    if end is not None:
        where.append("create_time <= ?"); params.append(end)
    if tf:
        where.append("(local_type & 0xFFFFFFFF) = ?"); params.append(tf[0])
        if len(tf) > 1:
            where.append("((local_type >> 32) & 0xFFFFFFFF) = ?"); params.append(tf[1])
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    hits, scanned, failures, t0 = [], 0, [], time.time()
    for rel in dbs:
        path = app.cache.get(rel)
        if not path:
            continue
        conn = sqlite3.connect(path); conn.text_factory = bytes
        id2u, tables = _tables(conn)
        for t, chat in tables:
            if chat_u and chat != chat_u:
                continue
            try:
                rows = conn.execute(f"SELECT {COLS} FROM [{t}] {where_sql} ORDER BY create_time DESC", params).fetchall()
            except Exception as e:
                failures.append("%s/%s: %s" % (rel, t, e)); continue
            for local_id, lt, ct, rs, mc, tag in rows:
                scanned += 1
                s = _text(mc); base = lt & 0xFFFFFFFF
                parts = [("正文", s)]
                if base == 49:
                    title, des, ref, _ = _appmsg(s)
                    parts += [("标题", title), ("摘要", des), ("引用的原消息", ref)]
                elif base == 50:
                    parts.append(("通话", _summary(base, s)))
                matched = [label for label, seg in parts if seg and kw in seg.lower()]
                if len(matched) > 1 and "正文" in matched:      # 链接/文件的原始内容里本身就含标题，只报更具体的那个
                    matched.remove("正文")
                if matched:
                    sender_u = id2u.get(rs, "")
                    if "@chatroom" in chat and _body(s) != s:
                        sender_u = s.split(":\n", 1)[0]       # 同 pending：群消息的发送者写在内容开头的前缀里
                    sender = "我" if sender_u == me else names.get(sender_u, sender_u)
                    hits.append({"time_str": _str(ct), "chat": names.get(chat, chat), "sender": sender, "type": format_msg_type(lt),
                                 "matched_in": matched, "summary": _summary(base, s)[:160], "db": os.path.basename(rel), "table": t, "local_id": local_id})
        conn.close()
    data = {"keyword": a.keyword, "scanned": scanned, "seconds": round(time.time() - t0, 1), "count": len(hits),
            "returned": min(len(hits), a.limit), "failures": failures, "hits": hits[:a.limit]}
    if a.format == "text":
        L = ["搜索「%s」：扫描 %d 条消息（%.1f 秒），命中 %d 条，显示 %d 条" % (a.keyword, scanned, data["seconds"], len(hits), data["returned"])]
        L += ["  %s  %s｜%s｜%s｜%s" % (x["time_str"], x["chat"], x["sender"], "/".join(x["matched_in"]), x["summary"][:70]) for x in hits[:a.limit]]
        print("\n".join(L))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=1))


# ---------- 命令行 ----------

def main():
    ap = argparse.ArgumentParser(description="微信本地数据扩展查询（只读）")
    common = argparse.ArgumentParser(add_help=False)          # 两个公共选项放在子命令后面
    common.add_argument("--account", default="1", choices=["1", "2"], help="微信账号，默认 1")
    common.add_argument("--format", default="json", choices=["json", "text"])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("moments", help="朋友圈", parents=[common])
    p.add_argument("--name"); p.add_argument("--query"); p.add_argument("--since"); p.add_argument("--until")
    p.add_argument("--limit", type=int, default=30)
    p = sub.add_parser("pending", help="待回复检查", parents=[common])
    p.add_argument("--since", help="48h / 7d / YYYY-MM-DD，默认 48h")
    p.add_argument("--pending-days", type=int, default=7, help="私聊「对方发完我没回」回看几天，默认 7")
    p = sub.add_parser("search-ext", help="增强搜索", parents=[common])
    p.add_argument("keyword"); p.add_argument("--chat"); p.add_argument("--since"); p.add_argument("--end")
    p.add_argument("--type", choices=MSG_TYPE_NAMES); p.add_argument("--limit", type=int, default=20)
    a = ap.parse_args()
    app = AppContext(ACCOUNT_CONFIG[a.account])
    {"moments": cmd_moments, "pending": cmd_pending, "search-ext": cmd_search_ext}[a.cmd](app, a)


if __name__ == "__main__":
    main()
