"""订阅号推送读取器：只读读取微信 PC 主进程内存中的订阅号推送，并按链接抓取文章全文。

背景：微信 4.2.0.53 起（本机 2026-11-16 起）订阅号推送不再写入本地数据库 biz_message_0.db，
只存在于主进程内存中（微信启动后同步最近约 5 天）。服务号仍照常落库，走 wechat-cli 常规流程。

安全性：只调用 OpenProcess(QUERY_INFORMATION|VM_READ) + ReadProcessMemory。
不写入目标进程、不挂起、不操作界面、不向微信发送任何网络请求。

用法：
  python sub_mem.py latest --account <1|2|all> [--since YYYY-MM-DD] [--name 公众号名] [--json 输出.json]
  python sub_mem.py fulltext <文章链接> [--out 输出.md]
"""
import argparse, ctypes, ctypes.wintypes as wt, gzip, html as H, json, os, re, sqlite3, subprocess, sys, time, urllib.request
from collections import defaultdict

KEY_SRC = b'"sourceUsername":"gh_'
KEY_DETAIL = b'"detailInfo":{'
DEC = json.JSONDecoder(strict=False)
STR = lambda k: re.compile(('"%s":' % k).encode() + rb'"((?:[^"\\]|\\.)*)"')
NUM = lambda k: re.compile(('"%s":' % k).encode() + rb'"?(\d{9,13})"?')
R_SHOW = STR("showName"); R_UID = STR("uniqueId"); R_TIME = NUM("sortSeqTime")
R_CNT = re.compile(rb'"totalCnt":(\d+)'); R_APP = NUM("AppMsgId"); R_DT = NUM("DateTime")
DIRTY = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]')      # 标题里被其他内存数据覆盖的字符
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"


def _url_mid(url):
    """文章链接里的文章号 mid（一次群发各篇共用）；非公众号文章链接返回 None"""
    m = re.search(r'[?&]mid=(\d+)', url or "")
    return m.group(1) if m else None


def _art_key(url):
    """文章自身的唯一键：biz + mid。同一篇文章的所有副本（含残片）都归到这个键"""
    b = re.search(r'[?&]__biz=([^&]+)', url or ""); m = _url_mid(url)
    return (b.group(1), m) if b and m else (None, url)
ACCOUNT_CONFIG = {"1": os.path.expanduser("~/.wechat-cli/config.json"),
                  "2": os.path.expanduser("~/.wechat-cli/config-wechat2.json")}


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p), ("AllocationProtect", wt.DWORD),
                ("PartitionId", wt.WORD), ("RegionSize", ctypes.c_size_t), ("State", wt.DWORD), ("Protect", wt.DWORD), ("Type", wt.DWORD)]


# ---------- 进程与内存 ----------

def find_weixin_pids():
    """所有 Weixin.exe 主进程 PID（排除带 --type= 的子进程）"""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process -Filter \"Name='Weixin.exe'\" | ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }"],
                         capture_output=True, text=True, encoding="gbk", errors="replace").stdout
    return [int(line.split("|", 1)[0]) for line in out.splitlines() if "|" in line and "--type=" not in line]


def _regions(pid, needle):
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wt.HANDLE
    k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
    k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        raise OSError(f"OpenProcess failed pid={pid} err={k32.GetLastError()}")
    out = []; addr = 0; mbi = MBI()
    while addr < 0x7FFFFFFFFFFF and k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        size = mbi.RegionSize
        if mbi.State == 0x1000 and not (mbi.Protect & 0x101) and size <= 64 * 1024 * 1024:
            buf = ctypes.create_string_buffer(size); got = ctypes.c_size_t(0)
            if k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)) and got.value and needle in buf.raw[:got.value]:
                out.append((addr, buf.raw[:got.value]))
        addr += size
        if size == 0:
            break
    k32.CloseHandle(h)
    return out


def _is_escaped(data, i):
    n = 0; j = i - 1
    while j >= 0 and data[j] == 0x5C:
        n += 1; j -= 1
    return n % 2 == 1


