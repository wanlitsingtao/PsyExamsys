# -*- coding: utf-8 -*-
"""
案例题进综合训练 + 配置项对齐 回归测试（2026-09-28，v2.8）

修的问题
    v2.7 初版
      1. 综合训练**完全没有案例题通道**：`_start_comprehensive` 调
         `extract_questions` 时没传 `indefinite_count`（默认 0）→ 案例题永远抽不到。
      2. `get_all_categories` 不统计案例题 → 板块 "总 N 题" 与 单选+多选+判断 之和
         对不上，综合训练可抽题数被低估。
      3. 答题页题型段标签硬编码 "单选/多选/判断" 三段 → 案例题被并进"判断"段显示。
    v2.8 修正（用户明确口径）
      4. **知识板块的专项训练不出案例题**，只有综合训练才出。
      5. 综合训练出不出案例题，改为**复选框**开关（`comp_case_enabled`），
         默认**不勾选**。
      6. **案例题以「案例」为单位**：case_count=1 即 1 个案例，该案例下有多少
         子题就带出多少，**不对子题数量做限制**。
      7. **模拟考试退出系统配置**：题数与时长一律走内置 `MOCK_EXAM_CONFIG`
         （模拟真实的固定试卷），`get_mock_exam_config()` 已移除。

本测试验证
    Part A 数据层（临时副本库）：
      1. DEFAULT_CONFIG 含 comp_case_enabled（布尔，默认 False），且**不含**任何
         spec_case_count / comp_case_count / exam_* 遗留键
      2. get_all_categories 的 total == single+multi+judge+case（四项和自洽）
      3. 综合训练：comp_case_enabled=True 时卷末出现案例题，且全部带 case_background
      4. 综合训练：comp_case_enabled=False 时不出案例题
      5. 案例题按「案例个数」抽取：case_count=1 → 恰好 1 个案例的全部子题，
         子题数不设上限（≥1 且与该案例真实子题数一致）
      6. 案例子题成组、组内按 index_num 有序
      7. 知识板块专项训练（case_count=0）：**任何板块都不出案例题**，
         含混入案例子题的板块（四级"异常心理学"）也不出
      8. 题库整体无案例题（初级）时 extract_case_questions 返回 []，不报错
      9. get_case_group_count 统计案例**个数**（非子题数）
     10. exam_type 隔离：抽案例题不会串到别的题库
    Part B 模拟考内置规则（v2.8：退出配置）：
     11. MOCK_EXAM_CONFIG 三层固定模型与真实试卷一致
     12. 系统配置层已无 exam_* 键；`get_mock_exam_config` 已移除；
         MOCK_EXAM_CONFIG 不因用户配置变化而改变
    Part C 页面（AppTest，走 _testenv 副本，真实库只读）：
     13. 配置页出现复选框「综合训练中出案例题」，且**没有**任何"其中案例题数"
         数字输入框，也**没有**模拟考试题数/时长入口
     14. 配置页出现"综合训练设置"段（含每轮总数）
     15. 专项训练开始页渲染无异常
     16. 勾选「综合训练中出案例题」+ 点「保存设置」提交后：「案例题数量」由置灰
         转为可编辑（默认 1）——v2.9.10 配置页表单化，控件改动不再即时重跑，
         需点保存才提交（改造前是"勾选即展开数量框"）
     17. 勾选后进入综合训练：卷末出现案例题，答题页出现「🟣 案例题」题型段标签
     18. 案例题作答页展示「案例背景」expander 且正文渲染
     19. 取消勾选后综合训练不再出案例题（配置真正可控）
     20. 板块专项训练（走页面按钮）不出案例题

安全
    Part A/B 全程在副本库（从真实库 SQLite backup），真实库只读；
    Part C 走 scripts/_testenv.py 改道。
    收尾校验真实库 sha256 + 体积未变。
"""

import sys
import tempfile
from collections import Counter
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ---- 隔离开关（必须在 import utils.* 之前设置）----
# 本脚本的数据层用例会把 da.SQLITE_DB / dm.DATA_DIR 指到临时库，但那只改
# 「库文件路径」、**不改「库模式」**：本机只要存在 .streamlit/secrets.toml
# （或 SUPABASE_DB_URL 之类），get_db_mode() 就解析成 supabase，测试数据直接
# 写进**云端生产库**（2026-10-09 实际发生过）。这里显式钉死 sqlite；
# 走 AppTest 的部分再由 _testenv.point_app_at_copy() 叠加副本改道（双保险）。
os.environ["EXMSYS_DB_MODE"] = "sqlite"

