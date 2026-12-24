"""
巩固练习 - 掌握不牢靠 + 遗忘预警题目
独立模块，与错题本并列
"""
import streamlit as st
import uuid
import time
from datetime import datetime

from utils.data_manager import (
    check_answer, get_answer_display,
    batch_update_wrong_and_stats,
    load_questions, load_question_stats, infer_category,
    get_mastery_distribution, load_uncertain_questions,
    save_draft, load_drafts, delete_draft, get_question_stats,
    load_config,
    sync_session_identity, refresh_stats_cache_after_submit,
)
from utils.answer_card import render_answer_card, case_background_html

# 题型固定顺序：单选 → 多选 → 判断 → 案例题（巩固练习不采用随机题型顺序）
_TYPE_ORDER = {"single": 0, "multi": 1, "judge": 2, "案例题": 3, "indefinite": 4}


def _get_cached_qstats(qid):
    """从 session_state 缓存获取题目统计；缓存缺失时回查数据库，避免切换考试类型后显示 0/0"""
    cache = st.session_state.get("consol_stats_cache", {})
    if qid in cache:
        return cache[qid]
    return get_question_stats(qid)


def show_consolidation():
    """巩固练习入口 — 三态状态机：idle / running / submitted"""
    # 初始化状态
    if "consol_state" not in st.session_state:
        st.session_state.consol_state = "idle"
    if "consol_submitted" not in st.session_state:
        st.session_state.consol_submitted = False
    if "consol_questions" not in st.session_state:
        st.session_state.consol_questions = []
    if "consol_confirm_submit" not in st.session_state:
        st.session_state.consol_confirm_submit = False

    # 路由
    if st.session_state.consol_state == "idle":
        _show_consol_start()
    elif st.session_state.consol_submitted:
        _show_consolidation_result()
    else:
        _show_consolidation_running()


# ============================
#  题目生成 + Start 页面
# ============================

def _clear_consol_show_ans():
    """清除所有题目的答案展开状态（新练习开始时调用）

    2026-09-29 修复：巩固练习的题池（消退型/遗忘预警/波动型/不确定题目）
    两轮之间高度重叠（实测 60/60 完全相同），原先未清理
    `consol_show_ans_{qid}` → 第二轮抽到上一轮做过的题时，答案会**自动处于展开状态**。
    与专项训练 `_clear_spec_show_ans()` 的行为、命名、时机保持一致。
    """
    keys_to_clear = [k for k in st.session_state if k.startswith("consol_show_ans_")]
    for k in keys_to_clear:
        del st.session_state[k]