def obj_start(data, pos):
    """从 pos 向前做括号回溯，返回包含 pos 的最内层对象起点；找不到返回 -1"""
    depth = 0; i = pos - 1; in_str = False; n = 0
    while i >= 0 and n < 60000:
        c = data[i]
        if c == 0x22 and not _is_escaped(data, i):
            in_str = not in_str
        elif not in_str:
            if c == 0x7D:
                depth += 1
            elif c == 0x7B:
                if depth == 0:
                    return i
                depth -= 1
        i -= 1; n += 1
    return -1


def obj_end(data, start):
    """从对象起点向后做括号配对，返回对象结束位置(闭区间下标)；失败返回 -1"""
    depth = 0; in_str = False; i = start; n = len(data)
    while i < n and i - start < 3_000_000:
        c = data[i]
        if c == 0x22 and not _is_escaped(data, i):
            in_str = not in_str
        elif not in_str:
            if c == 0x7B:
                depth += 1
            elif c == 0x7D:
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


# ---------- 解析 ----------

def _dec(b):
    try:
        return json.loads('"' + b.decode("utf-8", "replace") + '"')
    except Exception:
        return b.decode("utf-8", "replace")


def _last(rx, buf):
    ms = list(rx.finditer(buf))
    return ms[-1] if ms else None


def _num(m):
    return int(m.group(1)) if m else None


def parse_hit(data, hit_start, hit_end):
    """以一处 sourceUsername 命中为锚，解析其所属推送。返回 dict 或 None。

    内存中干净对象与被覆盖后的拼接残片并存，只有满足「头条详情块完整、且其后只隔着 showName 就到本公众号标识」
    才算可信(trusted)；不可信的记录一律丢弃，宁缺毋滥。
    """
    pre = data[max(0, hit_start - 60000): hit_start]
    gh = "gh_" + data[hit_end: hit_end + 24].split(b'"')[0].decode("ascii", "replace")
    o = {"username": gh, "trusted": False}
    i = pre.rfind(KEY_DETAIL)
    if i >= 0:
        try:
            body = pre[i + len(KEY_DETAIL) - 1:].decode("utf-8", "replace")
            d, end = DEC.raw_decode(body)          # end 是字符偏移，切 bytes 必须先转回字符
            gap = body[end:].encode("utf-8")
            mg = re.fullmatch(rb'\s*,\s*(?:"showName"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*)?\s*', gap)
            if isinstance(d, dict) and mg:
                o["trusted"] = True
                if mg.group(1):
                    o["showName"] = _dec(mg.group(1))
                o["title"] = d.get("Title") or d.get("ori_content") or None
                o["url"] = d.get("ContentUrl")
                o["digest"] = d.get("Digest")
                o["itemIndex"] = d.get("ItemIndex")
                head = pre[max(0, i - 600): i]
                o["appMsgId"] = _num(_last(R_APP, head)); o["dateTime"] = _num(_last(R_DT, head))
        except Exception:
            pass
    if not o["trusted"]:
        return None
    # 推送级字段只在本对象边界内取，否则时间会串到隔壁推送
    s = obj_start(data, hit_start); e = -1
    if s >= 0:
        e = obj_end(data, s)
    if e < 0:
        o["boundary_lost"] = True
        s = max(0, hit_start - 200); e = min(len(data), hit_end + 3000)
    post = data[hit_end: min(e + 1, hit_end + 6000)]
    near_pre = data[max(s, hit_start - 200): hit_start]
    m = _last(R_SHOW, near_pre) or _last(R_SHOW, post); o.setdefault("showName", _dec(m.group(1)) if m else None)
    m = _last(R_TIME, post);   o["sortSeqTime"] = _num(m)
    m = _last(R_UID, post);    o["uniqueId"] = _dec(m.group(1)) if m else None
    m = _last(R_CNT, post);    o["totalCnt"] = int(m.group(1)) if m else None
    # 归属校验(第二道)：文章号、身份号至少一个要与本篇文章链接里的文章号一致。
    # 内存里存在「文章详情 + 隔壁推送的身份/时间/篇数字段」拼成的错配残片，
    # 只靠详情块完整无法识别，会把别的推送的时间和篇数安到这篇头上。
    mid = _url_mid(o.get("url"))
    if mid:
        um = re.search(r'@(\d+)$', o.get("uniqueId") or "")
        by_head = str(o.get("appMsgId")) == mid
        by_uid = bool(um) and um.group(1) == mid
        o["appMsgId"] = int(mid)
        if by_head or by_uid:
            if o.get("uniqueId") and not by_uid:
                o["uniqueId"] = None            # 身份字段被邻居覆盖，不用
        else:
            o["mismatched"] = True               # 错配残片：推送级字段与公众号标识都不可信
            o["sortSeqTime"] = o["totalCnt"] = o["uniqueId"] = None
            o["boundary_lost"] = True
    return o


