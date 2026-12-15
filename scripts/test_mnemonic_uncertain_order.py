# -*- coding: utf-8 -*-
"""
助记助学「不确定题目」关开关不重排回归测试（2026-12-12）

用户反馈
    关掉某道不确定题目的「移除标记」开关后，整个页面的题目顺序被重新排列
    （板块按题数重排、全局序号重编），体验很差。
    用户给两个方案，明确倾向方案一：只关掉开关、系统记录该题已重置，
    不刷新界面（题目本次会话留在原位），点「刷新列表」或下次进入才移除。

根因
    `_render_uncertain_tab()` 是 @st.fragment，但每次重跑都重新查库
    （`load_uncertain_questions`）；关开关=写库把 self_uncertainty 清零，
    重查时该题不满足 >0 被过滤 → 板块按剩余题数重新降序、序号重编。

修复
    列表改走会话快照 `_ensure_uncertain_snapshot()`（sig=user_id|exam_type）：
      · 关开关只调 clear_uncertain_mark 写库，不碰快照、不 rerun → 顺序冻结；
      · 「刷新列表」按钮清快照 + st.rerun() → 题目与 Tab 计数同步移除；
      · 切用户/切题库 sig 变化自动重建。

本测试验证
    Part A 静态守卫（AST，含阴性对照）
      1. 片段列表走快照，不再直接查库
      2. toggle 回调只写库、不 pop 快照、不 st.rerun
      3. 刷新按钮 pop 快照 + st.rerun
      4. Tab 计数走快照计数
    Part B 副本库行为（AppTest 真交互）
      5. 关掉一道题的开关：库中标记清零，但快照顺序/题数不变、Tab 计数不变
      6. 阴性对照：同一时刻直接查库该题已消失（证明写库真的生效，界面是有意不刷新）
      7. 点「刷新列表」后该题才移除、Tab 计数减 1

安全
    全程在真实库的副本上跑（_testenv 改道），真实库只读；
    收尾校验真实库 sha256 + 体积未变。
"""

import ast
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 隔离开关：必须在 import utils.* 之前设 sqlite，防止误写云端生产库
os.environ["EXMSYS_DB_MODE"] = "sqlite"

from scripts._testenv import (  # noqa: E402
    point_app_at_copy, cleanup, snapshot_real_db, assert_real_db_untouched,
)

_before = snapshot_real_db()
_tmp = point_app_at_copy(quiet=True)

import sqlite3  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402
import utils.data_access as da  # noqa: E402
import utils.data_manager as dm  # noqa: E402

_passed = []
EXAM3 = "心理学会咨询师三级"


def ok(msg):
    _passed.append(msg)
    print(f"  ✅ {msg}")


def _func_node(src: str, name: str):
    tree = ast.parse(src)
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    raise AssertionError(f"找不到函数 {name}")


def _calls(node):
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                out.append(f.id)
            elif isinstance(f, ast.Attribute):
                out.append(f.attr)
    return out


# ---------------- Part A 静态守卫 ----------------
print("[A] 静态守卫（AST）")
_src = (ROOT / "pages" / "mnemonic.py").read_text(encoding="utf-8")

frag = _func_node(_src, "_render_uncertain_tab")
frag_calls = _calls(frag)
assert "_ensure_uncertain_snapshot" in frag_calls, "片段列表未走会话快照"
assert "load_uncertain_questions" not in frag_calls, \
    "片段仍直接查库（阴性对照失败：这正是重排根因）"
ok("片段列表走会话快照，不再每次重跑查库（阴性对照：无 load_uncertain_questions）")

ensure = _func_node(_src, "_ensure_uncertain_snapshot")
ensure_calls = _calls(ensure)
assert "load_uncertain_questions" in ensure_calls, "快照函数未查库"
assert "sync_session_identity" in ensure_calls, "快照 sig 未校正身份（串号风险）"
assert "_clear_uncertain_toggles" in ensure_calls, "快照重建未清旧 toggle 状态"
ok("快照函数：查库 + 身份校正 + 重建时清旧开关（sig=user_id|exam_type）")

