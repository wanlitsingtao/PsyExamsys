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

from pages.admin import show_admin

# 侧栏模块菜单与数据源说明统一由 pages.admin._side_nav() 渲染，
# 这里只负责启动独立应用，避免两处重复写 caption。
show_admin(check_role=False)
