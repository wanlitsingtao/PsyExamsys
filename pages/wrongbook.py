"""
错题本 v2.6 - 三入口模式 + 统一答题界面
  1. 高频错题 TOP 20：按历史累计答错次数排序（含已移出错题本的题），完整题目+解析
  2. 错题解析：按易错程度排序，左侧列表 + 右侧逐条解析
  3. 做错题：统一提交答题模式，操作元素与其他答题页面一致
"""
import streamlit as st
import uuid
from datetime import datetime

from utils.data_manager import (
    get_top_wrong_questions, check_answer, get_answer_display,
    batch_update_wrong_and_stats,
    remove_wrong_question, clear_all_wrong, get_wrong_stats,
    load_questions, load_question_stats, load_wrong_questions, infer_category,
    get_all_wrong_with_stats,
    get_question_stats, get_top_wrong_by_history,
    sync_session_identity, refresh_stats_cache_after_submit,
)
from utils.answer_card import render_answer_card, case_background_html


def _get_cached_qstats(qid):
    """从 session_state 缓存获取题目统计；缓存缺失时回查数据库，避免切换考试类型后显示 0/0"""
    cache = st.session_state.get("wb_stats_cache", {})
    if qid in cache:
        return cache[qid]
    return get_question_stats(qid)


def _orphan_notice(exam_type=None):
    """基础题库被管理员删除后，用户错题记录仍指向那些题 ID。

    用户口径（2026-12-10）：删基础库只删公共侧，用户数据一行不动。这些记录不能
    静默消失——这里给明确提示；列表本身仍只展示还能取到题干的题（删掉的题没法作答）。
    """
    try:
        wrong_ids = set(load_wrong_questions(exam_type))
        avail_ids = {q.get("id") for q in load_questions(exam_type)}
    except Exception:
        return
    orphans = wrong_ids - avail_ids
    if orphans:
        st.warning(f"⚠️ 有 **{len(orphans)}** 道历史错题的所属题目已下架"
                   "（公共基础题库调整）。你的错题记录、统计与考试记录都还在，"
                   "这些题目暂不参与练习和解析。")


def show_wrongbook():
    """错题本入口 — 根据模式路由"""
    mode = st.session_state.get("wb_mode", None)

    if mode is None:
        _show_wrongbook_home()
    elif mode == "top20":
        _show_top20_wrong()
    elif mode == "analysis":
        _show_wrong_analysis()
    elif mode == "practice":
        _show_wrong_practice()


# ============================
#  主页 — 双入口
# ============================

def _show_wrongbook_home():
    # ---- 错题本状态 ----
    wrong_stats = get_wrong_stats(st.session_state.get("exam_type"))

    if wrong_stats["total"] == 0:
        # 清空练习模式缓存
        for key in ["wb_questions", "wb_wrong_counts", "wb_answers", "wb_submitted", "wb_results", "wb_marked", "wb_uncertain"]:
            st.session_state.pop(key, None)
        st.success("🎉 太棒了！错题本为空，继续加油！")
        # 错题本为空时仍提供高频错题入口（历史口径含已移出错题本的题）
        _render_top20_home_entry(_load_top20_cached())
        return

    # ---- 错题解析 ----
    st.markdown("### 📖 错题解析")
    st.markdown(
        "按易错程度（答错次数 - 答对次数）由高到低排序，"
        "逐条查看题目、全部选项、正确答案和详细解析。"
        "适合深度理解错题背后的知识点。"
    )
    if st.button("📖 进入错题解析", key="btn_analysis", use_container_width=True, type="primary"):
        st.session_state.wb_mode = "analysis"
        st.session_state.wa_selected_idx = 0
        st.session_state.pop("wa_all_wrong", None)   # 强制刷新缓存
        st.rerun()

    st.markdown("---")

    st.markdown("### ✏️ 做错题")
    st.markdown(
        "重新作答高频错题，检验知识掌握程度。"
        "提交后可以看到每道题的选项标记和正确答案。"
        "掌握后可移出错题本。"
    )
    if st.button("✏️ 进入做错题", key="btn_practice", use_container_width=True, type="primary"):
        st.session_state.wb_mode = "practice"
        st.session_state.wb_regenerate = True
        st.rerun()

    # ---- 高频错题 TOP 20（历史口径）----
    _render_top20_home_entry(_load_top20_cached())

    # 清空错题（仅首页可见，避免与结果页混在一起）
    st.markdown("---")
    st.markdown("### 🗑️ 清空错题")
    st.markdown("清空后所有错题记录将被永久删除，不可恢复。")
    if st.button("🗑️ 清空所有错题", key="wb_home_clear_btn", use_container_width=True):
        st.session_state.wb_confirm_clear = True
    if st.session_state.get("wb_confirm_clear"):
        st.warning("⚠️ 确认清空所有错题吗？此操作不可恢复！")
        cc1, cc2 = st.columns(2)
        if cc1.button("✅ 确认清空", key="wb_home_confirm_clear", use_container_width=True):
            clear_all_wrong()
            st.session_state.wb_confirm_clear = False
            st.rerun()
        if cc2.button("❌ 取消", key="wb_home_cancel_clear", use_container_width=True):
            st.session_state.wb_confirm_clear = False
            st.rerun()


# ============================
#  高频错题 TOP 20 模式（历史口径）
# ============================

