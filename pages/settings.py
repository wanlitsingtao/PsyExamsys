"""
配置管理 - 题库管理、系统设置、用户管理

题库分两层（单库多租户）：
  · 公共题库（owner_id = '__public__'）：初始题库，**只有管理员**能导入/清空，
    改动对所有用户立即生效；
  · 我的题库（owner_id = 当前 user_id）：任何用户可自行导入/清空，只影响自己。

用户的可见题集 = 公共题库 ∪ 我的题库。
"""
import streamlit as st
from pathlib import Path
from utils.data_manager import (
    load_config, save_config, load_questions, import_questions, clear_questions,
    count_questions, get_question_count, backup_data,
    load_case_studies, save_case_studies, clear_exam_records, invalidate_rerun_cache,
    get_available_exam_types, get_exam_subjects, resolve_mock_rule, MOCK_RULE_FIELDS,
    EXAM_TYPE_LABELS, DEFAULT_EXAM_TYPE,
)
from utils.account_manager import is_admin, list_users, ROLE_ADMIN
from utils.parser import batch_parse

NEW_EXAM_TYPE_LABEL = "➕ 新建题库类型"


def _import_exam_choices(available_types, is_admin_user, preferred_code=None):
    """构造导入目标下拉项，返回 (显示标签列表, 标签→短码映射, 默认下标)。

    题库清单必须来自数据库里实际存在的 exam_type：
    EXAM_TYPE_LABELS 只是显示名映射，历史上只登记了四级，不能当题库清单用。
    """
    pairs = [(code, label or code) for code, label in available_types]
    if not pairs:
        # 空库兜底：保留系统默认题库，否则非管理员会面对一个没有选项的下拉框。
        pairs = [(DEFAULT_EXAM_TYPE, EXAM_TYPE_LABELS.get(DEFAULT_EXAM_TYPE, DEFAULT_EXAM_TYPE))]

    labels, codes = [], []
    for code, label in pairs:
        # 防御性去重：同名标签会让 st.selectbox 无法区分两个不同短码。
        if label in labels:
            label = f"{label}（{code}）"
        labels.append(label)
        codes.append(code)

    if is_admin_user:
        labels.append(NEW_EXAM_TYPE_LABEL)
        codes.append(None)
    label_to_code = dict(zip(labels, codes))

    default_index = 0
    for wanted in (preferred_code, DEFAULT_EXAM_TYPE):
        if wanted is None:
            continue
        for i, code in enumerate(codes):
            if code == wanted:
                default_index = i
                break
        else:
            continue
        break
    return labels, label_to_code, default_index


def show_settings():
    st.markdown("# ⚙️ 配置管理")
    st.markdown("---")

    _is_adm = is_admin(st.session_state.get("_user_id") or "")
    if _is_adm:
        tab1, tab2, tab3 = st.tabs(["📚 题库管理", "⚙️ 系统设置", "👥 用户管理"])
        with tab1:
            _show_tab_questions()
        with tab2:
            _show_tab_config()
        with tab3:
            _show_tab_users()
    else:
        tab1, tab2 = st.tabs(["📚 题库管理", "⚙️ 系统设置"])
        with tab1:
            _show_tab_questions()
        with tab2:
            _show_tab_config()


# ============================
# 题库管理
# ============================

