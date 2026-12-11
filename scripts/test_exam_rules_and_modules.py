# -*- coding: utf-8 -*-
"""
考试规则按考试类型配置 + 综合训练独立模块 回归测试（v2.9.26）

覆盖：
  A. 规则解析：resolve_mock_rule 系统默认 + 用户个人覆盖，categories 不可覆盖
  B. 配置页：出现「模拟考试设置」段，按当前题库科目渲染；默认仍取真实试卷值
  C. mock_exam._exam_cfg 走统一解析（开始页/答题页/计分页同一份）
  D. 导航：综合训练独立成侧栏模块，位于专项训练之后、模拟考试之前；游客可见
  E. 综合训练页：开始按钮 + 只列综合训练草稿；专项页不再有综合训练卡片/草稿
  F. 串台防护：spec_mode 不符时两页都回到 idle
  G. 管理后台：新建题库表单不再有「考试规则」控件
  H. 阴性对照：旧写法（一个题库多套 exam_rules 表 / 后台规则段）均不存在
"""
import ast
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts._testenv import point_app_at_copy, cleanup, sha256  # noqa: E402

REAL_DB = ROOT / "data" / "exmsys.db"
_real_sha = sha256(REAL_DB)
_tmp = point_app_at_copy(quiet=True)

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import utils.data_manager as dm  # noqa: E402

_passed = []


def ok(msg):
    _passed.append(msg)
    print(f"  [OK] {msg}")


def _src(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# ---------------- A. 规则解析 ----------------
def test_resolve_rule():
    print("\n[A] 规则解析：系统默认 + 用户覆盖")
    base = dm.resolve_mock_rule("psychology", "心理学会咨询师四级", {})
    assert base["single_count"] == 150, base
    assert base["multi_count"] == 50 and base["judge_count"] == 50, base
    ok("四级心理学综合默认仍为 150/50/50（真实试卷）")

    junior = dm.resolve_mock_rule("junior_basic", "心理协会咨询师初级", {})
    assert junior["single_count"] == 75 and junior["indefinite_count"] == 5, junior
    ok("初级基础知识默认仍为 75 单选 + 5 案例小问")

    override = dm.resolve_mock_rule(
        "psychology", "心理学会咨询师四级",
        {"mock_rules": {"psychology": {"single_count": 99, "time_minutes": 90}}},
    )
    assert override["single_count"] == 99 and override["time_minutes"] == 90, override
    assert override["multi_count"] == 50, "未覆盖字段应保持默认"
    ok("用户覆盖只改指定字段，其余保持默认")

    # 阴性对照：categories 不能通过 mock_rules 覆盖
    fake = dm.resolve_mock_rule(
        "junior_basic", "心理协会咨询师初级",
        {"mock_rules": {"junior_basic": {"categories": ["乱改"]}}},
    )
    assert fake["categories"] == dm.MOCK_EXAM_CONFIG["junior_basic"]["categories"], fake
    ok("阴性对照：categories 不受用户覆盖影响（防两科串题）")

    # 不同科目互不干扰
    other = dm.resolve_mock_rule(
        "counseling", "心理学会咨询师四级",
        {"mock_rules": {"psychology": {"single_count": 99}}},
    )
    assert other["single_count"] == 140, other
    ok("阴性对照：改 psychology 不影响 counseling")


# ---------------- B. 配置页 ----------------
def _render_config():
    import pages.settings as settings
    settings._show_tab_config()


def test_config_form():
    print("\n[B] 配置页：模拟考试设置段")
    at = AppTest.from_function(_render_config, default_timeout=90)
    at.run()
    assert not at.exception, f"配置页抛异常：{[str(e.value) for e in at.exception]}"
    texts = [str(m.value) for m in at.markdown]
    assert any("模拟考试设置" in t for t in texts), f"缺模拟考试设置段：{texts[-15:]}"
    ok("配置页出现「模拟考试设置」段")

    labels = [str(x.label) for x in at.number_input]
    assert "单选题数" in labels and "考试时长（分钟）" in labels, labels
    ok("按当前题库科目渲染时长/题数/分值输入框")

    # 四级两科各 9 个字段：expanders 里的控件默认折叠但仍在 tree
    assert labels.count("单选题数") == 2, f"四级应有两科单选题数：{labels}"
    ok("四级渲染两科（心理学综合 + 咨询实务）各一套规则")


# ---------------- C. _exam_cfg 统一解析 ----------------
def test_exam_cfg_source():
    print("\n[C] mock_exam._exam_cfg 统一走 resolve_mock_rule")
    src = _src("pages/mock_exam.py")
    tree = ast.parse(src)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    f = funcs["_exam_cfg"]
    calls = {ast.unparse(n.func) for n in ast.walk(f) if isinstance(n, ast.Call)}
    assert "resolve_mock_rule" in calls, calls
    assert "get_mock_exam_config" not in calls, "仍在直读 get_mock_exam_config"
    ok("_exam_cfg 调用 resolve_mock_rule，不再直读题库注册 config")

    # 全部调用点都走 _exam_cfg（不允许旁路直读 MOCK_EXAM_CONFIG[subject]）
    direct = [
        ast.unparse(n) for n in ast.walk(tree)
        if isinstance(n, ast.Subscript)
        and "MOCK_EXAM_CONFIG" in ast.unparse(n.value)
    ]
    assert not direct, f"存在绕过 _exam_cfg 的直读：{direct}"
    ok("阴性对照：无绕过 _exam_cfg 的 MOCK_EXAM_CONFIG 直读")


# ---------------- D. 导航 ----------------
def test_nav():
    print("\n[D] 导航：综合训练独立模块")
    src = _src("app.py")
    tree = ast.parse(src)
    assigns = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and any(getattr(t, "id", "") == "menu_items" for t in n.targets)
    ]
    assert assigns, "找不到 menu_items"
    keys = [ast.literal_eval(k) for k in assigns[0].value.keys]
    assert keys == ["首页", "专项训练", "综合训练", "模拟考试", "巩固练习",
                    "错题本", "助记助学", "配置管理"], keys
    ok("侧栏顺序：专项训练 → 综合训练 → 模拟考试（并列）")

    body = ast.get_source_segment(src, assigns[0]) or ""
    assert "GUEST_DISABLED_NAV" not in body
    guest = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and any(getattr(t, "id", "") == "GUEST_DISABLED_NAV" for t in n.targets)
    ]
    disabled = {ast.literal_eval(e) for e in guest[0].value.elts}
    assert "综合训练" not in disabled, disabled
    ok("游客可见综合训练（与专项训练一致）")

    # 路由确实指向新模块
    assert "from pages.comprehensive import show_comprehensive" in src, "缺路由"
    ok("app.py 有综合训练路由")