def _load_top20_cached():
    """高频错题 TOP 20 缓存：按 _data_version + exam_type 双键失效，避免每次交互重查"""
    _cur = st.session_state.get("_data_version", 0)
    _exam = st.session_state.get("exam_type")
    vkey = "wt_top20_v"
    ekey = "wt_top20_exam"
    if (_cur != st.session_state.get(vkey, -1)
            or st.session_state.get(ekey) != _exam
            or "wt_top20" not in st.session_state):
        st.session_state.wt_top20 = get_top_wrong_by_history(20, _exam)
        st.session_state[vkey] = _cur
        st.session_state[ekey] = _exam
    return st.session_state.wt_top20


def _render_top20_home_entry(top20):
    """错题本首页的 TOP 20 入口卡片（无历史错题数据时不显示）"""
    if not top20:
        return
    st.markdown("---")
    st.markdown("### 🔥 高频错题 TOP 20")
    st.markdown(
        f"按历史累计答错次数排序的最常错 {len(top20)} 题（含已移出错题本的题），"
        "逐条查看完整题目、选项、正确答案和解析。"
    )
    if st.button("🔥 查看高频错题 TOP 20", key="btn_top20", use_container_width=True, type="primary"):
        st.session_state.wb_mode = "top20"
        st.rerun()


def _show_top20_wrong():
    """高频错题 TOP 20 浏览页：完整题目 + 解析

    展开控制：顶部一个「全部展开」复选框 —— 勾选=全部展开，取消勾选=全部收起。
    """
    st.markdown("# 🔥 高频错题 TOP 20")

    items = _load_top20_cached()
    _orphan_notice(st.session_state.get("exam_type"))

    if not items:
        st.info("暂无历史错题数据，答题后这里将展示高频错题。")
        if st.button("返回", key="wt_back_empty", use_container_width=True):
            st.session_state.pop("wt_expand_all", None)
            st.session_state.pop("wb_mode", None)
            st.rerun()
        return

    # 顶部导航栏
    top_cols = st.columns([3, 1])
    with top_cols[0]:
        st.caption("口径：当前题库所有答过的题按历史累计答错次数降序（含已移出错题本的题），与首页统计一致")
    with top_cols[1]:
        if st.button("返回", key="wt_back", use_container_width=True):
            st.session_state.pop("wt_expand_all", None)
            st.session_state.pop("wb_mode", None)
            st.rerun()

    st.markdown(f"共 **{len(items)}** 题 · 按答错次数由高到低排列")

    # 全部展开开关：勾选=全部展开，取消=全部收起
    expand_all = st.checkbox("📖 全部展开", key="wt_expand_all",
                             help="勾选：全部展开；取消勾选：全部收起")

    st.markdown("---")

    for i, item in enumerate(items):
        _render_top20_item(item, i + 1, expanded=expand_all)


def _render_top20_item(item, rank, expanded=False):
    """渲染单条高频错题：完整题目 + 全部选项 + 正确答案 + 解析"""
    wc = item["wrong_count"]
    cc = item["correct_count"]
    medal = "🥇" if rank == 1 else ("🥈" if rank == 2 else ("🥉" if rank == 3 else f"#{rank}"))
    q_short = item["question"][:40] + "..." if len(item["question"]) > 40 else item["question"]
    with st.expander(f"{medal} TOP{rank} · 错{wc}次/对{cc}次 [{item['type_label']}] {q_short}",
                     expanded=expanded):
        # 题型 + 板块 + 统计
        st.markdown(
            f"**{item['type_label']}** · 📂 {item.get('category', '未知')}  "
            f"|  ⚠️ 答错 {wc} 次  |  ✅ 答对 {cc} 次  |  易错指数：{item['diff']}"
        )

        # 案例题：在题目上方显示案例背景
        case_bg = item.get("case_background", "")
        if case_bg:
            st.markdown(case_background_html(case_bg), unsafe_allow_html=True)

        # 完整题目
        st.markdown(f"**📝 题目：** {item['question']}")

        # 全部选项（正确答案用深绿色标注）
        st.markdown("**选项：**")
        options = item["options"]
        opt_keys = sorted(options.keys())
        correct_ans = item["answer"].strip().upper()
        for k in opt_keys:
            if k in correct_ans:
                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                            unsafe_allow_html=True)
            else:
                st.markdown(f'{k}: {options[k]}')

        # 正确答案
        correct_display = get_answer_display(item["type"], correct_ans, options)
        st.markdown(
            f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
            f'border-radius:4px;margin:4px 0;">'
            f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{correct_display}</span></div>',
            unsafe_allow_html=True,
        )

        # 解析
        explanation = item.get("explanation", "")
        if explanation:
            st.markdown("**📖 解析：**")
            st.markdown(explanation)
        else:
            st.info("暂无解析")


# ============================
#  错题解析模式
# ============================

