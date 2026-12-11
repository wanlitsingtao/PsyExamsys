# -*- coding: utf-8 -*-
"""管理后台 UI 回归测试（2026-12-10）

覆盖：
  A. 静态守卫：侧栏菜单 + 用户表控件多选批量删除 + 板块 CRUD + 旧三段式清除（阴性对照）
  B. AppTest 真渲染：四模块菜单、概览增长/使用图表、用户表选中→就地确认/取消/批量真删、板块改名、题库行内管理/删除
  C. 统计口径：独立临时库验证用户增长 / 答题趋势的日期聚合（含 Unix 秒串归一）
  D. 删基础库范围：独立临时库证明公共侧全删、用户数据一行不动（阴性对照）
  E. 副本库防呆：真实库全程只读

所有写操作都打在 _testenv 指向的 SQLite 副本上，绝不碰生产库。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts._testenv import (  # noqa: E402
    point_app_at_copy, cleanup, snapshot_real_db, assert_real_db_untouched,
)

_before = snapshot_real_db()
_tmp = point_app_at_copy(quiet=True)

from streamlit.testing.v1 import AppTest  # noqa: E402

_passed = []


def ok(msg):
    _passed.append(msg)
    print(f"  ✅ {msg}")


ADMIN_PY = ROOT / "pages" / "admin.py"
SRC = ADMIN_PY.read_text(encoding="utf-8")
TREE = ast.parse(SRC)


def _func(name):
    for node in ast.walk(TREE):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"admin.py 里找不到函数 {name}")


def _calls(node):
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                out.add(n.func.id)
            elif isinstance(n.func, ast.Attribute):
                out.add(n.func.attr)
    return out


def _segment(node):
    return ast.get_source_segment(SRC, node) or ""


# ============================================================
# A. 静态守卫
# ============================================================
print("[A] 静态结构守卫")

show = _func("show_admin")
nav = _func("_side_nav")
users = _func("_page_users")
batch = _func("_users_batch_confirm")
deletable = _func("_user_deletable")
banks = _func("_page_banks")
cat_detail = _func("_bank_inline_detail")
cat_edit = _func("_category_inline_edit")
overview = _func("_page_overview")

assert "st.tabs" not in _calls(show), "show_admin 仍在用顶部 tabs"
assert "radio" in _calls(nav) and "sidebar" in _segment(nav), "侧栏模块菜单不存在"
assert "概览" in SRC and "用户管理" in SRC and "题库管理" in SRC and "导入题目" in SRC, \
    "四模块菜单不全"
ok("侧栏四模块菜单替代顶部 tabs")

users_frag = _func("_users_table_fragment")
user_seg = _segment(users_frag)
assert "dataframe" in _calls(users_frag), "用户列表没有用 st.dataframe 表控件"
assert "on_select=\"rerun\"" in user_seg and "multi-row" in user_seg, \
    "用户表未开启多选"
assert "_users_table_fragment" in _calls(users), "用户页未把表格放进片段（选行会整页重跑）"
assert any(isinstance(d, ast.Attribute) and d.attr == "fragment"
           for d in users_frag.decorator_list), "用户表格片段缺 @st.fragment 装饰器"
assert "count_questions_by" in _calls(users_frag) and "owner_counts.get" in user_seg, \
    "用户列表未走批量分组统计"
assert "count_questions(" not in user_seg, "用户列表仍在逐用户查题目数（阴性对照）"
assert "admin_users_sel" in user_seg, "用户表缺固定 key，AppTest 无法定位"
assert "_selected_user_indices" in _calls(users_frag), "未读取表格选中行"
assert "admin_users_batch_del" in user_seg, "缺批量删除按钮"
assert "_user_deletable" in _calls(users_frag), "批量删除未做权限过滤"
assert "admin_users_batch_del_{" not in user_seg, "不应再有逐行删除按钮"
ok("用户列表用 dataframe 多行选择 + 批量删除按钮（无逐行按钮）")

bc = _calls(batch)
for fn in ("export_user_data", "_backup", "delete_user_data"):
    assert fn in bc, f"批量确认缺少 {fn}"
assert "admin_pending_users" in _segment(batch), "批量确认状态没有清理"
assert "admin_users_batch_go" in _segment(batch) and "admin_users_batch_cancel" in _segment(batch), \
    "批量确认缺确认/取消按钮"
dseg = _segment(deletable)
assert "current_uid" in dseg and "ROLE_ADMIN" in dseg, "删除权限过滤不完整"
ok("批量删除链路：权限过滤 → 逐用户留档 → 删除 → 清理状态")

for stale in ("admin_del_user_typed", "admin_del_user_confirm", "选择要删除的用户",
              "admin_bank_pick", "选择要管理的题库", "输入题库短码以最终确认",
              "admin_user_del_{uid}", "admin_confirm_user"):
    assert stale not in SRC, f"旧流程残留：{stale}"
ok("旧三段式与逐行删除流程已彻底移除（阴性对照）")

bank_seg = _segment(banks)
assert "admin_bank_manage_{key}" in bank_seg and "admin_bank_del_{key}" in bank_seg, \
    "题库列表没有行内管理/删除按钮"
assert "_bank_inline_detail" in _calls(banks) and "_bank_inline_confirm" in _calls(banks), \
    "题库列表未接行内详情/确认"
assert "public_only=True" in bank_seg, "题库管理没有限定公共基础题库（阴性对照）"
import_page = _func("_page_import")
assert "public_only=True" in _segment(import_page), "导入页仍可选用户私人题库（阴性对照）"
assert "public_only=True" in _segment(overview), "概览题库口径不是公共基础题库"
assert "include_all=True" not in SRC, "后台仍在用 include_all 列出全部用户题库（阴性对照）"
ok("题库列表行内管理与删除；后台只看公共基础题库")

# 删库范围：公共侧四张表，用户数据表一行不碰（用户口径 2026-12-10）
DAO_SRC = (ROOT / "utils" / "data_access.py").read_text(encoding="utf-8")
DAO_TREE = ast.parse(DAO_SRC)


def _dao_func(name):
    hits = [n for n in ast.walk(DAO_TREE)
            if isinstance(n, ast.FunctionDef) and n.name == name]
    assert hits, f"data_access.py 里找不到 {name}"
    return ast.get_source_segment(DAO_SRC, hits[-1]) or ""


_del_seg = _dao_func("delete_exam_bank")
_exp_seg = _dao_func("export_exam_bank_data")
_user_tables = ("question_stats", "wrong_questions", "answer_records",
                "exam_records", "mock_exam_records", "study_records", "drafts")
for tbl in _user_tables:
    assert f"DELETE FROM {tbl}" not in _del_seg, f"删基础库仍在删用户表 {tbl}（阴性对照）"
assert "owner_id = ? AND exam_type = ?" in _del_seg, "删基础库少了 owner_id 限定"
for tbl in _user_tables:
    assert f"FROM {tbl}" not in _exp_seg, f"删库备份仍导出用户表 {tbl}（阴性对照）"
ok("删基础库只删公共侧四张表，用户数据与备份范围均已收窄")

cat_seg = _segment(cat_detail)
assert "admin_cat_rename_" in cat_seg and "admin_cat_del_" in cat_seg, \
    "板块缺改名/删除入口"
assert "count_questions_by" in _calls(cat_detail), "板块列表未走批量题目统计"
ce = _calls(cat_edit)
assert "upsert_exam_category" in ce, "板块改名未落库"
assert "sort_order" in _segment(cat_edit) and "created_at" in _segment(cat_edit), \
    "板块改名未保留原排序/创建时间（会重置注册行）"
ok("知识板块 CRUD 完整：查（含题目数）/ 增 / 改名 / 删")

ov_calls = _calls(overview)
ov_literals = {n.value for n in ast.walk(overview)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)}
assert "get_admin_overview_stats" in ov_calls, "概览没有取增长/使用统计"
assert "bar_chart" in ov_calls and "line_chart" in ov_calls, "概览缺新增/答题趋势图"
assert any("用户增长" in s for s in ov_literals) and any(
    "系统使用" in s for s in ov_literals), "概览缺用户增长/系统使用两段"
assert "_goto" not in ov_calls, "概览仍保留快捷跳转"
assert not ({"快捷入口", "👥 管理用户", "📚 管理题库", "📥 导入题目"} & ov_literals), \
    "概览仍有快捷入口按钮（阴性对照）"
ok("概览已去快捷入口，改为增长 + 答题趋势两张图（阴性对照）")


# ============================================================
# B. AppTest 真渲染
# ============================================================
print("[B] AppTest 真渲染与交互")


def _render_admin():
    import pages.admin as admin
    admin.show_admin(check_role=False)


def _new_app():
    at = AppTest.from_function(_render_admin, default_timeout=90)
    at.run()
    assert not at.exception, f"管理页抛异常：{[str(e.value) for e in at.exception]}"
    return at


at = _new_app()
radio = at.sidebar.radio(key="admin_nav")
assert len(radio.options) == 4, radio.options
assert radio.options == ["📊 概览", "👥 用户管理", "📚 题库管理", "📥 导入题目"], radio.options
ok("侧栏渲染出四个菜单项且顺序正确")

_assert_overview = any("概览" in str(m.value) for m in at.markdown)
assert _assert_overview, "默认页不是概览"
ok("默认进入概览页")

_md = [str(m.value) for m in at.markdown]
assert any("用户增长" in v for v in _md) and any("系统使用" in v for v in _md), \
    f"概览没渲染增长/使用两段：{_md[:10]}"
_quick = {"👥 管理用户", "📚 管理题库", "📥 导入题目"}
assert not any(b.label in _quick for b in at.button), \
    f"概览仍有快捷入口按钮：{[b.label for b in at.button]}"
ok("AppTest 概览渲染两段统计，且快捷入口按钮已消失（阴性对照）")

# 副本里造一个可删的普通用户（用唯一用户名，避免与真实库数据撞名）
import utils.account_manager as acct  # noqa: E402

_uname = "admin_ui_tester"
_mgr = acct.AccountManager()
ok_bind, msg_bind = _mgr.bind_account("admin_ui_test_fp", _uname, "test_pwd")
assert ok_bind, f"副本中创建测试用户失败：{msg_bind}"
_uid = _mgr.get_user_id_for_username(_uname)
assert _uid, "找不到新建测试用户的 user_id"

radio.set_value("👥 用户管理")
at.run()
assert not at.exception, f"用户管理页抛异常：{[str(e.value) for e in at.exception]}"
assert [d for d in at.dataframe if (d.key or "") == "admin_users_sel"][0], "用户列表未渲染 st.dataframe"
batch_btn = at.button(key="admin_users_batch_del")
assert batch_btn and batch_btn.disabled, "未选中行时批量删除按钮应禁用"
assert not any(b.key == "admin_users_batch_go" for b in at.button), \
    "未点删除就出现了确认按钮"
ok("用户表渲染，未选中时批量删除按钮禁用（阴性对照）")

# 选中该用户所在行 → 批量删除按钮可用
# 表格行顺序 == list_users() 顺序（页面用同一份 users 生成 rows；本测试无搜索过滤）
_app_users = acct.list_users()
row_idx = next((i for i, u in enumerate(_app_users) if (u.get("user_id") or "") == _uid), None)
assert row_idx is not None, f"用户列表里找不到测试用户：{[u.get('username') for u in _app_users]}"
at.session_state["admin_users_sel"] = {
    "selection": {"rows": [row_idx], "columns": [], "cells": []}}
at.run()
assert not at.exception, f"选中表格行后抛异常：{[str(e.value) for e in at.exception]}"
assert not at.button(key="admin_users_batch_del").disabled, "选中后批量删除按钮应可用"
ok("表格选中行后批量删除按钮解锁")

# 点批量删除 → 就地出现确认条，但数据还没删
at.button(key="admin_users_batch_del").click()
at.run()
at.run()  # AppTest 对 st.rerun() 需再跑一帧才稳定
assert not at.exception, f"点批量删除后抛异常：{[str(e.value) for e in at.exception]}"
caps = [str(c.value) for c in at.caption]
assert any("合计约" in c for c in caps), f"批量确认条未展开：{caps[-8:]}"
assert _mgr.get_user_id_for_username(_uname) == _uid, "点批量删除就把用户删了（没等确认）"
ok("点批量删除只展开就地确认条，不立即删库")

# 取消 → 确认条消失
at.button(key="admin_users_batch_cancel").click()
at.run()
at.run()  # AppTest 对脚本内 st.rerun() 需要再跑一帧才稳定（真实浏览器无此问题）
assert not any("合计约" in str(c.value) for c in at.caption), "取消后确认条仍在"
assert _mgr.get_user_id_for_username(_uname) == _uid, "取消后用户被误删"
ok("取消批量删除后确认条消失、数据保留（阴性对照）")

# 再选中并确认 → 真删
at.session_state["admin_users_sel"] = {
    "selection": {"rows": [row_idx], "columns": [], "cells": []}}
at.run()
at.button(key="admin_users_batch_del").click()
at.run()
at.button(key="admin_users_batch_go").click()
at.run()
assert not at.exception, f"确认批量删除后抛异常：{[str(e.value) for e in at.exception]}"
assert _mgr.get_user_id_for_username(_uname) is None, "确认后用户没有被删除"
ok("确认后批量级联删除生效")

# 题库管理：副本里造一个题库 + 板块，避免依赖生产库是否做过注册表补齐
import utils.data_manager as dm  # noqa: E402

_test_bank = "admin_ui_test_bank"
dm.upsert_exam_bank({
    "exam_type": _test_bank, "owner_id": dm.PUBLIC_OWNER,
    "name": "管理后台测试题库", "description": "", "exam_config": "{}",
})
dm.upsert_exam_category({
    "exam_type": _test_bank, "owner_id": dm.PUBLIC_OWNER,
    "category": "admin_ui_test_cat", "name": "测试板块", "sort_order": 0,
})

# 题库管理：行内按钮，不再有 selectbox
at.sidebar.radio(key="admin_nav").set_value("📚 题库管理")
at.run()
assert not at.exception, f"题库管理页抛异常：{[str(e.value) for e in at.exception]}"
assert not any((s.key or "") == "admin_bank_pick" for s in at.selectbox), \
    "题库管理仍在用 selectbox 选对象"
manage_btns = [b for b in at.button if (b.key or "").startswith("admin_bank_manage_")]
del_btns = [b for b in at.button if (b.key or "").startswith("admin_bank_del_")
            and not (b.key or "").endswith(("_go", "_cancel"))]
assert manage_btns and del_btns, f"题库列表没有行内管理/删除按钮：{[b.key for b in at.button][:12]}"
ok("题库列表行内按钮渲染，且无旧 selectbox（阴性对照）")

# 点管理 → 就地展开板块详情
at.button(key=manage_btns[0].key).click()
at.run()
assert not at.exception, f"展开题库详情抛异常：{[str(e.value) for e in at.exception]}"
assert any("知识板块" in str(m.value) for m in at.markdown), "题库详情未就地展开"
ok("题库「管理」就地展开板块详情")

# 板块改名：只改显示名，短码不动
rename_btn = next((b for b in at.button
                   if (b.key or "").startswith("admin_cat_rename_admin_ui_test_bank")), None)
assert rename_btn, f"板块没有改名按钮：{[b.key for b in at.button][:20]}"
at.button(key=rename_btn.key).click()
at.run()
_name_inputs = [t for t in at.text_input if (t.key or "").startswith(
    f"admin_cat_name_{_test_bank}_{dm.PUBLIC_OWNER}_admin_ui_test_cat")]
assert _name_inputs, "改名编辑框未渲染"
_name_inputs[0].set_value("改名后的板块")
at.run()
save_btn = next((b for b in at.button if (b.key or "").startswith("admin_cat_save_")), None)
assert save_btn, "改名确认条没有保存按钮"
at.button(key=save_btn.key).click()
at.run()
updated = [c for c in dm.list_exam_categories(exam_type=_test_bank, owner_id=dm.PUBLIC_OWNER)
           if c.get("category") == "admin_ui_test_cat"]
assert len(updated) == 1 and updated[0].get("name") == "改名后的板块", updated
ok("板块改名生效，且短码保持只读")

# 题库删除 → 就地确认，取消
# AppTest 对「改名后 widget 被销毁、下一帧仍在 tree 里」处理有缺陷（真实浏览器无此问题），
# 新建实例继续验证，避免与已销毁的 text_input widget state 纠缠。
at = _new_app()
at.sidebar.radio(key="admin_nav").set_value("📚 题库管理")
at.run()
del_btns2 = [b for b in at.button if (b.key or "").startswith("admin_bank_del_")
             and not (b.key or "").endswith(("_go", "_cancel"))]
assert del_btns2, "新实例里题库删除按钮未渲染"
at.button(key=del_btns2[0].key).click()
at.run()
assert not at.exception, f"题库删除确认抛异常：{[str(e.value) for e in at.exception]}"
assert any("将清除" in str(c.value) for c in at.caption), "题库删除确认条未展开"
at.button(key="admin_bank_del_cancel").click()
at.run()
ok("题库删除使用就地二次确认，可取消")

# ============================================================
# C. 统计口径：独立临时库（不碰副本里的业务数据）
# ============================================================
print("[C] 概览统计口径")
from datetime import datetime, timedelta  # noqa: E402
from utils.data_access import SQLiteDataAccess  # noqa: E402

_sdb = SQLiteDataAccess(db_path=str(Path(_tmp) / "overview_stats_test.db"))
_today = datetime.now().date()
_d = lambda n: (_today - timedelta(days=n)).isoformat()  # noqa: E731
_conn = _sdb._get_conn()
try:
    _cur = _conn.cursor()
    _cur.executemany(
        "INSERT INTO users (user_id, created_at) VALUES (?, ?)",
        [("u_today", f"{_d(0)}T10:00:00"),
         ("u_3d", f"{_d(3)}T10:00:00"),
         ("u_old", f"{_d(40)}T10:00:00")])
    _cur.executemany(
        "INSERT INTO answer_records (user_id, question_id, is_correct, timestamp) "
        "VALUES (?, ?, 1, ?)",
        [("u_today", "q1", f"{_d(0)}T10:00:00"),
         ("u_today", "q2", f"{_d(0)}T11:00:00"),
         ("u_3d", "q3", f"{_d(3)}T10:00:00"),
         ("u_old", "q4", f"{_d(20)}T10:00:00"),
         ("u_old", "q5", f"{_d(40)}T10:00:00")])
    _conn.commit()
finally:
    _conn.close()

_st = _sdb.get_admin_overview_stats(days=14)
assert _st["users_total"] == 3 and _st["users_new_today"] == 1, _st
assert _st["users_new_7d"] == 2 and _st["users_new_30d"] == 2, _st
assert _st["answers_total"] == 5 and _st["answers_today"] == 2, _st
assert _st["answers_7d"] == 3, _st
assert _st["active_today"] == 1 and _st["active_7d"] == 2, _st
assert len(_st["dates"]) == 14 and sum(_st["new_users"]) == 2, _st
assert sum(_st["answers"]) == 3, _st  # 20 / 40 天前的都不在 14 天窗口内（阴性对照）
assert _sdb._stat_day("1779856788.05083") == datetime.fromtimestamp(
    1779856788.05083).strftime("%Y-%m-%d"), "Unix 秒串未归一"
ok("增长/答题统计按天聚合正确，14 天窗口外数据被排除（阴性对照）")

# ============================================================
# D. 删基础库范围：公共侧全删，用户数据一行不动
# ============================================================
print("[D] 删基础库范围")
_del_db = SQLiteDataAccess(db_path=str(Path(_tmp) / "delete_scope_test.db"))
_conn = _del_db._get_conn()
try:
    _cur = _conn.cursor()
    _cur.execute("INSERT INTO users (user_id, created_at) VALUES ('u1', ?)",
                 (datetime.now().isoformat(),))
    _cur.executemany(
        "INSERT INTO exam_banks (id, exam_type, owner_id, name) VALUES (?, 'ET', ?, ?)",
        [("bk_pub", "__public__", "公共ET"), ("bk_u1", "u1", "用户ET")])
    _cur.execute("INSERT INTO exam_categories (id, exam_type, owner_id, category, name) "
                 "VALUES ('ct_pub', 'ET', '__public__', '基础板块', '基础板块')")
    _cur.executemany(
        "INSERT INTO questions (id, owner_id, exam_type, category, type, question, options, "
        "answer, md5) VALUES (?, ?, 'ET', 'c', 'single', '题', '{}', 'A', ?)",
        [("q_pub", "__public__", "m1"), ("q_u1", "u1", "m2")])
    for tbl in ("question_stats", "wrong_questions"):
        _cur.executemany(
            f"INSERT INTO {tbl} (question_id, user_id) VALUES (?, 'u1')",
            [("q_pub",), ("q_u1",)])
    _cur.executemany(
        "INSERT INTO answer_records (user_id, question_id, is_correct, timestamp, exam_type) "
        "VALUES ('u1', ?, 1, ?, 'ET')",
        [("q_pub", datetime.now().isoformat()), ("q_u1", datetime.now().isoformat())])
    for tbl in ("exam_records", "mock_exam_records"):
        _cur.execute(f"INSERT INTO {tbl} (user_id, data, exam_type) VALUES ('u1', '{{}}', 'ET')")
    _cur.execute("INSERT INTO study_records (session_id, user_id, exam_type, start_time) "
                 "VALUES ('s1', 'u1', 'ET', '2026-12-10')")
    _cur.execute("INSERT INTO drafts (id, user_id, prefix, draft_id, data, saved_at, exam_type) "
                 "VALUES ('d1', 'u1', 'mock', 'd1', '{}', '2026-12-10', 'ET')")
    _conn.commit()
finally:
    _conn.close()

_counts = _del_db.delete_exam_bank("ET", "__public__")
assert _counts["questions"] == 1 and _counts["exam_categories"] == 1, _counts
assert _counts["exam_banks"] == 1, _counts
_conn = _del_db._get_conn()
try:
    _cur = _conn.cursor()
    _after = {}
    for tbl in ("question_stats", "wrong_questions", "answer_records",
                "exam_records", "mock_exam_records", "study_records", "drafts"):
        _after[tbl] = _cur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
    _after["private_question"] = _cur.execute(
        "SELECT COUNT(*) FROM questions WHERE owner_id='u1'").fetchone()[0]
    _after["private_bank"] = _cur.execute(
        "SELECT COUNT(*) FROM exam_banks WHERE owner_id='u1'").fetchone()[0]
finally:
    _conn.close()
assert _after == {
    "question_stats": 2, "wrong_questions": 2, "answer_records": 2,
    "exam_records": 1, "mock_exam_records": 1, "study_records": 1, "drafts": 1,
    "private_question": 1, "private_bank": 1,
}, _after
ok("删基础库只删公共题/板块/注册；用户统计/错题/流水/考试/草稿与私人题全保留（阴性对照）")

assert_real_db_untouched(*_before)
cleanup(_tmp)

print(f"\n✅ 管理后台 UI 回归测试全部通过（{len(_passed)} 项）")
