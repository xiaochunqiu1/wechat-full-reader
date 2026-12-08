#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""朋友圈读取（只读）：列出本机微信缓存里的朋友圈，包括作者、时间、文字、图片或视频、文章链接、评论和点赞。

朋友圈功能单独放在这个文件里，由 wechat_ext.py 的 moments 子命令调用。
技能包不带这个文件时，moments 子命令只给出提示。

用法:
  python wechat_ext.py moments --account 1 [--name 昵称] [--since 2026-11-01] [--until 2026-11-20] [--query 关键词] [--limit 30]
"""
import json
import os
import re
import sqlite3

import wechat_ext as X
from wechat_cli.core.contacts import get_contact_names
from wechat_cli.core.messages import parse_time_value


def cmd_moments(app, a):
    path = app.cache.get(os.path.join("sns", "sns.db"))
    if not path:
        raise SystemExit("无法解密 sns.db（朋友圈库）")
    names = get_contact_names(app.cache, app.decrypted_dir)
    since = parse_time_value(a.since, "--since") if a.since else None
    until = parse_time_value(a.until, "--until", is_end=True) if a.until else None
    conn = sqlite3.connect(path); conn.text_factory = bytes
    out = []
    for user, content in conn.execute("SELECT user_name, content FROM SnsTimeLine"):
        root = X._xml(X._text(content))
        tl = root.find(".//TimelineObject") if root is not None else None
        if tl is None:
            continue
        user = X._text(user); ct = int(tl.findtext("createTime") or 0)
        if (since and ct < since) or (until and ct > until):
            continue
        le = root.find(".//LocalExtraInfo")
        item = {"time": ct, "time_str": X._str(ct), "username": user,
                "author": (le.findtext("nickname") if le is not None else "") or names.get(user) or user,
                "text": (tl.findtext("contentDesc") or "").strip(), "images": [], "videos": [], "link": None}
        co = tl.find("ContentObject")
        if co is not None:
            url = (co.findtext("contentUrl") or "").strip()
            title = (co.findtext("title") or "").strip()
            if url and not title.startswith(("微信小视频", "当前微信版本不支持")):    # 视频类动态带的是占位标题，不算文章
                item["link"] = {"title": title, "desc": (co.findtext("description") or "").strip(), "url": url}
            for m in co.iter("media"):
                u = (m.findtext("url") or "").strip()
                if u:
                    item["videos" if (m.findtext("type") or "").strip() != "2" else "images"].append(u)
        if le is not None:
            def people(node):
                return [{"name": (u.findtext("nickname") or "").strip() or names.get(X._text(u.findtext("username")) or "") or X._text(u.findtext("username")),
                         "content": (u.findtext("content") or "").strip()} for u in node] if node is not None else []
            item["likes"] = [p["name"] for p in people(le.find("like_user_list"))]
            item["comments"] = [p for p in people(le.find("comment_user_list")) if p["content"]]
        out.append(item)
    conn.close()
    out.sort(key=lambda x: -x["time"])
    total = len(out)
    if a.name:
        out = [x for x in out if a.name in x["author"]]
    if a.query:
        out = [x for x in out if a.query in x["text"] or (x["link"] and (a.query in x["link"]["title"] or a.query in x["link"]["desc"]))]
    rows = out[:a.limit]
    if a.format == "text":
        lines = ["朋友圈：共 %d 条，符合条件 %d 条，显示 %d 条" % (total, len(out), len(rows))]
        for x in rows:
            tag = ""
            if x["images"]: tag += " [图片×%d]" % len(x["images"])
            if x["videos"]: tag += " [视频×%d]" % len(x["videos"])
            if x["link"]: tag += " [文章: %s]" % x["link"]["title"]
            lines.append("%s | %s | %s%s%s" % (x["time_str"], x["author"], re.sub(r"\s+", " ", x["text"])[:60], tag,
                         ("  💬%d" % len(x["comments"]) if x["comments"] else "") + ("  👍%d" % len(x["likes"]) if x["likes"] else "")))
        print("\n".join(lines))
    else:
        print(json.dumps({"total": total, "matched": len(out), "returned": len(rows), "items": rows}, ensure_ascii=False, indent=1))
