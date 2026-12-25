"""
模拟考试系统 - 实际考试模型（固定规则，不可配置）
心理学会咨询师四级（两科独立计时、独立提交）：
  1. 心理学综合（上午）：150单选×0.4 + 50多选×0.6 + 50判断×0.2 = 120分钟
  2. 咨询实务（下午）：140单选×0.4 + 60多选×0.6 + 10案例题（不定项）×0.8 = 120分钟
心理协会咨询师初级（2026-12 按真实试卷，两科独立、任选一科开考）：
  1. 基础知识（95 题）：75单选×1 + 15多选×1 + 案例5问×2 = 120分钟
  2. 操作技能（90 题）：50单选×1 + 30多选×1 + 案例10问×2 = 120分钟
  多选漏选得 0.5 分；案例题（不定项）漏选/错选均 0 分。
  案例题尚未导入时，满分按实际卷面动态计算，导入后自动补齐 100 分。
"""
import streamlit as st
import time
import uuid
import logging
from datetime import datetime
from utils.data_manager import (
    MOCK_EXAM_CONFIG, SUPER_CATEGORY_MAP, extract_questions, check_answer, get_answer_display,
    batch_update_wrong_and_stats, infer_category, load_question_stats,
    save_draft, load_drafts, delete_draft,
    load_case_studies, get_case_sub_questions, get_question_stats,
    sync_session_identity, refresh_stats_cache_after_submit,
    get_mock_exam_config, get_exam_subjects, resolve_mock_rule,
    draw_case_deck,
)


def _exam_cfg(subject_key, exam_type=None):
    """统一配置解析：系统默认（内置真实试卷 / 题库注册）+ 用户个人覆盖。

    v2.9.26：模拟考试规则开放到用户「配置管理」，开始页/答题页/计分页
    都走这里取同一份，避免各页读不同来源导致卷面与计分不一致。
    """
    et = exam_type or st.session_state.get("exam_type")
    return resolve_mock_rule(subject_key, et, st.session_state.get("config") or {})

from utils.answer_card import render_answer_card, case_background_html

_logger = logging.getLogger(__name__)


def _get_cached_qstats(qid):
    """从 session_state 缓存获取题目统计；缓存缺失时回查数据库，避免切换考试类型后显示 0/0"""
    cache = st.session_state.get("mock_stats_cache", {})
    if qid in cache:
        return cache[qid]
    return get_question_stats(qid)


def show_mock_exam():
    """模拟考试入口"""
    questions = st.session_state.questions
    if not questions:
        st.warning("⚠️ 题库为空，请先在配置管理中导入题库！")
        return

    # 初始化状态
    if "mock_state" not in st.session_state:
        st.session_state.mock_state = "idle"

    if st.session_state.mock_state == "idle":
        _show_mock_start()
    elif st.session_state.mock_state == "psychology":
        _show_exam_subject("psychology")
    elif st.session_state.mock_state == "psychology_finished":
        _show_subject_result("psychology")
    elif st.session_state.mock_state == "counseling":
        _show_exam_subject("counseling")
    elif st.session_state.mock_state == "counseling_finished":
        _show_subject_result("counseling")
    elif st.session_state.mock_state == "junior_psychology":
        _show_exam_subject("junior_psychology")
    elif st.session_state.mock_state == "junior_psychology_finished":
        _show_subject_result("junior_psychology")
    elif st.session_state.mock_state == "junior_basic":
        _show_exam_subject("junior_basic")
    elif st.session_state.mock_state == "junior_basic_finished":
        _show_subject_result("junior_basic")
    elif st.session_state.mock_state == "junior_skill":
        _show_exam_subject("junior_skill")
    elif st.session_state.mock_state == "junior_skill_finished":
        _show_subject_result("junior_skill")
    elif st.session_state.mock_state == "__custom__":
        _show_exam_subject("__custom__")
    elif st.session_state.mock_state == "__custom__finished":
        _show_subject_result("__custom__")
    elif st.session_state.mock_state == "all_finished":
        _show_final_result()


def _show_mock_start():
    """显示模拟考试开始界面"""
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    _subjects = get_exam_subjects(_exam_type)

    if "__custom__" in _subjects:
        _show_mock_start_custom()
    elif "junior_basic" in _subjects:
        _show_mock_start_junior()
    else:
        _show_mock_start_four()

    # ---- 历史草稿列表（如有，仅显示当前题库的草稿） ----
    mock_drafts = [d for d in load_drafts("mock")
                   if not d.get("exam_type") or d.get("exam_type") == _exam_type]
    if mock_drafts:
        st.markdown("---")
        st.markdown("### 📂 未完成的考试（点击继续作答）")
        SUBJECT_LABELS = {
            "psychology": "心理学综合",
            "counseling": "咨询实务",
            "junior_psychology": "心理学综合",
            "junior_basic": "基础知识",
            "junior_skill": "操作技能",
            "__custom__": "自定义题库",
        }
        for draft in mock_drafts:
            d_id = draft.get("draft_id", "")
            d_sub = SUBJECT_LABELS.get(draft.get("subject_key", ""), draft.get("subject_key", ""))
            d_answered = len(draft.get("answers", {}))
            d_total = len(draft.get("question_ids", []))
            remaining_sec = draft.get("remaining_seconds", 0)
            remaining_str = f"{int(remaining_sec)//60:02d}:{int(remaining_sec)%60:02d}"
            d_saved = draft.get("saved_at", "")
            dcol1, dcol2, dcol3 = st.columns([5, 2, 1])
            dcol1.markdown(
                f"**{d_sub}**　已答 {d_answered}/{d_total} 题　"
                f"剩余时间 {remaining_str}　🕐 {d_saved}"
            )
            if dcol2.button("▶ 继续作答", key=f"mock_resume_{d_id}", use_container_width=True, type="primary"):
                _resume_mock_draft(draft)
            if dcol3.button("🗑", key=f"mock_del_draft_{d_id}", use_container_width=True, help="删除此草稿"):
                delete_draft("mock", d_id)
                st.rerun()
        st.markdown("---")


def _show_mock_start_custom():
    """管理员新建题库 — 单科制开始界面（规则来自 exam_banks.exam_config）"""
    _et = st.session_state.get("exam_type", "")
    cfg = _exam_cfg("__custom__", _et)
    st.markdown(f"### 🚀 {cfg.get('name', _et)} — 模拟考试")
    st.markdown(f"本题库的考试规则由管理员在「管理员 → 题库管理」中维护。")
    total_q = (cfg.get("single_count", 0) + cfg.get("multi_count", 0)
               + cfg.get("judge_count", 0) + cfg.get("indefinite_count", 0))
    full_score = (cfg.get("single_count", 0) * cfg.get("single_score", 0)
                  + cfg.get("multi_count", 0) * cfg.get("multi_score", 0)
                  + cfg.get("judge_count", 0) * cfg.get("judge_score", 0)
                  + cfg.get("indefinite_count", 0) * cfg.get("indefinite_score", 0))
    st.markdown(f"- 计划题数 **{total_q}** 道 | 计划满分 **{full_score:g}** 分 "
                f"| **{cfg.get('time_minutes', 120)}** 分钟")
    st.markdown(f"- 单选 {cfg.get('single_count', 0)} 题（每题 {cfg.get('single_score', 0)} 分）"
                f" | 多选 {cfg.get('multi_count', 0)} 题（每题 {cfg.get('multi_score', 0)} 分）")
    if cfg.get("judge_count", 0):
        st.markdown(f"- 判断 {cfg['judge_count']} 题（每题 {cfg.get('judge_score', 0)} 分）")
    if cfg.get("indefinite_count", 0):
        st.markdown(f"- 案例题 {cfg['indefinite_count']} 小问"
                    f"（每问 {cfg.get('indefinite_score', 0)} 分）")
    cats = cfg.get("categories") or []
    if cats:
        st.markdown(f"- 抽题板块：{'、'.join(cats)}")
    st.caption("题量不足时按题库实际情况抽取，满分按实际卷面计算。")
    st.markdown("---")
    if st.button("开始模拟考试", key="start_custom", use_container_width=True, type="primary"):
        _start_subject("__custom__")