def _show_wrong_analysis():
    st.markdown("# 📖 错题解析")

    _cur = st.session_state.get("_data_version", 0)
    _exam = st.session_state.get("exam_type")

    # 1. 缓存错题列表（_data_version + exam_type 双键失效）
    #    只认 _data_version 不够：切题库不会递增版本号，会残留上一题库的列表
    _wa_all_vkey = "wa_all_wrong_v"
    _wa_all_ekey = "wa_all_wrong_exam"
    if (_cur != st.session_state.get(_wa_all_vkey, -1)
            or st.session_state.get(_wa_all_ekey) != _exam
            or "wa_all_wrong" not in st.session_state):
        st.session_state.wa_all_wrong = get_all_wrong_with_stats(_exam)
        st.session_state[_wa_all_vkey] = _cur
        st.session_state[_wa_all_ekey] = _exam
    all_wrong = st.session_state.wa_all_wrong
    _orphan_notice(_exam)

    # 2. 从 wa_all_wrong 构建 stats 缓存（避免全表加载）
    _wa_stats_vkey = "wa_stats_cache_v"
    _wa_stats_ekey = "wa_stats_cache_exam"
    if (_cur != st.session_state.get(_wa_stats_vkey, -1)
            or st.session_state.get(_wa_stats_ekey) != _exam
            or "wb_stats_cache" not in st.session_state):
        cache = {}
        for item in all_wrong:
            qid = item["question_id"]
            cache[qid] = {
                "correct_count": item["correct_count"],
                "wrong_count": item["wrong_count"],
                "last_answer_time": item.get("last_answer_time"),
                "last_correct": item.get("last_correct"),
                "mastery_level": item.get("mastery_level", "未掌握"),
                "confidence": item.get("confidence", 0),
            }
        st.session_state.wb_stats_cache = cache
        st.session_state.wb_stats_cache_exam_type = _exam
        st.session_state[_wa_stats_vkey] = _cur
        st.session_state[_wa_stats_ekey] = _exam

    if not all_wrong:
        st.success("🎉 没有错题！")
        return

    total = len(all_wrong)

    # 顶部导航栏
    top_cols = st.columns([3, 1])
    with top_cols[0]:
        st.markdown(f"共 **{total}** 题 · 按易错程度（答错次数 - 答对次数）由高到低排列")
    with top_cols[1]:
        if st.button("返回", key="wa_back", use_container_width=True):
            st.session_state.pop("wa_all_wrong", None)
            st.session_state.pop("wb_stats_cache", None)
            st.session_state.pop("wa_stats_cache_v", None)
            st.session_state.pop("wa_stats_cache_exam", None)
            st.session_state.pop("wa_all_wrong_v", None)
            st.session_state.pop("wa_all_wrong_exam", None)
            st.session_state.pop("wb_mode", None)
            st.rerun()

    st.markdown("---")

    # 确保选中索引有效
    if "wa_selected_idx" not in st.session_state:
        st.session_state.wa_selected_idx = 0
    if st.session_state.wa_selected_idx >= total:
        st.session_state.wa_selected_idx = 0

    # ====== 左右布局 ======
    col_left, col_right = st.columns([1.5, 2])

    # ---- 左侧：错题列表 ----
    with col_left:
        st.markdown("#### 📋 错题列表")

        cur_idx = st.session_state.wa_selected_idx

        # 已选提示
        cur_item = all_wrong[cur_idx]
        st.markdown(
            f"<div style='background:#e3f2fd;padding:4px 8px;border-radius:4px;font-size:13px;margin:4px 0;'>"
            f"📍 第 {cur_idx+1}/{total} 题 · 易错指数 <b>{cur_item['diff']}</b> "
            f"（错{cur_item['wrong_count']}/对{cur_item['correct_count']}）</div>",
            unsafe_allow_html=True,
        )

        # 单选列表：直接点击题目切换
        st.caption(f"共 {total} 题，点击列表直接跳转：")
        option_labels = []
        for i, item in enumerate(all_wrong):
            wc = item["wrong_count"]
            cc = item["correct_count"]
            diff = item["diff"]
            q_short = item["question"][:35] + "..." if len(item["question"]) > 35 else item["question"]
            diff_icon = "🔴" if diff >= 3 else ("🟠" if diff >= 2 else "🟡")
            option_labels.append(
                f"{diff_icon} {i+1}. 错{wc}/对{cc} [{item['type_label']}] {q_short}"
            )

        with st.container(height=480):
            selected = st.radio(
                "错题清单",
                options=list(range(total)),
                format_func=lambda i: option_labels[i],
                index=cur_idx,
                key=f"wa_radio_list_{cur_idx}",
                label_visibility="collapsed",
            )

        if selected != cur_idx:
            st.session_state.wa_selected_idx = selected
            st.rerun()

    # ---- 右侧：解析详情 ----
    with col_right:
        _render_analysis_detail(all_wrong[cur_idx], cur_idx, total)