# ---------------- E. 两个页面的开始态 ----------------
def _inject_questions(at):
    """给 AppTest 注入题目（直接读副本库，不经 app.py 的自动建用户）"""
    import utils.data_manager as dm
    dm.set_current_user(None)
    qs = dm.load_questions()
    assert qs, "副本库没有题目"
    at.session_state["questions"] = qs
    at.session_state["exam_type"] = "心理学会咨询师四级"
    at.session_state["_user_id"] = dm.get_current_user_id() if hasattr(dm, "get_current_user_id") else "test"
    return at


def _render_comp():
    import pages.comprehensive as comp
    comp.show_comprehensive()


def _render_spec():
    import pages.specialized as spec
    spec.show_specialized()


def test_pages():
    print("\n[E] 综合训练 / 专项训练 开始页")
    at = _inject_questions(AppTest.from_function(_render_comp, default_timeout=90))
    at.run()
    assert not at.exception, f"综合训练页抛异常：{[str(e.value) for e in at.exception]}"
    b = [x for x in at.button if (x.key or "") == "spec_start_comprehensive"]
    assert b, "综合训练页缺开始按钮"
    ok("综合训练页渲染正常，含「开始综合训练」按钮")

    at2 = _inject_questions(AppTest.from_function(_render_spec, default_timeout=90))
    at2.run()
    assert not at2.exception, f"专项训练页抛异常：{[str(e.value) for e in at2.exception]}"
    # 页面函数直接调用（不经 app.py 路由），spec_state 由 AppTest 初帧决定
    assert not [x for x in at2.button if (x.key or "") == "spec_start_comprehensive"], \
        "专项训练页不应再有综合训练按钮（阴性对照）"
    spec_cards = [str(x.label) for x in at2.button if "开始训练" in str(x.label)]
    assert spec_cards, f"专项训练页应有板块训练按钮：{[str(x.label) for x in at2.button]}"
    ok("专项训练页不再有综合训练卡片，板块训练按钮保留（阴性对照）")

    # 源码级守卫：专项页不再定义 _start_comprehensive / comp_* 统计
    spec_src = _src("pages/specialized.py")
    tree = ast.parse(spec_src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert "_start_comprehensive" not in names, "专项页仍定义综合训练抽题函数"
    assert "comp_case_enabled" not in spec_src, "专项页仍有综合训练案例题统计"
    ok("阴性对照：专项页源码无综合训练抽题函数与 comp_* 统计")

    comp_src = _src("pages/comprehensive.py")
    c_tree = ast.parse(comp_src)
    imports = set()
    for n in ast.walk(c_tree):
        if isinstance(n, ast.ImportFrom) and n.module == "pages.specialized":
            imports.update(a.name for a in n.names)
    assert {"_show_spec_running", "_show_spec_result", "_resume_spec_draft"} <= imports, imports
    ok("综合训练页复用专项训练的答题/结果/草稿恢复引擎")


# ---------------- F. 串台防护 ----------------
def _guard_src(func_name, src):
    tree = ast.parse(src)
    f = next(n for n in ast.walk(tree)
             if isinstance(n, ast.FunctionDef) and n.name == func_name)
    seg = ast.get_source_segment(src, f) or ""
    assert "spec_mode" in seg, f"{func_name} 缺 spec_mode 归属校验"
    ok(f"{func_name} 有 spec_mode 归属校验（防串台）")


def test_guards():
    print("\n[F] 模块切换串台防护")
    _guard_src("show_specialized", _src("pages/specialized.py"))
    _guard_src("show_comprehensive", _src("pages/comprehensive.py"))


# ---------------- G. 后台规则段 ----------------
def test_admin_no_rules():
    print("\n[G] 管理后台：新建题库无考试规则控件")
    src = _src("pages/admin.py")
    tree = ast.parse(src)
    f = next(n for n in ast.walk(tree)
             if isinstance(n, ast.FunctionDef) and n.name == "_create_bank_form")
    seg = ast.get_source_segment(src, f) or ""
    for label in ("时长（分钟）", "单选数量", "多选数量", "判断数量", "案例小问数",
                  "案例每问分值", "抽题板块白名单"):
        assert label not in seg, f"后台仍有规则控件：{label}"
    ok("新建题库表单已无规则控件（时长/题量/分值/板块白名单）")

    # 仍写 exam_config 默认值（兼容历史读取），但不从控件取值
    assert "get_default_bank_exam_config()" in seg, "未写默认 exam_config"
    ok("exam_config 仍写系统默认值（兼容历史读取）")


# ---------------- H. 阴性对照：不建 exam_rules 表 ----------------
def test_no_exam_rules_table():
    print("\n[H] 阴性对照：没有 exam_rules 表/多套规则实现")
    for rel in ("utils/data_access.py", "utils/data_access_pg.py", "utils/data_manager.py"):
        src = _src(rel)
        assert "exam_rules" not in src, f"{rel} 出现 exam_rules 表"
    ok("数据层无 exam_rules 表（按考试类型配置，不是题库下多套）")


def main():
    print("=" * 62)
    print("考试规则按考试类型配置 + 综合训练独立模块 回归测试（v2.9.26）")
    print("=" * 62)
    test_resolve_rule()
    test_config_form()
    test_exam_cfg_source()
    test_nav()
    test_pages()
    test_guards()
    test_admin_no_rules()
    test_no_exam_rules_table()

    assert sha256(REAL_DB) == _real_sha, "真实库被改动！"
    print(f"\n真实库 sha256 未变：{_real_sha[:16]}...")
    print(f"\n全部通过：{len(_passed)} 项")
    cleanup(_tmp)


if __name__ == "__main__":
    main()