def _show_mock_start_junior():
    """心理协会咨询师初级 — 双科制开始界面（两科独立、任选一科）"""
    _et = st.session_state.get("exam_type", "心理协会咨询师初级")
    st.markdown("### 🚀 心理协会咨询师初级 — 模拟考试")
    st.markdown("两科**独立计时、独立交卷**，可任选一科开始；每科满分 100 分、120 分钟。")

    # 案例题是否已导入：按本科 subject_key 分别判断（两科各自独立提示）
    def _cases_ready(key):
        try:
            return bool([cs for cs in load_case_studies(exam_type=_et, subject_key=key)
                         if get_case_sub_questions(cs["id"])])
        except Exception:
            return False

    cols = st.columns(2)
    for col, key in zip(cols, ("junior_basic", "junior_skill")):
        cfg = _exam_cfg(key)
        with col:
            icon = "📘" if key == "junior_basic" else "📗"
            st.markdown(f"#### {icon} 初级 - {cfg['name']}")
            total_q = cfg["single_count"] + cfg["multi_count"] + cfg["indefinite_count"]
            full_score = (cfg["single_count"] * cfg["single_score"]
                          + cfg["multi_count"] * cfg["multi_score"]
                          + cfg["indefinite_count"] * cfg["indefinite_score"])
            st.markdown(f"- 总题数 **{total_q}** 道 | 满分 **{full_score:.0f}** 分 | **{cfg['time_minutes']}** 分钟")
            st.markdown(f"- 单选 {cfg['single_count']} 题（每题 {cfg['single_score']} 分）")
            st.markdown(f"- 多选 {cfg['multi_count']} 题（每题 {cfg['multi_score']} 分）")
            st.markdown(f"- 案例题 {cfg['case_count']} 道（{cfg['indefinite_count']} 小问，每问 {cfg['indefinite_score']} 分）")
            _case_from = cfg["single_count"] + cfg["multi_count"] + 1
            st.markdown(f"- 题号：单选 1–{cfg['single_count']}，多选 {cfg['single_count'] + 1}–{_case_from - 1}，案例 {_case_from}–{total_q}")
            st.markdown(f"- 知识模块：{'、'.join(cfg['categories'])}")
            if not _cases_ready(key):
                actual_q = cfg["single_count"] + cfg["multi_count"]
                actual_score = cfg["single_count"] * cfg["single_score"] + cfg["multi_count"] * cfg["multi_score"]
                st.info(f"📌 案例题尚未导入，本次实际 **{actual_q}** 题 / 满分 **{actual_score:.0f}** 分；导入后自动补齐。")

    # 🩸 开始按钮必须放在独立的同一行 st.columns 里（v2.9.22）：
    # 两科「知识模块」条数不同（基础 10 项 vs 技能 4 项），换行数不等；
    # 若按钮跟着各列内容排，左列会被多出的行顶低约 19px，两按钮底端不齐。
    # 抽出来统一渲染后，两个 st.button 落在同一 horizontal block，天然顶/底对齐。
    _btn_cols = st.columns(2)
    for col, key in zip(_btn_cols, ("junior_basic", "junior_skill")):
        with col:
            st.markdown("---")
            _name = _exam_cfg(key)["name"]
            if st.button(f"开始{_name}", key=f"start_{key}", use_container_width=True, type="primary"):
                _start_subject(key)

    st.markdown("### 📋 考试规则")
    st.markdown("- 单选题：答对得 1 分；答错、不选得 0 分")
    st.markdown("- 多选题：答对得 1 分；**漏选得 0.5 分**；错选、多选、不选得 0 分")
    st.markdown("- 案例分析（不定项）：答对得 2 分；漏选、错选、多选、不选得 0 分")
    st.markdown("- 出题顺序：**单选题 → 多选题 → 案例题**")
    st.markdown("- 两科独立计时、独立提交，任选一科开考")
    st.markdown("- 未答题目视为错误；答错自动计入错题本")
    st.markdown("---")


def _show_mock_start_four():
    """心理学会咨询师四级 — 两科制模拟考试开始界面"""
    psy = _exam_cfg("psychology")
    cou = _exam_cfg("counseling")

    st.markdown("### 🚀 选择考试科目")
    st.markdown("请选择先考的科目（两科独立计时、独立提交）：")

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("#### 📘 第一科：心理学综合")
        st.markdown(f"- 单选 {psy['single_count']} 题（每题 {psy['single_score']} 分）")
        st.markdown(f"- 多选 {psy['multi_count']} 题（每题 {psy['multi_score']} 分）")
        st.markdown(f"- 判断 {psy['judge_count']} 题（每题 {psy['judge_score']} 分）")
        st.markdown(f"- 时间：{psy['time_minutes']} 分钟")
        st.markdown("---")
        if st.button("📘 开始心理学综合", use_container_width=True, type="primary", key="start_psy"):
            _start_subject("psychology")

    with col_b:
        st.markdown("#### 📗 第二科：咨询实务")
        st.markdown(f"- 单选 {cou['single_count']} 题（每题 {cou['single_score']} 分）")
        st.markdown(f"- 多选 {cou['multi_count']} 题（每题 {cou['multi_score']} 分）")
        if cou.get("indefinite_count", 0) > 0:
            st.markdown(f"- 案例题 {cou['indefinite_count']} 题（每题 {cou['indefinite_score']} 分）")
        st.markdown(f"- 时间：{cou['time_minutes']} 分钟")
        st.markdown("---")
        if st.button("📗 开始咨询实务", use_container_width=True, type="primary", key="start_cou"):
            _start_subject("counseling")

    st.markdown("---")

    st.markdown("### 📋 考试规则")
    st.markdown("#### 📘 第一科：心理学综合（9:30—11:30）")
    psy_total = psy["single_count"] + psy["multi_count"] + psy["judge_count"]
    psy_max = psy["single_count"] * psy["single_score"] + psy["multi_count"] * psy["multi_score"] + psy["judge_count"] * psy["judge_score"]
    st.markdown(f"- 共 **{psy_total}** 题 | 满分 **{psy_max:.0f}** 分 | 时间 **{psy['time_minutes']}** 分钟")
    st.markdown(f"  - 单选题 {psy['single_count']} 题（每题 {psy['single_score']} 分）")
    st.markdown(f"  - 多选题 {psy['multi_count']} 题（每题 {psy['multi_score']} 分）")
    st.markdown(f"  - 判断题 {psy['judge_count']} 题（每题 {psy['judge_score']} 分）")
    st.markdown(f"  - 出题顺序：**单选题 → 多选题 → 判断题**")
    st.markdown("")

    # 咨询实务
    st.markdown("#### 📗 第二科：咨询实务（13:00—15:00）")
    cou_total = cou["single_count"] + cou["multi_count"] + cou["judge_count"] + cou["indefinite_count"]
    cou_max = cou["single_count"] * cou["single_score"] + cou["multi_count"] * cou["multi_score"] + cou["judge_count"] * cou["judge_score"] + cou["indefinite_count"] * cou["indefinite_score"]
    st.markdown(f"- 共 **{cou_total}** 题 | 满分 **{cou_max:.0f}** 分 | 时间 **{cou['time_minutes']}** 分钟")
    st.markdown(f"  - 单选题 {cou['single_count']} 题（每题 {cou['single_score']} 分）")
    st.markdown(f"  - 多选题 {cou['multi_count']} 题（每题 {cou['multi_score']} 分）")
    if cou["indefinite_count"] > 0:
        st.markdown(f"  - 案例题 {cou['indefinite_count']} 题（每题 {cou['indefinite_score']} 分，围绕一个案例背景出题）")
    st.markdown(f"  - 出题顺序：**单选题 → 多选题 → 案例题**")
    st.markdown("")

    st.markdown("**规则说明：**")
    st.markdown("- 两科独立计时、独立提交")
    st.markdown("- 先考心理学综合，提交后方可进入咨询实务")
    st.markdown("- 多选题/案例题需**完全选对**才得分（漏选/多选均不得分）")
    st.markdown("- 案例题为咨询实务特有的不定项选择题，基于真实案例情境，部分题目只有一个正确答案，部分题目有多个正确答案")
    st.markdown("- 未答题目视为错误")
    st.markdown("- 答错自动计入错题本（以最后一次答题结果为准）")
    st.markdown("- 中途退出**不会**保存进度")