def _score(x):
    # 到达时间字段排在前面：完整副本带 sortSeqTime，只剩残片的副本只有发布时间 dateTime
    return (not x.get("mismatched"), bool(x.get("sortSeqTime")), not x.get("boundary_lost"), bool(x.get("url")),
            bool(x.get("title")) and len(x.get("title") or "") < 300, bool(x.get("showName")), bool(x.get("digest")))


def read_pid(pid):
    """读取一个微信主进程内存中的订阅号文章。

    每篇文章一个 key（公众号 + 文章编号）。内存中的副本会随时间被回收成残片：
    「文章详情块完整且紧贴公众号标识」即视为可信；到达时间字段可能已被覆盖，此时退回用文章发布时间。
    """
    items = {}
    for base, data in _regions(pid, KEY_SRC):
        for m in re.finditer(re.escape(KEY_SRC), data):
            try:
                o = parse_hit(data, m.start(), m.end())
            except Exception:
                continue
            if not o or not o.get("url"):
                continue
            if not o.get("sortSeqTime") and not o.get("appMsgId"):
                continue
            key = (o["username"], o.get("appMsgId") or o["sortSeqTime"])
            if key not in items or _score(o) > _score(items[key]):
                items[key] = o
    return list(items.values())


# ---------- 账号归属 ----------

