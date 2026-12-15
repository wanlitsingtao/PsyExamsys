# -*- coding: utf-8 -*-
"""
心理咨询师考试背题系统 - 独立管理后台

参照 bid-buddy-dev/admin_web.py 的做法：这是**独立的顶层 Streamlit 应用**，
用 `streamlit run admin_web.py` 单独启动，不经过考生端 app.py，也和考生端的
账号登录状态完全无关。入口见「启动管理页面.bat」。
"""
import os
import sys

import streamlit as st

st.set_page_config(
    page_title="管理后台",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# 健康检查（部署探活用；正常访问不受影响）
if st.query_params.get("health") is not None:
    st.json({"status": "healthy", "service": "exmsys-admin-page"})
    st.stop()

sys.path.insert(0, os.path.dirname(__file__))

from utils.data_access import detect_pg_dsn, get_db_mode

# 2026-12-11：管理后台**只连 Supabase 云端库**，不再静默回退本地 SQLite。
# 背景：云端管理后台是独立 Streamlit app，若它的 Secrets 没配 Supabase，
# 会回退到容器自带的空库 data/exmsys.db → 页面显示「基础题库 0 / 知识板块 0」
# 却看似一切正常，极易误判为数据丢失。这里直接拦下并给出修复指引。
# 注意：健康检查分支在上面，不受影响；测试脚本直接调 show_admin()，也不受影响。
if get_db_mode() != "supabase" or not detect_pg_dsn():
    st.error(
        "管理后台仅支持 Supabase 云端数据库。当前未检测到云端连接配置，"
        "已停止加载——不会使用本地 SQLite 空库展示数据。"
    )
    st.markdown(
        "**修复方式**（Streamlit Cloud → 本 app → Settings → Secrets）：\n\n"
        "```toml\n"
        "[supabase]\n"
        'url = "postgresql://..."\n'
        'schema = "public"\n'
        "```\n\n"
        "配置与用户端 app 保持一致即可；保存后云端会自动重启。"
        "本机开发请在项目 `.streamlit/secrets.toml` 里配置同样的内容。"
    )
    st.stop()

from pages.admin import show_admin

# 侧栏模块菜单与数据源说明统一由 pages.admin._side_nav() 渲染，
# 这里只负责启动独立应用，避免两处重复写 caption。
show_admin(check_role=False)
