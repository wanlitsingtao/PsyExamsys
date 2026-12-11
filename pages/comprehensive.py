"""
综合训练（v2.9.26 独立模块）

从专项训练中独立出来，在侧栏与模拟考试并列、位于专项训练之后、模拟考试之前。
答题/结果阶段复用 pages/specialized.py 的引擎（spec_* 状态键），
保证答题记录、统计、错题本、草稿链路完全不变；只把「开始页 + 抽题」搬过来。
"""
import streamlit as st
import uuid
import time
from utils.data_manager import (
    extract_questions, load_config, get_all_categories,
    get_category_training_stats, load_question_stats,
    extract_case_questions, get_case_group_count,
    load_drafts, delete_draft,
)
from pages.specialized import (
    _clear_spec_show_ans, _resume_spec_draft,
    _show_spec_running, _show_spec_result,
)


def show_comprehensive():
    """综合训练入口（与专项训练共用 spec_state，按 spec_mode 区分）"""
    questions = st.session_state.questions
    if not questions:
        st.warning("⚠️ 题库为空，请先在配置管理中导入题库！")
        return

    if "spec_state" not in st.session_state:
        st.session_state.spec_state = "idle"

    # 🩸 与专项训练共用 spec_* 状态；从专项切到综合时若 spec_mode=specialized，
    # 必须回到空闲态，避免在综合训练页继续渲染专项训练的题。
    if (st.session_state.spec_state in ("running", "finished")
            and st.session_state.get("spec_mode") != "comprehensive"):
        st.session_state.spec_state = "idle"

    if st.session_state.spec_state == "idle":
        _show_comp_start(questions)
    elif st.session_state.spec_state == "running":
        # 复用专项训练的答题片段：内部按 spec_mode 显示「综合训练」标题
        _show_spec_running()
    elif st.session_state.spec_state == "finished":
        _show_spec_result()


def _show_comp_start(questions):
    """综合训练开始页：全库混合抽题 + 历史草稿（只列综合训练）"""
    config = load_config()
    cats = get_all_categories(questions)
    if not cats:
        st.warning("⚠️ 题库为空，无法进行综合训练")
        return

    cat_stats = get_category_training_stats(questions)
    comp_single = config.get("comp_single_count", 30)
    comp_multi = config.get("comp_multi_count", 20)
    comp_judge = config.get("comp_judge_count", 10)
    comp_case_on = bool(config.get("comp_case_enabled", False))
    comp_case_n = int(config.get("comp_case_count", 1) or 1)

    case_group_count = get_case_group_count(questions)
    comp_total_all = sum(info["total"] for info in cats.values())
    comp_actual_single = min(comp_single, sum(info["single"] for info in cats.values()))
    comp_actual_multi = min(comp_multi, sum(info["multi"] for info in cats.values()))
    comp_actual_judge = min(comp_judge, sum(info.get("judge", 0) for info in cats.values()))
    comp_actual_case = min(comp_case_n, case_group_count) if comp_case_on else 0

    comp_answered = sum(cs.get("answered", 0) for cs in cat_stats.values())
    comp_correct = sum(cs.get("correct", 0) for cs in cat_stats.values())
    comp_wrong = sum(cs.get("wrong", 0) for cs in cat_stats.values())

    # 与专项训练一致的红底按钮样式
    st.markdown("""
    <style>
    div[data-testid="stButton"] button {
        background-color: #ff4b4b !important;
        border-color: #ff4b4b !important;
        color: #ffffff !important;
    }
    div[data-testid="stButton"] button:hover {
        background-color: #e03e3e !important;
        border-color: #e03e3e !important;
        color: #ffffff !important;
    }
    div[data-testid="stButton"] button:disabled {
        background-color: #ffadad !important;
        border-color: #ccc !important;
        color: #888 !important;
    }
    </style>
    """, unsafe_allow_html=True)

    # 页面无大标题（侧栏已高亮当前模块）；子模式标题一律 h3
    with st.container(border=True):
        st.markdown("### 📚 综合训练")
        st.caption("从当前题库的全部知识板块混合抽题，可在此调整每轮题数与案例题开关"
                   "（在「配置管理 → 系统设置」里修改）。")
        st.markdown(
            f"题库共 **{comp_total_all}** 题　|　已答 {comp_answered} 题　|　"
            f"对 {comp_correct} 题　|　错 {comp_wrong} 题"
        )
        st.markdown(
            f"本轮计划：单选 {comp_actual_single} 题 + 多选 {comp_actual_multi} 题 + "
            f"判断 {comp_actual_judge} 题"
            + (f" + 案例 {comp_actual_case} 个" if comp_case_on else "")
            + "（题量不足时按题库实际情况抽取）"
        )
        if st.button("🚀 开始综合训练", use_container_width=True, type="primary",
                     key="spec_start_comprehensive"):
            _start_comprehensive(questions)

    st.markdown("---")

    # 历史草稿：只显示综合训练的（专项训练草稿留在专项训练页）
    cur_exam = st.session_state.get("exam_type", "")
    drafts = [d for d in load_drafts("spec")
              if d.get("mode") == "comprehensive"
              and (not d.get("exam_type") or d.get("exam_type") == cur_exam)]
    if drafts:
        st.markdown("### 📂 未完成的训练（点击继续作答）")
        for draft in drafts:
            d_id = draft.get("draft_id", "")
            d_cat = draft.get("category", "综合训练")
            d_answered = len(draft.get("answers", {}))
            d_total = len(draft.get("question_ids", []))
            d_saved = draft.get("saved_at", "")
            dcol1, dcol2, dcol3 = st.columns([5, 2, 1])
            dcol1.markdown(
                f"**综合训练·{d_cat}**　已答 {d_answered}/{d_total} 题　🕐 {d_saved}"
            )
            if dcol2.button("▶ 继续作答", key=f"comp_resume_{d_id}",
                            use_container_width=True, type="primary"):
                _resume_spec_draft(draft, questions)
            if dcol3.button("🗑", key=f"comp_del_draft_{d_id}", use_container_width=True,
                            help="删除此草稿"):
                delete_draft("spec", d_id)
                st.rerun()
        st.markdown("---")