def account_maps():
    """{账号: {'biz': {username}, 'nick': {username: 昵称}}}，取自各账号的 contact.db"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import wx_boot  # noqa: F401  把工具还原到运行目录并加入模块搜索路径
    from wechat_cli.core.db_cache import DBCache
    out = {}
    for acc, cfg_path in ACCOUNT_CONFIG.items():
        try:
            cfg = json.load(open(cfg_path, encoding="utf-8"))
            keys = json.load(open(cfg["keys_file"], encoding="utf-8"))
            conn = sqlite3.connect(DBCache(keys, cfg["db_dir"]).get(r"contact\contact.db"))
            nick = {u: n for u, n in conn.execute("SELECT username, nick_name FROM contact") if u and u.startswith("gh_") and n}
            biz = {u for (u,) in conn.execute("SELECT username FROM biz_info") if u}
            conn.close()
        except Exception:
            nick, biz = {}, set()
        out[acc] = {"biz": biz, "nick": nick}
    return out


def history_articles(pid, items=()):
    """内存中「公众号历史列表」响应里的完整篇目：{(公众号, 文章号): [同次群发的全部文章dict]}。

    订阅号 feed 结构里每条推送只带头条；次篇只存在于这个响应里，
    而它仅在客户端打开过该公众号的历史页时才留在内存中。
    items 用于响应里的公众号标识缺失时，按文章号反查归属。
    """
    owner = {}
    for o in items:
        if o.get("appMsgId"):
            owner.setdefault(str(o["appMsgId"]), o["username"])
    out = {}
    for base, data in _regions(pid, b'"MsgList":{"Msg":['):
        for m in re.finditer(re.escape(b'"MsgList":{"Msg":['), data):
            s = obj_start(data, m.start())
            if s < 0:
                continue
            e = obj_end(data, s)
            if e < 0:
                continue
            try:
                obj, _ = DEC.raw_decode(data[s:e + 1].decode("utf-8", "replace"))
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            gh = (obj.get("AccountInfo") or {}).get("UserName")
            ml = obj.get("MsgList"); msgs = ml.get("Msg") if isinstance(ml, dict) else []
            for mm in msgs or []:
                app = mm.get("AppMsg") if isinstance(mm, dict) else None
                if not isinstance(app, dict):
                    continue
                amid = (app.get("BaseInfo") or {}).get("AppMsgId")
                arts = [a for a in (app.get("DetailInfo") or []) if isinstance(a, dict) and a.get("ContentUrl")]
                if not amid or not arts:
                    continue
                g = gh if isinstance(gh, str) and gh.startswith("gh_") else owner.get(str(amid))
                if g:
                    out[(g, str(amid))] = sorted(arts, key=lambda a: a.get("ItemIndex") or 9)
    return out


def clean_title(title, url):
    """标题被其他内存数据覆盖时：截到首个脏字符；真标题被截断的，用文章页标题补全。

    只读文章页的前 64KB（标题在页头 meta 里），拿不到合法标题就返回干净前缀。
    """
    if not title:
        return title
    m = DIRTY.search(title)
    if not m:
        return title
    head = title[:m.start()].strip()
    if len(head) < 40 and url:
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=8)
            t = re.search(r'<meta property="og:title" content="([^"]*)"', r.read(65536).decode("utf-8", "replace"))
            if t and t.group(1).strip():               # 空标题不接受
                head = H.unescape(t.group(1)).strip()
        except Exception:
            pass
    return head


def read_all():
    """读取所有微信主进程，返回 [{账号, 推送行...}]"""
    maps = account_maps(); result = []
    for pid in find_weixin_pids():
        items = read_pid(pid)
        if not items:
            continue
        hist = history_articles(pid, items)
        # 同一篇文章按其自身链接去重（残片与干净副本归并），只留最完整的一份
        by_art = {}
        for o in items:
            k = _art_key(o["url"])
            if k not in by_art or _score(o) > _score(by_art[k]):
                by_art[k] = o
        items = list(by_art.values())
        users = {o["username"] for o in items}
        acc = max(maps, key=lambda a: len(users & maps[a]["biz"]))
        nick = maps[acc]["nick"]; rev_nick = {n: u for u, n in nick.items()}
        rows = []
        for o in items:
            if o.get("mismatched"):
                # 错配残片的公众号标识不可信，按昵称重新归属；认不出来就丢弃，不张冠李戴
                g = rev_nick.get(o.get("showName"))
                if not g:
                    continue
                o["username"] = g
            t = o.get("sortSeqTime") or o.get("dateTime") or 0
            t = t / 1000 if t > 1e11 else t
            title = re.sub(r"\s+", " ", clean_title(o.get("title"), o["url"]) or "").strip()
            if len(title) > 120:
                title = title[:120] + "…"
            r = {"pid": pid, "username": o["username"], "account": nick.get(o["username"]) or o.get("showName") or o["username"],
                 "time": int(t), "time_str": time.strftime('%Y-%m-%d %H:%M', time.localtime(t)),
                 "title": title or None, "url": o["url"], "digest": (o.get("digest") or "").strip()[:120],
                 "itemIndex": o.get("itemIndex"), "totalCnt": o.get("totalCnt"), "uniqueId": o.get("uniqueId")}
            full = hist.get((o["username"], str(o["appMsgId"]))) if o.get("appMsgId") else None
            if full and len(full) > 1:
                r["full"] = [{"title": re.sub(r"\s+", " ", a.get("Title") or "").strip() or None, "url": a["ContentUrl"],
                              "digest": (a.get("Digest") or "").strip()[:120], "itemIndex": a.get("ItemIndex")} for a in full]
            rows.append(r)
        # 同一次群发的多篇时间相近（约 2 分钟内），合并为一次推送，头条排前
        pushes = []
        for r in sorted(rows, key=lambda r: (-r["time"], r["itemIndex"] if r["itemIndex"] else 9)):
            if pushes and pushes[-1]["username"] == r["username"] and pushes[-1]["time"] - r["time"] <= 150:
                if all(a["url"] != r["url"] for a in pushes[-1]["articles"]):
                    pushes[-1]["articles"].append(r)
            else:
                pushes.append({**r, "articles": [r]})
        for p in pushes:
            # 历史列表响应里有同次群发的完整篇目时，用它替换只含头条的列表
            full = next((a["full"] for a in p["articles"] if a.get("full")), None)
            p.pop("full", None)
            if full:
                p["articles"] = full
            p["articleCount"] = len(p["articles"])
            p["totalCnt"] = p.get("totalCnt") or p["articleCount"]
        result.append({"wechat": acc, "pid": pid, "rows": pushes})
    return result


# ---------- 留存 ----------

STORE = os.path.expanduser("~/.wechat-cli/sub_mem_store.json")


def _richer(a, b):
    """同一篇推送的两份记录，返回更完整的一份（到达时间可靠 > 篇数 > 读到的篇目 > 标题长）"""
    rank = lambda p: (bool(p.get("uniqueId")), p.get("totalCnt") or 0, len(p.get("articles") or ()), len(p.get("title") or ""))
    return a if rank(a) >= rank(b) else b


def merge_store(result):
    """把本次读到的推送并入本地留存，返回「留存 ∪ 本次」。

    微信会不断回收进程内存里的推送副本，同一条这一刻读得到、过一会就没了。
    每次读取都留底，之后查到的就不会再变少；微信没在运行时也能查到留存里的。
    """
    try:
        store = json.load(open(STORE, encoding="utf-8"))
    except Exception:
        store = {}
    stamp = time.strftime('%Y-%m-%d %H:%M', time.localtime())
    for grp in result:
        for p in grp["rows"]:
            q = {k: v for k, v in p.items() if k != "pid"}
            q["articles"] = [{k: v for k, v in in_a.items() if k != "pid"} for in_a in p.get("articles", [])]
            q["wechat"] = grp["wechat"]
            key = "%s|%s|%s" % (grp["wechat"], p["username"], _url_mid(p["url"]) or p["url"])
            old = store.get(key)
            if old:
                q = _richer(q, old)
                q["first_seen"] = min(q.get("first_seen", stamp), old.get("first_seen", stamp))
            else:
                q["first_seen"] = stamp
            q["last_seen"] = stamp
            store[key] = q
    try:
        with open(STORE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False)
        os.replace(STORE + ".tmp", STORE)
    except Exception as e:
        print("留存写入失败，本次只输出内存里读到的:", e, file=sys.stderr)
        return result
    rows_by = {grp["wechat"]: [] for grp in result}
    for p in store.values():
        rows_by.setdefault(p["wechat"], []).append(p)
    return [{"wechat": w, "pid": next((g["pid"] for g in result if g["wechat"] == w), None),
             "rows": sorted(rows, key=lambda r: -r["time"])} for w, rows in rows_by.items()]


# ---------- 全文 ----------

def fulltext(url):
    """抓取公众号文章网页，返回 {title, account, text, images}。图片以 [图N] 占位，URL 列在 images 中。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    r = urllib.request.urlopen(req, timeout=30); raw = r.read()
    if r.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    s = raw.decode("utf-8", "replace")
    g = lambda p: H.unescape(re.search(p, s, re.S).group(1)).strip() if re.search(p, s, re.S) else None
    title = g(r'<meta property="og:title" content="([^"]*)"')
    account = g(r'id="js_name"[^>]*>\s*(.*?)\s*<')
    images = []

    def _img(m):
        u = re.search(r'data-src="([^"]+)"', m.group(0)) or re.search(r'src="(https?://[^"]+)"', m.group(0))
        if u:
            images.append(H.unescape(u.group(1)))
        return "\n[图%d]\n" % len(images) if u else ""

    m = re.search(r'<div[^>]*id="js_content"[^>]*>(.*?)</div>\s*(?:<script|<div id="js_tags"|<div class="rich_media_tool")', s, re.S) \
        or re.search(r'<div[^>]*id="js_content"[^>]*>(.*)', s, re.S)
    if m:
        body = re.sub(r'(?i)<(br|/p|/section|/h[1-6]|/li|/blockquote|/tr)[^>]*>', "\n", m.group(1))
        body = re.sub(r'(?i)<img[^>]*>', _img, body)
        body = H.unescape(re.sub(r"<[^>]+>", "", body))
        text = "\n".join(ln.strip() for ln in body.split("\n") if ln.strip())
        source = "正文"
    else:
        text = (g(r'<meta property="og:description" content="([^"]*)"') or "").replace("\\x0a", "\n")
        source = "页面元数据（该页正文由脚本动态渲染，脚本抓不到正文，内容为摘要）"
    return {"title": title, "account": re.sub(r"<[^>]+>", "", account).strip() if account else None,
            "text": text, "images": images, "source": source}