def _generate_consol_questions():
    """加载并筛选需要巩固的题目，写入 session_state"""
    _clear_consol_show_ans()  # 新一轮：清空上一轮残留的答案展开状态
    questions = load_questions()
    q_map = {q["id"]: q for q in questions}
    mastery = get_mastery_distribution(questions, st.session_state.get("exam_type"))
    retention_list = mastery.get("retention_list", [])
    unstable_list = mastery.get("unstable_list", [])

    # 去重合并：消退型 → 遗忘预警 → 波动型 → 不确定题目
    seen = set()
    combined = []
    # 1. 消退型（答对过又答错，最需关注）
    for item in unstable_list:
        if item.get("unstable_type") != "消退型":
            continue
        qid = item["question_id"]
        if qid not in seen:
            seen.add(qid)
            combined.append(item)
    # 2. 遗忘预警（上次答对，复习到期）
    for item in retention_list:
        qid = item["question_id"]
        if qid not in seen:
            seen.add(qid)
            combined.append(item)
    # 3. 波动型（对错交替，掌握不稳定，放到遗忘预警之后）
    for item in unstable_list:
        if item.get("unstable_type") != "波动型":
            continue
        qid = item["question_id"]
        if qid not in seen:
            seen.add(qid)
            combined.append(item)
    # 4. 不确定题目（用户自标记，已按 uncertainty_score 降序，标记次数越多优先级越高）
    #    若同一题已在前三级中出现，跳过；只补充前三级尚未涵盖的不确定题目
    uncertain_qs = load_uncertain_questions(exam_type=st.session_state.get("exam_type", "心理学会咨询师四级"))
    for uq in uncertain_qs:
        qid = uq["id"]
        if qid not in seen:
            seen.add(qid)
            combined.append({
                "question_id": qid,
                "unstable_type": "不确定题目",
                "uncertainty_score": uq.get("uncertainty_score", 0),
            })

    # 取最多 N 题（N 由系统设置「每轮巩固练习总数」决定，默认 60）
    _consol_cfg = load_config()
    max_count = int(_consol_cfg.get("consol_per_round", 60) or 60)
    count = min(len(combined), max_count)
    selected = []
    tags = {}
    for item in combined[:count]:
        q = q_map.get(item["question_id"])
        if q:
            tag = item.get("unstable_type") or "遗忘预警"
            q_copy = dict(q)
            q_copy["_tag"] = tag
            selected.append(q_copy)
            tags[item["question_id"]] = tag

    # 题型顺序固定为 单选 → 多选 → 判断 → 案例题（2026-09-29 用户要求：不要随机顺序）；
    # 同类题内部保持既有优先级顺序（消退型 > 遗忘预警 > 波动型 > 不确定题目）——
    # Python 的 sort 是**稳定**排序，故组内次序不变。
    selected.sort(key=lambda _q: _TYPE_ORDER.get(_q.get("type"), 99))

    if not selected:
        # 无可巩固题目：保持 idle，不进入答题态（防止 cq[idx] IndexError）
        st.session_state.consol_no_candidates = True
        return
    st.session_state.consol_no_candidates = False

    st.session_state.consol_questions = selected
    st.session_state.consol_tags = tags
    st.session_state.consol_current = 0
    st.session_state.consol_answers = {}
    st.session_state.consol_marked = set()
    # 预填不确定开关：历史标记为不确定的题目默认打开
    _consol_stats = load_question_stats(exam_type=st.session_state.get("exam_type", "心理学会咨询师四级"))
    _consol_pre_uncertain = {qid for qid, s in _consol_stats.items() if s.get("self_uncertainty", 0) > 0}
    st.session_state.consol_uncertain = {q["id"] for q in selected if q["id"] in _consol_pre_uncertain}
    st.session_state.consol_submitted = False
    st.session_state.consol_results = {}
    st.session_state.consol_confirm_submit = False
    st.session_state.pop("consol_confirm_fresh", None)
    st.session_state.pop("consol_confirm_go", None)
    st.session_state.consol_state = "running"
    st.session_state.consol_last_auto_save = time.time()  # 自动保存计时起点
    if "consol_card_filter" in st.session_state:
        del st.session_state.consol_card_filter
    # 新练习清除旧草稿 ID
    if "consol_draft_id" in st.session_state:
        del st.session_state.consol_draft_id


def _show_consol_start():
    """巩固练习开始页面 — 开始练习 + 未完成草稿列表"""   
    # ---- 开始练习 ----
    if st.session_state.pop("consol_no_candidates", False):
        st.info("当前题库暂无需要巩固的题目（消退型/波动型/遗忘预警/不确定题目均为空）。先去答题积累一些记录吧！")
    if st.button("🚀 开始巩固练习", use_container_width=True, type="primary", key="consol_start_new"):
        _generate_consol_questions()
        st.rerun()

    # 说明文案：抽题规则 + 每轮数量（2026-11-10 用户要求把单句说明丰富成通俗描述）。
    # 数量取系统设置的真实值（consol_per_round，默认 60，可在配置页调 10~200），
    # 优先级顺序必须与 _generate_consol_questions 的合并顺序一致（消退型 > 遗忘预警 > 波动型 > 不确定）。
    _per_round = int(load_config().get("consol_per_round", 60) or 60)
    st.markdown(
        "巩固练习专挑你**掌握不牢**的题来练。系统按下面的优先级从答题记录里选题，"
        "排在前面的题先入选，不够再由后面的补上：\n\n"
        "1. **消退型** —— 以前答对过、最近又答错的题（最优先）；\n"
        "2. **遗忘预警** —— 答对过、但隔得较久快忘的题（复习到期）；\n"
        "3. **波动型** —— 时对时错、反复不定的题；\n"
        "4. **不确定题** —— 你做题时自己标记过「不确定」的题（标记次数越多越靠前）。\n\n"
        f"每轮最多 **{_per_round} 题**（在「配置管理 → 系统设置」可调，10~200 题），"
        "符合条件的不够时有多少练多少；做题顺序固定为**单选 → 多选 → 判断 → 案例题**，"
        "同类题内按上述优先级排列。"
    )

    # ---- 未完成的练习 ----
    # 🩸 必须按当前题库过滤（v2.9.14）：草稿里的题号属于抽题时的那个题库，
    #    跨题库列出来会让用户在三级题库里点到初级的题（用户手机实测的同一个 bug）。
    drafts = load_drafts("consol", exam_type=st.session_state.get("exam_type"))
    if drafts:
        st.markdown("---")
        st.markdown("### 📂 未完成的巩固练习（点击继续作答）")
        for draft in drafts:
            d_id = draft.get("draft_id", "")
            d_answered = len(draft.get("answers", {}))
            d_total = len(draft.get("question_ids", []))
            d_saved = draft.get("saved_at", "")
            dcol1, dcol2, dcol3 = st.columns([5, 2, 1])
            dcol1.markdown(
                f"已答 **{d_answered}/{d_total}** 题　🕐 {d_saved}"
            )
            if dcol2.button("▶ 继续作答", key=f"consol_resume_{d_id}", use_container_width=True, type="primary"):
                _resume_consol_draft(draft)
            if dcol3.button("🗑", key=f"consol_del_draft_{d_id}", use_container_width=True, help="删除此草稿"):
                delete_draft("consol", d_id)
                st.rerun()


