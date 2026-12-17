# -*- coding: utf-8 -*-
"""
管理员后台（2026-12 重构）

布局：侧栏四模块菜单（概览 / 用户管理 / 题库管理 / 导入题目），不再用顶部 tab。
交互：所有管理动作都在列表行内完成——
  · 用户列表每行「删除」按钮 → 就地展开确认条 → 确认后级联删除用户全部数据；
  · 题库列表每行「管理 / 删除」按钮 → 就地展开板块管理 / 删除确认。

设计取舍（2026-12-10）：
  旧版删除用户是「下拉选人 → 勾选确认 → 手输 user_id」三段式，操作路径过长且
  看不到要删的人。改为行内二次确认 + 删除前自动 JSON 留档，兼顾效率与可恢复性。
  题库同理：不再用 selectbox 选对象，直接从列表行进入。
"""
import json
import re
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from utils.data_manager import (
    BACKUP_DIR, EXAM_TYPE_LABELS,
    list_exam_banks, upsert_exam_bank, delete_exam_bank,
    list_exam_categories, upsert_exam_category, delete_exam_category,
    export_exam_bank_data, export_user_data, delete_user_data,
    count_questions_by, import_questions, get_default_bank_exam_config,
    invalidate_rerun_cache, backfill_exam_registry, get_current_db_path,
    get_admin_overview_stats, PUBLIC_OWNER,
)
from utils.account_manager import list_users, ROLE_ADMIN
from utils.parser import parse_docx

BUILTIN_EXAM_TYPES = set(EXAM_TYPE_LABELS.keys())

ADMIN_MENU = [("概览", "📊"), ("用户管理", "👥"), ("题库管理", "📚"), ("导入题目", "📥")]
_MENU_LABELS = [f"{icon} {name}" for name, icon in ADMIN_MENU]

_SIDE_CSS = """
<style>
  div[data-testid="stSidebar"] [data-testid="stRadio"] label {
    padding: 9px 12px; margin: 2px 0; border-radius: 10px;
    border: 1px solid rgba(128,128,148,.22);
  }
  div[data-testid="stSidebar"] [data-testid="stRadio"] label:hover {
    border-color: rgba(100,110,220,.55);
  }
  div[data-testid="stSidebar"] [data-testid="stRadio"] span[data-baseweb="radio"] {
    display: none;
  }
</style>
"""