# ---------- 命令行 ----------

def main():
    ap = argparse.ArgumentParser(description="订阅号推送读取（只读微信进程内存）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("latest", help="列出订阅号推送")
    p1.add_argument("--account", default="all", choices=["1", "2", "all"], help="微信账号，默认全部")
    p1.add_argument("--since", help="起始日期 YYYY-MM-DD")
    p1.add_argument("--name", help="只看某个公众号（昵称，支持部分匹配）")
    p1.add_argument("--json", help="结果另存为 JSON 文件")
    p2 = sub.add_parser("fulltext", help="抓取文章全文")
    p2.add_argument("url"); p2.add_argument("--out", help="全文另存为 .md 文件")
    a = ap.parse_args()
    if a.cmd == "latest":
        result = [r for r in merge_store(read_all()) if a.account == "all" or r["wechat"] == a.account]
        total = 0
        for grp in result:
            rows = grp["rows"]
            if a.since: rows = [r for r in rows if r["time_str"] >= a.since]
            if a.name: rows = [r for r in rows if a.name in (r["account"] or "")]
            print(f"\n=== 微信{grp['wechat']}（{('进程 %s' % grp['pid']) if grp['pid'] else '本次未读到，来自留存'}）：{len(rows)} 次推送 ===")
            for r in rows:
                print(f"{r['time_str']} | {r['account']} | {r['title'] or '(无标题)'}" + (f" | 本次 {r['totalCnt']} 篇" if (r.get("totalCnt") or 1) > 1 else ""))
                for i, art in enumerate(r.get("articles", [r])):
                    tag = "" if i == 0 else f"   └ 次篇{i}: {art['title'] or ''}\n     "
                    print(f"    {tag}{art['url']}")
            total += len(rows)
        if not result: print("未找到微信主进程，或内存中没有可解析的订阅号推送。")
        print(f"\n合计 {total} 次推送")
        if a.json:
            json.dump(result, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1); print("已保存:", a.json)
    else:
        r = fulltext(a.url)
        head = f"# {r['title'] or ''}\n\n公众号：{r['account'] or '未知'}｜来源：{r['source']}｜正文 {len(r['text'])} 字｜图片 {len(r['images'])} 张\n\n原文：{a.url}\n\n---\n\n"
        md = head + r["text"] + ("\n\n---\n图片链接：\n" + "\n".join(f"[图{i+1}] {u}" for i, u in enumerate(r["images"])) if r["images"] else "")
        if a.out:
            open(a.out, "w", encoding="utf-8").write(md); print(f"已保存: {a.out}（正文 {len(r['text'])} 字，图片 {len(r['images'])} 张，来源：{r['source']}）")
        else:
            print(md)


if __name__ == "__main__":
    main()
