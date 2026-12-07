"""wechat_ext.py 的回归测试：待回复检查每个分支 + 群聊里按文件名搜索。

假消息只放临时库；真实的联系人库只读。运行：python test_wechat_ext.py
真实数据里有些分支样本很少，不能拿「结果是 0」当作没问题，所以用构造数据逐个分支验证。
"""
import contextlib, hashlib, io, json, os, sqlite3, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wechat_ext as X
from wechat_cli.core.contacts import get_contact_names

app = X.AppContext(X.ACCOUNT_CONFIG["1"])
me = X.get_self_username(app.db_dir, app.cache, app.decrypted_dir)
my_name = get_contact_names(app.cache, app.decrypted_dir).get(me, me)
FRIEND, GROUP, SYS, OTHER = "wxid_friend_test", "test_room@chatroom", "filehelper", "wxid_courtesy_test"
db = os.path.join(tempfile.mkdtemp(), "fake_message_0.db")
c = sqlite3.connect(db)
c.execute("CREATE TABLE Name2Id (user_name TEXT)")
c.execute("INSERT INTO Name2Id(rowid, user_name) VALUES (1,?),(2,?),(3,?),(4,?),(5,?)", (me, FRIEND, GROUP, OTHER, SYS))
def table(u): return "Msg_" + hashlib.md5(u.encode()).hexdigest()
COLS = "local_id INTEGER, local_type INTEGER, real_sender_id INTEGER, message_content BLOB, WCDB_CT_message_content INTEGER, create_time INTEGER"
now = int(time.time())
QUOTE = '<msg><appmsg><title>%s</title><type>57</type><refermsg><type>1</type><fromusr>%s</fromusr><displayname>%s</displayname><content>原话</content></refermsg></appmsg></msg>'
CALL = '<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg><msg><![CDATA[%s]]></msg></VoIPBubbleMsg></voipmsg>'
rows = {
    GROUP: [  # (local_id, 类型, 发送者id, 内容, 秒前, 期望)
        (1, 49, 2, FRIEND + ":\n" + (QUOTE % ("这是回复我的", me, my_name)), 3600, "引用我"),
        (2, 1, 2, FRIEND + ":\n@" + my_name + X.AT_MARK + " 在吗", 7200, "@我"),
        (3, 1, 2, FRIEND + ":\n@所有人" + X.AT_MARK + " 开会", 1800, "@所有人"),
        (4, 1, 2, FRIEND + ":\n@" + my_name + "亮亮" + X.AT_MARK + " 相似名字", 900, "不列"),
        (5, 49, 2, FRIEND + ":\n" + (QUOTE % ("引用别人的", "wxid_other", "别人")), 600, "不列"),
        (6, 49, 1, QUOTE % ("我引用自己", me, my_name), 300, "不列"),
        (7, 1, 1, "我说的话", 100, "不列"),
        (8, 49, 2, FRIEND + ":\n" + '<msg><appmsg><title>季度报告.pdf</title><type>6</type></appmsg></msg>', 500, "搜索用"),
    ],
    FRIEND: [  # 私聊：最后一条有效消息是对方发的 → 未回；撤回提示不算发言；未接来电；已接听不算
        (1, 1, 2, "在吗，方案看了吗", 3600, "未回"),
        (2, 10002, 0, "对方撤回了一条消息", 60, "忽略"),
        (3, 50, 2, CALL % "对方已取消", 7200, "未接来电"),
        (4, 50, 2, CALL % "已在其它设备接听", 9000, "不列"),
        (5, 50, 1, CALL % "对方无应答", 5000, "不列（是我打给对方的）"),
    ],
    OTHER: [(1, 1, 4, "好", 600, "未回但标客套")],
    SYS: [(1, 1, 5, "文件传输助手消息", 100, "不列（系统号）")],
}
for u, rs in rows.items():
    c.execute(f"CREATE TABLE [{table(u)}] ({COLS})")
    c.executemany(f"INSERT INTO [{table(u)}] VALUES (?,?,?,?,0,?)", [(a, b, s, d.encode("utf-8"), now - e) for a, b, s, d, e, _ in rs])
c.commit(); c.close()

orig_get = app.cache.get
app.cache.get = lambda rel: db if rel == "fake" else orig_get(rel)      # 只替换消息库；联系人库等仍读真实（只读）
app.msg_db_keys = ["fake"]

class A: account, since, pending_days, format = "1", "14d", 7, "json"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    X.cmd_pending(app, A())
d = json.loads(buf.getvalue())

ok = True
def check(name, cond):
    global ok; ok = ok and bool(cond); print(("通过  " if cond else "失败  ") + name)

got = {m["kind"]: m["message"] for m in d["mentions"] if m["chat"] == GROUP}
check("群里：引用我 / @我 / @所有人 各列出，相似名字、引用别人、我自己发的都不列",
      set(got) == {"引用我", "@我", "@所有人"} and "这是回复我的" in got["引用我"] and got["@我"].endswith("在吗") and got["@所有人"].endswith("开会"))
check("私聊未回：方案那条列出且不标客套", any(x["message"] == "在吗，方案看了吗" and not x["courtesy"] for x in d["unreplied"]))
check("私聊未回：撤回提示不算发言", all(x["message"] != "[撤回]" for x in d["unreplied"]))
check("私聊未回：「好」列出并标客套", any(x["message"] == "好" and x["courtesy"] for x in d["unreplied"]))
check("未接来电：对方已取消 列出", [x["status"] for x in d["missed_calls"]] == ["对方已取消"])
check("系统号（文件传输助手）不列", all(x["chat"] != SYS for x in d["unreplied"]))
check("按 kind 排序后 @所有人 每群最多 2 条的逻辑没有误删", len(d["mentions"]) == 3)

# --- 增强搜索：群聊里的文件名（消息带发送者前缀）要能搜到 ---
class S: keyword, chat, since, end, type, limit, format = "季度报告", None, None, None, None, 20, "json"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    X.cmd_search_ext(app, S())
h = json.loads(buf.getvalue())
hit = h["hits"][0] if h["hits"] else {}
check("搜索：群聊里按文件名能搜到（命中位置是「标题」而不是空）", h["count"] == 1 and hit.get("matched_in") == ["标题"])
check("搜索：摘要带文件名、发送者是前缀里的那个人", hit.get("summary") == "[文件] 季度报告.pdf" and hit.get("sender") == FRIEND)
print("\n全部通过" if ok else "\n有失败项")