@st.fragment
def _render_import_area(available_types, label_to_code, default_idx):
    """导入区局部刷新：切换归属题库只重跑本片段，不重建整页。

    为什么用 fragment 而不是 form：
      选择「新建题库类型」后仍需立即出现名称输入框/重名报错，form 要等提交才生效；
      fragment 保留即时反馈，同时把重跑范围从整页缩到这一块。
    """
    selected_target = st.selectbox(
        "选择题目归属的题库类型",
        list(label_to_code.keys()),
        index=default_idx,
        key="import_exam_target",
        help="导入只进入你自己的题库；已有题库来自当前可见题库。",
    )
    if selected_target == NEW_EXAM_TYPE_LABEL:
        st.caption("新题库类型只在首次导入题目后出现在侧边栏。")
        new_exam_type = st.text_input(
            "新题库类型名称",
            key="import_new_exam_type",
            placeholder="例如：心理学会咨询师二级",
        )
        target_exam_type = new_exam_type.strip()
        if not target_exam_type:
            st.info("请输入新题库类型名称后再导入。")
        elif target_exam_type in {code for code, _ in available_types}:
            st.error(f"题库类型「{target_exam_type}」已存在，请直接选择它。")
            target_exam_type = ""
    else:
        target_exam_type = label_to_code.get(selected_target, DEFAULT_EXAM_TYPE)

    st.markdown("---")

    # ---- 导入题库 ----
    st.markdown("#### 📥 导入题库文件")
    st.markdown("从 `exmbase` 目录导入 docx 文件，或上传新的 docx 文件")
    st.caption("导入为**增量更新**：内容相同的题会跳过；改动过的题会按题干相似度对上原题、"
               "**保留原 ID 并更新内容**，因此用户的答题统计与错题历史不会断链。")

    base_dir = Path(__file__).resolve().parent.parent / "exmbase"
    docx_files = sorted(f for f in base_dir.rglob("*.docx") if not f.name.startswith("~$"))

    if docx_files:
        st.markdown(f"**`exmbase` 目录中检测到 {len(docx_files)} 个题库文件：**")
        for f in docx_files:
            size = f.stat().st_size
            st.markdown(f"- {str(f.relative_to(base_dir))} ({size / 1024:.1f} KB)")

        col_i1, col_i2 = st.columns([1, 3])
        if col_i1.button("🚀 批量导入所有文件", use_container_width=True, type="primary",
                         disabled=not target_exam_type):
            with st.spinner("正在解析题库文件..."):
                progress_bar = st.progress(0, text="准备解析...")
                log_area = st.empty()

                def progress_cb(current, total, filename, stats):
                    progress_bar.progress(current / total, text=f"[{current}/{total}] 正在解析: {filename}")
                    if stats.get("error"):
                        log_area.markdown(
                            (log_area.markdown or "") + f"\n- ❌ {filename}: 解析失败 - {stats['error']}")
                    else:
                        log_area.markdown(
                            (log_area.markdown or "")
                            + f"\n- ✅ {filename}: {stats['total']}题 (单{stats['single']} 多{stats['multi']} 判{stats['judge']})")

                new_questions, file_stats, case_backgrounds = batch_parse(base_dir, progress_cb)
                for q in new_questions:
                    q["exam_type"] = target_exam_type

                case_studies_to_save = _build_case_studies(new_questions, case_backgrounds, target_exam_type)
                report = _import_and_report(new_questions, case_studies_to_save,
                                            None, target_exam_type)

                progress_bar.empty()
                log_area.empty()
                _render_report(report, target_exam_type)
                backup_data()
                st.rerun()  # 导入后整页重跑，刷新计数与新题库选项

    st.markdown("---")

    # ---- 上传文件导入 ----
    st.markdown("#### 📤 上传 docx 文件")
    uploaded = st.file_uploader(
        "选择docx题库文件", type=["docx"], accept_multiple_files=True, key="uploader",
    )

    if uploaded:
        if st.button("解析并导入上传的文件", use_container_width=True,
                     disabled=not target_exam_type):
            with st.spinner("正在解析上传的文件..."):
                import tempfile
                import os

                all_new = []
                for uf in uploaded:
                    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
                        tmp.write(uf.getvalue())
                        tmp_path = tmp.name
                    try:
                        from utils.parser import parse_docx
                        qs = parse_docx(tmp_path)
                        for q in qs:
                            q["source_file"] = f"[上传] {uf.name}"
                        all_new.extend(qs)
                        st.info(f"✅ {uf.name}: 解析 {len(qs)} 题")
                    except Exception as e:
                        st.error(f"❌ {uf.name}: 解析失败 - {e}")
                    finally:
                        os.unlink(tmp_path)

                if all_new:
                    for q in all_new:
                        q["exam_type"] = target_exam_type
                    report = _import_and_report(all_new, [], None, target_exam_type)
                    _render_report(report, target_exam_type)
                    backup_data()
                    st.rerun()