def _start_subject(subject_key):
    """开始某一科的考试"""
    # 如果切换到下一科，先把当前科的成绩保存到 prev
    if subject_key != st.session_state.get("mock_subject"):
        current_result = st.session_state.get("mock_result")
        if current_result is not None:
            st.session_state.mock_prev_result = current_result

    cfg = _exam_cfg(subject_key)
    session_id = str(uuid.uuid4())[:8]

    # 根据科目映射到题源，再按优先级抽取（与专项训练完全一致）
    if subject_key in ("junior_basic", "junior_skill"):
        # 初级双科：按各自知识模块过滤，避免两科互相串题
        allowed = set(_exam_cfg(subject_key).get("categories", []))
        filtered = [q for q in st.session_state.questions
                    if q.get("category", "") in allowed]
    elif subject_key == "junior_psychology":
        # legacy 单科：不按超类过滤，使用当前题库全部题目
        filtered = list(st.session_state.questions)
    elif subject_key == "__custom__":
        # 管理员新建题库：按注册表中的板块白名单抽题；白名单为空=题库全部题目
        _cats = set(cfg.get("categories") or [])
        filtered = [q for q in st.session_state.questions
                    if not _cats or q.get("category", "") in _cats]
    else:
        super_category_map = {"psychology": "心理学综合", "counseling": "咨询实务"}
        super_cat = super_category_map.get(subject_key, "")
        sub_categories = SUPER_CATEGORY_MAP.get(super_cat, [])
        filtered = [q for q in st.session_state.questions if q.get("category", "") in sub_categories]

    # 模拟考试统一采用「洗牌袋轮转随机」（2026-12-25 用户确认方案 B）：
    # 不读答题统计、不掺错题优先，按（用户 × 题库 × 科目 × 题型/案例）轮转发牌。
    _et = st.session_state.get("exam_type", "心理学会咨询师四级")
    _deck_key = f"{_et}|{subject_key}"
    _deck_uid = sync_session_identity()

    indefinite_count = cfg.get("indefinite_count", 0)
    # 案例题：模拟考试保持**内置真实试卷规则** —— 按"子题数量"凑够
    # cfg["indefinite_count"]（如咨询实务 10 道案例小题），
    # 按案例为单位从洗牌袋抽取、子题按 index_num 排序。
    # （注意：综合训练的"案例个数"口径与此不同，见 extract_case_questions）
    case_backgrounds = {}  # {case_id: background_text} 用于 UI 展示
    case_subs_selected = []  # 被选中的案例子题列表
    if indefinite_count > 0:
        # 初级双科：按 subject_key 直接 SQL 过滤案例，避免两科案例串题。
        # 四级/三级案例没有科目（subject_key 均为空），传 None 表示不过滤。
        _subject_key = subject_key if subject_key in ("junior_basic", "junior_skill") else None
        # 过滤掉没有子题的脏案例背景记录（一次取齐子题，避免重复查库）
        all_cases = load_case_studies(exam_type=_et, subject_key=_subject_key)
        case_subs_map = {cs["id"]: get_case_sub_questions(cs["id"]) for cs in all_cases}
        cases = [cs for cs in all_cases if case_subs_map.get(cs["id"])]
        if cases:
            selected_cases = draw_case_deck(
                cases, indefinite_count, _deck_key,
                sub_count_fn=lambda cs: len(case_subs_map[cs["id"]]),
                user_id=_deck_uid,
            )
            # 收集被选案例的全部子题（按 index_num 排序）
            for cs in selected_cases:
                subs = case_subs_map[cs["id"]]
                for sub in subs:
                    sub["case_study_id"] = cs["id"]
                    case_subs_selected.append(sub)
                # 缓存案例背景（用于 UI 子题页面上方展示）
                # 案例背景文本存储在 case_studies.title 中，优先使用
                bg_text = cs.get("title", "")
                if bg_text:
                    case_backgrounds[cs["id"]] = bg_text

    selected = extract_questions(
        filtered,
        dan_count=cfg["single_count"],
        duo_count=cfg["multi_count"],
        pan_count=cfg["judge_count"],
        indefinite_count=0,  # 案例题过滤掉，下面单独追加
        shuffle_types=False,
        priority=False,      # 模拟考试：完全放开，洗牌袋轮转随机
        deck_key=_deck_key,
        user_id=_deck_uid,
    )

    # 案例题子题追加到试卷末尾（严格裁剪到配置题数）
    # 案例按「案例单位」随机选取，累计子题可能超过 indefinite_count
    # （如 6+5=11 而目标 10）。裁到恰好配置数，保证卷面 95/90 题口径，
    # 避免多出案例小问拉高动态满分。
    if case_subs_selected:
        selected.extend(case_subs_selected[:indefinite_count])
    # 案例题尚未导入时留标记（满分按实际卷面动态计算，见 _finish_subject）
    st.session_state.mock_case_missing = bool(indefinite_count > 0 and not case_subs_selected)

    # 计算各题型边界
    single_end = sum(1 for q in selected if q["type"] == "single")
    multi_end = single_end + sum(1 for q in selected if q["type"] == "multi")
    judge_end = multi_end + sum(1 for q in selected if q["type"] == "judge")

    # 预填不确定开关：历史标记为不确定的题目默认打开（仅用于 UI 标记，不参与抽题）
    _stats = load_question_stats(
        exam_type=_et,
        user_id=st.session_state.get("_user_id"))
    _pre_uncertain = {qid for qid, s in _stats.items() if s.get("self_uncertainty", 0) > 0}

    st.session_state.mock_subject = subject_key
    st.session_state.mock_questions = selected
    st.session_state.mock_current = 0
    st.session_state.mock_answers = {}
    st.session_state.mock_marked = set()
    st.session_state.mock_uncertain = {q["id"] for q in selected if q["id"] in _pre_uncertain}
    st.session_state.mock_start_time = time.time()
    st.session_state.mock_end_time = time.time() + cfg["time_minutes"] * 60
    st.session_state.mock_last_auto_save = time.time()  # 自动保存计时起点
    st.session_state.mock_confirm_submit = False
    st.session_state.pop("mock_confirm_fresh", None)
    st.session_state.pop("mock_confirm_go", None)
    st.session_state.mock_session_id = session_id
    st.session_state.mock_type_boundaries = {
        "single_end": single_end,
        "multi_end": multi_end,
        "judge_end": judge_end,
    }
    st.session_state.mock_case_backgrounds = case_backgrounds  # 案例背景缓存
    st.session_state.mock_state = subject_key
    st.session_state.pop("mock_draft_id", None)  # 新考试清除旧草稿ID
    st.session_state.pop("mock_paused_at", None)  # 清除暂停状态
    st.session_state.pop("mock_remaining_at_pause", None)
    st.rerun()