import utils.data_access as da  # noqa: E402
import utils.data_manager as dm  # noqa: E402
import utils.account_manager as acct  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from _testenv import snapshot_real_db, assert_real_db_untouched, cleanup  # noqa: E402

EXAM4 = "心理学会咨询师四级"
EXAM3 = "心理学会咨询师三级"
EXAM1 = "心理协会咨询师初级"
_passed = []


def ok(msg):
    _passed.append(msg)
    print(f"✅ {len(_passed):2d}. {msg}")


def _bind(tmp: Path):
    """把数据层重定向到副本库"""
    da.SQLITE_DB = tmp / "exmsys.db"
    dm.SQLITE_DB = da.SQLITE_DB
    dm.DATA_DIR = tmp
    dm.BACKUP_DIR = tmp / "backup"
    dm.DRAFTS_DIR = tmp / "drafts"
    da.reset_data_access()
    dm._dao = None
    dm._current_user_id = None


# ==================== Part A：数据层 ====================

def part_a_data_layer(tmp: Path):
    print("-" * 68)
    print("Part A 数据层（副本库）")
    print("-" * 68)

    _bind(tmp)
    dm.set_current_user(None)   # 公共题库视角
    dm.invalidate_rerun_cache()

    # ---- 1. 配置键：comp_case_enabled + comp_case_count 在，exam_* 全不在 ----
    assert "comp_case_enabled" in dm.DEFAULT_CONFIG, "DEFAULT_CONFIG 缺少 comp_case_enabled"
    assert dm.DEFAULT_CONFIG["comp_case_enabled"] is False, \
        "comp_case_enabled 默认应为 False（不勾选 = 综合训练不出案例题）"
    assert dm.DEFAULT_CONFIG.get("comp_case_count") == 1, \
        "comp_case_count 默认应为 1（1 个案例）"
    legacy = [k for k in ("spec_case_count", "exam_case_count")
              if k in dm.DEFAULT_CONFIG]
    assert not legacy, f"DEFAULT_CONFIG 不应再有旧案例题计数键：{legacy}"
    exam_keys = [k for k in dm.DEFAULT_CONFIG if k.startswith("exam_")]
    assert not exam_keys, f"DEFAULT_CONFIG 不应再有 exam_* 键：{exam_keys}"
    cfg = dm.load_config()
    assert "comp_case_enabled" in cfg, "load_config() 缺少 comp_case_enabled"
    assert "comp_case_count" in cfg, "load_config() 缺少 comp_case_count"
    assert not [k for k in cfg if k.startswith("exam_")], \
        f"load_config() 仍带 exam_* 键：{[k for k in cfg if k.startswith('exam_')]}"
    ok("DEFAULT_CONFIG/load_config 含 comp_case_enabled(False) + comp_case_count(1)，"
       "已无 spec/exam_case_count 遗留键")

    # ---- 2. get_all_categories 四项和自洽 ----
    qs4 = [q for q in dm.load_questions() if q.get("exam_type") == EXAM4]
    assert qs4, "副本库应有四级题库"
    cats = dm.get_all_categories(qs4)
    bad = {c: v for c, v in cats.items()
           if v["total"] != v["single"] + v["multi"] + v["judge"] + v["case"]}
    assert not bad, f"板块 total 与四项和不一致：{bad}"
    total_case = sum(v["case"] for v in cats.values())
    n_case_db = len([q for q in qs4 if q["type"] == "案例题"])
    assert total_case == n_case_db, f"案例题统计 {total_case} != 实际 {n_case_db}"
    ok(f"get_all_categories total == single+multi+judge+case（案例题计入，共 {n_case_db} 道）")

    # ---- 9. get_case_group_count 统计案例"个数" ----
    grp = dm.get_case_group_count(exam_type=EXAM4)
    sub_ids = {q.get("case_study_id") for q in qs4 if q["type"] == "案例题" and q.get("case_study_id")}
    assert grp == len(sub_ids), f"案例个数统计 {grp} != 实际 {len(sub_ids)}"
    assert grp < n_case_db, \
        f"四级案例个数({grp})应小于案例子题数({n_case_db})，否则口径仍是按题数"
    ok(f"get_case_group_count 按「案例个数」统计：四级 {n_case_db} 道子题 → {grp} 个案例")

    # ---- 5/6. 按案例个数抽取：case_count=1 = 1 个案例的全部子题 ----
    subs = dm.extract_case_questions(1, exam_type=EXAM4, questions=qs4)
    assert subs, "四级应能抽出案例题"
    assert all(q["type"] == "案例题" for q in subs), "抽出的应全是案例题"
    cids = {q.get("case_study_id") for q in subs}
    assert len(cids) == 1, f"case_count=1 应恰好抽 1 个案例，实际 {len(cids)} 个"
    # 子题数不限：应与该案例在题库中的真实子题数一致（不是固定 10）
    the_cid = next(iter(cids))
    n_real = len([q for q in qs4 if q["type"] == "案例题" and q.get("case_study_id") == the_cid])
    assert len(subs) == n_real, \
        f"应带出该案例全部子题 {n_real} 道（子题数不设限），实际 {len(subs)} 道"
    idxs = [q.get("index_num", 0) for q in subs]
    assert idxs == sorted(idxs), f"子题未按 index_num 排序：{idxs}"
    ok(f"extract_case_questions(1) 按案例个数抽：1 个案例 / {len(subs)} 道子题"
       f"（子题数不设限），组内按 index_num 有序")

    # ---- 5b. 案例个数可配：case_count=2 → 恰好 2 个案例（四级共 2 个案例）----
    subs2 = dm.extract_case_questions(2, exam_type=EXAM4, questions=qs4)
    cids2 = {q.get("case_study_id") for q in subs2}
    assert len(cids2) == 2, f"case_count=2 应抽 2 个案例，实际 {len(cids2)} 个"
    assert len(subs2) == n_case_db, \
        f"四级只有 {grp} 个案例，抽 2 个 = 全部 {n_case_db} 道子题，实际 {len(subs2)} 道"
    # 超出案例总数时按实际数量封顶，不报错、不造题
    subs9 = dm.extract_case_questions(9, exam_type=EXAM4, questions=qs4)
    assert len({q.get("case_study_id") for q in subs9}) == grp, \
        f"case_count 超出案例总数时应封顶为 {grp} 个案例"
    ok(f"案例个数可配：case_count=2 → 2 个案例 / {len(subs2)} 道子题；"
       f"超额（9）自动封顶为 {grp} 个案例，不报错")

    # ---- 3. 综合训练（模拟 _start_comprehensive 逻辑）----
    sel = dm.extract_questions(qs4, dan_count=30, duo_count=20, pan_count=10,
                               indefinite_count=0)          # 不带案例
    assert not [q for q in sel if q["type"] == "案例题"], "indefinite_count=0 不应有案例题"
    sel_on = list(sel) + dm.extract_case_questions(1, exam_type=EXAM4, questions=qs4)
    dist_on = Counter(q["type"] for q in sel_on)
    assert dist_on["案例题"] == len(subs), f"综合卷应含案例题：{dist_on}"
    assert all(q.get("case_background")
               for q in sel_on if q["type"] == "案例题"), "案例题必须带 case_background"
    assert dist_on["single"] == 30 and dist_on["multi"] == 20 and dist_on["judge"] == 10, dist_on
    ok(f"综合训练（开关开）：卷末追加 {dist_on['案例题']} 道案例题全部带背景，"
       f"卷型 {dist_on['single']}+{dist_on['multi']}+{dist_on['judge']}+{dist_on['案例题']}")

    # ---- 4. 开关关：不抽 ----
    sel_off = list(sel)   # comp_case_enabled=False 时的行为：不 append
    assert not [q for q in sel_off if q["type"] == "案例题"], \
        "开关关闭时综合训练不应有案例题"
    ok("综合训练（开关关）：只有单选+多选+判断，不出案例题（默认状态）")

    # ---- 7. 知识板块专项训练：case_count=0 → 一律不出案例题 ----
    sel_abn = dm.extract_questions_by_category(
        qs4, category="异常心理学", dan_count=30, duo_count=20, pan_count=10, case_count=0)
    abn_dist = Counter(q["type"] for q in sel_abn)
    assert abn_dist["single"] == 30 and abn_dist["multi"] == 20 and abn_dist["judge"] == 10, abn_dist
    assert abn_dist["案例题"] == 0, \
        f"知识板块专项训练不应出案例题（异常心理学混有 1 道案例子题也不带出）：{abn_dist}"
    ok("知识板块专项训练（case_count=0）只出单选/多选/判断，"
       "即使板块内混有案例子题也不带出")

    # 全部板块逐一确认
    leaked = []
    for cat in cats:
        if cat in ("案例题", ""):
            continue
        picked = dm.extract_questions_by_category(
            qs4, category=cat, dan_count=30, duo_count=20, pan_count=10, case_count=0)
        if [q for q in picked if q["type"] == "案例题"]:
            leaked.append(cat)
    assert not leaked, f"以下板块的专项训练漏出了案例题：{leaked}"
    ok(f"四级全部 {len([c for c in cats if c not in ('案例题', '')])} 个知识板块专项训练均无案例题")

    # ---- 8. 无案例题的题库整体降级 ----
    assert dm.extract_case_questions(1, exam_type=EXAM1) == [], "初级题库无案例题应返回 []"
    assert dm.get_case_group_count(exam_type=EXAM1) == 0, "初级案例个数应为 0"
    ok(f"题库整体无案例题（{EXAM1}）时按案例抽取返回 []、个数统计为 0，不报错")

    # ---- 10. exam_type 隔离 ----
    subs3 = dm.extract_case_questions(1, exam_type=EXAM3)
    assert subs3, "三级应有案例题"
    assert all(q.get("exam_type") == EXAM3 for q in subs3), "三级例题不能串到别的题库"
    assert not ({q["id"] for q in subs3} & {q["id"] for q in subs}), \
        "四级与三级的案例题不应重叠"
    ok(f"exam_type 隔离：三级抽到 {len(subs3)} 道子题、四级抽到 {len(subs)} 道，互不串号")