# 回调：只写库，不碰快照、不 rerun
cb_src = ast.get_source_segment(_src, frag) or ""
assert "clear_uncertain_mark" in cb_src, "toggle 回调未写库"
cb_node = None
for n in ast.walk(frag):
    if isinstance(n, ast.FunctionDef) and n.name == "_cb":
        cb_node = n
        break
assert cb_node is not None, "找不到 _cb 回调"
cb_calls = _calls(cb_node)
assert "clear_uncertain_mark" in cb_calls, "回调未调 clear_uncertain_mark"
assert "st" not in cb_calls and "rerun" not in cb_calls, "回调触发了 rerun（阴性对照失败）"
assert "_MNEM_UNCERTAIN_SNAP_KEY" not in [
    n.id for n in ast.walk(cb_node) if isinstance(n, ast.Name)
], "回调改动了快照（阴性对照失败：会重排）"
ok("关开关回调只写库：不 rerun、不碰快照（阴性对照通过）")

# 刷新按钮：pop 快照 + rerun
assert "rerun" in frag_calls, "刷新按钮未触发整页刷新"
assert "pop" in frag_calls, "刷新按钮未清快照"
ok("「刷新列表」按钮清快照 + 整页刷新（与关开关刻意区分）")

# Tab 计数走快照计数
show = _func_node(_src, "show_mnemonic")
show_src = ast.get_source_segment(_src, show) or ""
assert "uncertain_count = len(_ensure_uncertain_snapshot()[\"items\"])" in show_src, \
    "Tab 计数未走快照（阴性对照失败：会与列表不同步）"
ok("Tab 标签计数与列表共用同一份快照")


# ---------------- Part B 副本库行为 ----------------
print("[B] 副本库行为（AppTest 真交互）")
da.SQLITE_DB = _tmp / "exmsys.db"
dm.SQLITE_DB = da.SQLITE_DB
dm.DATA_DIR = _tmp
dm.BACKUP_DIR = _tmp / "backup"
dm.DRAFTS_DIR = _tmp / "drafts"
da.reset_data_access()
dm._dao = None
dm._current_user_id = None

dao = da.get_data_access()
wanli = dao.get_user_by_username("wanli")
uid = wanli["user_id"]
dm.set_current_user(uid)
dm.invalidate_rerun_cache()

# 构造 4 道不确定题：不同分值 → 顺序固定；不同板块 → 能体现板块重排
c = sqlite3.connect(da.SQLITE_DB)
qids = []
cats_seen = set()
for qid, cat in c.execute(
        "SELECT id,category FROM questions WHERE exam_type=? AND owner_id='__public__'", (EXAM3,)):
    if cat not in cats_seen:
        qids.append(qid)
        cats_seen.add(cat)
    if len(qids) >= 4:
        break
assert len(qids) >= 4, f"构造数据失败：只找到 {len(qids)} 个板块的题目"
c.execute("DELETE FROM question_stats WHERE user_id=?", (uid,))
for qid, v in zip(qids, [0.9, 0.6, 0.3, 0.2]):
    c.execute("INSERT INTO question_stats(question_id,user_id,self_uncertainty,exam_type,correct_count,wrong_count) VALUES(?,?,?,?,0,0)",
              (qid, uid, v, EXAM3))
c.commit()
c.close()
dm.invalidate_rerun_cache()


def _render():
    import streamlit as st
    # 函数自包含：uid 现场从当前 DAO 取（AppTest.from_function 约束）
    from utils import data_manager as _dm
    _u = (_dm._dao.get_user_by_username("wanli") or {}).get("user_id", "") if _dm._dao else ""
    st.session_state["exam_type"] = "心理学会咨询师三级"
    st.session_state["_user_id"] = _u
    from pages.mnemonic import show_mnemonic
    show_mnemonic()