def _show_tab_questions(is_admin_user: bool = True):
    """题库管理标签页。

    参数保留只为兼容旧调用：配置页现已只面向当前用户自己的题库，
    公共题库导入/清空移到后续独立管理员页，所有导入 owner 恒为 None。
    """
    st.markdown("### 📚 题库管理")
    st.markdown("")

    visible = len(load_questions())
    mine_n = count_questions()
    stats = get_question_count()

    c1, c2 = st.columns(2)
    c1.metric("可见题库", f"{visible} 题")
    c2.metric("我的题库", f"{mine_n} 题", help="导入/清空只作用于这里，不影响其他用户")

    if stats["total"] > 0:
        col1, col2, col3 = st.columns(3)
        col1.metric("单选题", stats["single"])
        col2.metric("多选题", stats["multi"])
        col3.metric("判断题", stats["judge"])

    st.markdown("---")

    # ---- 导入目标 ----
    st.markdown("#### 📂 导入目标")
    st.caption("导入的题目只会进入 **我的题库**，不影响其他用户。")
    available_types = get_available_exam_types()
    current_exam = st.session_state.get("exam_type", DEFAULT_EXAM_TYPE)
    exam_labels_display, label_to_code, default_idx = _import_exam_choices(
        available_types, True, current_exam)
    _render_import_area(available_types, label_to_code, default_idx)

    # 导入区已移入 _render_import_area（st.fragment 局部刷新），此处只放题库管理操作。

    # ---- 题库管理操作 ----
    st.markdown("#### 🗑️ 题库管理操作")
    current_exam = st.session_state.get("exam_type", DEFAULT_EXAM_TYPE)
    col_d1, col_d2 = st.columns(2)

    if col_d1.button("🔄 刷新题库缓存", use_container_width=True):
        st.session_state.questions = load_questions()
        st.success(f"✅ 已刷新，当前可见题库 {len(st.session_state.questions)} 题")
        st.rerun()

    if col_d2.button("🧹 清空答题记录", use_container_width=True,
                     disabled=(visible == 0),
                     help=f"仅清空「{EXAM_TYPE_LABELS.get(current_exam, current_exam)}」下你自己的答题记录，"
                          f"保留题目，其他题库不受影响。"):
        st.session_state.confirm_clear_records = current_exam

    st.markdown("")
    _show_clear_questions_block(mine_n)

    # 清空答题记录确认
    if st.session_state.get("confirm_clear_records"):
        target_exam = st.session_state.confirm_clear_records
        target_label = EXAM_TYPE_LABELS.get(target_exam, target_exam)
        st.error(f"⚠️ 确认清空「{target_label}」下你自己的所有答题记录吗？")
        st.markdown("**将被清除的数据（保留题目）：**")
        st.markdown("- 答题记录（answer_records）")
        st.markdown("- 题目统计（question_stats，正确/错误次数等）")
        st.markdown("- 错题本（wrong_questions）")
        st.markdown("- 考试记录（exam_records）")
        st.markdown("- 模拟考试记录（mock_exam_records）")
        st.markdown("- 学习记录（study_records）")
        st.markdown("- 答题草稿（drafts）")
        st.markdown("**只影响你自己的数据，其他用户与题库本身都不受影响。**")

        cr1, cr2 = st.columns(2)
        if cr1.button("✅ 确认清空答题记录", use_container_width=True):
            result = clear_exam_records(target_exam)
            total_cleared = sum(result.values())
            invalidate_rerun_cache()
            st.session_state.questions = load_questions()
            st.session_state._data_version = st.session_state.get("_data_version", 0) + 1
            st.session_state.confirm_clear_records = False
            st.success(f"✅ 已清空「{target_label}」下你的 {total_cleared} 条答题记录（题目保留）")
            st.rerun()
        if cr2.button("❌ 取消", use_container_width=True):
            st.session_state.confirm_clear_records = False
            st.rerun()


def _build_case_studies(new_questions, case_backgrounds, target_exam_type):
    """把解析出的案例背景转成 case_studies 记录，并回填子题的 case_study_id"""
    case_studies_to_save = []
    for cbg in case_backgrounds:
        sub_count = 0
        for q in new_questions:
            if (q["source_file"] == cbg["source_file"]
                    and cbg["start_num"] < q.get("index", q.get("index_num", 0)) <= cbg["end_num"]):
                q["case_study_id"] = cbg["case_id"]
                sub_count += 1
        case_studies_to_save.append({
            "case_id": cbg["case_id"],
            "title": cbg["title"],
            "background_id": "",
            "question_count": sub_count,
            "exam_type": target_exam_type,
        })
    return case_studies_to_save