def _backup(kind: str, ident: str, payload: dict) -> Path:
    """删除前留档；文件名做字符清洗，避免题库名里的斜杠破坏路径。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]", "_", ident)[:60] or "unknown"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = BACKUP_DIR / f"admin_{kind}_{safe}_{stamp}.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return path


def _bank_label(bank: dict) -> str:
    owner = "公共" if bank.get("owner_id") == PUBLIC_OWNER else (bank.get("owner_id") or "未知")
    return f"{bank.get('name') or bank.get('exam_type')}｜{bank.get('exam_type')}｜{owner}"


def _bank_key(bank: dict) -> str:
    return f"{bank.get('exam_type')}||{bank.get('owner_id') or ''}"


def _stat_row(items):
    cols = st.columns(len(items))
    for col, (label, value, tip) in zip(cols, items):
        col.metric(label, value, help=tip)


def _side_nav() -> str:
    """侧栏模块菜单；返回模块名（去掉图标前缀）。"""
    st.sidebar.markdown(_SIDE_CSS, unsafe_allow_html=True)
    st.sidebar.markdown("### 🛡️ 管理后台")
    picked = st.sidebar.radio(
        "管理模块", _MENU_LABELS, key="admin_nav", label_visibility="collapsed")
    st.sidebar.markdown("---")
    st.sidebar.caption(f"数据源：{get_current_db_path()}")
    st.sidebar.caption("独立后台 · 与考生端登录无关")
    return picked.split(" ", 1)[-1]


def show_admin(check_role=True):
    """check_role=False 供独立管理后台 admin_web.py 使用（不走考生端登录）。"""
    if check_role and st.session_state.get("_role") != ROLE_ADMIN:
        st.error("⛔ 仅管理员可访问此页面。")
        return

    page = _side_nav()
    if page == "用户管理":
        _page_users()
    elif page == "题库管理":
        _page_banks()
    elif page == "导入题目":
        _page_import()
    else:
        _page_overview()


# ============================================================
# 概览
# ============================================================

def _page_overview():
    st.markdown("## 📊 概览")
    st.caption("管理后台总览；写操作都在左侧对应模块完成。")

    users = list_users()
    banks = list_exam_banks(public_only=True)
    cats = list_exam_categories(exam_type=None, owner_id=PUBLIC_OWNER)
    bound = sum(1 for u in users if u.get("username"))
    _stat_row([
        ("用户数", len(users), "账号 + 设备游客"),
        ("已绑定账号", bound, "有用户名的账号"),
        ("基础题库", len(banks), "公共题库，管理员维护"),
        ("基础板块", len(cats), "公共题库下的板块注册"),
    ])

    st.markdown("---")
    # 2026-12-10：去掉快捷入口（左栏菜单已能直达），概览只承载数据。
    stats = get_admin_overview_stats(days=14)

    st.markdown("### 用户增长")
    _stat_row([
        ("累计用户", stats["users_total"], "账号 + 设备游客"),
        ("今日新增", stats["users_new_today"], "按 users.created_at 的北京时间自然日"),
        ("近 7 天新增", stats["users_new_7d"], "含今日，北京时间"),
        ("近 30 天新增", stats["users_new_30d"], "含今日，北京时间"),
    ])
    # v2.9.38：参照 bid-buddy-dev —— 范围切换 + 新增/累计双视图。
    # 两图分开画：新增量级小、累计量级大，混在一张图会把新增压成平线。
    growth_range = st.selectbox(
        "统计范围", ("近 7 天", "近 30 天", "近 90 天", "全部时间"),
        index=1, key="admin_user_growth_range",
    )
    growth_days = {"近 7 天": 7, "近 30 天": 30, "近 90 天": 90, "全部时间": 0}[growth_range]
    growth_series = stats["user_growth"]
    if growth_days:
        growth_series = growth_series[-growth_days:]
    if growth_series:
        growth_df = pd.DataFrame(growth_series).set_index("date")
        growth_col1, growth_col2 = st.columns(2)
        with growth_col1:
            st.caption("每日新增用户（北京时间自然日，与「今日新增」同源）")
            st.bar_chart(growth_df["new_users"], height=220)
        with growth_col2:
            st.caption("累计注册用户（含统计范围之前的注册）")
            st.line_chart(growth_df["total_users"], height=220)
        st.caption(
            "口径：按 users.created_at 换算北京时间后分日统计；无注册时间/时间非法的记录不进图。"
            "切换统计范围只影响图表，不影响上方指标。"
        )
    else:
        st.info("暂无可统计的用户注册时间数据，无法绘制增长趋势。")

    st.markdown("### 系统使用")
    _stat_row([
        ("今日活跃", stats["active_today"], "当日有答题记录的用户数"),
        ("近 7 天活跃", stats["active_7d"], "近 7 天有答题记录的去重用户数"),
        ("今日答题", stats["answers_today"], "当日答题记录数"),
        ("近 7 天答题", stats["answers_7d"], "含今日"),
        ("累计答题", stats["answers_total"], "全部答题记录数"),
    ])
    st.line_chart(
        pd.DataFrame({"答题数": stats["answers"]}, index=stats["dates"]),
        height=220,
    )

    st.markdown("### 最近备份")
    backup_dir = Path(BACKUP_DIR)
    files = (sorted(backup_dir.glob("admin_*.json"),
                    key=lambda p: p.stat().st_mtime, reverse=True)[:5]
             if backup_dir.exists() else [])
    if not files:
        st.caption("尚无管理操作备份。删除用户/题库时会自动导出 JSON 留档。")
    else:
        for f in files:
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))
            st.caption(f"- `{f.name}`　{stamp}")


# ============================================================
# 用户管理：列表行内直接删除
# ============================================================

def _user_deletable(u: dict, current_uid: str) -> bool:
    """当前登录账号与其他管理员都受保护，不允许删除。"""
    uid = u.get("user_id") or ""
    return bool(uid) and uid != current_uid and u.get("role") != ROLE_ADMIN


def _page_users():
    st.markdown("## 👥 用户管理")
    st.caption("用户列表每行末尾「🗑」可直接删除。删除会级联清除该用户的题库、题目、"
               "答题与考试数据；点删除后在本行二次确认，确认前自动 JSON 留档。")

    users = list_users()
    kw = st.text_input("搜索用户名 / 用户ID", key="admin_user_kw",
                       placeholder="输入关键字过滤列表").strip()
    if kw:
        users = [u for u in users
                 if kw in (u.get("username") or "") or kw in (u.get("user_id") or "")]

    _stat_row([
        ("用户总数", len(users), "当前筛选结果"),
        ("已绑定账号", sum(1 for u in users if u.get("username")), "有用户名"),
        ("游客设备", sum(1 for u in users if not u.get("username")), "未绑定账号"),
        ("管理员", sum(1 for u in users if u.get("role") == ROLE_ADMIN), "role=admin"),
    ])

    st.markdown("---")
    st.markdown("### 用户列表")
    if not users:
        st.info("没有匹配的用户。")
        return

    # 一次 GROUP BY 拿全部 owner 的题目数，避免逐用户往返（云端每次约 120ms）
    owner_counts = count_questions_by("owner_id")
    current_uid = st.session_state.get("_user_id") or ""

    widths = [1.7, 2.2, 0.9, 0.7, 0.7, 1.2, 0.9]
    heads = st.columns(widths)
    for col, text in zip(heads, ["用户", "用户ID", "角色", "设备", "题目", "最近登录", "操作"]):
        col.markdown(f"**{text}**")
    st.markdown('<div style="height:2px;background:rgba(128,128,148,.25);"></div>',
                unsafe_allow_html=True)

    for u in users:
        uid = u.get("user_id") or ""
        deletable = _user_deletable(u, current_uid)
        cols = st.columns(widths)
        cols[0].markdown(f"**{u.get('username') or '访客'}**")
        cols[1].caption(uid)
        cols[2].caption("管理员" if u.get("role") == ROLE_ADMIN else "普通用户")
        cols[3].write(u.get("device_count", 0))
        cols[4].write(owner_counts.get(uid, 0))
        cols[5].caption((u.get("last_login") or "—")[:16])

        if deletable:
            if cols[6].button("🗑", key=f"admin_user_del_{uid}",
                              help=f"删除 {u.get('username') or uid}"):
                st.session_state["admin_confirm_user"] = uid
                st.rerun()
        else:
            cols[6].caption("当前账号" if uid == current_uid else "管理员")

        if st.session_state.get("admin_confirm_user") == uid:
            _user_inline_confirm(u)


def _user_inline_confirm(u: dict):
    """本行就地展开删除确认：显示影响面 → 留档 → 删除 / 取消。"""
    uid = u.get("user_id") or ""
    payload = export_user_data(uid)
    n = sum(len(v) for v in payload.values())
    detail = "、".join(f"{k} {len(v)}" for k, v in payload.items() if v)
    with st.container(border=True):
        st.markdown(f"###### ⚠️ 确认删除用户 **{u.get('username') or '访客'}**（`{uid}`）")
        st.caption(f"将清除约 **{n}** 条记录（{detail or '无'}）。")
        st.warning("不可撤销；点确认时会先导出 JSON 备份到 data/backup/ 再写库。")
        c1, c2, _ = st.columns([1.2, 1, 3])
        if c1.button("✅ 确认删除", type="primary", key=f"admin_user_del_go_{uid}"):
            _backup("user", uid, export_user_data(uid))
            deleted = sum(delete_user_data(uid).values())
            st.session_state.pop("admin_confirm_user", None)
            st.toast(f"已删除用户，共 {deleted} 条记录", icon="✅")
            st.rerun()
        if c2.button("❌ 取消", key=f"admin_user_del_cancel_{uid}"):
            st.session_state.pop("admin_confirm_user", None)
            st.rerun()

# ============================================================
# 题库管理：列表行内管理 / 删除
# ============================================================

def _page_banks():
    st.markdown("## 📚 题库管理")
    st.caption("这里只管理**公共基础题库**（初级 / 三级 / 四级等）——所有新用户登录后自动获得。"
               "用户自建的个性化题库由用户自己在「配置管理」里管理，管理员不在此展示、也不删除。")

    all_banks = list_exam_banks(public_only=True)
    all_cats = list_exam_categories(exam_type=None, owner_id=PUBLIC_OWNER)
    # 一次性分组统计，避免逐题库/逐板块往返（云端每次往返约 120ms）
    bank_counts = count_questions_by("owner_id", "exam_type")
    cat_registry = {}
    for cat in all_cats:
        k = (cat.get("owner_id"), cat.get("exam_type"))
        cat_registry[k] = cat_registry.get(k, 0) + 1
    _stat_row([
        ("基础题库", len(all_banks), "owner_id=__public__，新用户自动获得"),
        ("知识板块", len(all_cats), "公共题库下的板块注册"),
        ("基础题总数", sum(v for (o, _), v in bank_counts.items() if o == PUBLIC_OWNER),
         "公共题库题目数"),
        ("私人题库", "不管理", "用户自建、用户自管，管理员不可见"),
    ])

    with st.expander("➕ 新建题库", expanded=False):
        _create_bank_form({b.get("exam_type") for b in all_banks})

    if st.button("🔄 从现有题目补齐注册表",
                 help="首次升级管理员功能时用；幂等，不覆盖已有配置"):
        result = backfill_exam_registry()
        st.toast(f"补齐题库 {result['banks_added']} 个、板块 {result['categories_added']} 个")
        st.rerun()

    st.markdown("---")
    st.markdown("### 基础题库（公共）")
    heads = st.columns([2.4, 1.8, 1.0, 0.8, 0.8, 1.5])
    for col, text in zip(heads, ["题库", "短码", "归属", "题目", "板块", "操作"]):
        col.markdown(f"**{text}**")
    st.markdown('<div style="height:2px;background:rgba(128,128,148,.25);"></div>',
                unsafe_allow_html=True)

    if not all_banks:
        st.info("还没有注册题库，点上面的「补齐注册表」或「新建题库」。")
        return

    for bank in all_banks:
        et = bank.get("exam_type") or ""
        owner = bank.get("owner_id")
        key = _bank_key(bank)
        cols = st.columns([2.4, 1.8, 1.0, 0.8, 0.8, 1.5])
        cols[0].markdown(f"**{bank.get('name') or et}**")
        cols[1].caption(et)
        cols[2].caption("公共")
        cols[3].write(bank_counts.get((owner, et), 0))
        cols[4].write(cat_registry.get((owner, et), 0))
        bc1, bc2 = cols[5].columns(2)
        if bc1.button("管理", key=f"admin_bank_manage_{key}"):
            st.session_state["admin_manage_bank"] = key
            st.session_state.pop("admin_confirm_bank", None)
            st.rerun()
        if bc2.button("🗑", key=f"admin_bank_del_{key}", help=f"删除题库 {et}"):
            st.session_state["admin_confirm_bank"] = key
            st.session_state.pop("admin_manage_bank", None)
            st.rerun()

        if st.session_state.get("admin_manage_bank") == key:
            _bank_inline_detail(bank)
        if st.session_state.get("admin_confirm_bank") == key:
            _bank_inline_confirm(bank)


def _create_bank_form(existing_codes):
    with st.form("admin_create_bank", clear_on_submit=True):
        c1, c2 = st.columns(2)
        with c1:
            name = st.text_input("题库显示名", placeholder="例如：心理学会咨询师二级")
        with c2:
            code = st.text_input("题库短码（exam_type）", placeholder="例如：心理学会咨询师二级")
        desc = st.text_input("说明（可选）")
        # v2.9.26：考试规则不在管理后台维护。四种考试类型的规则各一套，
        # 默认取系统内置值，具体调整由用户在自己的「配置管理 → 系统设置」里做。
        # 这里只登记题库的显示名/短码/说明；exam_config 写入系统默认值，
        # 仅为兼容历史读取路径（老题库仍可能带自定义 exam_config）。
        st.caption("考试规则在系统设置中按考试类型统一维护，创建题库时无需设置。")

        submitted = st.form_submit_button("➕ 创建题库", use_container_width=True, type="primary")
    if not submitted:
        return
    nm, cd = name.strip(), code.strip()
    if not nm or not cd:
        st.error("显示名与短码都不能为空。")
    elif cd in existing_codes:
        st.error(f"题库短码「{cd}」已存在，请换一个。")
    else:
        upsert_exam_bank({
            "exam_type": cd, "owner_id": PUBLIC_OWNER, "name": nm,
            "description": desc.strip(),
            "exam_config": json.dumps(get_default_bank_exam_config(), ensure_ascii=False),
        })
        st.toast(f"已创建题库「{nm}」（{cd}）", icon="✅")
        st.rerun()


def _bank_inline_detail(bank: dict):
    """该行就地展开：板块列表（查/改/删）+ 新建板块。"""
    et, owner = bank.get("exam_type"), bank.get("owner_id")
    with st.container(border=True):
        st.markdown(f"###### 知识板块 · {bank.get('name') or et}")
        cats = list_exam_categories(exam_type=et, owner_id=owner)
        cat_counts = count_questions_by("owner_id", "exam_type", "category")
        if not cats:
            st.caption("暂无板块，可先创建空板块。")
        else:
            cc = st.columns([2, 2, 0.8, 1.6])
            for col, text in zip(cc, ["显示名", "短码（只读）", "题目", "操作"]):
                col.markdown(f"**{text}**")
            for cat in cats:
                c_code = cat.get("category") or ""
                cols = st.columns([2, 2, 0.8, 1.6])
                cols[0].markdown(f"**{cat.get('name') or c_code}**")
                cols[1].caption(c_code)
                cols[2].write(cat_counts.get((owner, et, c_code), 0))

                edit_key = f"admin_cat_edit_{et}_{owner}_{c_code}"
                if st.session_state.get("admin_edit_cat") == edit_key:
                    _category_inline_edit(et, owner, cat, edit_key)
                else:
                    b1, b2 = cols[3].columns(2)
                    if b1.button("✏️ 改名", key=f"admin_cat_rename_{et}_{owner}_{c_code}",
                                 help="只改显示名；短码是题目归属键，不能改"):
                        st.session_state["admin_edit_cat"] = edit_key
                        # 每次展开换一个 widget key，避免复用上一次的 text_input 状态
                        st.session_state["admin_edit_cat_seq"] = (
                            st.session_state.get("admin_edit_cat_seq", 0) + 1)
                        st.rerun()
                    if b2.button("🗑", key=f"admin_cat_del_{et}_{owner}_{c_code}",
                                 help="只删板块注册，不删题目"):
                        delete_exam_category(et, owner, c_code)
                        st.toast(f"已删除板块注册「{c_code}」（题目未改动）")
                        st.rerun()


def _category_inline_edit(et: str, owner, cat: dict, edit_key: str):
    """板块就地改名：只写 name，保留 short code / sort_order / created_at。"""
    c_code = cat.get("category") or ""
    with st.container(border=True):
        st.caption(f"重命名板块「{cat.get('name') or c_code}」；"
                   f"短码 `{c_code}` 只读（题目归属键）")
        _seq = st.session_state.get("admin_edit_cat_seq", 0)
        new_name = st.text_input(
            "新的显示名", value=cat.get("name") or c_code,
            key=f"admin_cat_name_{et}_{owner}_{c_code}_{_seq}",
        )
        b1, b2, _ = st.columns([1.2, 1, 2])
        if b1.button("✅ 保存", type="primary", key=f"admin_cat_save_{et}_{owner}_{c_code}"):
            nm = new_name.strip()
            if not nm:
                st.error("显示名不能为空。")
            else:
                upsert_exam_category({
                    "exam_type": et, "owner_id": owner, "category": c_code,
                    "name": nm, "sort_order": cat.get("sort_order", 0),
                    "created_at": cat.get("created_at"),
                })
                st.session_state.pop("admin_edit_cat", None)
                st.toast(f"板块已改名为「{nm}」")
                st.rerun()
        if b2.button("❌ 取消", key=f"admin_cat_cancel_{et}_{owner}_{c_code}"):
            st.session_state.pop("admin_edit_cat", None)
            st.rerun()

        with st.expander("➕ 新建知识板块（可以没有题目）"):
            with st.form("admin_create_cat", clear_on_submit=True):
                cc1, cc2 = st.columns(2)
                with cc1:
                    cat_code = st.text_input("板块短码（与题目 category 一致）")
                with cc2:
                    cat_name = st.text_input("板块显示名")
                if st.form_submit_button("创建板块", type="primary"):
                    c, n = cat_code.strip(), cat_name.strip()
                    if not c:
                        st.error("板块短码不能为空。")
                    elif any(x.get("category") == c for x in cats):
                        st.error("该板块已存在。")
                    else:
                        upsert_exam_category({
                            "exam_type": et, "owner_id": owner,
                            "category": c, "name": n or c, "sort_order": len(cats),
                        })
                        st.toast(f"已创建板块「{n or c}」")
                        st.rerun()


def _bank_inline_confirm(bank: dict):
    et, owner = bank.get("exam_type"), bank.get("owner_id")
    with st.container(border=True):
        st.markdown(f"###### ⚠️ 确认删除题库 {bank.get('name') or et}（`{et}`）")
        payload = export_exam_bank_data(et, owner)
        detail = "、".join(f"{k} {len(v)}" for k, v in payload.items() if v)
        st.caption(f"将清除：{detail or '（无关联记录）'}")
        st.warning("只清除基础题库自身的题目、案例与板块注册，**不影响任何用户数据**："
                   "用户的统计、错题本、答题流水、考试记录与草稿全部保留；"
                   "这些记录里指向已删题目的地方会显示「题目已下架」。不可撤销，"
                   "确认前自动导出 JSON 备份。")
        c1, c2, _ = st.columns([1.2, 1, 3])
        if c1.button("✅ 确认删除", type="primary", key="admin_bank_del_go"):
            path = _backup("bank", et + "_" + (owner or "public"), payload)
            counts = delete_exam_bank(et, owner)
            st.session_state.pop("admin_confirm_bank", None)
            st.toast(f"已删除题库 {et}，共 {sum(counts.values())} 条记录", icon="✅")
            st.rerun()
        if c2.button("❌ 取消", key="admin_bank_del_cancel"):
            st.session_state.pop("admin_confirm_bank", None)
            st.rerun()


# ============================================================
# 导入题目：指定题库 + 知识板块
# ============================================================

def _page_import():
    st.markdown("## 📥 导入题目")
    st.caption("解析出的每道题都写入所选**公共基础题库**与所选板块；"
               "用户个性化题库由用户自己在配置管理里导入，管理员不代导入。")

    banks = list_exam_banks(public_only=True)
    if not banks:
        st.info("请先到「题库管理」创建题库和板块。")
        return
    labels = {_bank_label(b): b for b in banks}
    label = st.selectbox("目标题库", list(labels.keys()), key="admin_import_bank")
    bank = labels[label]
    cats = list_exam_categories(exam_type=bank["exam_type"], owner_id=bank["owner_id"])
    if not cats:
        st.warning("该题库还没有知识板块，请先到「题库管理」创建。")
        return
    cat_labels = {c.get("name") or c["category"]: c["category"] for c in cats}
    cat_name = st.selectbox("目标知识板块", list(cat_labels.keys()), key="admin_import_cat")
    chosen_cat = cat_labels[cat_name]

    uploaded = st.file_uploader("选择 docx 题库文件", type=["docx"],
                                accept_multiple_files=True, key="admin_import_files")
    if not uploaded:
        return
    if not st.button("解析并导入", type="primary", key="admin_import_go"):
        return

    import tempfile
    questions = []
    with st.spinner("正在解析..."):
        for f in uploaded:
            with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tmp:
                tmp.write(f.getvalue())
                tmp_path = tmp.name
            try:
                parsed = parse_docx(tmp_path)
            except Exception as e:
                st.error(f"❌ {f.name} 解析失败：{e}")
                continue
            finally:
                Path(tmp_path).unlink(missing_ok=True)
            for q in parsed:
                if q.get("is_case_background"):
                    continue
                q["exam_type"] = bank["exam_type"]
                q["category"] = chosen_cat
                q["source_file"] = f"[管理员导入] {f.name}"
                questions.append(q)
            st.info(f"✅ {f.name}：解析 {len(parsed)} 题")

    if not questions:
        st.warning("没有可导入的题目。")
        return
    report = import_questions(questions, owner_id=bank["owner_id"],
                              mode="append", exam_type=bank["exam_type"])
    invalidate_rerun_cache()
    st.success(f"✅ 导入完成：新增 {report.get('added', 0)} 题，"
               f"更新 {report.get('updated', 0)} 题，未变 {report.get('unchanged', 0)} 题，"
               f"跳过 {report.get('skipped', 0)} 题。")
    with st.expander("导入明细"):
        st.json(report)
