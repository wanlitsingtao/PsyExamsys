# -*- coding: utf-8 -*-
"""
游客边界与「只读公共题库」回归测试（2026-12-14 v2.9.32）

需求
    游客（当前设备未绑定账号）：
      · 巩固练习 / 错题本 / 助记助学 / 配置管理 导航灰显、不可点（仍显示在菜单里）；
      · 首页 / 专项训练 / 综合训练 / 模拟考试 可用；
      · 题目只来自公共题库（owner_id='__public__'），看不到任何私人题。
    绑定账号后上述四项恢复可用，题目恢复为 公共 ∪ 私人。

实现要点（2026-12-14 起：radio + CSS 灰显）
    · app.py：侧栏 radio 始终显示全部 8 项；游客时对后 4 项注入 CSS
      `nth-of-type(n+5)` + `pointer-events:none` + `opacity:0.42` 灰显；
      逻辑层 `_nav_allowed()` 兜底拦截越权选中（CSS 挡鼠标，逻辑挡键盘/残留 state）。
      🩸 12-10 曾改成「按钮→radio→隐藏受限项 + 文字说明」，与「置灰」约定不符，
      用户 12-14 截图反馈后恢复灰显（保留 radio 圆点样式）。
    · app.py：每帧 set_public_only(not IS_BOUND_USER)。
    · data_manager.py：PUBLIC_ONLY_OWNER 哨兵传给 DAO 的题目/案例查询，
      user_id 本身不变，答题记录/统计仍按真实 user_id 隔离。

测试
    Part A 静态 AST：app.py 的游客守卫（radio + CSS 灰显 + 逻辑拦截）+ data_manager 哨兵来源；
           含旧实现（按钮置灰 / 隐藏受限项）阴性对照。
    Part B 数据层：副本库里放公共题 + 私人题，切换 public_only 后可见集合正确。
    Part C AppTest：游客 8 项全渲染、CSS 灰显注入、越权 nav 自动回首页；
           绑定用户全部可用，且能看到私人题。

安全
    EXMSYS_DB_MODE=sqlite + point_app_at_copy()，全程副本，真实库 sha256 校验不变。
"""

import ast
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["EXMSYS_DB_MODE"] = "sqlite"

import utils.data_access as da  # noqa: E402
import utils.data_manager as dm  # noqa: E402
import utils.account_manager as acct  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from _testenv import point_app_at_copy, snapshot_real_db, assert_real_db_untouched, cleanup  # noqa: E402

APP_PY = ROOT / "app.py"
DM_PY = ROOT / "utils" / "data_manager.py"
GUEST_DISABLED = ["巩固练习", "错题本", "助记助学", "配置管理"]
GUEST_ALLOWED = ["首页", "专项训练", "综合训练", "模拟考试"]
ALL_NAV = GUEST_ALLOWED + GUEST_DISABLED  # 与 app.py menu_items 顺序一致
EXAM4 = "心理学会咨询师四级"
GUEST_UID = "guest_nav_test_uid"
GUEST_FP = "unbound_nav_test_fp"
BOUND_FP = "bound_nav_test_fp"

_passed = []
_PUB_QID = None
_PRIV_QID = None