def _resume_consol_draft(draft: dict):
    """从草稿恢复巩固练习状态"""
    _clear_consol_show_ans()  # 恢复草稿：清空残留的答案展开状态（与专项训练一致）
    # 只从**当前题库**取题：历史草稿（v2.9.14 之前没有 exam_type 隔离）里可能混着
    # 别的题库的题号，按 id 直接恢复会把它们带进当前题库的练习里。
    _exam_type = st.session_state.get("exam_type")
    q_map = {q["id"]: q for q in load_questions()
             if q.get("exam_type") == _exam_type}
    restored_questions = [q_map[qid] for qid in draft.get("question_ids", []) if qid in q_map]
    if not restored_questions:
        st.error("❌ 草稿中的题目已不存在于题库中，无法恢复。")
        return

    st.session_state.consol_questions = restored_questions
    st.session_state.consol_answers = draft.get("answers", {})
    st.session_state.consol_marked = set(draft.get("marked", []))
    st.session_state.consol_uncertain = set(draft.get("uncertain", []))
    st.session_state.consol_current = draft.get("current_idx", 0)
    st.session_state.consol_submitted = False
    st.session_state.consol_confirm_submit = False
    st.session_state.pop("consol_confirm_fresh", None)
    st.session_state.pop("consol_confirm_go", None)
    st.session_state.consol_draft_id = draft.get("draft_id", "")
    st.session_state.consol_state = "running"
    st.session_state.consol_last_auto_save = time.time()  # 自动保存计时起点
    st.rerun()


# ============================
#  答题模式
# ============================

