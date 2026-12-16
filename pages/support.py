# -*- coding: utf-8 -*-
"""
技术支持页（v2.9.37）
参照 bid-buddy-dev/views/comments.py：扫码入口 + 留言 + 留言列表 + 点赞。

数据落 support_messages 表（全局共享，不按 user_id 隔离）——
exmsys 无 FastAPI 后端、最终只云端 Supabase，参考工程的本地 JSON 文件方案
在云端会随重启丢失，故改为数据库持久化。点赞按既定口径「简单 +1、不防重复」。
"""
from pathlib import Path

import streamlit as st

from utils.data_manager import (
    add_support_message, list_support_messages, like_support_message,
)

# 技术支持二维码：exmsys 与 bid-buddy-dev 是同一张（md5 df80a658…），此前未使用。
# 用 __file__ 定位而非 cwd —— 云端启动目录不一定是项目根（对齐 gzh.png 口径）。
_SUPPORT_IMAGE_PATH = Path(__file__).resolve().parent.parent / "resource" / "support.jpg"
_MAX_CHARS = 500
_LIST_LIMIT = 20


def _sanitize(text: str) -> str:
    """留言/署名进 HTML 前转义，防注入（对齐 bid-buddy-dev 的 sanitize_html）。"""
    return (str(text or "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#x27;"))


def show_support():
    st.markdown("### 💬 技术支持")
    st.markdown("---")

    # 扫码入口：三列 [2,1,2]，中间列等比缩放居中（同 bid-buddy-dev 口径）。
    _col_l, _col_c, _col_r = st.columns([2, 1, 2])
    with _col_c:
        if _SUPPORT_IMAGE_PATH.exists():
            st.image(str(_SUPPORT_IMAGE_PATH), use_container_width=True)
        else:
            st.warning("二维码图片缺失（resource/support.jpg）")
    st.markdown(
        "<div style='text-align:center;color:#888;font-size:0.9em;margin-top:4px;'>"
        "扫码联系技术支持</div>",
        unsafe_allow_html=True,
    )
    st.markdown("---")

    # 留言表单：先加载列表（点赞/提交后 st.rerun 重取，保证看到最新数据）。
    messages = list_support_messages(_LIST_LIMIT)

    with st.expander("✍️ 留言", expanded=False):
        with st.form("support_message_form", clear_on_submit=True):
            content = st.text_area(
                "留言内容",
                placeholder="分享你的问题或建议，帮助我们把系统做得更好…",
                height=100,
                max_chars=_MAX_CHARS,
                key="support_msg_content",
            )
            submitted = st.form_submit_button("发表留言", use_container_width=True)
        if submitted:
            text = (content or "").strip()
            if not text:
                st.warning("留言内容不能为空")
            else:
                try:
                    # 🩸 署名与 user_id 显式取值：绑定用户用 session 里的用户名，
                    # 未绑定（理论上本页游客灰显进不来）用「访客」兜底。
                    uid = st.session_state.get("_user_id") or ""
                    uname = st.session_state.get("_current_username") or "访客"
                    add_support_message(text, user_id=uid, username=uname)
                    st.success("留言已发表，感谢你的反馈！")
                    st.rerun()
                except Exception as exc:
                    st.error(f"留言发表失败：{exc}")

    # 留言列表：最近 20 条（时间 + 署名 + 内容 + 点赞按钮）。
    if messages:
        for msg in messages:
            ts = _sanitize((msg.get("created_at") or "")[:16].replace("T", " "))
            uname = _sanitize(msg.get("username") or "访客")
            body = _sanitize(msg.get("content") or "")
            likes = int(msg.get("likes") or 0)
            lc_l, lc_r = st.columns([5, 1])
            with lc_l:
                st.markdown(
                    f"<div style='padding:10px;background-color:#f0f2f6;"
                    f"border-radius:5px;margin:5px 0;'>"
                    f"<span style='color:#666;font-size:0.85em;'>🕒 {ts} · {uname}</span><br>"
                    f"{body}</div>",
                    unsafe_allow_html=True,
                )
            with lc_r:
                if st.button(f"👍 {likes}", key=f"support_like_{msg['id']}"):
                    try:
                        like_support_message(msg["id"])
                        st.rerun()
                    except Exception as exc:
                        st.error(f"点赞失败：{exc}")
    else:
        st.caption("暂无留言，欢迎留下第一条反馈。")