# ==================== Part B：模拟考内置规则（v2.8 退出配置） ====================

def part_b_mock_exam_builtin(tmp: Path):
    print("-" * 68)
    print("Part B 模拟考内置规则（v2.8：系统配置不再暴露模拟考）")
    print("-" * 68)

    _bind(tmp)
    dm.set_current_user(None)

    F = ("single_count", "multi_count", "judge_count", "indefinite_count")
    FIXED = {
        "psychology": (150, 50, 50, 0),
        "counseling": (140, 60, 0, 10),
        "junior_psychology": (200, 100, 0, 0),
    }

    # ---- 11. 内置固定试卷模型与真实一致 ----
    for k, exp in FIXED.items():
        c = dm.MOCK_EXAM_CONFIG[k]
        got = tuple(c[x] for x in F)
        assert got == exp, f"{k} 内置模型被改写：got={got} expect={exp}"
        assert c["time_minutes"] == 120, f"{k} 时长应为 120 分钟"
    assert dm.MOCK_EXAM_CONFIG["counseling"]["indefinite_score"] == 0.8
    ok("MOCK_EXAM_CONFIG 三层固定模型 == 真实试卷（150/50/50 · 140/60/0+10 · 200/100/0，均 120 分钟）")

    # ---- 12. 配置层已无模拟考入口；改配置不影响内置模型 ----
    assert not hasattr(dm, "get_mock_exam_config"), \
        "get_mock_exam_config() 应已于 v2.8 移除"
    assert not [k for k in dm.DEFAULT_CONFIG if k.startswith("exam_")], \
        "DEFAULT_CONFIG 不应有 exam_* 键"
    snapshot = {k: dict(v) for k, v in dm.MOCK_EXAM_CONFIG.items()}
    # 即使往配置里塞历史键，也不应影响模拟考
    dm.save_config({"exam_single_count": 7, "exam_time_minutes": 45,
                    "exam_case_count": 18, "spec_case_count": 5, "comp_case_count": 5})
    assert dm.MOCK_EXAM_CONFIG == snapshot, \
        "写入历史 exam_* 键不应改变内置模拟考模型"
    ok("系统配置已无模拟考入口：get_mock_exam_config 移除、exam_* 键写入也不影响内置模型")

    # mock_exam.py 直读 MOCK_EXAM_CONFIG（静态检查）
    src = (ROOT / "pages" / "mock_exam.py").read_text(encoding="utf-8")
    assert "get_mock_exam_config" not in src, "mock_exam.py 仍有 get_mock_exam_config 残留引用"
    assert "MOCK_EXAM_CONFIG" in src, "mock_exam.py 应直读 MOCK_EXAM_CONFIG"
    ok("pages/mock_exam.py 全部直读 MOCK_EXAM_CONFIG（无 get_mock_exam_config 残留）")