def _import_and_report(questions, case_studies_to_save, owner_id, target_exam_type):
    """执行导入：先落案例背景，再 upsert 题目；返回导入报告"""
    if case_studies_to_save:
        existing_cs = {cs["id"] for cs in load_case_studies()}
        new_cs = [cs for cs in case_studies_to_save if cs["case_id"] not in existing_cs]
        if new_cs:
            save_case_studies(new_cs, owner_id=owner_id)
    return import_questions(questions, owner_id=owner_id, mode="append", exam_type=target_exam_type)


def _render_report(report, target_exam_type):
    st.success(
        f"✅ 导入完成（我的题库）：新增 **{report['added']}** 题，"
        f"更新 **{report['updated']}** 题，未变 {report['unchanged']} 题，"
        f"跳过重复 {report['skipped']} 题"
    )
    logs = report.get("log") or []
    if logs:
        with st.expander(f"导入明细（{len(logs)} 条）"):
            for line in logs[:50]:
                st.markdown(line)
            if len(logs) > 50:
                st.markdown(f"... 还有 {len(logs) - 50} 条")


def _show_clear_questions_block(mine_n: int):
    """清空题库操作：配置页只清自己的题库，公共题库留待独立管理员页。"""
    st.caption(f"清空只作用于 **我的题库**（当前 {mine_n} 题），公共题库与其他用户不受影响。")
    if st.button("🗑️ 清空我的题库", use_container_width=True, disabled=(mine_n == 0)):
        st.session_state.confirm_clear_questions = "mine"

    if st.session_state.get("confirm_clear_questions"):
        st.error("⚠️ 确认清空 **我的题库** 吗？此操作不可恢复！"
                 "（公共题库与你的答题记录都会保留）")
        cc1, cc2 = st.columns(2)
        if cc1.button("✅ 确认清空", type="primary", use_container_width=True):
            n = clear_questions(owner_id=None)
            st.session_state.questions = load_questions()
            st.session_state._data_version = st.session_state.get("_data_version", 0) + 1
            st.session_state.confirm_clear_questions = False
            st.success(f"✅ 已清空我的题库中的 {n} 道题")
            st.rerun()
        if cc2.button("❌ 取消", use_container_width=True):
            st.session_state.confirm_clear_questions = False
            st.rerun()


# ============================
# 用户管理（管理员）
# ============================

def _show_tab_users():
    st.markdown("### 👥 用户管理")
    users = list_users()
    st.markdown(f"共 **{len(users)}** 个用户")
    st.caption("账号与设备身份存放在同一个数据库里（users / user_devices 表）。")

    rows = []
    for u in users:
        rows.append({
            "用户ID": u.get("user_id") or "",
            "用户名": u.get("username") or "（访客）",
            "角色": "管理员" if u.get("role") == ROLE_ADMIN else "普通用户",
            "绑定设备数": u.get("device_count", 0),
            "创建时间": (u.get("created_at") or "")[:19],
            "最后登录": (u.get("last_login") or "")[:19],
        })
    if rows:
        st.dataframe(rows, use_container_width=True)


# ============================
# 系统设置
# ============================

_MOCK_FIELD_LABELS = {
    "time_minutes": ("考试时长（分钟）", 10, 300, 5),
    "single_count": ("单选题数", 0, 300, 1),
    "single_score": ("单选每题分值", 0.0, 10.0, 0.1),
    "multi_count": ("多选题数", 0, 200, 1),
    "multi_score": ("多选每题分值", 0.0, 10.0, 0.1),
    "judge_count": ("判断题数", 0, 200, 1),
    "judge_score": ("判断每题分值", 0.0, 10.0, 0.1),
    "indefinite_count": ("案例小问数", 0, 200, 1),
    "indefinite_score": ("案例每问分值", 0.0, 10.0, 0.1),
}