def _render_analysis_detail(item, idx, total):
    """渲染错题解析详情（右侧面板）"""
    st.markdown(f"#### 第 {idx+1}/{total} 题")

    # 题型 + 板块
    st.markdown(
        f"**{item['type_label']}** · 📂 {item.get('category', '未知')}  "
        f"|  ⚠️ 答错 {item['wrong_count']} 次  |  ✅ 答对 {item['correct_count']} 次  "
        f"|  易错指数：{item['diff']}"
    )

    # 案例题：在题目上方显示案例背景
    case_bg = item.get("case_background", "")
    if case_bg:
        with st.expander("📋 案例背景", expanded=True):
            st.markdown(case_background_html(case_bg, label=False), unsafe_allow_html=True)

    # 题目
    st.markdown("---")
    st.markdown(f"**📝 题目：** {item['question']}")

    # 全部选项（正确答案用深绿色标注）
    st.markdown("**选项：**")
    options = item["options"]
    opt_keys = sorted(options.keys())
    correct_ans = item["answer"].strip().upper()

    for k in opt_keys:
        is_correct = k in correct_ans
        if is_correct:
            st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                        unsafe_allow_html=True)
        else:
            st.markdown(f'{k}: {options[k]}')

    # 正确答案
    correct_display = get_answer_display(item["type"], correct_ans, options)
    st.markdown(
        f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
        f'border-radius:4px;margin:4px 0;">'
        f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{correct_display}</span></div>',
        unsafe_allow_html=True,
    )

    # 解析
    explanation = item.get("explanation", "")
    if explanation:
        with st.expander("📖 题目解析", expanded=True):
            st.markdown(explanation)

    # 底部导航：切换至相邻题目
    st.markdown("---")
    op_c1, op_c2, op_c3 = st.columns([1, 1, 1])
    with op_c1:
        if st.button("◀ 上一题", key=f"wa_detail_prev_{idx}",
                     use_container_width=True, disabled=(idx == 0)):
            st.session_state.wa_selected_idx = idx - 1
            st.rerun()
    with op_c2:
        st.caption(f"第 {idx+1} / {total} 题")
    with op_c3:
        if st.button("下一题 ▶", key=f"wa_detail_next_{idx}",
                     use_container_width=True, disabled=(idx >= total - 1)):
            st.session_state.wa_selected_idx = idx + 1
            st.rerun()


# ============================
#  做错题模式（原错题本答题功能）
# ============================