# ==================== Part C：页面 ====================

def part_c_app_page(copy_dir: Path):
    print("-" * 68)
    print("Part C 页面（AppTest + 副本库）")
    print("-" * 68)

    _bind(copy_dir)
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    assert not at.exception, f"应用抛出异常：{[str(e.value) for e in at.exception]}"
    ok("app.py 首次渲染无异常")

    # ---- 13/14. 配置页：复选框在、案例题数字框与模拟考入口都不在 ----
    at.session_state["nav"] = "配置管理"
    at.run()
    assert not at.exception, f"配置页抛异常：{[str(e.value) for e in at.exception]}"
    labels = [n.label for n in at.number_input]
    cb_labels = [c.label for c in at.checkbox]
    md_texts = " ".join(m.value for m in at.markdown)

    assert "综合训练中出案例题" in cb_labels, \
        f"配置页缺少复选框「综合训练中出案例题」，实际复选框：{cb_labels}"
    # v2.9.10：配置页表单化后「案例题数量」**常显**，未勾选时置灰（不再隐藏）
    assert [lb for lb in labels if "案例题数量" in lb], \
        f"「案例题数量」输入框应常显（未勾选时置灰），实际数字框：{labels}"
    assert at.number_input(key="cfg_comp_case_count").disabled is True, \
        "未勾选「综合训练中出案例题」时「案例题数量」应置灰（disabled=True）"
    assert not [lb for lb in labels if "案例题数" in lb and "数量" not in lb], \
        f"配置页不应再有旧的「其中案例题数」数字输入框：{labels}"
    assert not [lb for lb in labels if "模拟" in lb], \
        f"配置页不应再有模拟考试题数/时长输入框：{labels}"
    assert "综合训练设置" in md_texts, "配置页缺少「综合训练设置」段"
    assert "每轮综合训练总数" in labels, f"缺少综合训练题数输入：{labels}"
    ok("配置页出现复选框「综合训练中出案例题」；「案例题数量」常显且未勾选时置灰；"
       "旧的「其中案例题数」与模拟考入口均不存在")

    # 复选框默认未勾选（不勾选 = 综合训练默认不出案例题）
    cb = at.checkbox(key="cfg_comp_case")
    assert cb.value is False, f"复选框默认应为未勾选，实际 {cb.value}"
    ok("复选框默认未勾选（综合训练默认按 单选+多选+判断 出题，不出案例题）")

    # v2.9.10：配置页控件包在 st.form 内 → 勾选后要点「保存设置」提交，
    # 提交后「案例题数量」转为可编辑（默认 1），语义 = 案例个数
    at.checkbox(key="cfg_comp_case").set_value(True)
    [b for b in at.button if "保存设置" in str(b.label)][0].click()
    at.run()
    assert not at.exception, f"提交配置后抛异常：{[str(e.value) for e in at.exception]}"
    cc = at.number_input(key="cfg_comp_case_count")
    assert cc.disabled is False, "勾选并提交后「案例题数量」应转为可编辑（disabled=False）"
    assert cc.value == 1, f"「案例题数量」默认应为 1，实际 {cc.value}"
    ok("勾选并点「保存设置」提交后，「案例题数量」转为可编辑（默认 1 = 抽 1 个案例）")

    # ---- 15/16/17/18/19. 专项训练页 ----
    uid_app = at.session_state["_user_id"]
    exam_app = at.session_state["exam_type"]

    # 切到含案例题的题库（三级/四级才有案例题），并重建该用户的题池
    if exam_app not in (EXAM3, EXAM4):
        at.session_state["exam_type"] = EXAM4
        at.session_state["questions"] = list(
            da.get_data_access().load_questions(exam_type=EXAM4, user_id=uid_app)
        )
        at.run()
        assert not at.exception, f"切到四级后抛异常：{[str(e.value) for e in at.exception]}"

    at.session_state["nav"] = "专项训练"
    at.run()
    assert not at.exception, f"专项训练页抛异常：{[str(e.value) for e in at.exception]}"
    assert len(at.session_state["questions"]) > 0, "题池不应为空"
    ok("专项训练开始页渲染无异常")

    # 打开综合训练案例题开关（案例个数 = 1）
    da.get_data_access().save_config(
        {"comp_case_enabled": True, "comp_case_count": 1, "comp_single_count": 20,
         "comp_multi_count": 10, "comp_judge_count": 5},
        user_id=uid_app)
    dm.invalidate_rerun_cache()
    at.run()
    assert not at.exception, f"改配置后重跑抛异常：{[str(e.value) for e in at.exception]}"

    # 走综合训练验证端到端（「案例题」不作为独立板块展示）
    try:
        btn = at.button(key="spec_start_comprehensive")
    except KeyError:
        btn = None
    assert btn is not None, "专项训练页应有「开始综合训练」按钮"
    btn.click()
    at.run()
    assert not at.exception, f"进入综合训练抛异常：{[str(e.value) for e in at.exception]}"
    assert at.session_state["spec_state"] == "running", "应进入答题状态"
    sq = at.session_state["spec_questions"]
    dist = Counter(q["type"] for q in sq)
    assert dist["案例题"] > 0, f"勾选后综合训练卷里应含案例题：{dist}"
    # 案例个数为 1（子题数不限，随题库实际情况）
    case_cids = {q.get("case_study_id") for q in sq if q["type"] == "案例题"}
    assert len(case_cids) == 1, f"综合训练应只抽 1 个案例，实际 {len(case_cids)} 个"
    md_texts = " ".join(m.value for m in at.markdown)
    assert "🟣 案例题" in md_texts, f"答题页应出现「🟣 案例题」题型段标签：{md_texts[:400]}"
    ok(f"勾选后进入综合训练：卷型 {dist['single']}+{dist['multi']}+{dist['judge']}"
       f"+{dist['案例题']}（1 个案例），答题页出现「🟣 案例题」段标签")

    # 跳到第一道案例题，验证案例背景展示（渲染在 st.expander 里）
    case_idx = next(i for i, q in enumerate(sq) if q["type"] == "案例题")
    at.session_state["spec_current"] = case_idx
    at.run()
    assert not at.exception, f"跳到案例题抛异常：{[str(e.value) for e in at.exception]}"
    exp_labels = [e.label for e in at.expander]
    assert any("案例背景" in str(lb) for lb in exp_labels), \
        f"案例题作答页应展示「案例背景」expander：{exp_labels}"
    bg_text = next(q.get("case_background", "") for q in sq if q["type"] == "案例题")
    body = " ".join(m.value for m in at.markdown)
    assert bg_text and bg_text[:20] in body, f"案例背景正文未渲染：{bg_text[:40]!r}"
    ok("案例题作答页展示「案例背景」expander 且正文渲染（子题与背景正确关联）")

    # 关闭开关 → 综合训练不应再出案例题
    da.get_data_access().save_config({"comp_case_enabled": False}, user_id=uid_app)
    dm.invalidate_rerun_cache()
    at.session_state["spec_state"] = "idle"
    at.run()
    at.button(key="spec_start_comprehensive").click()
    at.run()
    assert not at.exception, f"关案例题后进入训练抛异常：{[str(e.value) for e in at.exception]}"
    sq0 = at.session_state["spec_questions"]
    assert not [q for q in sq0 if q["type"] == "案例题"], \
        f"开关关闭时不应有案例题：{Counter(q['type'] for q in sq0)}"
    ok("取消勾选后综合训练不出案例题（配置真正可控）")

    # ---- 19. 板块专项训练（走页面）不出案例题 ----
    at.session_state["spec_state"] = "idle"
    at.run()
    btn_key = None
    for cand in ("异常心理学", "心理学导论", "咨询心理学"):
        try:
            at.button(key=f"spec_start_{cand}")
            btn_key = f"spec_start_{cand}"
            break
        except KeyError:
            continue
    assert btn_key, "专项训练页应至少有一个知识板块的开始按钮"
    at.button(key=btn_key).click()
    at.run()
    assert not at.exception, f"进入板块专项训练抛异常：{[str(e.value) for e in at.exception]}"
    sqc = at.session_state["spec_questions"]
    distc = Counter(q["type"] for q in sqc)
    assert distc["案例题"] == 0, \
        f"板块专项训练不应出案例题（{btn_key}）：{distc}"
    ok(f"板块专项训练（{btn_key.split('_', 2)[-1]}）不出案例题：卷型 "
       f"{distc['single']}+{distc['multi']}+{distc['judge']}")