at = AppTest.from_function(_render, default_timeout=120)
at.run()
assert not at.exception, f"首屏渲染异常：{[str(e.value) for e in at.exception]}"

snap0 = at.session_state["_mnem_uncertain_snapshot"]
ids0 = [q["id"] for q in snap0["items"]]
assert ids0 == qids, f"初始快照顺序与构造分值顺序不符：{[i[-8:] for i in ids0]}"
tab0 = [t.label for t in at.tabs if "不确定题目" in t.label][0]
assert "（4）" in tab0, f"初始 Tab 计数错误：{tab0}"
ok("首屏快照 4 题按分值降序，Tab 计数 4")

# 关掉第 2 题的开关（触发真实 on_change 回调）
close_qid = qids[1]
close_key = f"mnemonic_uncertain_toggle_{close_qid}"
tg = [t for t in at.toggle if t.key == close_key]
assert len(tg) == 1, f"找不到目标 toggle：{close_key}"
tg[0].set_value(False)
at.run()
assert not at.exception, f"关开关后渲染异常：{[str(e.value) for e in at.exception]}"

# 5. 库中标记清零
c = sqlite3.connect(da.SQLITE_DB)
db_val = c.execute("SELECT self_uncertainty FROM question_stats WHERE user_id=? AND question_id=?",
                   (uid, close_qid)).fetchone()
c.close()
assert db_val and db_val[0] == 0, f"库中标记未清零：{db_val}"
ok("关开关后库中 self_uncertainty 清零（系统已记录重置）")

# 5b. 快照顺序/题数不变
snap1 = at.session_state["_mnem_uncertain_snapshot"]
ids1 = [q["id"] for q in snap1["items"]]
assert ids1 == ids0, f"快照顺序变了：{[i[-8:] for i in ids0]} → {[i[-8:] for i in ids1]}"
tab1 = [t.label for t in at.tabs if "不确定题目" in t.label][0]
assert tab1 == tab0, f"Tab 计数变了：{tab0} → {tab1}"
tg1 = [t for t in at.toggle if t.key == close_key]
assert len(tg1) == 1 and tg1[0].value is False, "开关状态未保持 OFF"
ok("关开关后快照顺序/题数、Tab 计数、开关 OFF 状态全部保持不变（核心诉求）")

# 6. 阴性对照：此刻直接查库，该题确实已不满足 >0（证明写库生效，界面是有意冻结）
fresh = dm.load_uncertain_questions(exam_type=EXAM3, user_id=uid)
fresh_ids = [q["id"] for q in fresh]
assert close_qid not in fresh_ids, "阴性对照失败：库中仍能查到该题，写库未生效"
assert len(fresh_ids) == 3, f"阴性对照：直接查库应剩 3 题，实际 {len(fresh_ids)}"
ok("阴性对照：同一时刻直接查库该题已消失（界面冻结是有意为之，非写库失败）")

# 7. 点「刷新列表」→ 清快照 + 整页刷新 → 该题移除、计数减 1
btn = [b for b in at.button if b.key == "mnemonic_refresh_uncertain"]
assert len(btn) == 1, "找不到「刷新列表」按钮"
btn[0].click()
at.run()
assert not at.exception, f"刷新后渲染异常：{[str(e.value) for e in at.exception]}"
snap2 = at.session_state["_mnem_uncertain_snapshot"]
ids2 = [q["id"] for q in snap2["items"]]
assert close_qid not in ids2, f"刷新后被关的题仍在快照里：{[i[-8:] for i in ids2]}"
assert len(ids2) == 3, f"刷新后应剩 3 题，实际 {len(ids2)}"
tab2 = [t.label for t in at.tabs if "不确定题目" in t.label][0]
assert "（3）" in tab2, f"刷新后 Tab 计数未减：{tab2}"
ok("点「刷新列表」后该题才移除，Tab 计数 4→3（下次进入同理）")

assert_real_db_untouched(*_before)
cleanup(_tmp)
print(f"\n✅ 不确定题目顺序回归测试全部通过（{len(_passed)} 项）")