def _resume_mock_draft(draft: dict):
    """从草稿恢复模拟考试状态"""
    questions = st.session_state.questions
    q_map = {q["id"]: q for q in questions}
    restored_questions = [q_map[qid] for qid in draft.get("question_ids", []) if qid in q_map]
    if not restored_questions:
        st.error("❌ 草稿中的题目已不存在于题库中，无法恢复。")
        return

    subject_key = draft.get("subject_key", "psychology")
    remaining_seconds = draft.get("remaining_seconds", 0)

    # 重建案例背景缓存
    case_backgrounds = {}
    from utils.data_manager import load_case_studies, get_case_sub_questions
    all_cases = load_case_studies(exam_type=st.session_state.get("exam_type", "心理学会咨询师四级"))
    case_ids_in_exam = set(q.get("case_study_id", "") for q in restored_questions if q.get("case_study_id"))
    for cs in all_cases:
        if cs["id"] in case_ids_in_exam:
            bg_text = cs.get("title", "")
            if bg_text:
                case_backgrounds[cs["id"]] = bg_text
    st.session_state.mock_case_backgrounds = case_backgrounds

    # 保存上一科成绩（如有）
    current_result = st.session_state.get("mock_result")
    if current_result is not None:
        st.session_state.mock_prev_result = current_result

    st.session_state.mock_subject = subject_key
    st.session_state.mock_questions = restored_questions
    st.session_state.mock_answers = draft.get("answers", {})
    st.session_state.mock_marked = set(draft.get("marked", []))
    st.session_state.mock_uncertain = set(draft.get("uncertain", []))
    st.session_state.mock_current = draft.get("current_idx", 0)
    st.session_state.mock_session_id = draft.get("session_id", "")
    st.session_state.mock_type_boundaries = draft.get("type_boundaries", {"single_end": 0, "multi_end": 0, "judge_end": 0})
    # 🩸 这里把开始时间重置成「现在」——所以**绝不能用它算用时**（只会得到最后一段）。
    #    用时统一走 `_elapsed_seconds()`：总时长 − 剩余时间（跨段累计，暂停不计）。
    #    本行仅保留以兼容清理列表/旧状态，不参与任何统计。
    st.session_state.mock_start_time = time.time()
    # 恢复剩余时间：end_time = 当前时间 + 剩余秒数（不足 60 秒按 60 秒保底，用户确认保留）
    st.session_state.mock_end_time = time.time() + max(remaining_seconds, 60)
    st.session_state.mock_last_auto_save = time.time()  # 自动保存计时起点
    st.session_state.mock_confirm_submit = False
    st.session_state.pop("mock_confirm_fresh", None)
    st.session_state.pop("mock_confirm_go", None)
    st.session_state.mock_state = subject_key
    # 标记草稿ID，提交时删除
    st.session_state.mock_draft_id = draft.get("draft_id", "")
    st.rerun()