def _copy_real_db(dst_dir: Path):
    """把真实库用 SQLite backup API 复制到临时目录（与 _testenv 同法，安全）"""
    import sqlite3
    dst_dir.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(str(ROOT / "data" / "exmsys.db"))
    try:
        d = sqlite3.connect(str(dst_dir / "exmsys.db"))
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def part_d_case_bg_font():
    """v2.9.21 案例背景字号统一（纯静态 + AppTest 渲染，不碰库）"""
    print("\nPart D 案例背景字号统一（v2.9.21）")

    import re
    from utils.answer_card import case_background_html

    # 1. 字号只在 app.py 的 .sx-case-bg 一处定义（20px = 1.111rem @18px 根字号）
    app_src = (ROOT / "app.py").read_text(encoding="utf-8")
    css = [m for m in re.findall(r"\.sx-case-bg\s*\{\{([^}]*)\}\}", app_src)
           if "font-size" in m]
    assert len(css) == 1, f"app.py 应恰好一处定义 .sx-case-bg 字号，实际 {len(css)}"
    assert "1.111rem" in css[0], f"字号应为 20px（1.111rem）：{css[0]}"
    assert "!important" in css[0], f"必须 !important 覆盖内联/主题字号：{css[0]}"
    ok("app.py 一处定义 .sx-case-bg 字号 = 1.111rem(20px) !important，比正文 18px 大一号")

    # 2. 统一函数：label/boxed 三形态 + HTML 转义 + 换行
    plain = case_background_html("来访者，男，34岁")
    assert 'class="sx-case-bg"' in plain and "📋 案例背景" in plain, plain
    no_label = case_background_html("背景文本", label=False)
    assert "📋" not in no_label, no_label
    boxed = case_background_html("背景文本", label=False, boxed=True)
    assert "border-left:5px solid #9c27b0" in boxed, boxed
    escaped = case_background_html("a <b> & c\nx")
    assert "&lt;b&gt;" in escaped and "&amp;" in escaped and "<br>" in escaped, escaped
    assert "<b>" not in escaped.replace("&lt;b&gt;", "").replace("<b>📋 案例背景：</b>", ""), escaped
    ok("case_background_html 三形态（默认带标题/无标题/紫色框）+ HTML 转义 + 换行保留")

    # 3. 11 处案例背景渲染点全部走统一函数，零残留散落写法
    pages = ["mock_exam.py", "specialized.py", "consolidation.py", "wrongbook.py", "statistics.py"]
    total_calls = 0
    for name in pages:
        src = (ROOT / "pages" / name).read_text(encoding="utf-8")
        calls = len(re.findall(r"case_background_html\(", src))
        total_calls += calls
        # 阴性对照：不得再有裸的 st.markdown(case_bg) / 16px 紫色框
        assert "st.markdown(case_bg)" not in src, f"{name} 仍有裸渲染"
        assert "font-size:16px;line-height:1.8" not in src, f"{name} 仍有旧 16px 字号"
    assert total_calls == 11, f"应有 11 处渲染点，实际 {total_calls}"
    ok("11 处案例背景渲染点（4 答题页 + 错题本 4 + 统计回顾 + 成绩报告）全部走统一函数，零旧字号残留")

    # 4. 阴性对照：把 app.py 字号改回 16px 必须被上面的断言抓住
    fake = app_src.replace("font-size: 1.111rem !important", "font-size: 16px !important")
    fake_css = [m for m in re.findall(r"\.sx-case-bg\s*\{\{([^}]*)\}\}", fake) if "font-size" in m]
    assert "1.111rem" not in fake_css[0], "阴性对照失效：改回 16px 竟仍被判通过"
    ok("阴性对照：字号改回 16px 后断言如期变红")


def main():
    before = snapshot_real_db()

    tmp_a = Path(tempfile.mkdtemp(prefix="exmsys_caseq_partA_"))
    try:
        _copy_real_db(tmp_a)
        part_a_data_layer(tmp_a)
        part_b_mock_exam_builtin(tmp_a)
    finally:
        import shutil
        shutil.rmtree(tmp_a, ignore_errors=True)

    from _testenv import point_app_at_copy
    tmp_c = point_app_at_copy()
    try:
        part_c_app_page(tmp_c)
    finally:
        if str(tmp_c) != str(ROOT / "data"):
            cleanup(tmp_c)

    part_d_case_bg_font()

    print("\n" + "=" * 68)
    print(f"✅ 全部通过（{len(_passed)} 项）")
    assert_real_db_untouched(*before)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as e:
        print(f"\n❌ 验收失败：{e}")
        raise SystemExit(1)