@st.fragment
def _show_consolidation_running():
    """巩固练习答题模式（操作元素与其他答题页面一致）

    性能：@st.fragment 片段化——答题区内任何交互（选答案/翻题/标记/筛选答题卡）
    仅重跑本片段，不再触发整页刷新；需要整页切换的状态（返回/提交）内部调用
    st.rerun() 默认 app 范围，行为与改版前一致。
    """
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    # 🩸 片段入口必须重新校正用户身份：fragment 重跑不执行 app.py，
    # 而 _current_user_id 是模块级全局，可能被同进程其他 session 覆盖（串号）。
    sync_session_identity()
    # 🩸 提交确认提示只在触发它的那一轮显示：此后任何交互（继续答题 / 翻题 / 选答案 /
    #    标记 …）都会重跑本片段并自动清掉，避免警告条一直挂在答题区。
    #    fresh = 点「提交所有答案」那一轮；go = 点「确认提交」那一轮（必须保留确认块）。
    _fresh = st.session_state.pop("consol_confirm_fresh", False)
    _go = st.session_state.pop("consol_confirm_go", False)
    if not (_fresh or _go):
        st.session_state.consol_confirm_submit = False
    # ---- 自动保存：每 5 分钟静默保存 ----
    _now = time.time()
    if _now - st.session_state.get("consol_last_auto_save", _now) >= 300:
        _save_consol_draft(auto_save=True)
        st.session_state.consol_last_auto_save = _now

    cq = st.session_state.consol_questions
    if not cq:
        st.warning("⚠️ 没有可作答的题目，请返回首页重新开始。")
        if st.button("返回", key="consol_running_empty_back", use_container_width=True):
            st.session_state.consol_state = "idle"
            st.rerun()
        return
    total_q = len(cq)
    idx = st.session_state.consol_current
    q = cq[idx]
    qid = q["id"]
    tag = q.get("_tag", "")

    # 缓存答题统计（避免每题渲染时重复读盘），同时按 exam_type 隔离并在切换后刷新
    if ("consol_stats_cache" not in st.session_state or
            st.session_state.get("consol_stats_cache_exam_type") != _exam_type):
        st.session_state.consol_stats_cache = load_question_stats(
            exam_type=_exam_type, user_id=st.session_state.get("_user_id"))
        st.session_state.consol_stats_cache_exam_type = _exam_type

    answered = len(st.session_state.consol_answers)
    unanswered = total_q - answered

    # ---- 标题行 + 返回按钮（同行居右；保存按钮已移至导航行） ----
    title_col, back_col = st.columns([5, 1])
    with title_col:
        st.markdown("### 🎯 巩固练习")
    with back_col:
        if st.button("返回", key="consol_back_running", use_container_width=True):
            st.session_state.consol_state = "idle"
            st.rerun()
    # 保存成功提示
    if st.session_state.pop("consol_draft_saved", False):
        st.success("✅ 进度已保存，可在本页未完成练习中继续作答。", icon="💾")

    st.markdown("---")

    # 题型段标签
    single_count = sum(1 for q_item in cq if q_item.get("type") == "single")
    multi_count = sum(1 for q_item in cq if q_item.get("type") == "multi")
    judge_count = sum(1 for q_item in cq if q_item.get("type") == "judge")
    st.markdown(
        f"🔵 单选 {single_count}题 / 🟢 多选 {multi_count}题 / 🟠 判断 {judge_count}题"
    )

    st.markdown("---")

    # ---- 答题区：左栏题目区 / 右栏答题卡（右栏与左栏等高、滚动时常驻可见）----
    main_col, card_col = st.columns([3.05, 1], gap="large")

    with main_col:
        # ---- 题目显示 ----
        type_labels = {"single": "🔵 单选题", "multi": "🟢 多选题", "judge": "🟠 判断题", "案例题": "🟣 案例题", "indefinite": "🟡 不定项选择题"}
        category = q.get("category", infer_category(q.get("source_file", "")))
        q_stats = _get_cached_qstats(qid)

        # 题号行：左侧题号，右侧历史统计
        title_cols = st.columns([1, 2])
        with title_cols[0]:
            st.markdown(f"##### 第 {idx + 1}/{total_q} 题")
        with title_cols[1]:
            stats_parts = []
            if q_stats["correct_count"] > 0 or q_stats["wrong_count"] > 0:
                stats_parts.append(f"📊 答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
            last_correct = q_stats.get("last_correct")
            if last_correct is True:
                stats_parts.append("🟢 上次答对")
            elif last_correct is False:
                stats_parts.append("🔴 上次答错")
            if q.get("_tag"):
                tag = q.get("_tag", "")
                if tag in ("消退型", "波动型"):
                    stats_parts.append("⚠️ 消退/波动型")
                elif tag == "不确定题目":
                    stats_parts.append("🎯 不确定题目")
                else:
                    stats_parts.append("⏰ 遗忘预警")
            if stats_parts:
                st.markdown(f"<div style='text-align:right;padding-top:0.5em;color:#888;font-size:13px;'>{'&nbsp;·&nbsp;'.join(stats_parts)}</div>", unsafe_allow_html=True)

        # 题型标签 + 不确定按钮 + 标记按钮 同行
        type_col1, type_col2, type_col3 = st.columns([5, 2.5, 2.5])
        with type_col1:
            st.markdown(f"**{type_labels[q['type']]}**"
                        f" · 📂 {category}")
        # 答过 3 次以上才显示「不确定」开关
        total_answers = q_stats["correct_count"] + q_stats["wrong_count"]
        with type_col2:
            if total_answers >= 3:
                toggle_key = f"consol_uncertain_toggle_{qid}"
                if toggle_key not in st.session_state:
                    st.session_state[toggle_key] = qid in st.session_state.consol_uncertain

                def _on_consol_uncertain_toggle():
                    if st.session_state[toggle_key]:
                        st.session_state.consol_uncertain.add(qid)
                    else:
                        st.session_state.consol_uncertain.discard(qid)

                st.toggle("不确定",
                          key=toggle_key,
                          value=qid in st.session_state.consol_uncertain,
                          help="标记此题为不确定，可在助学助记模块中，统一汇总复习。",
                          on_change=_on_consol_uncertain_toggle)
        with type_col3:
            marked = qid in st.session_state.consol_marked

            def _toggle_mark(q=qid):
                if q in st.session_state.consol_marked:
                    st.session_state.consol_marked.discard(q)
                else:
                    st.session_state.consol_marked.add(q)

            st.button("⭐ 标记" if marked else "☆ 标记",
                      key=f"consol_mark_{qid}",
                      help="取消标记" if marked else "标记此题",
                      use_container_width=True,
                      on_click=_toggle_mark)

        # 案例题子题：在题目上方展示案例背景
        case_bg = q.get("case_background", "")
        if case_bg:
            with st.expander("📋 **案例背景**", expanded=True):
                st.markdown(case_background_html(case_bg, label=False), unsafe_allow_html=True)

        st.markdown(f"**{q['question']}**")

        # 选项样式（与模拟考试/专项训练一致）
        st.markdown("""
        <style>
        div[data-testid="stRadio"] > div { gap: 0.75em; }
        div[data-testid="stRadio"] > div > label { padding: 0.3em 0; }
        div[data-testid="stCheckbox"] > label { padding: 0.3em 0; }
        /* 正文区按钮字号与不确定开关一致（答题卡区有 10px 覆盖） */
        div.stButton > button {
            font-size: 13px !important;
        }
        </style>
        """, unsafe_allow_html=True)

        options = q["options"]
        opt_keys = sorted(options.keys())
        user_ans = st.session_state.consol_answers.get(qid, "")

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
                key=f"consol_radio_{qid}",
                index=idx_in_list,
                label_visibility="collapsed",
            )
            if selected_opt:
                selected_key = selected_opt.split(":")[0]
                if st.session_state.consol_answers.get(qid) != selected_key:
                    st.session_state.consol_answers[qid] = selected_key

        elif q["type"] in ("multi", "案例题", "indefinite"):
            cols = st.columns(2)
            selected_keys = []
            for i, k in enumerate(opt_keys):
                col = cols[i % 2]
                checked = col.checkbox(
                    f"{k}: {options[k]}",
                    key=f"consol_cb_{qid}_{k}",
                    value=(k in user_ans),
                )
                if checked:
                    selected_keys.append(k)

            if selected_keys:
                ans_str = "".join(sorted(selected_keys))
                if st.session_state.consol_answers.get(qid) != ans_str:
                    st.session_state.consol_answers[qid] = ans_str
                st.caption(f"已选: {', '.join(selected_keys)}")
            else:
                st.caption("请选择至少一个选项")

        # 查看答案功能（切换式：展开/收起）
        st.markdown("---")
        show_answer_key = f"consol_show_ans_{qid}"
        showing = st.session_state.get(show_answer_key, False)
        btn_label = "🙈 收起答案" if showing else "📖 查看答案"
        btn_key = f"consol_toggle_ans_{qid}"

        # 使用 on_click 回调避免双重 rerun：状态在脚本体之前更新
        def _toggle_answer():
            st.session_state[show_answer_key] = not st.session_state.get(show_answer_key, False)

        st.button(btn_label, key=btn_key, use_container_width=False, on_click=_toggle_answer)
        if showing:
            correct_display = get_answer_display(q["type"], q["answer"], options)
            st.markdown(
                f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
                f'border-radius:4px;margin:4px 0;">'
                f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{q["answer"]} - {correct_display}</span></div>',
                unsafe_allow_html=True,
            )
            if q.get("explanation"):
                with st.expander("📖 查看解析", expanded=True):
                    st.markdown(q["explanation"])

        # ---- 导航按钮（上一题、下一题、保存、提交按钮同行） ----
        nav_cols = st.columns([1, 1, 1, 1])

        def _go_prev():
            st.session_state.consol_current = max(0, st.session_state.consol_current - 1)

        def _go_next():
            st.session_state.consol_current = min(total_q - 1, st.session_state.consol_current + 1)

        def _save_callback():
            _save_consol_draft()

        def _confirm_submit():
            st.session_state.consol_confirm_submit = True
            st.session_state.consol_confirm_fresh = True

        # key 前缀 nav_* 供手机端 CSS 定位这一行（≤640px 折成 2×2），四个答题页统一命名
        nav_cols[0].button("◀ 上一题", key="nav_prev", use_container_width=True,
                           disabled=(idx == 0), on_click=_go_prev)
        nav_cols[1].button("下一题 ▶", key="nav_next", use_container_width=True,
                           disabled=(idx >= total_q - 1), on_click=_go_next)
        nav_cols[2].button("💾 保存", key="nav_save", use_container_width=True, on_click=_save_callback)
        nav_cols[3].button("📤 提交所有答案", key="nav_submit", use_container_width=True,
                           type="primary", on_click=_confirm_submit)

        if st.session_state.get("consol_confirm_submit"):
            answered = len(st.session_state.consol_answers)
            unanswered = total_q - answered
            st.warning(f"⚠️ 还有 {unanswered} 题未答，确认提交吗？未答题将计为错误。")
            col_c1, col_c2 = st.columns(2)
            # 提交动作必须在脚本体内执行：on_click 回调里 st.rerun() 是 no-op。
            # on_click 只打一次性标记，让片段入口保留本块（见入口 _go）。
            if col_c1.button("✅ 确认提交", use_container_width=True,
                             on_click=lambda: st.session_state.update(consol_confirm_go=True)):
                _submit_consolidation()
                st.rerun()
            col_c2.button("❌ 继续答题", use_container_width=True,
                          on_click=lambda: st.session_state.update(consol_confirm_submit=False))

    # ---- 答题卡：右栏常驻 ----
    filter_key = "consol_card_filter"
    if filter_key not in st.session_state:
        st.session_state[filter_key] = "all"

    with card_col:
        render_answer_card(
            state_prefix="consol",
            questions=cq,
            answers=st.session_state.consol_answers,
            marked=st.session_state.consol_marked,
            uncertain=st.session_state.consol_uncertain,
            current_idx=idx,
            filter_mode=st.session_state[filter_key],
        )