@st.fragment
def _show_exam_subject(subject_key):
    """显示某一科的考试进行中界面

    性能：@st.fragment 片段化——答题区内交互（选答案/翻题/标记/筛选答题卡）
    仅重跑本片段，不整页刷新；倒计时暂停/恢复逻辑在片段内照常执行；
    返回/提交等状态切换内部 st.rerun() 仍为整页，行为不变。
    """
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    # 🩸 片段入口必须重新校正用户身份：fragment 重跑不执行 app.py，
    # 而 _current_user_id 是模块级全局，可能被同进程其他 session 覆盖（串号）。
    sync_session_identity()
    # 🩸 提交确认提示只在触发它的那一轮显示：此后任何交互（继续答题 / 翻题 / 选答案 /
    #    标记 …）都会重跑本片段并自动清掉，避免警告条一直挂在答题区。
    #    fresh = 点「提交试卷」那一轮；go = 点「确认提交」那一轮（必须保留确认块）。
    _fresh = st.session_state.pop("mock_confirm_fresh", False)
    _go = st.session_state.pop("mock_confirm_go", False)
    if not (_fresh or _go):
        st.session_state.mock_confirm_submit = False
    # ---- 自动保存：每 5 分钟静默保存 ----
    _now = time.time()
    if _now - st.session_state.get("mock_last_auto_save", _now) >= 300:
        try:
            _save_mock_draft(subject_key, auto_save=True)
        except Exception as e:
            # 🩸 后台自动保存绝不能把答题界面打成红屏：断网/连接被服务端回收时
            # 只是这一轮没存上，答题状态全在 session_state 里，5 分钟后还会再存；
            # 交卷写正式记录时若仍失败，那里会给出明确报错。
            _logger.warning(
                "模拟考自动保存失败（%s / %s）：%s: %s",
                _exam_type, subject_key, type(e).__name__, e,
            )
        st.session_state.mock_last_auto_save = _now

    cfg = _exam_cfg(subject_key)
    eq = st.session_state.mock_questions
    total_q = len(eq)
    idx = st.session_state.mock_current

    # 守卫：题目列表为空时避免 IndexError 崩溃
    if not eq or idx >= total_q:
        st.error("⚠️ 无法加载考试题目，可能是该科目在当前题库中没有对应题目。")
        if st.button("返回模拟考试首页", key="mock_empty_back"):
            _reset_mock_exam()
        return

    q = eq[idx]
    qid = q["id"]
    boundaries = st.session_state.mock_type_boundaries

    # 缓存答题统计（避免每次渲染读文件，与专项训练一致），同时按 exam_type 隔离并在切换后刷新
    if ("mock_stats_cache" not in st.session_state or
            st.session_state.get("mock_stats_cache_exam_type") != _exam_type):
        st.session_state.mock_stats_cache = load_question_stats(
            exam_type=_exam_type, user_id=st.session_state.get("_user_id"))
        st.session_state.mock_stats_cache_exam_type = _exam_type

    # 标题行 + 返回按钮（同行居右；保存按钮已移至导航行）
    cfg_name = cfg["name"]
    title_col, back_col = st.columns([5, 1])
    with title_col:
        st.markdown(f"#### 🎯 模拟考试 — {cfg_name}")
    with back_col:
        if st.button("返回", key="mock_back_to_start", use_container_width=True):
            st.session_state.mock_state = "idle"
            keys_to_clear = [
                "mock_subject", "mock_questions", "mock_current",
                "mock_answers", "mock_marked", "mock_start_time", "mock_end_time",
                "mock_confirm_submit", "mock_confirm_fresh", "mock_confirm_go", "mock_session_id", "mock_type_boundaries",
                "mock_result", "mock_prev_result", "mock_stats_cache",
                "mock_case_backgrounds",
            ]
            for key in keys_to_clear:
                if key in st.session_state:
                    del st.session_state[key]
            st.rerun()
    # 保存成功提示（提前读取标志，供倒计时暂停/恢复判断）
    _post_save = st.session_state.pop("mock_draft_saved", False)
    if _post_save:
        st.success("✅ 进度已保存，倒计时已暂停。继续作答将自动恢复倒计时。", icon="💾")

    # 倒计时（时间耗尽后不强制提交，允许继续作答）
    # 暂停/恢复机制：保存后暂停，用户继续交互时自动恢复
    if st.session_state.get("mock_paused_at"):
        if _post_save:
            # 刚保存完的重渲染：保持暂停，显示冻结时间
            remaining = st.session_state.get("mock_remaining_at_pause", 0)
        else:
            # 用户做了其他操作（答题/翻题等）→ 恢复倒计时
            paused_elapsed = time.time() - st.session_state.pop("mock_paused_at")
            st.session_state.mock_end_time += paused_elapsed
            st.session_state.pop("mock_remaining_at_pause", None)
            remaining = st.session_state.mock_end_time - time.time()
    else:
        remaining = st.session_state.mock_end_time - time.time()

    if remaining > 0:
        mins = int(remaining // 60)
        secs = int(remaining % 60)
        time_str = f"{mins:02d}:{secs:02d}"

        if st.session_state.get("mock_paused_at"):
            st.warning(f"⏸️ **{time_str}** (倒计时已暂停)")
        elif remaining < 300:
            st.error(f"⏰ **{time_str}** (⚠️ 时间不足5分钟！)")
        elif remaining < 600:
            st.warning(f"⏰ **{time_str}**")
        else:
            st.info(f"⏰ 剩余时间: **{time_str}**")
    else:
        # 时间已耗尽，显示警告但允许继续作答
        exceeded = int(abs(remaining))
        if st.session_state.get("mock_paused_at"):
            st.warning(f"⏸️ **时间已到！** 倒计时已暂停。")
        else:
            st.error(f"⏰ **时间已到！** 已超时 {exceeded // 60}分{exceeded % 60}秒，但仍可继续作答。答完后请点击「📤 提交试卷」。")

    # 题型段标签
    se = boundaries["single_end"]
    me = boundaries["multi_end"]
    je = boundaries["judge_end"]
    type_labels_parts = [f"🔵 单选 {se}题"]
    if me - se > 0:
        type_labels_parts.append(f"🟢 多选 {me-se}题")
    if je - me > 0:
        type_labels_parts.append(f"🟠 判断 {je-me}题")
    case_count = total_q - je
    if case_count > 0:
        case_qids = [eq[i]["id"] for i in range(je, total_q)]
        case_study_ids = set(eq[i].get("case_study_id", "") for i in range(je, total_q))
        case_count_label = f"🟣 案例 {case_count}题 ({len(case_study_ids)}个案例)"
        type_labels_parts.append(case_count_label)
    st.markdown(" / ".join(type_labels_parts))

    st.markdown("---")

    # 全局选项样式（注入一次，避免每次渲染重复）
    st.markdown("""
    <style>
    div[data-testid="stRadio"] > div { gap: 0.75em; }
    div[data-testid="stRadio"] > div > label { padding: 0.3em 0; }
    div[data-testid="stCheckbox"] > label { padding: 0.3em 0; }
    </style>
    """, unsafe_allow_html=True)

    # ---- 答题区：左栏题目区 / 右栏答题卡（右栏与左栏等高、滚动时常驻可见）----
    main_col, card_col = st.columns([3.05, 1], gap="large")

    with main_col:
        # 题目显示
        type_labels = {"single": "🔵 单选题", "multi": "🟢 多选题", "judge": "🟠 判断题", "案例题": "🟣 案例题", "indefinite": "🟡 不定项选择题"}
        category = q.get('category', infer_category(q.get('source_file', '')))

        # 案例题子题：在题目上方展示案例背景
        case_study_id = q.get("case_study_id", "")
        if case_study_id:
            bg_text = st.session_state.get("mock_case_backgrounds", {}).get(case_study_id, "")
            if bg_text:
                with st.expander("📋 **案例背景**", expanded=True):
                    st.markdown(case_background_html(bg_text, label=False, boxed=True),
                                unsafe_allow_html=True)

        # 获取本题答题统计（从缓存读取，与专项训练一致）
        q_stats = _get_cached_qstats(qid)

        # 题号行：左侧题号，右侧历史统计（与专项训练布局一致）
        title_cols = st.columns([1, 2])
        with title_cols[0]:
            st.markdown(f"##### 第 {idx+1}/{total_q} 题")
        with title_cols[1]:
            stats_parts = []
            if q_stats["correct_count"] > 0 or q_stats["wrong_count"] > 0:
                stats_parts.append(f"📊 答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
            last_correct = q_stats.get("last_correct")
            if last_correct is True:
                stats_parts.append("🟢 上次答对")
            elif last_correct is False:
                stats_parts.append("🔴 上次答错")
            # 掌握状态标签
            if q_stats.get("retention_due"):
                stats_parts.append("⏰ 遗忘预警")
            if q_stats.get("unstable"):
                history = q_stats.get("answer_history", [])
                if history and not history[-1]:
                    stats_parts.append("⚠️ 消退型")
                else:
                    stats_parts.append("⚠️ 波动型")
            if stats_parts:
                st.markdown(f"<div style='text-align:right;padding-top:0.5em;color:#888;font-size:13px;'>{'&nbsp;·&nbsp;'.join(stats_parts)}</div>", unsafe_allow_html=True)
    
        # 题型标签 + 不确定按钮 + 标记按钮 同行
        title_col1, title_col2, title_col3 = st.columns([5, 2.5, 2.5])
        # 答过 3 次以上才显示「不确定」开关
        total_answers = q_stats["correct_count"] + q_stats["wrong_count"]
        with title_col1:
            st.markdown(f"**{type_labels.get(q['type'], q['type'])}**"
                        f"{' · 📂 ' + category if category else ''}")
        with title_col2:
            if total_answers >= 3:
                toggle_key = f"mock_uncertain_toggle_{qid}"
                if toggle_key not in st.session_state:
                    st.session_state[toggle_key] = qid in st.session_state.mock_uncertain

                def _on_mock_uncertain_toggle():
                    if st.session_state[toggle_key]:
                        st.session_state.mock_uncertain.add(qid)
                    else:
                        st.session_state.mock_uncertain.discard(qid)

                st.toggle("不确定",
                          key=toggle_key,
                          value=qid in st.session_state.mock_uncertain,
                          help="标记此题为不确定，可在助学助记模块中，统一汇总复习。",
                          on_change=_on_mock_uncertain_toggle)
        with title_col3:
            marked = qid in st.session_state.mock_marked

            def _toggle_mark(q=qid):
                if q in st.session_state.mock_marked:
                    st.session_state.mock_marked.discard(q)
                else:
                    st.session_state.mock_marked.add(q)

            st.button("⭐ 标记" if marked else "☆ 标记",
                      key=f"mock_mark_{qid}",
                      help="取消标记" if marked else "标记此题",
                      use_container_width=True,
                      on_click=_toggle_mark)
    
        st.markdown(f"**{q['question']}**")

        # 选项行距：1.5倍
        st.markdown("""
        <style>
        div[data-testid="stRadio"] label,
        div[data-testid="stCheckbox"] label {
            line-height: 1.5;
        }
        /* 正文区按钮字号与不确定开关一致（答题卡区有 10px 覆盖） */
        div.stButton > button {
            font-size: 13px !important;
        }
        </style>
        """, unsafe_allow_html=True)

        options = q["options"]
        opt_keys = sorted(options.keys())
        user_ans = st.session_state.mock_answers.get(qid, "")

        if q["type"] in ("single", "judge"):
            options_list = [f"{k}: {options[k]}" for k in opt_keys]
            idx_in_list = None
            for i, opt in enumerate(options_list):
                if opt.startswith(user_ans + ":"):
                    idx_in_list = i
                    break

            selected_opt = st.radio(
                "请选择答案：",
                options_list,
                key=f"mock_radio_{qid}",
                index=idx_in_list,
                label_visibility="collapsed",
            )
            if selected_opt:
                selected_key = selected_opt.split(":")[0]
                if st.session_state.mock_answers.get(qid) != selected_key:
                    st.session_state.mock_answers[qid] = selected_key
        elif q["type"] in ("multi", "案例题", "indefinite"):
            cols = st.columns(2)
            selected_keys = []
            for i, k in enumerate(opt_keys):
                col = cols[i % 2]
                checked = col.checkbox(
                    f"{k}: {options[k]}",
                    key=f"mock_cb_{qid}_{k}",
                    value=(k in user_ans),
                )
                if checked:
                    selected_keys.append(k)

            if selected_keys:
                ans_str = "".join(sorted(selected_keys))
                if st.session_state.mock_answers.get(qid) != ans_str:
                    st.session_state.mock_answers[qid] = ans_str
                st.caption(f"已选: {', '.join(selected_keys)}")
            else:
                st.caption("请选择至少一个选项")

        st.markdown("---")

        # 导航按钮（上一题、下一题、保存、提交按钮同行）
        nav_cols = st.columns([1, 1, 1, 1])

        def _go_prev():
            st.session_state.mock_current = idx - 1

        def _go_next():
            st.session_state.mock_current = idx + 1

        # key 前缀 nav_* 供手机端 CSS 定位这一行（≤640px 折成 2×2），四个答题页统一命名
        nav_cols[0].button("◀ 上一题", key="nav_prev", use_container_width=True,
                           disabled=(idx == 0), on_click=_go_prev)
        nav_cols[1].button("下一题 ▶", key="nav_next", use_container_width=True,
                           disabled=(idx >= total_q - 1), on_click=_go_next)
        nav_cols[2].button("💾 保存", key="nav_save", use_container_width=True,
                           on_click=lambda: _save_mock_draft(subject_key))
        nav_cols[3].button("📤 提交试卷", key="nav_submit", use_container_width=True, type="primary",
                           on_click=lambda: st.session_state.update(
                               mock_confirm_submit=True, mock_confirm_fresh=True))

        if st.session_state.get("mock_confirm_submit"):
            unanswered = total_q - len(st.session_state.mock_answers)
            st.warning(f"⚠️ 还有 {unanswered} 题未答，确认提交吗？（未答题不计为错题，但本题不得分）")
            col_c1, col_c2 = st.columns(2)
            # 提交动作必须在脚本体内执行：on_click 回调里 st.rerun() 是 no-op
            # （_finish_subject 内部会整页 st.rerun()）。on_click 只打一次性标记，
            # 让片段入口保留本块（见入口 _go）。
            if col_c1.button("✅ 确认提交", use_container_width=True,
                             on_click=lambda: st.session_state.update(mock_confirm_go=True)):
                _finish_subject(subject_key)
            col_c2.button("❌ 继续答题", use_container_width=True,
                          on_click=lambda: st.session_state.update(mock_confirm_submit=False))

    # ---- 答题卡：右栏常驻 ----
    filter_key = "mock_card_filter"
    if filter_key not in st.session_state:
        st.session_state[filter_key] = "all"

    with card_col:
        render_answer_card(
            state_prefix="mock",
            questions=eq,
            answers=st.session_state.mock_answers,
            marked=st.session_state.mock_marked,
            uncertain=st.session_state.mock_uncertain,
            current_idx=idx,
            filter_mode=st.session_state[filter_key],
        )



def _save_mock_draft(subject_key: str, auto_save: bool = False):
    """将当前模拟考试状态保存为草稿

    auto_save=True: 后台静默保存，不暂停倒计时，不显示提示
    auto_save=False: 手动保存（由「💾 保存」按钮的 on_click 回调触发）——
        只设置状态标志与暂停标记，**不调用 st.rerun()**：
        回调内的 st.rerun() 是 no-op，且会弹出
        "Calling st.rerun() within a callback is a no-op." 警告。
        回调结束后 Streamlit 会自动重跑，届时由本片段开头读取
        mock_draft_saved 标志展示「已保存」提示（与专项训练/巩固练习一致）。
    """
    session_id = st.session_state.get("mock_session_id", "")
    now = time.time()
    # 🩸 手动保存由 on_click 回调触发，而**回调先于片段体执行**（2026-10-11 实证）
    #    → 片段入口的 sync_session_identity() 还没跑到，此处必须自己先校正身份，
    #    否则草稿会写到被其他 session 覆盖过的全局身份下（别人的 user_id）。
    _uid = sync_session_identity()
    # 暂停期间倒计时冻结：优先使用暂停时刻的剩余时间
    if "mock_paused_at" in st.session_state:
        remaining_seconds = st.session_state.get("mock_remaining_at_pause",
                                                 max(0, st.session_state.get("mock_end_time", now) - now))
    else:
        remaining_seconds = max(0, st.session_state.get("mock_end_time", now) - now)
    draft_data = {
        "exam_type": st.session_state.get("exam_type", ""),
        "subject_key": subject_key,
        "question_ids": [q["id"] for q in st.session_state.get("mock_questions", [])],
        "answers": dict(st.session_state.get("mock_answers", {})),
        "marked": list(st.session_state.get("mock_marked", set())),
        "uncertain": list(st.session_state.get("mock_uncertain", set())),
        "current_idx": st.session_state.get("mock_current", 0),
        "session_id": session_id,
        "type_boundaries": dict(st.session_state.get("mock_type_boundaries", {})),
        "remaining_seconds": remaining_seconds,
    }
    save_draft("mock", session_id, draft_data, user_id=_uid)
    st.session_state.mock_draft_id = session_id
    if auto_save:
        return  # 静默保存，不暂停，不显示提示
    st.session_state.mock_draft_saved = True
    # 暂停倒计时（下次重跑时由本片段读取并冻结显示）
    st.session_state.mock_paused_at = now
    st.session_state.mock_remaining_at_pause = remaining_seconds
    # 注意：此处不调用 st.rerun()——本函数由按钮 on_click 回调触发，
    # 回调内 st.rerun() 是 no-op 且会弹警告；回调结束后 Streamlit 自动重跑。


def _elapsed_seconds(cfg, end_time, now, paused_at=None, remaining_at_pause=None):
    """累计答题用时（秒）= 该科总时长 − 当前剩余，保存期间不计时。

    「剩余时间」的唯一权威来源是 `mock_end_time`：
      · 手动保存 → 冻结倒计时，当时剩余写入 `mock_remaining_at_pause`；
      · 继续作答 → 片段顶部把暂停时长加回 `mock_end_time`（等价于暂停不计时）；
      · 从草稿恢复 → `end_time = 现在 + 草稿里的 remaining_seconds`，
        跨会话累计自动成立。

    因此「总时长 − 剩余」恰好等于各段答题时长之和。
    🩸 **不能用 `time.time() - mock_start_time`**：`_resume_mock_draft`
    会把 `mock_start_time` 重置成恢复时刻（v2.9.12 修复），
    用它只能算出「最后一次恢复 → 提交」这一段。

    超时后继续作答：剩余为负数 → 结果大于总时长，按实际用时如实显示（用户口径）。
    """
    total = float(cfg["time_minutes"]) * 60
    if paused_at is not None:
        # 暂停中提交：剩余时间取冻结快照，不随时间流逝
        remaining = remaining_at_pause
        if remaining is None:
            remaining = total
    else:
        remaining = float(end_time) - float(now)
    return max(0.0, total - float(remaining))


def _question_full_score(q, cfg):
    """按题型返回该题满分（用于动态满分计算）"""
    t = q["type"]
    if t == "single":
        return cfg["single_score"]
    if t == "multi":
        return cfg["multi_score"]
    if t == "judge":
        return cfg["judge_score"]
    if t in ("案例题", "indefinite"):
        return cfg.get("indefinite_score", 0)
    return 0


def _finish_subject(subject_key):
    """结束某一科考试，计算成绩"""
    cfg = _exam_cfg(subject_key)
    eq = st.session_state.mock_questions
    total_q = len(eq)
    answers = st.session_state.mock_answers
    # 用时 = 总时长 − 提交时剩余（各段累计、保存期间不计时）
    duration = _elapsed_seconds(
        cfg,
        end_time=st.session_state.get("mock_end_time", time.time()),
        now=time.time(),
        paused_at=st.session_state.get("mock_paused_at"),
        remaining_at_pause=st.session_state.get("mock_remaining_at_pause"),
    )

    # 计分
    correct_count = 0
    total_score = 0.0
    details = []
    wrong_qids = []        # 收集答错的 (qid, user_ans) — 只含实际作答的
    correct_qids = []      # 收集答对的 qid
    answer_records = []    # 收集答题记录
    uncertain_map = {}     # 答题者自评不确定性 {qid: bool}
    # 初级「多选漏选得 0.5 分」；四级配置没有此键 -> 行为完全不变
    partial_score = cfg.get("multi_partial_score", 0)

    for qi, q in enumerate(eq):
        qid = q["id"]
        user_ans = answers.get(qid, "")
        is_answered = user_ans != ""  # 是否实际作答
        is_uncertain = qid in st.session_state.mock_uncertain

        # 必须在分支前初始化：未作答时 details 也会引用该字段
        # （v3 只写在 else 分支，留空题交卷会抛 UnboundLocalError）
        partial_credit = False
        if not is_answered:
            # 未作答：不计分，不计入错题/统计
            is_correct = False
            score = 0
        else:
            # 防御性校验：单选/判断题的 answer 应为单个字母
            # 如果内存数据异常（如被多选题答案污染），从数据库重新读取
            effective_answer = q["answer"]
            if q["type"] in ("single", "judge") and len(effective_answer) != 1:
                from utils.data_access import get_data_access
                fresh = get_data_access().load_question_by_id(qid)
                if fresh and len(fresh.get("answer", "")) == 1:
                    effective_answer = fresh["answer"]

            is_correct = check_answer(q["type"], user_ans, effective_answer)
            score = 0
            partial_credit = False
            if is_correct:
                score = _question_full_score(q, cfg)
                correct_count += 1
                correct_qids.append(qid)
            else:
                # 纯漏选：所选是正确答案的真子集且没有错选 -> 得部分分。
                # 仍按「答错」处理（不计正确数、进错题本），只有得分不同。
                if q["type"] == "multi" and partial_score:
                    _u = set(str(user_ans).strip().upper().replace(" ", ""))
                    _c = set(str(effective_answer).strip().upper().replace(" ", ""))
                    if _u and _u < _c:
                        score = partial_score
                        partial_credit = True
                wrong_qids.append((qid, user_ans))
            total_score += score

        uncertain_map[qid] = is_uncertain

        answer_records.append({
            "question_id": qid,
            "user_answer": user_ans,
            "is_correct": is_correct,
            "mode": "mock_exam",
            "session_id": st.session_state.get("mock_session_id", ""),
            "is_uncertain": is_uncertain,
        })

        details.append({
            "id": q["id"],
            "index": qi + 1,
            "type": q["type"],
            "question": q["question"],
            "options": q.get("options", {}),
            "explanation": q.get("explanation", ""),
            "user_answer": user_ans,
            "correct_answer": q["answer"],
            "is_correct": is_correct,
            "score": score,
            "partial": partial_credit,
            "category": q.get("category", infer_category(q.get("source_file", ""))),
        })

    # ---- 归属用户：显式取会话身份，绝不用进程级全局（防串号）----
    _uid = sync_session_identity()
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")

    duration_str = f"{int(duration // 60)}分{int(duration % 60)}秒"

    # 按知识板块统计
    cat_stats = {}
    for d in details:
        cat = d.get("category", "未知")
        if cat not in cat_stats:
            cat_stats[cat] = {"total": 0, "correct": 0}
        cat_stats[cat]["total"] += 1
        if d["is_correct"]:
            cat_stats[cat]["correct"] += 1

    # 计算满分：初级案例题未导入时按实际卷面算，避免「满分 100 但全对只有 90」
    if cfg.get("dynamic_max_score"):
        max_score = sum(_question_full_score(q, cfg) for q in eq)
    else:
        max_score = (
            cfg["single_count"] * cfg["single_score"]
            + cfg["multi_count"] * cfg["multi_score"]
            + cfg["judge_count"] * cfg["judge_score"]
            + cfg.get("indefinite_count", 0) * cfg.get("indefinite_score", 0)
        )

    result = {
        "total": total_q,
        "correct": correct_count,
        "score": round(total_score, 1),
        "max_score": round(max_score, 1),
        "duration": duration_str,
        "accuracy": f"{correct_count/total_q*100:.1f}%",
        "details": details,
        "category_stats": cat_stats,
    }

    # 模拟考记录（与统计/答题记录放在同一事务内写入）
    record = {
        "subject": subject_key,
        "subject_name": cfg["name"],
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": total_q,
        "correct": correct_count,
        "score": round(total_score, 1),
        "max_score": round(max_score, 1),
        "duration": duration_str,
        "accuracy": f"{correct_count/total_q*100:.1f}%",
        "status": "completed",
        "session_id": st.session_state.get("mock_session_id", ""),
        "category_stats": cat_stats,
    }

    # ★ 提交落库：统计 + 错题本 + 答题记录 + 模拟考记录 + 删草稿 —— **单个事务**
    #   上云后每次连接都要经 Session pooler 建会话，把原来的 4 次连接/事务
    #   压成 1 次，是「提交试卷慢」的主要提速来源。
    _draft_id = st.session_state.get("mock_draft_id")
    stats_updates = [(qid, True) for qid in correct_qids] + [(qid, False) for qid, _ in wrong_qids]
    _updated_stats = batch_update_wrong_and_stats(
        wrong_qids, correct_qids, stats_updates, uncertain_map,
        user_id=_uid,
        exam_type=_exam_type,
        answer_records=answer_records,
        mock_exam_record=record,
        delete_draft_key=("mock", _draft_id) if _draft_id else None,
    )
    st.session_state.pop("mock_draft_id", None)

    # 标记数据已变更，触发首页统计缓存刷新
    st.session_state._data_version = st.session_state.get("_data_version", 0) + 1

    # 刷新统计缓存：用本次事务刚写好的那 N 条增量 merge（显式带 user_id —— per-rerun
    # 缓存按全局 user 校验，可能已被污染），不再全量重读上千行统计
    refresh_stats_cache_after_submit(
        st.session_state, "mock_stats_cache", "mock_stats_cache_exam_type",
        _exam_type, _updated_stats, user_id=_uid)

    st.session_state.mock_result = result
    if subject_key in ("junior_basic", "junior_skill"):
        _acc = dict(st.session_state.get("mock_subject_results", {}))
        _acc[subject_key] = result
        st.session_state.mock_subject_results = _acc
    st.session_state.mock_state = f"{subject_key}_finished"
    st.rerun()


def _show_subject_result(subject_key):
    """显示某一科的成绩"""
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    # 守卫初始化：防止页面刷新后 session state 丢失
    if "mock_marked" not in st.session_state:
        st.session_state.mock_marked = set()
    if "mock_uncertain" not in st.session_state:
        st.session_state.mock_uncertain = set()
    if ("mock_stats_cache" not in st.session_state or
            st.session_state.get("mock_stats_cache_exam_type") != _exam_type):
        st.session_state.mock_stats_cache = load_question_stats(
            exam_type=_exam_type, user_id=st.session_state.get("_user_id"))
        st.session_state.mock_stats_cache_exam_type = _exam_type

    cfg = _exam_cfg(subject_key)
    result = st.session_state.mock_result
    total = result["total"]
    correct = result["correct"]
    score = result["score"]
    max_score = result["max_score"]
    duration = result["duration"]
    details = result["details"]
    cat_stats = result.get("category_stats", {})

    accuracy = correct / total * 100

    # ---- 成绩报告 + 错题回顾（单列浏览，结果页不使用答题卡）----
    with st.container():
        st.markdown(f"### 📊 {cfg['name']} - 成绩报告")
        st.markdown("---")
        cols = st.columns([1.2, 1.8, 1, 1])
        cols[0].metric("✅ 正确", f"{correct}/{total}", f"{accuracy:.1f}%")
        cols[1].metric("📊 得分", f"{score:.1f} / {max_score:.1f}")
        cols[2].metric("⏱️ 用时", duration)
        cols[3].metric("📈 准确率", f"{accuracy:.1f}%")
        # 分题型统计
        st.markdown("---")
        st.markdown("### 分题型统计")
        type_stats = {}
        for d in details:
            tp = d["type"]
            if tp not in type_stats:
                type_stats[tp] = {"total": 0, "correct": 0, "score": 0.0}
            type_stats[tp]["total"] += 1
            type_stats[tp]["score"] += d["score"]
            if d["is_correct"]:
                type_stats[tp]["correct"] += 1
        type_names = {"single": "单选题", "multi": "多选题", "judge": "判断题", "案例题": "案例题"}
        for tp, stats in type_stats.items():
            pct = stats["correct"] / stats["total"] * 100 if stats["total"] > 0 else 0
            st.markdown(f"**{type_names.get(tp, tp)}**: {stats['correct']}/{stats['total']} 正确 ({pct:.1f}%)")
            st.progress(stats["correct"] / max(stats["total"], 1))
        # 知识板块统计
        if cat_stats:
            st.markdown("---")
            st.markdown("### 📂 知识板块分析")
            for cat, stats in sorted(cat_stats.items()):
                pct = stats["correct"] / stats["total"] * 100 if stats["total"] > 0 else 0
                st.markdown(f"**{cat}**: {stats['correct']}/{stats['total']} 正确 ({pct:.1f}%)")
                st.progress(stats["correct"] / max(stats["total"], 1))
        # 错题回顾（单列逐题浏览）
        st.markdown("---")
        review_idxs = [i for i, d in enumerate(details) if not d["is_correct"]]
        if review_idxs:
            st.markdown(f"### ❌ 错题回顾 ({len(review_idxs)}题)")
            expand_all = True
            for i, qi in enumerate(review_idxs):
                d = details[qi]
                wn = qi + 1
                tp_label = {"single": "单选", "multi": "多选", "judge": "判断", "案例题": "案例题"}.get(d["type"], d["type"])
                cat_label = d.get("category", "")
                user_ans = d.get("user_answer", "").strip().upper()
                correct_ans = d["correct_answer"].strip().upper()
                options = d.get("options", {})
                opt_keys = sorted(options.keys())
                _partial_tag = "（漏选 · 部分得分）" if d.get("partial") else ""
                with st.expander(f"{wn}. [{tp_label}]{_partial_tag} {d['question'][:60]}...", expanded=expand_all):
                    st.markdown(f"**题目**: {d['question']}")
                    # 显示所有选项，用颜色标记
                    # 注意：单选/判断题 correct_ans 是单个字母（如 "A"），必须用 ==不能用 in
                    # 多选/案例题 correct_ans 是多个字母（如 "ABC"），用 in 判断
                    is_multi = d["type"] in ("multi", "案例题", "indefinite")
                    for k in opt_keys:
                        is_user_selected = k in user_ans
                        is_correct_key = (k in correct_ans) if is_multi else (k == correct_ans)
                        if is_multi:
                            if is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                            unsafe_allow_html=True)
                            elif is_user_selected and not is_correct_key:
                                st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌️ {k}: {options[k]} (错选)</p>',
                                            unsafe_allow_html=True)
                            elif not is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]} (漏选)</p>',
                                            unsafe_allow_html=True)
                            else:
                                st.markdown(f'{k}: {options[k]}')
                        else:
                            if is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                            unsafe_allow_html=True)
                            elif is_user_selected and not is_correct_key:
                                st.markdown(f'{k}: {options[k]}')
                            elif not is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                            unsafe_allow_html=True)
                            else:
                                st.markdown(f'{k}: {options[k]}')
                    # 你的答案（含选项内容）
                    if user_ans:
                        user_display = get_answer_display(d["type"], user_ans, options)
                        st.error(f"**你的答案**：{user_display}")
                    else:
                        st.error("**你的答案**：未作答")
                    # 正确答案（含选项内容）
                    correct_display = get_answer_display(d["type"], correct_ans, options)
                    st.markdown(
                        f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
                        f'border-radius:4px;margin:4px 0;">'
                        f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{correct_display}</span></div>',
                        unsafe_allow_html=True,
                    )
                    # 解析（直接跟在正确答案后面）
                    explanation = d.get("explanation", "")
                    if explanation:
                        st.markdown(explanation)
                    if cat_label:
                        st.markdown(f"**知识板块**：{cat_label}")
                    q_stats = _get_cached_qstats(d.get("id", ""))
                    st.caption(f"📊 答题统计：答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
        # 下一科 / 返回
        st.markdown("---")
        if subject_key == "psychology":
            col1, col2, col3 = st.columns([1, 2, 1])
            if col2.button("📗 进入咨询实务", key="mock_go_counseling", use_container_width=True, type="primary"):
                _start_subject("counseling")
        elif subject_key in ("junior_basic", "junior_skill"):
            # 初级两科独立：回首页 / 看已考科目总成绩 / 重考本科
            c1, c2, c3 = st.columns(3)
            if c1.button("🏠 返回首页", key="mock_junior_home", use_container_width=True):
                _reset_mock_exam()
            if c2.button("📊 查看总成绩", key="mock_junior_final", use_container_width=True, type="primary"):
                _aggregate_final_result()
            if c3.button("🔄 重考本科", key="mock_junior_retry", use_container_width=True):
                _start_subject(subject_key)
        else:
            col1, col2, col3 = st.columns(3)
            if col2.button("🏠 查看总成绩", key="mock_view_final", use_container_width=True, type="primary"):
                _aggregate_final_result()
            if col3.button("🔄 重新考试", key="mock_retry_exam", use_container_width=True):
                _reset_mock_exam()


def _aggregate_final_result():
    """汇总成绩（兼容四级两科制和初级单科制）"""
    current_result = st.session_state.mock_result
    subject_key = st.session_state.get("mock_subject", "")

    if subject_key in ("junior_basic", "junior_skill"):
        # 初级两科独立：汇总本轮已考过的科目（最多两科）
        results = dict(st.session_state.get("mock_subject_results", {}))
        results[subject_key] = current_result
        st.session_state.mock_final_results = results
    elif subject_key == "junior_psychology":
        # legacy 初级单科制：只有心理学综合一科
        st.session_state.mock_final_results = {
            "junior_psychology": current_result,
        }
    elif subject_key == "__custom__":
        # 管理员新建题库：单科制
        st.session_state.mock_final_results = {
            "__custom__": current_result,
        }
    else:
        # 四级两科制：当前科为咨询实务，前一科为心理学综合
        prev_result = st.session_state.get("mock_prev_result")
        st.session_state.mock_final_results = {
            "psychology": prev_result,
            "counseling": current_result,
        }
    st.session_state.mock_state = "all_finished"
    st.rerun()


def _show_final_result():
    """显示总成绩"""
    results = st.session_state.mock_final_results

    st.markdown("### 🏆 模拟考试 - 总成绩")
    st.markdown("---")

    total_score = 0
    total_max = 0
    total_correct = 0
    total_questions = 0

    num_subjects = len(results)
    cols = st.columns(num_subjects) if num_subjects > 0 else st.columns(1)
    for i, (key, res) in enumerate(results.items()):
        cfg = _exam_cfg(key)
        if res:
            total_score += res.get("score", 0)
            total_max += res.get("max_score", 0)
            total_correct += res.get("correct", 0)
            total_questions += res.get("total", 0)

            with cols[i]:
                accuracy = res["correct"] / res["total"] * 100 if res["total"] > 0 else 0
                st.metric(
                    f"📘 {cfg.get('name', key)}",
                    f"{res['score']:.1f}/{res['max_score']:.1f}",
                    f"{accuracy:.1f}% 正确率"
                )
                st.markdown(f"正确: {res['correct']}/{res['total']} | 用时: {res.get('duration', '')}")

    st.markdown("---")
    overall_accuracy = total_correct / total_questions * 100 if total_questions > 0 else 0
    st.markdown(f"### 📊 总评")
    st.markdown(f"- **总分**: {total_score:.1f} / {total_max:.1f}")
    st.markdown(f"- **总正确**: {total_correct}/{total_questions} ({overall_accuracy:.1f}%)")
    st.progress(total_correct / max(total_questions, 1))

    st.markdown("---")
    col1, col2, col3 = st.columns(3)
    if col1.button("🔄 重新考试", key="mock_final_retry", use_container_width=True):
        _reset_mock_exam()
    if col3.button("返回", key="mock_final_home", use_container_width=True, type="primary"):
        _reset_mock_exam()
        st.session_state.pop("nav_to", None)
        st.rerun()


def _reset_mock_exam():
    """重置模拟考试状态，返回模拟考试首页"""
    keys_to_clear = [
        "mock_state", "mock_subject", "mock_questions", "mock_current",
        "mock_answers", "mock_start_time", "mock_end_time",
        "mock_confirm_submit", "mock_confirm_fresh", "mock_confirm_go", "mock_session_id", "mock_type_boundaries",
        "mock_result", "mock_prev_result", "mock_final_results",
        "mock_subject_results", "mock_case_missing",
        "mock_stats_cache", "mock_case_backgrounds",
        "mock_marked", "mock_uncertain", "mock_draft_id",
        "mock_paused_at", "mock_remaining_at_pause", "mock_last_auto_save",
        "mock_draft_saved",
    ]
    for key in keys_to_clear:
        if key in st.session_state:
            del st.session_state[key]
    # 显式设置状态为 idle，确保下次渲染进入首页
    st.session_state.mock_state = "idle"
    st.rerun()