def _start_comprehensive(questions):
    """开始综合训练（全库混合抽题，逻辑与旧版一致）"""
    _clear_spec_show_ans()
    config = load_config()
    comp_single = config.get("comp_single_count", 30)
    comp_multi = config.get("comp_multi_count", 20)
    comp_judge = config.get("comp_judge_count", 10)

    selected = extract_questions(
        questions,
        dan_count=comp_single,
        duo_count=comp_multi,
        pan_count=comp_judge,
        indefinite_count=0,
        shuffle_types=False,
    )

    if config.get("comp_case_enabled", False):
        exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
        case_n = int(config.get("comp_case_count", 1) or 1)
        case_subs = extract_case_questions(case_n, exam_type=exam_type, questions=questions)
        if case_subs:
            selected.extend(case_subs)

    if not selected:
        st.error("❌ 没有可用的题目")
        st.session_state.spec_state = "idle"
        return

    session_id = str(uuid.uuid4())[:8]
    single_end = sum(1 for q in selected if q["type"] == "single")
    multi_end = single_end + sum(1 for q in selected if q["type"] == "multi")
    judge_end = multi_end + sum(1 for q in selected if q["type"] == "judge")

    exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    stats = load_question_stats(exam_type=exam_type)
    pre_uncertain = {qid for qid, s in stats.items() if s.get("self_uncertainty", 0) > 0}

    st.session_state.spec_questions = selected
    st.session_state.spec_current = 0
    st.session_state.spec_answers = {}
    st.session_state.spec_marked = set()
    st.session_state.spec_uncertain = {q["id"] for q in selected if q["id"] in pre_uncertain}
    st.session_state.spec_state = "running"
    st.session_state.spec_session_id = session_id
    st.session_state.spec_last_auto_save = time.time()
    st.session_state.spec_category = "综合训练"
    st.session_state.spec_confirm_submit = False
    st.session_state.spec_type_boundaries = {
        "single_end": single_end,
        "multi_end": multi_end,
        "judge_end": judge_end,
    }
    st.session_state.spec_mode = "comprehensive"
    st.session_state.pop("spec_draft_id", None)
    st.rerun()