@st.fragment
def _show_wrong_practice():
    """做错题练习界面

    性能：@st.fragment 片段化——答题区内交互仅重跑本片段，不整页刷新；
    返回/提交等状态切换内部 st.rerun() 仍为整页，行为不变。
    """
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")
    # 🩸 片段入口必须重新校正用户身份：fragment 重跑不执行 app.py，
    # 而 _current_user_id 是模块级全局，可能被同进程其他 session 覆盖（串号）。
    sync_session_identity()
    # 🩸 提交确认提示只在触发它的那一轮显示：此后任何交互（继续答题 / 翻题 / 选答案 /
    #    标记 …）都会重跑本片段并自动清掉，避免警告条一直挂在答题区。
    #    fresh = 点「提交全部答案」那一轮；go = 点「确认提交」那一轮（必须保留确认块）。
    _fresh = st.session_state.pop("wb_confirm_fresh", False)
    _go = st.session_state.pop("wb_confirm_go", False)
    if not (_fresh or _go):
        st.session_state.wb_confirm_submit = False
    # 缓存答题统计（避免每题渲染时重复读盘），同时按 exam_type 隔离并在切换后刷新
    if ("wb_stats_cache" not in st.session_state or
            st.session_state.get("wb_stats_cache_exam_type") != _exam_type):
        st.session_state.wb_stats_cache = load_question_stats(
            exam_type=_exam_type, user_id=st.session_state.get("_user_id"))
        st.session_state.wb_stats_cache_exam_type = _exam_type

    wrong_stats = get_wrong_stats(_exam_type, user_id=st.session_state.get("_user_id"))
    config = st.session_state.config
    type_labels = {"single": "🔵 单选题", "multi": "🟢 多选题", "judge": "🟠 判断题", "案例题": "🟣 案例题", "indefinite": "🟡 不定项选择题"}

    if wrong_stats["total"] == 0:
        for key in ["wb_questions", "wb_wrong_counts", "wb_answers", "wb_submitted", "wb_results", "wb_marked", "wb_uncertain"]:
            st.session_state.pop(key, None)
        st.success("🎉 太棒了！错题本为空，继续加油！")
        return

    # 检测文件数据是否已变化（其他模块可能已更新错题库）
    # 注意：已提交状态下不触发重新初始化，避免清空 wb_results 导致结果页丢失
    if not st.session_state.get("wb_submitted"):
        cached_total = st.session_state.get("wb_cached_total", -1)
        if cached_total != wrong_stats["total"]:
            st.session_state.wb_regenerate = True

    # 初始化错题学习状态（已提交状态下不重新初始化，保留结果页）
    if ("wb_questions" not in st.session_state or st.session_state.get("wb_regenerate")) \
            and not st.session_state.get("wb_submitted"):
        count = config["wrongbook_extract_count"]
        top_wrong = get_top_wrong_questions(count, _exam_type, user_id=st.session_state.get("_user_id"))

        if not top_wrong:
            st.warning("⚠️ 没有可提取的错题")
            return

        st.session_state.wb_questions = [item[0] for item in top_wrong]
        st.session_state.wb_wrong_counts = {item[0]["id"]: item[1] for item in top_wrong}
        st.session_state.wb_current = 0
        st.session_state.wb_answers = {}
        st.session_state.wb_marked = set()
        # 预填不确定开关：历史标记为不确定的题目默认打开
        _wb_stats = load_question_stats(exam_type=_exam_type, user_id=st.session_state.get("_user_id"))
        _wb_pre_uncertain = {qid for qid, s in _wb_stats.items() if s.get("self_uncertainty", 0) > 0}
        st.session_state.wb_uncertain = {q["id"] for q in st.session_state.wb_questions if q["id"] in _wb_pre_uncertain}
        st.session_state.wb_submitted = False
        st.session_state.wb_results = {}
        st.session_state.wb_regenerate = False
        st.session_state.wb_cached_total = wrong_stats["total"]
        st.session_state.wb_confirm_submit = False
        st.session_state.pop("wb_confirm_fresh", None)
        st.session_state.pop("wb_confirm_go", None)

    wq = st.session_state.get("wb_questions")
    if not wq:
        st.info("错题已全部掌握！")
        return

    total_q = len(wq)
    idx = st.session_state.wb_current
    q = wq[idx]
    qid = q["id"]
    is_submitted = st.session_state.wb_submitted
    wrong_count = st.session_state.wb_wrong_counts.get(qid, 0)
    correct_count = sum(1 for v in st.session_state.wb_results.values() if v.get("correct", False))

    # 确保 wb_marked / wb_uncertain 始终存在（从草稿恢复时可能缺失）
    if "wb_marked" not in st.session_state:
        st.session_state.wb_marked = set()
    if "wb_uncertain" not in st.session_state:
        st.session_state.wb_uncertain = set()

    # ---- 标题行 + 返回（保存按钮已移至导航行） ----
    if is_submitted:
        title_col, back_col = st.columns([5, 1])
        with title_col:
            st.markdown(f"## ✏️ 做错题 — 结果")
    else:
        title_col, back_col = st.columns([5, 1])
        with title_col:
            st.markdown("## ✏️ 做错题")

    with back_col:
        if st.button("返回", key="wb_back_practice", use_container_width=True):
            for key in ["wb_mode", "wb_questions", "wb_wrong_counts", "wb_answers", "wb_submitted", "wb_results",
                         "wb_marked", "wb_uncertain", "wb_current", "wb_regenerate", "wb_confirm_submit", "wb_confirm_clear",
                         "wb_confirm_fresh", "wb_confirm_go", "wb_card_filter"]:
                st.session_state.pop(key, None)
            st.rerun()

    st.markdown("---")

    # ---- 答题区：答题中左题右卡；提交后单列浏览（结果态不使用答题卡）----
    if is_submitted:
        main_col, card_col = st.container(), None
    else:
        main_col, card_col = st.columns([3.05, 1], gap="large")

    with main_col:
        if is_submitted:
            # ======== 已提交状态：显示结果 ========
            result = st.session_state.wb_results.get(qid, {})
            correct = result.get("correct", False)

            # 选项间距（与 mock_exam 一致）
            st.markdown("""
            <style>
            div[data-testid="stRadio"] > div { gap: 0.75em; }
            div[data-testid="stRadio"] > div > label { padding: 0.3em 0; }
            div[data-testid="stCheckbox"] > label { padding: 0.3em 0; }
            </style>
            """, unsafe_allow_html=True)

            # 题号行：左侧题号，右侧历史统计（与 mock_exam 一致）
            title_cols = st.columns([1, 2])
            with title_cols[0]:
                st.markdown(f"##### 第 {idx+1}/{total_q} 题")
            with title_cols[1]:
                q_stats = _get_cached_qstats(qid)
                stats_parts = []
                if q_stats["correct_count"] > 0 or q_stats["wrong_count"] > 0:
                    stats_parts.append(f"答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
                last_correct = q_stats.get("last_correct")
                if last_correct is True:
                    stats_parts.append("🟢 上次答对")
                elif last_correct is False:
                    stats_parts.append("🔴 上次答错")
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

            # 题型标签行
            st.markdown(f"**{type_labels[q['type']]}**"
                        f"{' · 📂 ' + q.get('category', infer_category(q.get('source_file', ''))) if q.get('category') or q.get('source_file') else ''}")

            # 案例题子题：在题目上方展示案例背景
            case_bg = q.get("case_background", "")
            if case_bg:
                with st.expander("📋 **案例背景**", expanded=True):
                    st.markdown(case_background_html(case_bg, label=False), unsafe_allow_html=True)

            st.markdown(f"**{q['question']}**")

            if correct:
                st.success("✅ **回答正确！**")
            else:
                st.error("❌ **回答错误！**")

            options = q["options"]
            opt_keys = sorted(options.keys())

            for k in opt_keys:
                user_ans = st.session_state.wb_answers.get(qid, "")
                is_selected = k in user_ans
                is_correct_key = k in q["answer"]

                if q["type"] in ("multi", "案例题", "indefinite"):
                    if is_selected and is_correct_key:
                        st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                    unsafe_allow_html=True)
                    elif is_selected and not is_correct_key:
                        st.markdown(f'{k}: {options[k]}')
                    elif not is_selected and is_correct_key:
                        st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]} (漏选)</p>',
                                    unsafe_allow_html=True)
                    else:
                        st.markdown(f'{k}: {options[k]}')
                else:
                    if is_selected and is_correct_key:
                        st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                    unsafe_allow_html=True)
                    elif is_selected and not is_correct_key:
                        st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌ {k}: {options[k]} (错选)</p>',
                                    unsafe_allow_html=True)
                    elif not is_selected and is_correct_key:
                        st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {k}: {options[k]}</p>',
                                    unsafe_allow_html=True)
                    else:
                        st.markdown(f'{k}: {options[k]}')

            correct_display = get_answer_display(q["type"], q["answer"], options)
            st.markdown(
                f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
                f'border-radius:4px;margin:4px 0;">'
                f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{correct_display}</span></div>',
                unsafe_allow_html=True,
            )

            if q.get("explanation"):
                with st.expander("📖 查看解析", expanded=True):
                    st.markdown(q["explanation"])

            if st.button("✅ 我已掌握本题（从错题本移除）", use_container_width=True):
                remove_wrong_question(qid)
                wq_updated = [w for w in st.session_state.wb_questions if w["id"] != qid]
                st.session_state.wb_questions = wq_updated
                if not wq_updated:
                    st.session_state.wb_submitted = False
                if st.session_state.wb_current >= len(st.session_state.wb_questions):
                    st.session_state.wb_current = max(0, len(st.session_state.wb_questions) - 1)
                st.rerun()

        else:
            # ======== 未提交状态：答题模式 ========
            # 获取答题统计（提前到不确定开关之前）
            q_stats = _get_cached_qstats(qid)
            total_answers = q_stats["correct_count"] + q_stats["wrong_count"]

            # 题型标签 + 不确定按钮 + 标记按钮 同行
            title_col1, title_col2, title_col3 = st.columns([5, 2.5, 2.5])
            with title_col1:
                st.markdown(f"##### 第 {idx+1}/{total_q} 题  |  ⚠️ 答错 {wrong_count} 次")
                st.markdown(f"**{type_labels[q['type']]}**"
                            f"{' · 📂 ' + q.get('category', infer_category(q.get('source_file', ''))) if q.get('category') or q.get('source_file') else ''}")
            with title_col2:
                if total_answers >= 3:
                    if "wb_uncertain" not in st.session_state:
                        st.session_state.wb_uncertain = set()

                    toggle_key = f"wb_uncertain_toggle_{qid}"
                    if toggle_key not in st.session_state:
                        st.session_state[toggle_key] = qid in st.session_state.wb_uncertain

                    def _on_wb_uncertain_toggle():
                        if st.session_state[toggle_key]:
                            st.session_state.wb_uncertain.add(qid)
                        else:
                            st.session_state.wb_uncertain.discard(qid)

                    st.toggle("不确定",
                              key=toggle_key,
                              value=qid in st.session_state.wb_uncertain,
                              help="标记此题为不确定，可在助学助记模块中，统一汇总复习。",
                              on_change=_on_wb_uncertain_toggle)
            with title_col3:
                marked = qid in st.session_state.get("wb_marked", set())

                def _toggle_mark(q=qid):
                    if "wb_marked" not in st.session_state:
                        st.session_state.wb_marked = set()
                    if q in st.session_state.wb_marked:
                        st.session_state.wb_marked.discard(q)
                    else:
                        st.session_state.wb_marked.add(q)

                st.button("⭐ 标记" if marked else "☆ 标记",
                          key=f"wb_mark_{qid}",
                          help="取消标记" if marked else "标记此题",
                          use_container_width=True,
                          on_click=_toggle_mark)
            # 案例题子题：在题目上方展示案例背景
            case_bg = q.get("case_background", "")
            if case_bg:
                with st.expander("📋 **案例背景**", expanded=True):
                    st.markdown(case_background_html(case_bg, label=False), unsafe_allow_html=True)
            st.markdown(f"**{q['question']}**")
            # 正文区按钮字号与不确定开关一致（答题卡区有 10px 覆盖）
            st.markdown("""
            <style>
            div.stButton > button {
                font-size: 13px !important;
            }
            </style>
            """, unsafe_allow_html=True)
            stats_parts = []
            if q_stats["correct_count"] > 0 or q_stats["wrong_count"] > 0:
                stats_parts.append(f"答对 {q_stats['correct_count']} 次 / 答错 {q_stats['wrong_count']} 次")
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
                st.caption("📊 " + " · ".join(stats_parts))

            options = q["options"]
            opt_keys = sorted(options.keys())
            user_ans = st.session_state.wb_answers.get(qid, "")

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
                    key=f"wb_radio_{qid}",
                    index=idx_in_list,
                    label_visibility="collapsed",
                )
                if selected_opt:
                    selected_key = selected_opt.split(":")[0]
                    if st.session_state.wb_answers.get(qid) != selected_key:
                        st.session_state.wb_answers[qid] = selected_key

            elif q["type"] in ("multi", "案例题", "indefinite"):
                cols = st.columns(2)
                selected_keys = []
                for i, k in enumerate(opt_keys):
                    col = cols[i % 2]
                    checked = col.checkbox(
                        f"{k}: {options[k]}",
                        key=f"wb_cb_{qid}_{k}",
                        value=(k in user_ans),
                    )
                    if checked:
                        selected_keys.append(k)

                if selected_keys:
                    ans_str = "".join(sorted(selected_keys))
                    if st.session_state.wb_answers.get(qid) != ans_str:
                        st.session_state.wb_answers[qid] = ans_str
                    st.caption(f"已选: {', '.join(selected_keys)}")
                else:
                    st.caption("请选择至少一个选项")

        st.markdown("---")

        # ---- 导航按钮（上一题、下一题、提交按钮同行） ----
        nav_cols = st.columns([1, 1, 1])

        def _go_prev():
            st.session_state.wb_current = idx - 1

        def _go_next():
            st.session_state.wb_current = idx + 1

        # key 前缀 nav_* 供手机端 CSS 定位这一行（≤640px 折成 2×2），四个答题页统一命名
        nav_cols[0].button("◀ 上一题", key="nav_prev", use_container_width=True,
                           disabled=(idx == 0), on_click=_go_prev)
        nav_cols[1].button("下一题 ▶", key="nav_next", use_container_width=True,
                           disabled=(idx >= total_q - 1), on_click=_go_next)

        if not is_submitted:
            nav_cols[2].button("📤 提交全部答案", key="nav_submit", use_container_width=True, type="primary",
                               on_click=lambda: st.session_state.update(
                                   wb_confirm_submit=True, wb_confirm_fresh=True))

        if st.session_state.get("wb_confirm_submit"):
            unanswered = total_q - len(st.session_state.wb_answers)
            st.warning(f"⚠️ 还有 {unanswered} 题未答，确认提交吗？未答题将计为错误。")
            col_c1, col_c2 = st.columns(2)
            # 提交动作必须在脚本体内执行：on_click 回调里 st.rerun() 是 no-op。
            # on_click 只打一次性标记，让片段入口保留本块（见入口 _go）。
            if col_c1.button("✅ 确认提交", use_container_width=True,
                             on_click=lambda: st.session_state.update(wb_confirm_go=True)):
                _submit_wrongbook()
                st.rerun()
            col_c2.button("❌ 继续答题", use_container_width=True,
                          on_click=lambda: st.session_state.update(wb_confirm_submit=False))

    # ---- 答题卡：仅答题中显示（提交后结果页为单列浏览，不再渲染答题卡）----
    if not is_submitted:
        filter_key = "wb_card_filter"
        if filter_key not in st.session_state:
            st.session_state[filter_key] = "all"
        with card_col:
            render_answer_card(
                state_prefix="wb",
                questions=wq,
                answers=st.session_state.wb_answers,
                marked=st.session_state.get("wb_marked", set()),
                uncertain=st.session_state.get("wb_uncertain", set()),
                current_idx=idx,
                filter_mode=st.session_state.get(filter_key, "all"),
                filter_state_key=filter_key,
                submitted=False,
            )

    # 完成提示
    if is_submitted and total_q > 0:
        # ======== 错题回顾 ========
        wrong_qs = []
        for _q in wq:
            _qid = _q["id"]
            _result = st.session_state.wb_results.get(_qid, {})
            if not _result.get("correct", True):
                wrong_qs.append((_q, _result.get("user_answer", "")))
        
        if wrong_qs:
            st.markdown("---")
            st.markdown(f"### ❌ 错题回顾 ({len(wrong_qs)}题)")
            for wi, (_wq, _user_ans) in enumerate(wrong_qs):
                _wqid = _wq["id"]
                _wtype = _wq["type"]
                _woptions = _wq["options"]
                _wopt_keys = sorted(_woptions.keys())
                _wcorrect_ans = _wq["answer"].strip().upper()
                _wuser_ans = _user_ans.strip().upper()
                _is_multi = _wtype in ("multi", "案例题", "indefinite")
                
                _review_tp_labels = {"single": "单选", "multi": "多选", "judge": "判断", "案例题": "案例题", "indefinite": "不定项选择题"}
                with st.expander(f"{wi+1}. [{_review_tp_labels.get(_wtype, _wtype)}] {_wq['question'][:60]}...", expanded=True):
                    # 案例背景
                    _wcase_bg = _wq.get("case_background", "")
                    if _wcase_bg:
                        st.markdown(case_background_html(
                            _wcase_bg[:200] + ('...' if len(_wcase_bg) > 200 else '')),
                            unsafe_allow_html=True)
                    
                    st.markdown(f"**题目**: {_wq['question']}")
                    
                    # 显示所有选项，用颜色标记（与 mock_exam 一致）
                    for _k in _wopt_keys:
                        _is_user_sel = _k in _wuser_ans
                        _is_correct_key = (_k in _wcorrect_ans) if _is_multi else (_k == _wcorrect_ans)
                        
                        if _is_multi:
                            if _is_user_sel and _is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {_k}: {_woptions[_k]}</p>', unsafe_allow_html=True)
                            elif _is_user_sel and not _is_correct_key:
                                st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌ {_k}: {_woptions[_k]} (错选)</p>', unsafe_allow_html=True)
                            elif not _is_user_sel and _is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {_k}: {_woptions[_k]} (漏选)</p>', unsafe_allow_html=True)
                            else:
                                st.markdown(f'{_k}: {_woptions[_k]}')
                        else:
                            if _is_user_sel and _is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {_k}: {_woptions[_k]}</p>', unsafe_allow_html=True)
                            elif _is_user_sel and not _is_correct_key:
                                st.markdown(f'<p style="color:#b71c1c;font-weight:bold;">❌ {_k}: {_woptions[_k]} (错选)</p>', unsafe_allow_html=True)
                            elif not _is_user_sel and _is_correct_key:
                                st.markdown(f'<p style="color:#1b5e20;font-weight:bold;">✅ {_k}: {_woptions[_k]}</p>', unsafe_allow_html=True)
                            else:
                                st.markdown(f'{_k}: {_woptions[_k]}')
                    
                    # 你的答案
                    if _wuser_ans:
                        _user_display = get_answer_display(_wtype, _wuser_ans, _woptions)
                        st.error(f"**你的答案**：{_user_display}")
                    else:
                        st.error("**你的答案**：未作答")
                    
                    # 正确答案
                    _correct_display = get_answer_display(_wtype, _wcorrect_ans, _woptions)
                    st.markdown(
                        f'<div style="background:#e8f5e9;border-left:4px solid #1b5e20;padding:8px 12px;'
                        f'border-radius:4px;margin:4px 0;">'
                        f'<span style="color:#1b5e20;font-weight:bold;">✅ 正确答案：{_correct_display}</span></div>',
                        unsafe_allow_html=True,
                    )
                    
                    # 解析
                    _wexplanation = _wq.get("explanation", "")
                    if _wexplanation:
                        st.markdown(_wexplanation)
                    
                    _wcat = _wq.get("category", "") or infer_category(_wq.get("source_file", ""))
                    if _wcat:
                        st.markdown(f"**知识板块**：{_wcat}")
                    
                    _wstats = _get_cached_qstats(_wqid)
                    st.caption(f"📊 答题统计：答对 {_wstats['correct_count']} 次 / 答错 {_wstats['wrong_count']} 次")
        
        st.markdown("---")
        pct = correct_count / total_q * 100
        if pct >= 80:
            st.balloons()
            st.success(f"🎉 **错题复习完成！** 正确率: {pct:.1f}%")
        else:
            st.info(f"📖 **错题复习完成！** 正确率: {pct:.1f}%。继续加油！")

        # 操作按钮（与其他模块一致：再来一次 + 返回）
        op_col1, op_col2 = st.columns(2)
        if op_col1.button("🔄 再来一次", key="wb_result_retry", use_container_width=True, type="primary"):
            # 重新出题
            st.session_state.wb_regenerate = True
            # 清除提交相关状态
            for k in ("wb_submitted", "wb_results", "wb_confirm_submit", "wb_confirm_clear",
                      "wb_confirm_fresh", "wb_confirm_go"):
                st.session_state.pop(k, None)
            st.rerun()
        if op_col2.button("返回", key="wb_result_back", use_container_width=True):
            # 返回错题本首页
            st.session_state.wb_mode = None
            for k in ("wb_submitted", "wb_results", "wb_questions",
                       "wb_answers", "wb_wrong_counts", "wb_current",
                       "wb_marked", "wb_uncertain", "wb_regenerate",
                       "wb_confirm_submit", "wb_confirm_clear", "wb_confirm_fresh", "wb_confirm_go",
                       "wb_cached_total",
                       "wb_card_filter"):
                st.session_state.pop(k, None)
            st.rerun()