def _save_consol_draft(auto_save: bool = False):
    """保存巩固练习进度到草稿（复用已有 draft_id 做覆盖保存）
    
    auto_save=True: 后台静默保存，不显示提示
    """
    draft_id = st.session_state.get("consol_draft_id", str(uuid.uuid4()))
    # 🩸 手动保存由 on_click 回调触发，而**回调先于片段体执行**（2026-10-11 实证）
    #    → 此处必须自己先校正身份，否则草稿会写到别人的 user_id 下。
    _uid = sync_session_identity()
    draft_data = {
        "question_ids": [q["id"] for q in st.session_state.consol_questions],
        "answers": dict(st.session_state.consol_answers),
        "marked": list(st.session_state.consol_marked),
        "uncertain": list(st.session_state.consol_uncertain),
        "current_idx": st.session_state.consol_current,
    }
    # exam_type 必须写入：草稿列表按题库过滤，否则换库后还能点到别库的草稿。
    save_draft("consol", draft_id, draft_data,
               exam_type=st.session_state.get("exam_type"), user_id=_uid)
    st.session_state.consol_draft_id = draft_id
    if not auto_save:
        st.session_state.consol_draft_saved = True


def _submit_consolidation():
    """统一提交巩固练习答案（批量 I/O 优化）"""
    cq = st.session_state.consol_questions
    answers = st.session_state.consol_answers
    uncertain_set = st.session_state.consol_uncertain
    session_id = str(uuid.uuid4())[:8]
    now = datetime.now().isoformat()

    # 1. 先纯计算所有结果（无 I/O）
    results = {}
    wrong_qids = []     # (qid, user_answer)
    correct_qids = []   # qid
    stats_updates = []  # (qid, is_correct)
    uncertain_map = {}  # {qid: bool}
    answer_records = [] # 批量答题记录

    for q in cq:
        qid = q["id"]
        user_ans = answers.get(qid, "")

        # 防御性校验：单选/判断题的 answer 应为单个字母
        effective_answer = q["answer"]
        if q["type"] in ("single", "judge") and len(effective_answer) != 1:
            from utils.data_access import get_data_access
            fresh = get_data_access().load_question_by_id(qid)
            if fresh and len(fresh.get("answer", "")) == 1:
                effective_answer = fresh["answer"]

        is_correct = check_answer(q["type"], user_ans, effective_answer)
        is_uncertain = qid in uncertain_set

        results[qid] = {"correct": is_correct}

        if is_correct:
            correct_qids.append(qid)
        else:
            wrong_qids.append((qid, user_ans))
        stats_updates.append((qid, is_correct))
        uncertain_map[qid] = is_uncertain  # 明确传入 True/False，False 时触发立即清零

        answer_records.append({
            "question_id": qid,
            "user_answer": user_ans,
            "is_correct": is_correct,
            "mode": "consolidation",
            "session_id": session_id,
            "is_uncertain": is_uncertain,
            "timestamp": now,
        })

    # ---- 归属用户：显式取会话身份，绝不用进程级全局（防串号）----
    _uid = sync_session_identity()
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")

    # 2. 批量 I/O：统计 + 错题本 + 考试记录 + 答题记录 + 删草稿 —— **单个事务**
    #    上云后每次连接都要经 Session pooler 建会话，合并事务是提交提速的主要来源。
    correct_count = sum(1 for v in results.values() if v.get("correct"))
    exam_record = {
        "type": "consolidation",
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": len(cq),
        "correct": correct_count,
        "accuracy": f"{correct_count/len(cq)*100:.1f}%" if len(cq) > 0 else "0%",
        # v2.9.17：带上 session_id，数据统计「考试记录」可精确回溯当次错题
        "session_id": session_id,
    }
    _draft_id = st.session_state.pop("consol_draft_id", None)
    _updated_stats = batch_update_wrong_and_stats(
        wrong_qids, correct_qids, stats_updates, uncertain_map,
        user_id=_uid, exam_type=_exam_type,
        exam_record=exam_record, answer_records=answer_records,
        delete_draft_key=("consol", _draft_id) if _draft_id else None,
    )

    # 刷新统计缓存：结果页的 _get_cached_qstats 依赖它，否则每题回查一次库
    # （60 题 = 60 次往返）。改用本次事务刚写好的那 N 条增量 merge，不再全量重读。
    refresh_stats_cache_after_submit(
        st.session_state, "consol_stats_cache", "consol_stats_cache_exam_type",
        _exam_type, _updated_stats, user_id=_uid)

    # 标记数据已变更，触发首页统计缓存刷新
    st.session_state._data_version = st.session_state.get("_data_version", 0) + 1

    st.session_state.consol_results = results
    st.session_state.consol_submitted = True

    # 对应草稿已在上面的单事务里一并删除（见 batch_update_wrong_and_stats 调用）