def _mock_rule_form_fields(config, exam_type):
    """在 st.form 内渲染当前题库各科的模拟考试规则，返回 {subject: {field: value}}。

    🩸 必须放在 cfg_system_form 同一表单内；切题库会整页重跑，科目集合随之重建。
    覆盖值只含 MOCK_RULE_FIELDS（题数/分值/时长），categories 等结构字段不暴露。
    """
    out = {}
    for subject in get_exam_subjects(exam_type):
        base = resolve_mock_rule(subject, exam_type, config)
        with st.expander(f"📝 {base.get('name') or subject}", expanded=False):
            out[subject] = {}
            left, right = st.columns(2)
            for idx, field in enumerate(MOCK_RULE_FIELDS):
                label, lo, hi, step = _MOCK_FIELD_LABELS[field]
                default = base.get(field, lo)
                # float 字段用 float 输入，int 字段用 int 输入，避免 0.0/0 混写
                widget = (left if idx % 2 == 0 else right).number_input(
                    label,
                    min_value=float(lo) if isinstance(lo, float) else lo,
                    max_value=float(hi) if isinstance(hi, float) else hi,
                    value=float(default) if isinstance(lo, float) else int(default or 0),
                    step=step,
                    key=f"cfg_mock_{subject}_{field}",
                )
                out[subject][field] = widget
    return out