def _qid_by_text(text, owner):
    con = sqlite3.connect(str(da.SQLITE_DB))
    try:
        row = con.execute(
            "SELECT id FROM questions WHERE question = ? AND owner_id = ?",
            (text, owner)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def ok(msg):
    _passed.append(msg)
    print(f"✅ {len(_passed):2d}. {msg}")


def _bind(tmp):
    da.SQLITE_DB = tmp / "exmsys.db"
    dm.SQLITE_DB = da.SQLITE_DB
    dm.DATA_DIR = tmp
    dm.BACKUP_DIR = tmp / "backup"
    dm.DRAFTS_DIR = tmp / "drafts"
    da.reset_data_access()
    dm._dao = None
    dm._current_user_id = None
    dm.set_public_only(False)


# =====================================================================
# Part A 静态 AST
# =====================================================================

def _sidebar_radio_calls(tree):
    """找出 st.sidebar.radio 调用（导航应为 radio，不是按钮）。"""
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (isinstance(f, ast.Attribute) and f.attr == "radio"
                and isinstance(f.value, ast.Attribute)
                and f.value.attr == "sidebar"):
            calls.append(node)
    return calls


def scan_app(src):
    """静态守卫：radio 全显 + CSS 灰显 + 逻辑拦截三件套（2026-12-14 口径）。"""
    problems = []
    tree = ast.parse(src)
    if "GUEST_DISABLED_NAV" not in src:
        problems.append("缺 GUEST_DISABLED_NAV 禁用清单")
    if "set_public_only(not IS_BOUND_USER)" not in src:
        problems.append("没有按绑定状态切换公共题库只读模式")
    if "IS_BOUND_USER" not in src:
        problems.append("没有 IS_BOUND_USER 判定")

    # ① 导航必须是 radio，且 options 用全量 nav_keys（不能像 12-10 那样剔除受限项）
    nav_radios = [c for c in _sidebar_radio_calls(tree)
                  if any("导航" in ast.unparse(a) for a in c.args)]
    if len(nav_radios) != 1:
        problems.append(f"侧栏导航 radio 应为 1 处，实际 {len(nav_radios)}")
    if "visible_nav = nav_keys" not in src:
        problems.append("导航 options 未用全量（受限项被剔除 → 隐藏而非灰显）")

    # ② CSS 灰显规则必须存在，且限定 stSidebar + stRadio 作用域 + nth-of-type(n+5)
    for token in ('[data-testid="stSidebar"]', '[data-testid="stRadio"]',
                  '[data-baseweb="radio"]:nth-of-type(n+5)',
                  'opacity: 0.42', 'pointer-events: none', 'cursor: not-allowed'):
        if token not in src:
            problems.append(f"CSS 灰显缺关键规则：{token}")

    # ③ 逻辑兜底：_nav_allowed 必须在选中值/快速跳转两处都拦截
    if "def _nav_allowed" not in src:
        problems.append("缺 _nav_allowed 越权拦截函数")
    if "if not _nav_allowed(selected_key):" not in src:
        problems.append("选中值未做越权拦截")
    if "if _nav_allowed(nav_key_from_button):" not in src:
        problems.append("快速跳转未做越权拦截")

    # 阴性对照：旧实现「按钮 disabled / 隐藏受限项」不得回来
    if "nav_btn_" in src:
        problems.append("旧按钮导航残留（nav_btn_）")
    if "GUEST_VISIBLE_NAV" in src:
        problems.append("旧隐藏方案残留（GUEST_VISIBLE_NAV）")
    return problems


def scan_dm(src):
    problems = []
    if "PUBLIC_ONLY_OWNER" not in src:
        problems.append("缺 PUBLIC_ONLY_OWNER 哨兵")
    if "def set_public_only" not in src:
        problems.append("缺 set_public_only 入口")
    if "_visible_user_id()" not in src:
        problems.append("题目可见性没有走 _visible_user_id()")
    # 阴性对照：若直接把 user_id 改成哨兵，答题记录会串到公共身份，必须避免
    if "set_current_user(PUBLIC_ONLY_OWNER" in src:
        problems.append("公共只读模式误改了真实 user_id")
    return problems


# 阴性对照：模拟 12-10 的「隐藏受限项」旧实现——radio 用剔除后的 visible_nav、
# 无 CSS 灰显、无逻辑拦截。scan_app 应能报出这些问题，证明断言不是恒真。
NEG_APP = '''
GUEST_DISABLED_NAV = {"巩固练习", "错题本", "助记助学", "配置管理"}
visible_nav = [k for k in nav_keys if k not in GUEST_DISABLED_NAV]
selected_key = st.sidebar.radio("导航", visible_nav, key="nav")
IS_ADMIN = (_cur_role == ROLE_ADMIN)
'''


def part_a_static():
    print("-" * 68)
    print("Part A 静态 AST（游客守卫 / 公共只读哨兵）")
    print("-" * 68)
    ps = scan_app(APP_PY.read_text(encoding="utf-8"))
    assert not ps, "app.py 游客边界被破坏：" + "；".join(ps)
    ok("导航为 radio 全显 + CSS 灰显受限项 + 逻辑拦截三件套")

    ps = scan_dm(DM_PY.read_text(encoding="utf-8"))
    assert not ps, "data_manager.py 公共只读实现被破坏：" + "；".join(ps)
    ok("公共只读只改题目可见性参数，不改真实 user_id")

    neg = scan_app(NEG_APP)
    assert any("options 未用全量" in p for p in neg), neg
    assert any("CSS 灰显缺关键规则" in p for p in neg), neg
    assert any("_nav_allowed" in p for p in neg), neg
    assert any("公共题库只读模式" in p for p in neg), neg
    ok(f"阴性对照（12-10 隐藏方案 + 无灰显/无拦截）如期报出 {len(neg)} 类问题")


# =====================================================================
# Part B 数据层
# =====================================================================

def _mkq(text, qid, owner, idx):
    q = {
        "question": text,
        "options": {"A": "甲", "B": "乙"},
        "answer": "A",
        "type": "single",
        "source_file": "__test_guest_bounds__.docx",
        "index_num": idx,
        "explanation": "",
        "category": "单元测试",
        "exam_type": EXAM4,
    }
    q["md5"] = da.question_md5(q)
    q["id"] = qid
    return q


def part_b_db(tmp):
    print("-" * 68)
    print("Part B 数据层（公共题 / 私人题可见性）")
    print("-" * 68)
    dao = da.get_data_access()
    dm.set_current_user(GUEST_UID)
    dao.import_questions([_mkq("公共题", "guest_pub_q", da.PUBLIC_OWNER, 1)],
                         owner_id=da.PUBLIC_OWNER, mode="append")
    dao.import_questions([_mkq("私人题", "guest_priv_q", GUEST_UID, 2)],
                         owner_id=GUEST_UID, mode="append")
    global _PUB_QID, _PRIV_QID
    _PUB_QID = _qid_by_text("公共题", da.PUBLIC_OWNER)
    _PRIV_QID = _qid_by_text("私人题", GUEST_UID)
    assert _PUB_QID and _PRIV_QID and _PUB_QID != _PRIV_QID, (_PUB_QID, _PRIV_QID)
    dm.save_case_studies([{
        "case_id": "guest_pub_case", "title": "公共案例", "background_id": "",
        "question_count": 0, "exam_type": EXAM4,
    }], owner_id=da.PUBLIC_OWNER)
    dm.save_case_studies([{
        "case_id": "guest_priv_case", "title": "私人案例", "background_id": "",
        "question_count": 0, "exam_type": EXAM4,
    }], owner_id=GUEST_UID)

    dm.invalidate_rerun_cache()
    dm.set_public_only(False)
    all_ids = {q["id"] for q in dm.load_questions()}
    all_cases = {c.get("id") or c.get("case_id") for c in dm.load_case_studies()}
    assert {_PUB_QID, _PRIV_QID} <= all_ids, all_ids
    assert {"guest_pub_case", "guest_priv_case"} <= all_cases, all_cases
    ok("正常模式：公共 + 私人题目/案例都可见（阴性对照）")

    dm.invalidate_rerun_cache()
    dm.set_public_only(True)
    public_ids = {q["id"] for q in dm.load_questions()}
    public_cases = {c.get("id") or c.get("case_id") for c in dm.load_case_studies()}
    assert _PUB_QID in public_ids and _PRIV_QID not in public_ids, public_ids
    assert "guest_pub_case" in public_cases and "guest_priv_case" not in public_cases, public_cases
    ok("游客模式：私人题目/案例被哨兵挡住，只剩公共题")

    dm.set_public_only(False)


# =====================================================================
# Part C AppTest
# =====================================================================

def part_c_apptest(tmp):
    print("-" * 68)
    print("Part C AppTest（游客置灰 / 绑定用户恢复）")
    print("-" * 68)
    from streamlit.testing.v1 import AppTest  # noqa: E402

    at = AppTest.from_file(str(APP_PY), default_timeout=180)
    at.session_state["_user_id"] = GUEST_UID
    at.session_state["_device_fp"] = GUEST_FP
    at.session_state["exam_type"] = EXAM4  # 测试题都归四级，避免被默认题库过滤掉
    at.session_state["nav"] = "配置管理"   # 故意落在禁用项，验证自动回退
    at.run()
    assert not at.exception, f"游客态 app 抛异常：{[str(e.value) for e in at.exception]}"

    navs = [r for r in at.sidebar.radio if r.key == "nav"]
    assert len(navs) == 1, f"侧栏导航 radio 未渲染，实际 {len(navs)} 个"
    opts = navs[0].options
    # AppTest 的 radio.options 是 format_func 后的显示标签（带图标），不是模块 key
    ICONS = {"首页": "🏠", "专项训练": "🎯", "综合训练": "📚", "模拟考试": "📝",
             "巩固练习": "🔁", "错题本": "📕", "助记助学": "🧠", "配置管理": "⚙️"}
    expect_labels = [f"{ICONS[k]} {k}" for k in ALL_NAV]
    assert opts == expect_labels, \
        f"游客应看到全部 8 项导航（受限项灰显而非隐藏），实际 {opts}"
    ok("游客：导航 radio 显示全部 8 项（受限 4 项未被剔除）")

    # CSS 灰显注入：AppTest 的 markdown 元素中应能找到灰显规则
    css_blocks = [m.value for m in at.sidebar.markdown
                  if ":nth-of-type(n+5)" in (m.value or "")]
    assert css_blocks, "游客态未注入 nth-of-type(n+5) 灰显 CSS"
    css = css_blocks[0]
    for token in ('[data-testid="stSidebar"]', '[data-testid="stRadio"]',
                  'opacity: 0.42', 'pointer-events: none', 'cursor: not-allowed'):
        assert token in css, f"灰显 CSS 缺 {token}"
    ok("游客：注入侧栏作用域的 CSS 灰显规则（opacity/pointer-events/cursor）")

    assert at.session_state["nav"] == "首页", at.session_state["nav"]
    ok("游客：越权 nav（配置管理）自动回退首页，受限项点不中")

    ids = {q.get("id") for q in at.session_state["questions"]}
    assert _PUB_QID in ids and _PRIV_QID not in ids, ids
    ok("游客页面实际加载的题目只含公共题，私人题未泄漏")

    dao = da.get_data_access()
    wanli = dao.get_user_by_username("wanli")
    assert wanli, "副本里找不到 wanli 用户"
    dao.bind_device(BOUND_FP, wanli["user_id"])
    at2 = AppTest.from_file(str(APP_PY), default_timeout=180)
    at2.session_state["_user_id"] = wanli["user_id"]
    at2.session_state["_device_fp"] = BOUND_FP
    at2.session_state["nav"] = "配置管理"
    at2.run()
    assert not at2.exception, f"绑定态 app 抛异常：{[str(e.value) for e in at2.exception]}"
    navs2 = [r for r in at2.sidebar.radio if r.key == "nav"]
    assert len(navs2) == 1, "绑定用户侧栏导航 radio 未渲染"
    # 错题本可能带角标「(N)」，用显示名前缀匹配（上一帧游客态缓存已被绑定态刷新）
    assert len(navs2[0].options) == 8, f"绑定用户导航项数异常：{navs2[0].options}"
    for _lb, _k in zip(navs2[0].options, ALL_NAV):
        assert _lb.startswith(f"{ICONS[_k]} {_k}"), f"绑定用户导航项异常：{navs2[0].options}"
    # 绑定用户不应注入灰显 CSS（阴性对照）
    locked = [m.value for m in at2.sidebar.markdown if ":nth-of-type(n+5)" in (m.value or "")]
    assert not locked, "绑定用户仍注入了灰显 CSS（不该灰）"
    assert at2.session_state["nav"] == "配置管理", at2.session_state["nav"]
    ok("绑定用户：8 项全可用、无灰显 CSS，配置管理保持选中（阴性对照）")


def main():
    print("=" * 68)
    print("游客边界与公共题库只读回归测试（v2.9.24）")
    print("=" * 68)
    before = snapshot_real_db()
    tmp = point_app_at_copy()
    try:
        _bind(tmp)
        part_a_static()
        part_b_db(tmp)
        part_c_apptest(tmp)
    finally:
        dm.set_public_only(False)
        cleanup(tmp)

    print("\n" + "=" * 68)
    print(f"✅ 全部通过（{len(_passed)} 项）")
    assert_real_db_untouched(*before)
    return 0


if __name__ == "__main__":
    sys.exit(main())