# ============================
#  结果展示
# ============================

def _show_consolidation_result():
    """提交后：展示结果 + 逐题回顾 + 答题卡"""
    # 守卫初始化：防止页面刷新后 session state 丢失
    if "consol_marked" not in st.session_state:
        st.session_state.consol_marked = set()
    if "consol_uncertain" not in st.session_state:
        st.session_state.consol_uncertain = set()

    # ---- 成绩报告 + 错题回顾（单列浏览，结果页不使用答题卡）----
    with st.container():
        st.markdown("### 🎯 巩固练习 - 成绩报告")
        cq = st.session_state.consol_questions
        total_q = len(cq)
        results = st.session_state.consol_results
        correct_count = sum(1 for v in results.values() if v.get("correct"))
        pct = correct_count / total_q * 100 if total_q else 0
        st.markdown("---")
        cols = st.columns(4)
        cols[0].metric("✅ 正确", f"{correct_count}/{total_q}", f"{pct:.1f}%")
        cols[1].metric("❌ 错误", f"{total_q - correct_count}/{total_q}")
        cols[2].metric("⭐ 已标记", f"{len(st.session_state.consol_marked)}")
        cols[3].metric("📈 正确率", f"{pct:.1f}%")
        # 完成提示
        if pct >= 80:
            st.success(f"🎉 **巩固练习完成！** 正确率: {pct:.1f}%")
        elif pct >= 60:
            st.info(f"📖 **巩固练习完成！** 正确率: {pct:.1f}%。继续加油！")
        else:
            st.warning(f"📚 **巩固练习完成！** 正确率: {pct:.1f}%。需要更多练习。")
        st.markdown("---")
        # ---- 错题回顾（单列逐题浏览） ----
        review_idxs = [i for i, _q in enumerate(cq) if not results.get(_q["id"], {}).get("correct")]
        if review_idxs:
            st.markdown("---")
            st.markdown(f"### ❌ 错题回顾 ({len(review_idxs)}题)")
            expand_all = True
            for i, qi in enumerate(review_idxs):
                q = cq[qi]
                qid = q["id"]
                tag = q.get("_tag", "")
                options = q["options"]
                cat_str = q.get("category", infer_category(q.get("source_file", "")))
                user_ans_str = st.session_state.consol_answers.get(qid, "")
                tp_label = {"single": "单选", "multi": "多选", "judge": "判断"}.get(q["type"], q["type"])
                expander_title = f"{qi+1}. [{tp_label}] {q['question'][:60]}..."
                if tag:
                    if tag in ("消退型", "波动型"):
                        tag_emoji = "⚠️"
                    elif tag == "不确定题目":
                        tag_emoji = "🎯"
                    else:
                        tag_emoji = "⏰"
                    expander_title += f" {tag_emoji}{tag}"
                with st.expander(expander_title, expanded=expand_all):
                    # 案例背景
                    case_bg = q.get("case_background", "")
                    if case_bg:
                        st.markdown(case_background_html(
                            case_bg[:200] + ('...' if len(case_bg) > 200 else '')),
                            unsafe_allow_html=True)
                    st.markdown(f"**题目**: {q['question']}")
                    for k in sorted(options.keys()):
                        is_user_selected = k in user_ans_str
                        is_correct_key = k in q["answer"]
                        if q["type"] in ("multi", "案例题", "indefinite"):
                            if is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                            unsafe_allow_html=True)
                            elif is_user_selected and not is_correct_key:
                                st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌ {k}: {options[k]} (错选)</p>',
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
                                st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌ {k}: {options[k]} (错选)</p>',
                                            unsafe_allow_html=True)
                            elif not is_user_selected and is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                            unsafe_allow_html=True)
                            else:
                                st.markdown(f'{k}: {options[k]}')
                    # 用户答案（使用 st.error 统一样式）
                    if user_ans_str:
                        user_display = get_answer_display(q["type"], user_ans_str, options)
                        st.error(f"**你的答案**：{user_display}")
                    else:
                        st.error("**你的答案**：未作答")
                    # 正确答案
                    correct_display = get_answer_display(q["type"], q["answer"], options)
                    st.markdown(
                        f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
                        f'border-radius:4px;margin:4px 0;">'
                        f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{correct_display}</span></div>',
                        unsafe_allow_html=True,
                    )
                    # 解析
                    if q.get("explanation"):
                        st.markdown(q["explanation"])
                    # 知识板块 + 答题统计
                    if cat_str:
                        st.markdown(f"**知识板块**：{cat_str}")
                    q_stats = _get_cached_qstats(qid)
                    st.caption(f"📊 答题统计：答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
        # ---- 操作按钮 ----
        st.markdown("---")
        c1, c2 = st.columns(2)
        if c1.button("🔄 重新练习", key="consol_retry", use_container_width=True, type="primary"):
            st.session_state.consol_state = "idle"
            st.rerun()
        if c2.button("返回", key="consol_back", use_container_width=True):
            st.session_state.consol_state = "idle"
            st.rerun()