def _submit_wrongbook():
    """统一提交所有错题答案（批量 I/O 优化）"""
    wq = st.session_state.wb_questions
    answers = st.session_state.wb_answers
    session_id = str(uuid.uuid4())[:8]
    now = datetime.now().isoformat()

    # 1. 纯计算所有结果（无 I/O）
    results = {}
    wrong_qids = []
    correct_qids = []
    stats_updates = []
    uncertain_map = {}
    answer_records = []

    for q in wq:
        qid = q["id"]
        user_ans = answers.get(qid, "")
        is_correct = check_answer(q["type"], user_ans, q["answer"])
        is_uncertain = qid in st.session_state.get("wb_uncertain", set())

        results[qid] = {"correct": is_correct, "user_answer": user_ans}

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
            "mode": "wrongbook",
            "session_id": session_id,
            "is_uncertain": is_uncertain,
            "timestamp": now,
        })

    # ---- 归属用户：显式取会话身份，绝不用进程级全局（防串号）----
    _uid = sync_session_identity()
    _exam_type = st.session_state.get("exam_type", "心理学会咨询师四级")

    # 2. 批量 I/O：统计 + 错题本 + 考试记录 + 答题记录 —— **单个事务**
    #    上云后每次连接都要经 Session pooler 建会话，合并事务是提交提速的主要来源。
    correct_count = sum(1 for v in results.values() if v.get("correct"))
    exam_record = {
        "type": "wrongbook",
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": len(wq),
        "correct": correct_count,
        "accuracy": f"{correct_count/len(wq)*100:.1f}%" if len(wq) > 0 else "0%",
        # v2.9.17：带上 session_id，数据统计「考试记录」可精确回溯当次错题
        "session_id": session_id,
    }
    _updated_stats = batch_update_wrong_and_stats(
        wrong_qids, correct_qids, stats_updates, uncertain_map,
        user_id=_uid, exam_type=_exam_type,
        exam_record=exam_record, answer_records=answer_records,
    )

    # 刷新统计缓存：结果页的 _get_cached_qstats 依赖它，否则每题回查一次库。
    # 改用本次事务刚写好的那 N 条增量 merge，不再全量重读上千行统计。
    refresh_stats_cache_after_submit(
        st.session_state, "wb_stats_cache", "wb_stats_cache_exam_type",
        _exam_type, _updated_stats, user_id=_uid)

    st.session_state.wb_results = results
    st.session_state.wb_submitted = True

    # 标记数据已变更，触发首页统计缓存刷新
    st.session_state._data_version = st.session_state.get("_data_version", 0) + 1