def _show_tab_config():
    """系统设置标签页（配置按用户隔离，改的是你自己的设置）

    🩸 所有输入控件都包在 `st.form` 内：Streamlit 的默认行为是「任一控件值变化 →
    整脚本重跑」，配置页有 13 个控件，裸露在页面上就会「每改一项刷新一次」
    （整页重绘 + 每次重跑还多读一次 `load_config()`）。
    放进表单后，表单内的改动只暂存在浏览器端，**不触发重跑**；
    点「💾 保存设置」时才重跑一次并一次性写库。
    """
    st.markdown("### ⚙️ 系统设置")
    st.caption("以下配置保存在你自己的用户配置里，不影响其他用户。")
    st.caption("改动统一点最下方的「💾 保存设置」才会生效；编辑过程中页面不会刷新。")
    config = load_config()

    with st.form("cfg_system_form"):
        st.markdown("---")
        st.markdown("**专项训练设置**")
        st.markdown("专项训练按题型分别出题，可在此调整各题型题数配置。"
                    "（知识板块专项训练不出案例题，案例题只在综合训练中出现）")

        spec_per_round = st.number_input(
            "每轮专项训练总数", min_value=10, max_value=200, value=config.get("spec_per_round", 60),
            help="专项训练每轮抽取的总题数", key="cfg_spec_total")
        spec_single = st.number_input(
            "其中单选题数", min_value=0, max_value=100, value=config.get("spec_single_count", 30),
            key="cfg_spec_single")
        spec_multi = st.number_input(
            "其中多选题数", min_value=0, max_value=100, value=config.get("spec_multi_count", 20),
            key="cfg_spec_multi")
        spec_judge = st.number_input(
            "其中判断题数", min_value=0, max_value=100, value=config.get("spec_judge_count", 10),
            key="cfg_spec_judge")

        st.markdown("---")
        st.markdown("**综合训练设置**")
        st.markdown("综合训练从全部知识板块混合抽题，可在此调整各题型题数配置。")

        comp_per_round = st.number_input(
            "每轮综合训练总数", min_value=10, max_value=300, value=config.get("comp_per_round", 60),
            help="综合训练每轮抽取的总题数", key="cfg_comp_total")
        comp_single = st.number_input(
            "其中单选题数", min_value=0, max_value=200, value=config.get("comp_single_count", 30),
            key="cfg_comp_single")
        comp_multi = st.number_input(
            "其中多选题数", min_value=0, max_value=200, value=config.get("comp_multi_count", 20),
            key="cfg_comp_multi")
        comp_judge = st.number_input(
            "其中判断题数", min_value=0, max_value=200, value=config.get("comp_judge_count", 10),
            key="cfg_comp_judge")
        comp_case_enabled = st.checkbox(
            "综合训练中出案例题",
            value=bool(config.get("comp_case_enabled", False)),
            help="勾选后，综合训练会额外抽案例题追加到卷末；该题库无案例题时不会报错，自动不出",
            key="cfg_comp_case")
        # 数量框常显（数量 = 案例**个数**，不是子题数）；未勾选时置灰。
        # ⚠️ 表单内勾选不触发重跑，故「灰/亮」状态要点保存后才随勾选框一起更新。
        comp_case_count = st.number_input(
            "案例题数量",
            min_value=1, max_value=20,
            value=max(1, int(config.get("comp_case_count", 1))),
            help="按**案例个数**配置：填 1 表示抽 1 个案例，该案例下有多少道子题就出多少道"
                 "（子题数不设限制，依题库中案例题的实际情况）；填 2 表示抽 2 个案例，以此类推",
            disabled=not comp_case_enabled,
            key="cfg_comp_case_count")

        st.markdown("---")
        st.markdown("**巩固练习设置**")
        st.markdown("巩固练习从「不稳固题目」（消退型 / 波动型 / 遗忘预警 / 不确定题目）中"
                    "按优先级抽题，**各题型数量由题库实况决定**，故此处只配总题数。")
        consol_per_round = st.number_input(
            "每轮巩固练习总数", min_value=10, max_value=200,
            value=config.get("consol_per_round", 60),
            help="巩固练习每轮抽取的最大题数；不稳固题目不足时按实际数量出题，不报错",
            key="cfg_consol_total")

        st.markdown("---")
        st.markdown("**模拟考试设置**")
        st.markdown("按当前题库的科目分别调整题数、分值和时长；默认取系统内置的真实试卷规则，"
                    "改动只保存在你自己的配置里。")
        mock_overrides = _mock_rule_form_fields(config, st.session_state.get("exam_type", DEFAULT_EXAM_TYPE))

        st.markdown("---")
        st.markdown("**错题本设置**")
        wrong_count = st.number_input(
            "每次提取错题数", min_value=10, max_value=200, value=config["wrongbook_extract_count"],
            help="从错题库中优先提取答错次数最多的N道题", key="cfg_wrong_count")

        st.markdown("---")
        st.markdown("**遗忘预警设置**")
        retention_threshold = st.number_input(
            "遗忘预警阈值（天）", min_value=1, max_value=30,
            value=config.get("retention_days_threshold", 5),
            help="距上次答对超过此天数后，触发遗忘预警标签，提示需要复习",
            key="cfg_retention_threshold")

        st.markdown("---")
        # 表单提交按钮：点它才触发重跑 + 写库（表单内其它交互一律不重跑）
        _submitted = st.form_submit_button(
            "💾 保存设置", use_container_width=True, type="primary")

    if _submitted:
        config.update({
            # 保留其他题库的科目覆盖，只更新当前题库展示的科目
            "mock_rules": {**(config.get("mock_rules") or {}), **mock_overrides},
            "spec_per_round": spec_per_round,
            "spec_single_count": spec_single,
            "spec_multi_count": spec_multi,
            "spec_judge_count": spec_judge,
            "comp_per_round": comp_per_round,
            "comp_single_count": comp_single,
            "comp_multi_count": comp_multi,
            "comp_judge_count": comp_judge,
            "comp_case_enabled": comp_case_enabled,
            "comp_case_count": int(comp_case_count),
            "consol_per_round": consol_per_round,
            "wrongbook_extract_count": wrong_count,
            "retention_days_threshold": retention_threshold,
        })
        save_config(config)
        st.session_state.config = config
        st.success("✅ 设置已保存！")

    st.markdown("---")
    st.markdown("**数据备份**")
    if st.button("📦 立即备份所有数据", use_container_width=True):
        ts = backup_data()
        from utils.data_access import get_db_mode, get_db_provider, get_db_label
        if get_db_mode() == "supabase":
            # 各托管商免费版的备份策略不同，不能一刀切说「每日自动备份」
            provider = get_db_provider()
            if provider == "neon":
                advice = (
                    "**Neon 免费版没有自动定时备份**，只有 1 个可手动创建的快照"
                    "（外加 6 小时内的即时恢复）。重要节点请到 Neon 控制台手动建快照。"
                )
            elif provider == "aiven":
                advice = (
                    "**Aiven 免费版不含自动备份**（Developer 档起才有）。"
                    "重要节点请在 Aiven 控制台自行导出。"
                )
            elif provider == "supabase":
                advice = (
                    "Supabase 免费版提供**每日自动备份**（保留 7 天），无需手动操作。"
                )
            else:
                advice = (
                    "当前连接的托管商未识别，请自行确认其备份策略。"
                )
            st.info(
                f"☁️ 当前使用的是云端数据库（{get_db_label()}），本地没有库文件可备份。\n\n"
                f"{advice}\n\n"
                f"**建议同时在本地留一份 data/exmsys.db 作为兜底。**\n"
                f"（本次操作时间戳：{ts}）"
            )
        else:
            st.success(f"✅ 数据已备份到 data/backup/ 目录 (时间戳: {ts})")
