"""
心理咨询师考试背题系统 - 主入口
本地 C/S 版 (Streamlit 单机应用)
"""
import base64
import streamlit as st
import streamlit.components.v1 as components
import sys
import uuid
from pathlib import Path

# 将项目根目录加入路径
sys.path.insert(0, str(Path(__file__).resolve().parent))

# 仅首次加载时调用 set_page_config，避免每次 st.rerun() 触发 tab 标题闪烁
if "_app_initialized" not in st.session_state:
    st.set_page_config(
        page_title="心理咨询师考试背题系统",
        page_icon="📚",
        layout="centered",
        # auto：≤768px 自动收起（手机 / iPad 标准竖屏打开直接看到主页面），
        # ≥820px 保持展开（PC 与 iPad 横屏行为不变）。
        # 阈值 768px 为 2026-10-10 实测结论（1440/1280/1100/1024/992/960/900/860/820 → 展开；
        # 768/700/640/560/480 → 收起），且与 UA 无关（iPad 桌面级 UA 在 768px 同样收起）。
        initial_sidebar_state="auto",
    )
    st.session_state._app_initialized = True

# 将主内容区域做成“自适应 70% + 最大宽度上限”的布局，
# 这样在浏览器 100% 下也能保持比较舒适的阅读体验
CONTENT_WIDTH_RATIO = 0.72
MAX_CONTENT_WIDTH_PX = 1280
st.markdown(f"""
<style>
    .block-container {{
        max-width: min({MAX_CONTENT_WIDTH_PX}px, {CONTENT_WIDTH_RATIO * 100:.0f}vw) !important;
        width: min(100%, {MAX_CONTENT_WIDTH_PX}px);
        margin: 0 auto;
        /* 主内容区顶部留白：默认 6rem(=108px@18px根字号) 过大。
           2026-11-09 实测（1440×900）：侧栏首行标题文字顶端 = 64.8px。
           下面那条「隐藏空 style 容器」的规则去掉了 3 个 0 高度容器所占的 gap，
           主内容整体上移 18px，故最初补到 62px（首行文字落在 ~64.5px）—— 该值不够，见下。
           🩸 2026-11-10 用户反馈「右侧顶部遮挡一点文字/卡片边框」：Streamlit 的
           [data-testid="stHeader"] 是 position:absolute + z-index:999990 + **白底**，
           高度 = 3.75rem —— 本项目根字号 18px ⇒ **67.5px**（不是默认 16px 的 60px）。
           62px < 67.5px，首个元素（专项训练/巩固练习的首屏卡片，top=62）有 5.5px
           被白条盖住，卡片顶边框直接消失。故改为「头部高度 + 4px 余量」，
           用 rem 表达：根字号换成手机端的 16px 时头高同步变 60px，仍然对得上。 */
        padding-top: calc(3.75rem + 4px) !important;
        padding-left: clamp(0.75rem, 2vw, 1.25rem);
        padding-right: clamp(0.75rem, 2vw, 1.25rem);
    }}
    /* 主内容标题去掉 Streamlit 的 13.5px「锚点偏移」内边距。
       🩸 为什么不能用 :first-child 精确命中首个标题：主内容 stVerticalBlock 的前
       5 个 stElementContainer 是高度为 0 的注入容器（身份 Cookie 写入 iframe、
       云宿主净化脚本等），真正的标题排在第 6 个 → `:first-child` 永远不匹配。
       统一取消后：标题页与正文页的首行文字顶端同基线（差 14px 的问题消失），
       顺带让页内标题与上文的间距更紧凑。 */
    .block-container h1,
    .block-container h2,
    .block-container h3,
    .block-container h4 {{
        padding-top: 0 !important;
    }}
    /* 只含 <style> 的空容器不参与布局：它高度为 0，却仍占一个 flex gap（6.3px/个），
       把首行内容整体下推 —— 专项训练页有 4 个（app.py 3 个全局样式 + 页内按钮样式），
       实测首行比侧栏标题低 24px。:not(:has(p/h1..h4)) 保证带可见文字的同块不被误藏。 */
    .block-container [data-testid="stElementContainer"]:has(style):not(:has(p, h1, h2, h3, h4)) {{
        display: none !important;
    }}
    /* ============ 侧边栏整体布局（适配 Streamlit 1.57 DOM） ============ */
    /* 说明：不再强制 width，保留原生 300px 默认 + 拖拽记忆（localStorage sidebarWidth） */
    /* 说明：全局根字号 18px 会把 Streamlit 内部 rem 间距放大（1rem=18px），
       此处用固定 px 收紧头部/留白，避免顶部空隙与底部死区 */
    /* 头部：固定高度收起（默认 3.75rem 被 18px 根字号放大到 67.5px），去掉下方 1rem 空隙 */
    section[data-testid="stSidebar"][aria-expanded="true"] [data-testid="stSidebarHeader"] {{
        height: 46px !important;
        min-height: 46px !important;
        max-height: 46px !important;
        padding: 0 0.5rem !important;
        margin-bottom: 0 !important;
        align-items: center !important;
    }}
    /* 折叠按钮自身不再占用上下大 margin */
    section[data-testid="stSidebar"][aria-expanded="true"] [data-testid="stSidebarCollapseButton"] {{
        margin: 0 !important;
    }}
    /* 无 st.logo 时隐藏占位块，标题区更紧凑 */
    [data-testid="stLogoSpacer"] {{ display: none !important; }}
    /* ============ 隐藏 Streamlit Cloud 宿主注入的工具栏按钮 ============ */
    /* 右上角的「✏️ 编辑应用 / 🐙 GitHub 源码」不是本应用渲染的：社区云外壳通过
       hostToolbarItems 推给前端，落在 [data-testid="stToolbarActions"] 容器里，
       因此只能从 CSS 层面隐藏（与 bid-buddy-dev 的做法一致）。
       ⚠️ 不要整块隐藏 [data-testid="stToolbar"] —— 侧边栏折叠后出现的
       「展开侧边栏」按钮（stExpandSidebarButton）也在其中，会被一并隐藏。 */
    [data-testid="stToolbarActions"],
    [data-testid="stToolbarActionButton"] {{ display: none !important; }}
    /* header 固定顶部；stSidebarUserContent 单独滚动（内容超高不裁底、不滚动走头部） */
    [data-testid="stSidebarContent"] {{
        display: flex !important;
        flex-direction: column !important;
        overflow: hidden !important;
    }}
    [data-testid="stSidebarUserContent"] {{
        flex: 1 1 auto !important;
        min-height: 0 !important;
        display: flex !important;
        flex-direction: column !important;
        overflow-y: auto !important;
        overflow-x: hidden !important;
        scrollbar-width: thin !important;
        /* 原默认 padding-bottom 6rem(=108px) 是底部死区，收紧 */
        padding-bottom: 0.75rem !important;
    }}
    /* 1.57 实际结构：uc > 匿名div(st-emotion) > stVerticalBlock > 顶层元素
       逐层改为纵向 flex 并撑满高度，供最后一个块（账号容器）吸底 */
    [data-testid="stSidebarUserContent"] > div {{
        flex: 1 1 auto !important;
        min-height: 0 !important;
        display: flex !important;
        flex-direction: column !important;
    }}
    [data-testid="stSidebarUserContent"] > div > div[data-testid="stVerticalBlock"] {{
        flex: 1 1 auto !important;
        min-height: 0 !important;
        display: flex !important;
        flex-direction: column !important;
    }}
    /* 顶层元素不允许纵向压缩：空间不足时应滚动而非挤压内容 */
    [data-testid="stSidebarUserContent"] > div > div[data-testid="stVerticalBlock"] > * {{
        flex-shrink: 0 !important;
    }}
    /* 账号容器（顶层最后一个块）吸底：空间足够贴底，不足时随内容滚动
       overflow:hidden 用于裁掉「折叠 expander 隐藏内容」造成的幽灵滚动溢出（约5px） */
    [data-testid="stSidebarUserContent"] > div > div[data-testid="stVerticalBlock"] > :last-child {{
        margin-top: auto !important;
        overflow: hidden !important;
    }}
    /* 账号信息卡片 */
    .sx-user-card {{
        border: 1px solid rgba(148, 163, 184, 0.4) !important;
        border-radius: 0.7rem !important;
        padding: 0.55rem 0.75rem !important;
        background: linear-gradient(180deg, #f8fafc, #f1f5f9) !important;
        /* 底部留白拉大，避免与下方操作按钮边界相撞 */
        margin: 0.15rem 0 0.55rem !important;
        line-height: 1.5 !important;
    }}
    /* 卡片之后的按钮组补足上间距（与卡片 margin 叠加，双重保障） */
    [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.sx-user-card) {{
        margin-bottom: 0.3rem !important;
    }}
    /* 渐变色头像方块（首字母），借鉴 bid-buddy-dev */
    .sx-user-avatar {{
        display: inline-flex;
        width: 1.7rem; height: 1.7rem;
        border-radius: 8px;
        background: linear-gradient(135deg, #4f46e5, #8b5cf6);
        color: white;
        align-items: center;
        justify-content: center;
        font-weight: 700;
        font-size: 0.95rem;
        flex-shrink: 0;
    }}
    /* 副信息：user_id / 状态文案 */
    .sx-user-sub {{
        font-size: 0.74rem;
        color: #64748b;
        margin-top: 2px;
    }}
    /* KPI 网格：答题数 / 错题数（两列） */
    .sx-kpi-grid {{
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 0.45rem;
        margin: 0.4rem 0 0.55rem;
    }}
    .sx-kpi-box {{
        background: rgba(255, 255, 255, 0.7);
        border: 1px solid #dbe5f2;
        border-radius: 8px;
        padding: 0.4rem 0.55rem;
        text-align: center;
    }}
    .sx-kpi-label {{
        color: #64748b;
        font-size: 0.72rem;
        line-height: 1.2;
    }}
    .sx-kpi-value {{
        color: #1f2937;
        font-size: 1.05rem;
        font-weight: 700;
        line-height: 1.25;
        margin-top: 1px;
    }}
    /* ============ 侧边栏账号按钮：固定配色，不跟随主题/页面变化 ============ */
    /* 说明：不能用 st.markdown("<div class='...'>") 做包裹容器——Streamlit 每个元素独立渲染，
       那个 div 是封闭空元素，包不住后面的按钮。必须用真实存在的容器做作用域：[data-testid="stSidebar"]。
       选择器用后代（不带 >），因为 button 外面还套了一层 wrapper 组件。
       specificity (0,2,1) 高于专项训练红色 CSS 的 (0,1,2)，可稳定压制。 */
    [data-testid="stSidebar"] [data-testid="stButton"] button {{
        background: #ffffff !important;
        background-image: none !important;
        color: #0f172a !important;
        border: 1px solid rgba(148, 163, 184, 0.4) !important;
        box-shadow: none !important;
    }}
    [data-testid="stSidebar"] [data-testid="stButton"] button:hover {{
        background: #f1f5f9 !important;
        background-image: none !important;
        color: #0f172a !important;
        border-color: rgba(100, 116, 139, 0.5) !important;
    }}
    /* 「确认解绑」是 primary，但故意不做主题色高亮，仍用中性灰蓝（避免破坏整体协调） */
    [data-testid="stSidebar"] [data-testid="stButton"] button[data-testid="baseButton-primary"] {{
        background: linear-gradient(135deg, #475569, #334155) !important;
        background-image: linear-gradient(135deg, #475569, #334155) !important;
        color: #ffffff !important;
        border: 1px solid transparent !important;
    }}
    [data-testid="stSidebar"] [data-testid="stButton"] button[data-testid="baseButton-primary"]:hover {{
        background: linear-gradient(135deg, #334155, #1e293b) !important;
        background-image: linear-gradient(135deg, #334155, #1e293b) !important;
    }}

    /* 账号操作按钮组：两列等宽 */
    .sx-action-row {{
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 0.4rem;
        margin: 0.35rem 0;
    }}
    /* 解绑二次确认区 */
    .sx-unbind-confirm {{
        background: #fff7ed;
        border: 1px solid #fed7aa;
        border-radius: 8px;
        padding: 0.45rem 0.55rem;
        margin: 0.3rem 0 0.4rem;
        font-size: 0.78rem;
        color: #9a3412;
    }}
    /* 表单弹窗：缩小 padding、紧凑 */
    [data-testid="stSidebar"] [data-testid="stExpander"] details {{
        border: 1px solid #dbe5f2 !important;
        border-radius: 10px !important;
        background: rgba(255, 255, 255, 0.55) !important;
    }}
    [data-testid="stSidebar"] [data-testid="stExpander"] summary {{
        font-weight: 600 !important;
        font-size: 0.92rem !important;
    }}
    /* 底部版本号居中 */
    .sx-footer {{
        text-align: center;
        color: #94a3b8;
        font-size: 0.75rem;
        margin-top: 0.5rem;
        letter-spacing: 0.02em;
    }}
    /* sidebar 内的 text_input / password_input 字号略缩 */
    [data-testid="stSidebar"] input[type="text"],
    [data-testid="stSidebar"] input[type="password"] {{
        font-size: 0.88rem !important;
    }}
    /* sidebar 内 form_submit_button 紧凑 */
    [data-testid="stSidebar"] [data-testid="stFormSubmitButton"] button {{
        min-height: 2.2rem !important;
        font-size: 0.88rem !important;
    }}
    /* 账号面板按钮：单行显示，去掉换行（中文+emoji 容易撑爆容器宽度） */
    [data-testid="stSidebar"] button[kind="secondary"],
    [data-testid="stSidebar"] button[kind="primary"] {{
        white-space: nowrap !important;
        padding-left: 0.4rem !important;
        padding-right: 0.4rem !important;
        font-size: 0.86rem !important;
    }}
    /* 侧边栏内导航 radio 紧凑化 */
    [data-testid="stSidebarUserContent"] div[data-testid="stRadio"] label {{
        padding: 0.18rem 0.2rem !important;
    }}
    /* 侧边栏标题紧凑：单行不换行（默认 H2 在 300px 宽下会折两行） */
    [data-testid="stSidebarUserContent"] h2 {{
        font-size: 0.95rem !important;
        line-height: 1.3 !important;
        margin: 0.1rem 0 0.3rem !important;
        white-space: nowrap !important;
        overflow: hidden !important;
        text-overflow: ellipsis !important;
    }}
    /* 侧边栏内 hr 缩小间距 */
    [data-testid="stSidebarUserContent"] hr {{
        margin: 0.35rem 0 !important;
    }}
    /* 侧边栏 widget 标签字号 */
    [data-testid="stSidebarUserContent"] [data-testid="stWidgetLabel"] {{
        font-size: 0.92rem !important;
    }}
    /* 题库选择(selectbox)：与上方分割线、下方下拉列表的间距适当放宽 */
    [data-testid="stSidebarUserContent"] .stSelectbox {{
        margin-top: 0.5rem !important;
        margin-bottom: 0.42rem !important;
    }}
    [data-testid="stSidebarUserContent"] .stSelectbox [data-testid="stWidgetLabel"] {{
        margin-bottom: 0.45rem !important;
    }}

    /* 统一按钮间距与圆角 */
    div[data-testid="stButton"] button {{
        border-radius: 0.7rem !important;
        padding: 0.45rem 0.9rem !important;
        margin: 0.15rem 0 !important;
    }}

    /* 统一标题、正文、选项、答案区的排版 */
    h1, h2, h3, h4, h5, h6 {{
        line-height: 1.25 !important;
        margin-top: 0.25rem !important;
        margin-bottom: 0.45rem !important;
        letter-spacing: 0.01em !important;
    }}
    p, li, .stMarkdown {{
        line-height: 1.6 !important;
        font-size: 1rem !important;
    }}
    .stTextInput > div > div > input,
    .stTextArea > div > textarea,
    .stSelectbox > div > div {{
        font-size: 0.98rem !important;
    }}
    .stRadio > label,
    .stCheckbox > label,
    .stSelectbox label,
    .stTextInput label,
    .stTextArea label {{
        font-size: 0.98rem !important;
        line-height: 1.5 !important;
    }}
    .stAlert, .stSuccess, .stWarning, .stError, .stInfo {{
        font-size: 0.96rem !important;
        line-height: 1.55 !important;
    }}

    /* 题目选项区更清晰 */
    div[data-testid="stRadio"] label,
    div[data-testid="stCheckbox"] label {{
        font-size: 1rem !important;
        line-height: 1.6 !important;
        padding: 0.2rem 0 !important;
    }}

    /* 答案区强调 */
    .answer-highlight {{
        background: #f1f8e9 !important;
        border-left: 4px solid #2e7d32 !important;
        border-radius: 0.6rem !important;
        padding: 0.75rem 0.9rem !important;
        margin: 0.35rem 0 0.6rem !important;
        line-height: 1.6 !important;
    }}

    /* 统一卡片/容器间距 */
    div[data-testid="stVerticalBlockBorderWrapper"] {{
        border-radius: 0.8rem !important;
        padding: 0.8rem 0.95rem !important;
        margin-bottom: 0.6rem !important;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06) !important;
    }}

    /* 让垂直/水平块之间的间距更自然 */
    div[data-testid="stVerticalBlock"] {{
        gap: 0.35rem !important;
    }}
    div[data-testid="stHorizontalBlock"] {{
        gap: 0.35rem !important;
    }}

    /* 表格更好看 */
    div[data-testid="stDataFrame"] {{
        border-radius: 0.7rem !important;
        overflow: hidden !important;
        border: 1px solid rgba(0, 0, 0, 0.08) !important;
    }}
    div[data-testid="stDataFrame"] .dataframe {{
        font-size: 0.95rem !important;
    }}

    /* 题目区域更像考试系统界面 */
    .question-card {{
        background: linear-gradient(180deg, #ffffff 0%, #fafcff 100%) !important;
        border: 1px solid #e5eaf2 !important;
        border-left: 4px solid #2563eb !important;
        border-radius: 0.95rem !important;
        padding: 1rem 1.1rem !important;
        margin: 0.6rem 0 0.9rem !important;
        box-shadow: 0 2px 8px rgba(37, 99, 235, 0.06) !important;
    }}
    .question-title {{
        font-size: 1.08rem !important;
        font-weight: 700 !important;
        color: #172033 !important;
        line-height: 1.6 !important;
        margin-bottom: 0.45rem !important;
    }}
    .question-meta {{
        display: inline-block !important;
        background: #eef4ff !important;
        color: #2453c5 !important;
        border-radius: 999px !important;
        padding: 0.22rem 0.65rem !important;
        font-size: 0.9rem !important;
        font-weight: 600 !important;
        margin-bottom: 0.6rem !important;
    }}
    .option-item {{
        border: 1px solid #e7ebf0 !important;
        border-radius: 0.7rem !important;
        padding: 0.6rem 0.75rem !important;
        margin: 0.35rem 0 !important;
        background: #ffffff !important;
        transition: all 0.2s ease !important;
    }}
    .option-item:hover {{
        border-color: #93b9ff !important;
        box-shadow: 0 1px 4px rgba(37, 99, 235, 0.08) !important;
    }}
    .answer-box {{
        background: #f6fbf3 !important;
        border: 1px solid #d9ebd3 !important;
        border-left: 4px solid #2f8f3f !important;
        border-radius: 0.8rem !important;
        padding: 0.8rem 0.95rem !important;
        margin-top: 0.7rem !important;
        line-height: 1.6 !important;
    }}

    .question-index {{
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        min-width: 3.2rem !important;
        height: 3.2rem !important;
        border-radius: 50% !important;
        background: linear-gradient(135deg, #2563eb, #3b82f6) !important;
        color: #ffffff !important;
        font-weight: 700 !important;
        box-shadow: 0 4px 12px rgba(37, 99, 235, 0.18) !important;
        margin-right: 0.9rem !important;
        font-size: 1rem !important;
    }}

    .question-meta-tag {{
        font-size: 0.9rem !important;
        font-weight: 600 !important;
        color: #ffffff !important;
        background: #1d4ed8 !important;
        border-radius: 999px !important;
        padding: 0.28rem 0.65rem !important;
        margin-left: 0.5rem !important;
    }}

    .question-nav-bar {{
        display: flex !important;
        gap: 0.7rem !important;
        align-items: center !important;
        justify-content: space-between !important;
        margin: 1rem 0 0.7rem !important;
        padding: 0.85rem 0.95rem !important;
        border-radius: 0.85rem !important;
        background: #f8fafc !important;
        border: 1px solid rgba(148, 163, 184, 0.25) !important;
    }}

    .question-nav-button {{
        border-radius: 0.85rem !important;
        padding: 0.68rem 1rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.01em !important;
        transition: transform 0.15s ease, box-shadow 0.15s ease !important;
    }}
    .question-nav-button:hover {{
        transform: translateY(-1px) !important;
        box-shadow: 0 6px 18px rgba(37, 99, 235, 0.14) !important;
    }}

    .question-status-chip {{
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        border-radius: 999px !important;
        padding: 0.25rem 0.7rem !important;
        font-size: 0.88rem !important;
        font-weight: 700 !important;
    }}

    .status-correct {{
        background: #dcfce7 !important;
        color: #166534 !important;
        border: 1px solid #86efac !important;
    }}
    .status-wrong {{
        background: #fee2e2 !important;
        color: #991b1b !important;
        border: 1px solid #fecaca !important;
    }}
    .status-unanswered {{
        background: #e2e8f0 !important;
        color: #1e293b !important;
        border: 1px solid #cbd5e1 !important;
    }}

    /* 答题卡导航按钮高亮 */
    .question-card + .question-nav-bar {{
        margin-top: 0.9rem !important;
    }}
    .question-card {{
        margin-bottom: 1rem !important;
    }}

    /* 主区按钮美化（Streamlit 1.57 button container 实际是 div[data-testid="stButton"]，
       这里用 class 选择器 div.stButton 是历史遗留错误选择器，本来就一直未生效。
       保持原状，不动 selector，避免引入意外样式变化。） */
    div.stButton > button {{
        border-radius: 0.85rem !important;
        padding: 0.75rem 1rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.01em !important;
        transition: transform 0.16s ease, box-shadow 0.16s ease, background 0.16s ease !important;
    }}
    div.stButton > button:hover {{
        transform: translateY(-1px) !important;
        box-shadow: 0 6px 18px rgba(37, 99, 235, 0.14) !important;
    }}
    div.stButton > button:disabled {{
        opacity: 0.65 !important;
        cursor: not-allowed !important;
    }}

    div.stButton > button[type="primary"] {{
        background: linear-gradient(135deg, #2563eb, #3b82f6) !important;
        color: #ffffff !important;
        border-color: transparent !important;
        box-shadow: 0 8px 20px rgba(37, 99, 235, 0.18) !important;
    }}
    div.stButton > button[type="secondary"] {{
        background: #f8fafc !important;
        color: #0f172a !important;
        border: 1px solid rgba(148, 163, 184, 0.35) !important;
    }}
    div.stButton > button[type="secondary"]:hover {{
        background: #eff6ff !important;
    }}

    .question-nav-bar button {{
        border-radius: 0.85rem !important;
    }}

    @media (max-width: 1200px) {{
        .block-container {{
            max-width: 92vw !important;
            width: 92vw;
        }}
    }}
    @media (max-width: 900px) {{
        .block-container {{
            max-width: 100% !important;
            width: 100%;
            padding-left: 0.5rem;
            padding-right: 0.5rem;
        }}
        /* 注：侧边栏的「展开态占满全宽」规则**不在这里**，已下移到 ≤640px 块。
           阈值若用 900px 会把 iPad 竖屏（CSS 视口 768 / 810 / 820 / 834px）一起卷进来；
           而 iPad Safari 从 iOS 13 起上报桌面级 UA（Macintosh; Intel Mac OS X），
           Streamlit 因此判它非移动端、不自动收起侧边栏，配合 initial_sidebar_state="expanded"
           → 侧边栏展开态占满 100% 宽、主内容区被挤成 0 宽，打开就是满屏左侧栏。
           （2026-10-10 实测复现：768×1024 下 sidebarWidth=768 / mainWidth=0） */
    }}
    /* ============ 手机竖屏（≤640px）：触控优化，PC/平板完全不受影响 ============ */
    @media (max-width: 640px) {{
        /* 手机抽屉：**故意不设宽度**，保留 Streamlit 原生 300px
           （原生 min-width:200px / max-width: min(600px, 90vw)）。
           展开后是「窄覆盖层」——右侧露出主内容，与 WordStyle/bid-buddy-pub 的
           移动端侧边栏形态一致（实测 360/390/430px 下均为 300px）。
           🩸 不要在这里写 width/min-width/max-width: 100% —— 那会把它撑成全宽，
           主内容被完全遮住（v2.9.4 曾如此，2026-10-10 按用户意见移除）。 */
        /* 底部导航条：390px 宽下"上一题/状态chip/下一题"挤压时自动折行 */
        .question-nav-bar {{
            flex-wrap: wrap !important;
            gap: 0.5rem !important;
        }}
        /* 触控目标 ≥44px（Apple HIG / Material 规范）。两种选择器兼顾 1.57 的
           button 容器写法；答题卡网格内的格子不在此列 —— answer_card.py 在
           ≤640px 单独放宽到 32px，且其选择器特异性更高、注入更晚，稳赢。 */
        div.stButton > button,
        div[data-testid="stButton"] > button {{
            min-height: 44px !important;
        }}
        .question-nav-button {{
            min-height: 44px !important;
        }}
        /* ---- 答题导航行（上一题 / 下一题 / 保存 / 提交）折成 2×2 ----
           该行是 st.columns([1,1,1,1])，390px 下每列仅 89px，
           会把按钮文字折成 3~4 行、"📤 提交所有答案"行高撑到 103px。
           用 :has 命中这一行（含 nav_prev），并用 :not(:has(答题卡)) 排除外层
           "题目区 + 答题卡"那一行，避免误改答题区布局。 */
        [data-testid="stHorizontalBlock"]:has([class*="st-key-nav_prev"]):not(:has([class*="st-key-answer_card_side"])) {{
            flex-wrap: wrap !important;
            gap: 0.5rem !important;
        }}
        [data-testid="stHorizontalBlock"]:has([class*="st-key-nav_prev"]):not(:has([class*="st-key-answer_card_side"])) > [data-testid="stColumn"] {{
            flex: 0 0 calc(50% - 0.25rem) !important;
            width: calc(50% - 0.25rem) !important;
            min-width: 0 !important;
            max-width: calc(50% - 0.25rem) !important;
        }}
        /* ---- 题型行（题型·板块 / 不确定 / 标记）折两行 ----
           该行是 st.columns([5, 2.5, 2.5])，第 2 列在 390px 下仅约 93px，
           装不下「不确定」开关（复选框 + 3 字）→ 文字被挤成竖排。
           改为：第 1 列（题型+板块）独占一行，后两列各占一半。
           四个答题页（专项训练/巩固练习/模拟考试/错题本）的题型行结构完全一致，
           故用 _mark_ 通配一次覆盖。 */
        [data-testid="stHorizontalBlock"]:has([class*="_mark_"]):not(:has([class*="st-key-answer_card_side"])) {{
            flex-wrap: wrap !important;
            gap: 0.4rem !important;
        }}
        [data-testid="stHorizontalBlock"]:has([class*="_mark_"]):not(:has([class*="st-key-answer_card_side"])) > [data-testid="stColumn"]:first-child {{
            flex: 0 0 100% !important;
            width: 100% !important;
            max-width: 100% !important;
        }}
        [data-testid="stHorizontalBlock"]:has([class*="_mark_"]):not(:has([class*="st-key-answer_card_side"])) > [data-testid="stColumn"]:not(:first-child) {{
            flex: 1 1 0 !important;
            min-width: 0 !important;
            max-width: calc(50% - 0.2rem) !important;
        }}
    }}
    /* 隐藏 Streamlit 默认多页面导航（放首块 CSS 尽早生效，配合 config.toml 双重保险） */
    [data-testid="stSidebarNav"] {{ display: none !important; }}
    [data-testid="stSidebarNavItems"] {{ display: none !important; }}
    [data-testid="stSidebarNavSeparator"] {{ display: none !important; }}
    /* 隐藏「身份 Cookie 写入」用的 0 高度组件容器：iframe 高度为 0，但作为 flex 子项
       仍会占用一个 gap（约 6px）→ 用 display:none 彻底消除，不占布局也不留空隙。
       ⚠️ display:none 的 iframe 仍会加载并执行内部脚本（已端到端复验 cookie 照常写入）。 */
    [data-testid="stElementContainer"]:has(> iframe[title="st.iframe"]) {{ display: none !important; }}
    /* 案例背景正文统一字号（v2.9.21）：比正文 18px 大一号 = 20px。
       4 个答题页 + 错题本 TOP20 + 成绩报告/考试记录回顾共 11 处渲染点
       统一挂 .sx-case-bg，字号只在这里定义一处，避免各处再散落写 px。 */
    .sx-case-bg {{ font-size: 1.111rem !important; line-height: 1.8; }}
</style>
""", unsafe_allow_html=True)

# 隐藏社区云外壳右下角的「Manage app」入口。
# 它由外壳文档渲染（在应用 iframe 之外），CSS 碰不到，只能注入脚本跨文档隐藏。
# 每个会话只注入一次：脚本自带 MutationObserver，外壳重渲染时会自动再次隐藏。
# ⚠️ 该入口本来就只对「已登录 Community Cloud 的开发者」显示，普通访客看不到；
#    这里主要是让自己平时使用时界面干净（与「✏️/GitHub」图标一并隐藏）。
if "_cloud_chrome_hidden" not in st.session_state:
    try:
        from utils.cloud_chrome import hide_manage_app
        hide_manage_app()
    except Exception:
        pass
    st.session_state._cloud_chrome_hidden = True

# 初始化 session_state
from utils.data_manager import load_config, save_config, load_questions, get_available_exam_types, DEFAULT_EXAM_TYPE, invalidate_rerun_cache, get_questions_version, set_current_user, set_public_only
from utils.account_manager import (
    generate_device_fingerprint, get_or_create_user, ensure_admin, is_admin,
    is_admin_password_default, ROLE_ADMIN, AccountManager,
    # 身份持久化令牌（Cookie 承载）：修复指纹漂移 / 会话回收导致的身份丢失
    sign_user_id, verify_user_token, device_bound_user_id, bind_device_if_absent,
    IDENTITY_COOKIE_NAME, IDENTITY_TOKEN_PARAM,
    # 身份 v2（浏览器持久化随机 ID）：指纹不再随 User-Agent 漂移
    new_bid, is_valid_bid, fingerprint_from_bid, claim_legacy_identity,
    identity_cookies_script, IDENTITY_BID_COOKIE_NAME,
    IDENTITY_MODE, IDENTITY_MODE_V1,
)
from utils.answer_card import CARD_CSS

# 答题卡右栏样式（模拟考试/专项训练/巩固练习/错题本 共用一套，收在一处避免各页重复注入）
st.markdown(CARD_CSS, unsafe_allow_html=True)

# 每次 rerun 开始时清除数据缓存，确保使用最新数据
invalidate_rerun_cache()

# ============================
# 多用户身份识别（设备指纹 → 用户；单库内按 user_id 隔离）
# 首次访问：自动生成指纹 → 创建用户 → 直接看到公共题库（不再复制题库文件）
# 再次访问：同一浏览器指纹不变 → 自动识别同一用户（稳定绑定）
# ============================

def _identity_token_from_cookie():
    """读浏览器 Cookie 里的身份令牌；读不到 / 环境不支持则返回 None。"""
    try:
        return (st.context.cookies or {}).get(IDENTITY_COOKIE_NAME)
    except Exception:
        return None


def _identity_bid_from_cookie():
    """读浏览器 Cookie 里的持久化随机 ID（bid）；读不到 / 不合法则返回 None。"""
    try:
        raw = (st.context.cookies or {}).get(IDENTITY_BID_COOKIE_NAME)
    except Exception:
        return None
    return raw if is_valid_bid(raw) else None


def _fallback_fingerprint():
    """取不到 User-Agent 时的兜底指纹：**会话级随机盐**。

    ⚠️ 绝不能再退回 md5("unknown-device") —— 那会让所有取不到 UA 的访问
    共用同一行 users（v1 的"共用桶"缺陷，与 bid-buddy-dev 同源）。
    """
    salt = st.session_state.get("_identity_salt")
    if not salt:
        salt = uuid.uuid4().hex
        st.session_state._identity_salt = salt
    return generate_device_fingerprint(f"fallback|{salt}")


def _clear_url_identity_param():
    """把历史遗留的 `?u=` 身份令牌从地址栏清掉（身份已改由 Cookie 承载）。

    老链接 / 老书签仍会被**读取一次**（见 _resolve_current_user），恢复身份后立即清除，
    避免身份凭证继续留在地址栏、浏览器历史与分享链接里。
    """
    try:
        if IDENTITY_TOKEN_PARAM in st.query_params:
            del st.query_params[IDENTITY_TOKEN_PARAM]
    except Exception:
        pass


def _sync_identity_cookie():
    """把「身份令牌 + 浏览器持久化 ID(bid)」写进 Cookie（**不再往地址栏写任何东西**）。

    与 _resolve_current_user 配合：解析身份 → 回写 Cookie，这样「刷新 / 断线重连 /
    浏览器会话被回收」都能恢复到同一身份，且**不依赖指纹稳定性**。

    2026-10-26 身份 v2（对齐 bid-buddy-dev 的 IDENTITY v2），两点变化：
      1. 多写一个 `exmsys_bid`（浏览器持久化随机 ID）。令牌管"你是谁"，bid 管
         "你是哪台浏览器" —— 令牌丢了（被清/隐私模式）还能靠 bid 找回同一身份。
      2. **有效期改为滑动续期**。浏览器对 cookie 有效期有 **400 天上限**
         （Chrome / Edge / Firefox 皆如此），而 max-age 只在**写入那一刻**开始计时，
         不会因"用户又来了一次"而自动延长 —— 不续期的话，天天用的用户也会在第
         400 天突然变成新用户。所以**每个新会话都重写一次**。

    去重粒度是「每会话一次」（不是每帧一次），避免每帧多一个隐藏 iframe。
    """
    if st.session_state.get("_cookie_synced"):
        return
    try:
        token = sign_user_id(st.session_state.get("_user_id"))
    except Exception:
        token = None
    bid = st.session_state.get("_identity_bid")
    script = identity_cookies_script(token, bid)
    if not script:
        return
    try:
        # height=0 的隐藏组件：其 iframe 与主页面**同源**，document.cookie 才写得到本站点
        # （2026-10-11 实测：写入后刷新页面，服务端 st.context.cookies 能读到该值）
        components.html(script, height=0)
        st.session_state._cookie_synced = True
    except Exception:
        pass


def _restore_login_session_to_state():
    """每个新会话只查一次服务端登录态，并按结果切换当前身份。

    对齐 bid-buddy-dev：Streamlit 的 session_state 只活在当前 WebSocket，
    刷新/新标签会清空；服务端 user_login_sessions 负责记住「这台设备当前登录的是谁」。
    """
    if st.session_state.get("_login_session_checked", False):
        return None
    st.session_state._login_session_checked = True

    fp = st.session_state.get("_device_fp", "")
    mgr = AccountManager()
    sess = mgr.get_login_session(fp) if fp else {}
    uid = sess.get("user_id") if sess else ""
    if not uid:
        # 会话过期 / 已退出但设备仍指向账号 → 退回游客，避免绕过 7 天有效期。
        current_uid = st.session_state.get("_user_id") or device_bound_user_id(fp) or ""
        current_account = mgr.get_account_for_user_id(current_uid)
        if current_account and current_account.get("username"):
            _ok_out, _msg_out, guest_uid = mgr.logout_account(fp)
            if _ok_out and guest_uid:
                st.session_state._user_id = guest_uid
                st.session_state._role = "user"
                st.session_state.pop("_current_username", None)
                st.session_state.pop("_current_user_bound_fp", None)
        return None

    account = mgr.get_account_for_user_id(uid)
    if not account or not account.get("username"):
        # 账号已被解绑/删除，残留登录态立即失效
        mgr.clear_login_session(fp)
        return None

    bound_uid = device_bound_user_id(fp)
    if bound_uid and bound_uid != uid:
        bound_account = mgr.get_account_for_user_id(bound_uid)
        if bound_account and bound_account.get("username"):
            # 设备已被重新绑定到别的账号，旧登录态不允许抢回身份
            mgr.clear_login_session(fp)
            return None
        # 设备当前只是刚建出的游客身份 → 由服务端登录态接管
        mgr._dao.bind_device(fp, uid)
    elif not bound_uid:
        bind_device_if_absent(fp, uid)

    st.session_state._user_id = uid
    st.session_state._role = ROLE_ADMIN if is_admin(uid) else "user"
    st.session_state._current_username = account["username"]
    st.session_state._current_user_bound_fp = account.get("bound_device") or fp
    return sess


def _identity_token_allowed(token_uid: str, fingerprint: str) -> bool:
    """签名令牌指向账号时，仍必须有有效服务端登录态。

    防止退出登录 / 7 天会话过期后，残留的长期身份 Cookie 把账号重新登回去。
    游客身份仍只用签名令牌，不走账号会话表。
    """
    if not token_uid:
        return False
    try:
        acct = AccountManager().get_account_for_user_id(token_uid)
        if not acct or not acct.get("username"):
            return True
        sess = AccountManager().get_login_session(fingerprint) if fingerprint else {}
        return bool(sess and sess.get("user_id") == token_uid)
    except Exception:
        return False


def _resolve_current_user():
    """解析设备指纹并绑定/创建当前用户。全系统共用一个库，隔离靠 user_id。

    ⚠️ 2026-09-14 关键修复：本函数**每一帧都会执行路由同步**，不再因为
    session 里已有 _user_id 就整体跳过。

    原因：data_manager 的 _current_user_id 是**模块级全局变量**，
      (a) 会被其他 session（多标签页/多浏览器，同进程共享）覆盖；
      (b) 代码热重载时会被重置为 None；
    而旧逻辑 "_user_id 已存在 → 直接 return" 会跳过 set_current_user，
    于是后续所有读库都落到「无用户」上下文 → 页面报"题库为空"。

    现在拆成三段：
      1) 身份解析 —— 仅首次执行。优先级链（2026-10-26 起为三层）：
         **① 身份令牌（Cookie 承载，服务端签名）→ ② 浏览器持久化 ID（bid）
         → ③ UA 设备指纹兜底**；
      2) 数据路由同步 —— 每帧无条件执行（set_current_user 已幂等，无额外开销）；
      3) 回写 Cookie + 清除地址栏遗留令牌 —— 每帧无条件执行（均幂等）。

    为什么令牌与 bid 都排在 UA 指纹前面：
      · UA 指纹 = md5(User-Agent|Sec-CH-UA-Platform)，浏览器自动升级 / Client Hints
        策略变化就会漂移。线上实证（2026-10-26）：主账号一个月内累计 **8 个不同指纹**，
        并在 users 表留下 11 个零业务数据的空壳用户。
      · 令牌由服务端签名、bid 是随机 UUID，两者**都不随 UA 变化**；
      · 令牌还能防定向冒充（签名 + 校验用户存在 → 拿不到签名就造不出管理员令牌），
        bid 负责"令牌也没了（被清 / 隐私模式）"时的兜底。
    存 Cookie 而非 URL：不出现在地址栏 / 分享链接 / 浏览器历史里（分享链接≠分享身份）。
    """
    if "_user_id" not in st.session_state:
        try:
            headers = st.context.headers
            ua = headers.get("User-Agent", "") or ""
            platform = (headers.get("Sec-CH-UA-Platform", "")
                        or headers.get("sec-ch-ua-platform", "") or "")
        except Exception:
            ua, platform = "", ""
        raw_ua = f"{ua}|{platform}".strip("|")

        # ---- ① 身份主键：浏览器持久化随机 ID（bid）优先，UA 指纹兜底 ----
        # v2：有 bid → 指纹 = md5("exs2|"+bid)，与 UA 解耦，浏览器升级也不变；
        #     无 bid（首次访问 / 浏览器清了 cookie）→ 本次仍按 v1 UA 指纹跑完
        #     （保证老用户本次不丢数据），同时把新 bid 写进 Cookie，
        #     下一次访问即切到 v2 并完成历史账号认领。
        _fresh_bid = None
        if IDENTITY_MODE == IDENTITY_MODE_V1:
            _bid = None                     # 紧急回滚档：完全回到旧行为
        else:
            _bid = _identity_bid_from_cookie()
        if _bid:
            fingerprint = fingerprint_from_bid(_bid)
            st.session_state._identity_bid = _bid
        else:
            fingerprint = (generate_device_fingerprint(raw_ua) if raw_ua
                           else _fallback_fingerprint())
            # 新 bid 也要存进 session：本会话后续帧与 Cookie 回写都要用它
            _fresh_bid = new_bid()
            st.session_state._identity_bid = _fresh_bid
        # 设备指纹始终记录：绑定/解绑设备、账号面板都要用（与身份决定解耦）
        st.session_state._device_fp = fingerprint

        # ---- ① 身份令牌优先：Cookie 为主；URL `?u=` 仅作历史链接兼容（用后即清）----
        # 条件：签名有效 + 用户存在 + 未占用「已绑定其他账号」的设备
        _token_uid = verify_user_token(_identity_token_from_cookie())
        if not _token_uid:
            _url_token = None
            try:
                _url_token = st.query_params.get(IDENTITY_TOKEN_PARAM)
            except Exception:
                _url_token = None
            _token_uid = verify_user_token(_url_token)
        _bound_uid = device_bound_user_id(fingerprint)
        # 注意用 `not _bound_uid`：device_bound_user_id 已把「未登记」归一为 None，
        # 但不能写成 `is None` —— DAO 层未命中返回空串，历史上因此漏判过。
        if (_token_uid and (not _bound_uid or _bound_uid == _token_uid)
                and _identity_token_allowed(_token_uid, fingerprint)):
            st.session_state._user_id = _token_uid
            st.session_state._role = ROLE_ADMIN if is_admin(_token_uid) else "user"
            # 设备指纹未登记（全新设备 / 浏览器升级导致指纹漂移）→ 顺手登记到该身份，
            # 这样下次即使没有令牌（从收藏夹打开、手动输入域名）也能命中同一身份，
            # 彻底止血"指纹一变就换号 → 昨天的答题记录不见了"。
            # 已登记到别的账号时保持不动 —— 避免点击别人的链接就把自己的设备改绑。
            if not _bound_uid:
                try:
                    bind_device_if_absent(fingerprint, _token_uid)
                except Exception:
                    pass
        else:
            # ---- ② 无令牌 / 令牌不可用 → 按当前指纹识别（先认领，再决定是否建号）----
            # 历史账号认领（详见 utils/account_manager.claim_legacy_identity）：
            #   首次带着 bid 访问时，v2 指纹在库里必然没登记过 → 先把它挂到本次 UA 的
            #   v1 指纹所指向的老 user_id 上。不做这步就会按 v2 指纹派生新号 → 丢数据。
            if _bid and (not _bound_uid):
                try:
                    claim_legacy_identity(fingerprint, raw_ua)
                except Exception:
                    pass
            user = get_or_create_user(fingerprint, raw_ua)
            st.session_state._user_id = user["user_id"]
            st.session_state._role = user.get("role") or "user"

        # ---- ②b 服务端登录保持：刷新/新标签后恢复到该设备当前登录的账号 ----
        # 必须在 bid 指纹登记前恢复，确保新 bid 也绑定到真正的登录账号。
        _restore_login_session_to_state()

        # ---- ③ 本次刚拿到新 bid → 立刻把 v2 指纹登记到当前身份 ----
        # 为什么必须「现绑」而不是等下次：
        #   下次带 bid 进来时，UA 很可能已经变了（浏览器刚自动升级），
        #   那时再用 v1 指纹去认领，查到的只会是空 → 又换号。
        #   现在就把 fp_v2 绑到当前 user_id，下次访问直接命中 fp_v2，
        #   **与 UA 变没变、令牌还在不在都无关** —— 这是根治「UA 一升就换号」的关键一步。
        #   本会话的 _device_fp 仍是本次算出的指纹（本次行为不变）。
        if _fresh_bid:
            try:
                bind_device_if_absent(fingerprint_from_bid(_fresh_bid),
                                      st.session_state._user_id)
            except Exception:
                pass
        # 首次进入/切换用户：强制重载可见题库与配置
        for key in ["questions", "config", "_cache_available_exams",
                    "_db_questions_version", "_data_version", "_mnemonic_data"]:
            st.session_state.pop(key, None)

    # 每帧同步数据路由（幂等）：修复跨 session 全局变量污染 / 热重载丢路由
    set_current_user(st.session_state._user_id)
    # 每帧回写身份 Cookie（幂等，且只在需要时渲染一次写入组件）
    _sync_identity_cookie()
    # 每帧清掉地址栏里历史遗留的 ?u= 令牌（幂等）
    _clear_url_identity_param()


_resolve_current_user()

# 启动引导：确保存在初始管理员账号（username=admin / 初始密码 admin）
# 幂等且廉价（一条 SELECT），每个 session 只做一次。
if not st.session_state.get("_admin_checked"):
    try:
        ensure_admin()
    except Exception:
        pass
    st.session_state._admin_checked = True

# 身份可能被「登录/绑定/解绑」改动过，每帧按 user_id 校正一次角色
_cur_role = st.session_state.get("_role")
if _cur_role is None:
    _cur_role = ROLE_ADMIN if is_admin(st.session_state._user_id) else "user"
    st.session_state._role = _cur_role
IS_ADMIN = (_cur_role == ROLE_ADMIN)

# ---- 账号绑定状态：游客（未绑定账号）只读公共题库 ----
# 判定口径：当前设备指纹能反查到一个**有用户名**的账号 = 已绑定用户。
# 只按 user_id 存在与否不够——每个游客首次访问都会自动建一条无 username 的 user 记录。
_acct_mgr = AccountManager()
# 优先按「当前 user_id 是否对应账号」判定——测试/令牌恢复时可能还没写 _device_fp；
# 只有当前身份是游客时，才按设备指纹兜底查一次（防止用户切走后设备仍留旧绑定）。
_bound_acct_early = _acct_mgr.get_account_for_user_id(
    st.session_state.get("_user_id", "") or "")
if not (_bound_acct_early and _bound_acct_early.get("username")):
    _bound_uid_early = device_bound_user_id(st.session_state.get("_device_fp", ""))
    _bound_acct_early = (_acct_mgr.get_account_for_user_id(_bound_uid_early)
                         if _bound_uid_early else None)
IS_BOUND_USER = bool(_bound_acct_early and _bound_acct_early.get("username"))
if IS_BOUND_USER and not st.session_state.get("_current_username"):
    # 令牌登录的新设备：_resolve_current_user 已把设备登记到该账号，这里回填显示名
    st.session_state._current_username = _bound_acct_early["username"]
    st.session_state._current_user_bound_fp = st.session_state.get("_device_fp", "")
# 游客题目可见性收窄到公共题库；答题记录仍按真实 user_id 隔离，不受影响。
set_public_only(not IS_BOUND_USER)

# 检测题库数据版本号是否变更（仅在 save_questions 导入/替换题库时递增），
# 答题过程中的自动保存、统计更新等不会触发，避免页面答题中途被刷出
_db_version = get_questions_version()
if "_db_questions_version" not in st.session_state or st.session_state._db_questions_version != _db_version:
    st.session_state._db_questions_version = _db_version
    # 题库版本号变了，才是真正需要刷新题库缓存
    for key in ["questions", "_cache_available_exams"]:
        st.session_state.pop(key, None)

if "config" not in st.session_state:
    st.session_state.config = load_config()
if "exam_type" not in st.session_state:
    # 检测可用题库：优先沿用用户上次使用的题库（记住跨会话），
    # 否则回退到第一个可用题库。避免每次进入都跳回名字排序第一个（曾导致
    # 用户以为"考试记录全没了"——其实记录都在他上次用的题库里）。
    available = get_available_exam_types()
    _codes = [c for c, _ in available]
    _last = (st.session_state.get("config") or {}).get("last_exam_type")
    if _last and _last in _codes:
        st.session_state.exam_type = _last
    elif available:
        st.session_state.exam_type = available[0][0]  # 使用短码
    else:
        st.session_state.exam_type = DEFAULT_EXAM_TYPE
if "questions" not in st.session_state:
    st.session_state.questions = load_questions()
if "_data_version" not in st.session_state:
    st.session_state._data_version = 0


# ============================
# 题库切换辅助（考试进行中确认 + 状态重置）
# ============================

# 模拟考试"进行中"的状态值（对应 MOCK_EXAM_CONFIG 的科目 key）
_MOCK_ACTIVE_STATES = (
    "psychology", "counseling",
    "junior_psychology",  # legacy：旧初级单科模型，仅兼容历史状态
    "junior_basic", "junior_skill",
    "__custom__",  # 管理员新建题库的单科模拟考
)
_MOCK_SUBJECT_LABELS = {
    "psychology": "心理学综合",
    "counseling": "咨询实务",
    "junior_psychology": "心理学综合",
    "junior_basic": "基础知识",
    "junior_skill": "操作技能",
    "__custom__": "自定义题库",
}


def _get_active_exam_sessions():
    """检测进行中的模拟考试/专项训练，返回 [(类型, 描述)] 列表"""
    active = []
    mock_state = st.session_state.get("mock_state", "idle")
    if mock_state in _MOCK_ACTIVE_STATES:
        active.append(("mock", f"模拟考试（{_MOCK_SUBJECT_LABELS.get(mock_state, mock_state)}）"))
    if st.session_state.get("spec_state") == "running":
        mode = st.session_state.get("spec_mode", "specialized")
        if mode == "comprehensive":
            active.append(("spec", "综合训练"))
        else:
            active.append(("spec", f"专项训练（{st.session_state.get('spec_category', '')}）"))
    return active


def _save_active_exam_drafts():
    """将进行中的模拟考试/专项训练进度静默保存为草稿"""
    mock_state = st.session_state.get("mock_state", "idle")
    if mock_state in _MOCK_ACTIVE_STATES:
        from pages.mock_exam import _save_mock_draft
        subject_key = st.session_state.get("mock_subject", mock_state)
        _save_mock_draft(subject_key, auto_save=True)
    if st.session_state.get("spec_state") == "running":
        from pages.specialized import _save_spec_draft
        _save_spec_draft(auto_save=True)


def _reset_exam_states_for_switch():
    """题库切换 / 换账号时彻底清理答题类会话状态

    覆盖：模拟考试（mock_*）、专项/综合训练（spec_*）、巩固练习（consol_*）。
    为什么巩固练习也要清（v2.9.14）：它的题目是**按题库抽的**，但状态只存在
    session_state 里、不认题库归属 —— 在初级题库答到一半切到三级，
    `consol_state` 仍是 "running"，页面会继续渲染初级题库的题（用户手机实测）。
    同一题库下切换模块不经过本函数（那只是 nav 变化），所以「同库切模块保留页面」
    的行为不受影响。
    """
    for k in [k for k in list(st.session_state) if k.startswith("mock_")]:
        del st.session_state[k]
    st.session_state.mock_state = "idle"
    for k in [k for k in list(st.session_state) if k.startswith("spec_")]:
        del st.session_state[k]
    st.session_state.spec_state = "idle"
    for k in [k for k in list(st.session_state) if k.startswith("consol_")]:
        del st.session_state[k]
    st.session_state.consol_state = "idle"


def _save_consol_draft_before_switch():
    """跨题库切换前，把进行中的巩固练习静默存成草稿（不丢已答内容）。

    ⚠️ 必须在 `exam_type` 被改写**之前**调用：草稿要盖「旧题库」的章，
    否则切回来时它会被当成新题库的草稿（题号对不上）。
    """
    if st.session_state.get("consol_state") != "running":
        return
    if not st.session_state.get("consol_questions"):
        return
    try:
        from pages.consolidation import _save_consol_draft
        _save_consol_draft(auto_save=True)
    except Exception:
        # 存草稿失败不能阻断切库（避免用户被卡在旧题库）
        pass


def _reset_stats_caches_for_switch():
    """清除所有「按题库统计」的会话缓存。

    为什么必须清：这些缓存的失效只认 `_data_version`（答题后才递增），
    而**切题库不会递增 _data_version**。若残留，切题库后首页/错题本会显示
    上一个题库的统计（曾观测到「三级题库页显示四级的已学 2080/掌握 1674」，
    或因为 key 不同而显示全 0）。切题库 = 换了一整套题，统计必须整体作废。
    """
    stale = []
    for k in list(st.session_state):
        if k in ("_stats_cache", "wb_stats_cache", "wa_all_wrong",
                 "wt_top20", "_cache_wrong_stats") \
                or k.startswith("_mastery_cache_") \
                or k.startswith("_cache_wrong_stats_") \
                or k.startswith("_cache_wrong_stats_v_") \
                or k.startswith("wa_all_wrong_v") \
                or k.startswith("wa_stats_cache_v") \
                or k.startswith("wt_top20_v") \
                or k.startswith("wt_top20_exam"):
            stale.append(k)
    for k in stale:
        st.session_state.pop(k, None)


def _perform_exam_switch(new_code):
    """执行题库切换：保留当前模块不变，仅切换题库。

    实现要点：
    1) 在 pop 缓存前先记录当前 nav（即用户当前所在模块）；
    2) 切题库后显式把 nav 恢复回该模块，避免 Streamlit 在 value 不在 options 时
       自动重置 nav 导致跳到首页/错位。
    考试/训练进行中切题库时，会先由 _exam_switch_confirm_dialog 保存进度。
    """
    # 1) 记录当前模块（与 2) 的恢复是双重保险）
    _preserved_nav = st.session_state.get("nav", "首页")
    # 1b) 巩固练习进行中 → 先按**旧题库**存草稿（切回来可在「未完成的练习」里续答）
    _save_consol_draft_before_switch()
    # 2) 切换题库
    st.session_state.exam_type = new_code
    # 记住用户最后使用的题库（首页默认值用它，避免每次登录都跳回名字排序第一个）
    if "_user_id" in st.session_state:
        try:
            save_config({"last_exam_type": new_code})
        except Exception:
            pass
    # 清除旧数据缓存，强制重新加载（含助记助学缓存，保证按新题库生成）
    for key in ["questions", "wb_questions", "wb_wrong_counts", "wb_answers",
                "wb_submitted", "wb_results", "wb_mode", "wa_selected_idx",
                "_cache_available_exams", "_mnemonic_data"]:
        st.session_state.pop(key, None)
    # 统计类缓存整体作废（否则切题库后显示上一题库的统计）
    _reset_stats_caches_for_switch()
    _reset_exam_states_for_switch()
    # 3) 显式恢复 nav，确保切题库后导航按钮和右侧页面都不变
    st.session_state.nav = _preserved_nav
    st.rerun()


def _switch_user(new_user_id):
    """账号登录/切换用户：重置当前用户上下文与全部会话缓存"""
    set_current_user(new_user_id)
    st.session_state._user_id = new_user_id
    st.session_state._role = ROLE_ADMIN if is_admin(new_user_id) else "user"
    for key in ["questions", "config", "_cache_available_exams",
                "_db_questions_version", "_data_version", "_mnemonic_data",
                "_cache_wrong_stats"]:
        st.session_state.pop(key, None)
    # 关闭账号面板的弹窗态
    for k in ("sx_show_bind", "sx_show_login", "sx_show_pwd", "sx_show_unbind_confirm"):
        st.session_state.pop(k, None)
    # 清掉旧登录身份缓存（下一个渲染帧会按新 user_id 重新反查）
    st.session_state.pop("_current_username", None)
    st.session_state.pop("_current_user_bound_fp", None)
    # 身份变了 → 清掉本会话的「已写 Cookie」标记，让**下一个渲染帧**把新身份写进 Cookie。
    # ⚠️ 此处不能直接渲染写入组件：紧随其后的 st.rerun() 会在组件 JS 执行前把它丢弃，
    #    于是 Cookie 仍是旧身份 → 下次刷新被带回旧账号。
    st.session_state.pop("_cookie_synced", None)
    _reset_exam_states_for_switch()
    # 切账号后导航回首页。⚠️ sidebar.radio(key="nav") 在本帧已实例化，
    # 不能直接 st.session_state.nav = ...（会触发 StreamlitAPIException）。
    # 改用 nav_to 标志位，让 rerun 后到下一帧通过 nav_default_index 选中目标模块。
    st.session_state.nav_to = "首页"
    st.rerun()


@st.dialog("⚠️ 考试正在进行中")
def _exam_switch_confirm_dialog(active_sessions, new_code, new_label):
    """考试进行中切换题库的确认弹窗"""
    descs = "、".join(desc for _, desc in active_sessions)
    st.markdown(f"当前有进行中的 **{descs}**（题库：{st.session_state.exam_type}）。")
    st.markdown(f"是否切换到 **{new_label}** 并保存当前考试进度？")
    st.caption("选「是」：自动保存考试进度（之后可在原题库的「未完成的考试/训练」列表中继续作答）并切换题库；"
               "选「否」：不切换，继续当前考试。")
    col_yes, col_no = st.columns(2)
    if col_yes.button("✅ 是，保存进度并切换", type="primary", use_container_width=True):
        _save_active_exam_drafts()
        _perform_exam_switch(new_code)
    if col_no.button("❌ 否，继续当前考试", use_container_width=True):
        st.rerun()


# ============================
# 侧边栏导航（自定义，不使用 Streamlit 默认多页面标签）
# ============================

st.sidebar.markdown("## 📚 心理咨询师考试背题系统")
st.sidebar.markdown("---")

# 题库选择器（缓存 available_exams，仅在导入题目后刷新）
if "_cache_available_exams" not in st.session_state:
    st.session_state._cache_available_exams = get_available_exam_types()
available_exams = st.session_state._cache_available_exams
if available_exams:
    # 构建标签列表用于显示
    exam_labels = [label for _, label in available_exams]
    exam_codes = [code for code, _ in available_exams]
    current_idx = 0
    if st.session_state.exam_type in exam_codes:
        current_idx = exam_codes.index(st.session_state.exam_type)

    # 注意：不绑定 widget key。用户在确认弹窗中选「否」不切换后，
    # 下一轮 rerun 时选择框会自动回退显示当前题库（index=current_idx），
    # 避免选择框显示与新题库不一致的问题。
    selected_label = st.sidebar.selectbox(
        "📂 题库选择",
        exam_labels,
        index=current_idx,
    )
    selected_code = exam_codes[exam_labels.index(selected_label)]
    if selected_code != st.session_state.exam_type:
        active_sessions = _get_active_exam_sessions()
        if active_sessions:
            # 考试/训练进行中：弹窗确认是否保存进度并切换题库；
            # 用户未确认前不修改 exam_type，页面继续渲染当前题库的考试页面
            _exam_switch_confirm_dialog(active_sessions, selected_code, selected_label)
        else:
            _perform_exam_switch(selected_code)

# 根据当前 exam_type 过滤题目（供各页面使用；st.session_state.questions 始终为该题库的题）
all_qs = st.session_state.questions if st.session_state.questions else load_questions()
st.session_state.questions = [q for q in all_qs if q.get("exam_type") == st.session_state.exam_type]

# 失配自愈：若按当前 exam_type 过滤结果为空但全量题库非空，说明 st.session_state.questions
# 残留了上一个题库（或当前 exam_type 已失效，如导入题库/切换后），强制用全量重新过滤并校正
# exam_type，避免误报「题库为空」。正常情况（过滤结果非空）不会走这里，无额外 I/O 开销。
if not st.session_state.questions:
    _all_full = load_questions()
    if _all_full:
        _avail = get_available_exam_types()
        if st.session_state.exam_type not in [c for c, _ in _avail] and _avail:
            # exam_type 在当前题库中已不存在：回退到第一个可用题库，避免页面指向空库
            st.session_state.exam_type = _avail[0][0]
        st.session_state.questions = [q for q in _all_full if q.get("exam_type") == st.session_state.exam_type]

# —— 空题库提示（放在「过滤 + 自愈」之后，避免缓存/时序导致的误报）——
# 只有走完上面两步后仍为空，才说明当前用户库确实没有题目。
if len(st.session_state.questions) == 0:
    st.sidebar.warning("⚠️ 题库为空，请先在配置管理中导入题库")
st.sidebar.markdown("---")

# 导航菜单
menu_items = {
    "首页": "🏠",
    "专项训练": "🎯",
    "综合训练": "📚",
    "模拟考试": "📝",
    "巩固练习": "🔁",
    "错题本": "📕",
    "助记助学": "🧠",
    "配置管理": "⚙️",
    "技术支持": "💬",
}

# 检测错题本是否有角标（缓存，仅在数据版本变化时重新加载）
from utils.data_manager import get_wrong_stats
_cache_key = f"_cache_wrong_stats_{st.session_state.exam_type}"
_vkey = f"_cache_wrong_stats_v_{st.session_state.exam_type}"
_cur = st.session_state.get("_data_version", 0)
if _cur != st.session_state.get(_vkey, -1) or _cache_key not in st.session_state:
    st.session_state[_cache_key] = get_wrong_stats(st.session_state.exam_type)
    st.session_state[_vkey] = _cur
wrong_stats = st.session_state[_cache_key]
wrong_badge = f" ({wrong_stats['total']})" if wrong_stats['total'] > 0 else ""

nav_keys = list(menu_items.keys())

# 归一化旧 session 的 nav 值：上一版 radio 的 value 是带图标的 label（如"🎯 专项训练"），
# 新版改为模块 key（如"专项训练"），旧 value 不在 options 时 Streamlit 会自动重置 nav 为
# options[0]（即"首页"），导致切题库后右侧跳回首页。这里逐项匹配模块名子串，把旧值
# 规整成模块 key，消除 Streamlit 的自动重置，确保切题库不改变当前模块。
if "nav" in st.session_state and st.session_state.nav not in nav_keys:
    _old_nav = st.session_state.nav
    for _k in nav_keys:
        if _k in _old_nav:
            st.session_state.nav = _k
            break
    else:
        # 旧值无法识别，fallback 到首页（与首次访问默认一致）
        st.session_state.nav = nav_keys[0]

# 用模块 key 作为导航值，_nav_label 负责显示带角标的标签。
# 这样当切换题库保留当前模块时，即使"错题本"角标数量变化，导航值(模块 key)也不会失效。
def _nav_label(key: str) -> str:
    icon = menu_items[key]
    if key == "错题本":
        return f"{icon} {key}{wrong_badge}"
    return f"{icon} {key}"

# 游客：巩固练习/错题本/助记助学/配置管理/技术支持 隐藏不可用；
# 首页、专项训练、模拟考试仍可用，且题目可见性已由 set_public_only 收窄为公共题库。
GUEST_DISABLED_NAV = {"巩固练习", "错题本", "助记助学", "配置管理", "技术支持"}

# 游客受限菜单：全部 9 项照常渲染，只是后 5 项「灰显不可点」（CSS + 逻辑双保险）。
# 🩸 2026-12-14 恢复灰显：12-10 曾因 radio 不支持逐项 disabled 改成「隐藏受限项 +
# 一段文字说明」，用户反馈与「置灰」约定不符（截图中只看到 4 项）。radio 前端每个选项
# 都是同一个父容器下的 [data-baseweb="radio"] LABEL，后 5 项固定为受限模块
# （巩固练习/错题本/助记助学/配置管理/技术支持），用 nth-of-type(n+5) + 侧栏/radio
# 作用域即可精准灰显，不动其余 radio（答题卡等）。
# 逻辑层仍拦截越权选中（CSS pointer-events 只挡鼠标，挡不住 session_state 残留/键盘）。
def _nav_allowed(key: str) -> bool:
    return key in nav_keys and (IS_BOUND_USER or key not in GUEST_DISABLED_NAV)


visible_nav = nav_keys  # 始终显示全部 8 项；受限项靠 CSS 灰显，不再从 options 里剔除

nav_key_from_button = st.session_state.pop("nav_to", None)
selected_key = st.session_state.get("nav", "首页")
if not _nav_allowed(selected_key):
    # 游客落到受限模块时，退回到第一个可用模块（首页）
    selected_key = nav_keys[0]
if _nav_allowed(nav_key_from_button):
    selected_key = nav_key_from_button
# 先写入 session_state，再实例化 radio：这样 nav_to 快速跳转下一帧一定生效
# （radio 绑定同一 key 后，index 参数会被已有 state 覆盖，不能只靠 index 跳转）
st.session_state.nav = selected_key

st.sidebar.radio(
    "导航", visible_nav, key="nav",
    index=visible_nav.index(selected_key) if selected_key in visible_nav else 0,
    format_func=_nav_label,
)

if not IS_BOUND_USER:
    # CSS 灰显受限菜单项（radio 无原生逐项 disabled）：
    # 浏览器实测 Streamlit 1.57 侧栏 radio 的 9 个选项都是同一父容器下的
    # [data-baseweb="radio"] LABEL，后 5 项依次为 巩固练习/错题本/助记助学/配置管理/技术支持，
    # 故 :nth-of-type(n+5) 精准命中。限定 stSidebar + stRadio 作用域，避免误伤
    # 答题卡等其它 radio。pointer-events:none 挡鼠标；逻辑层 _nav_allowed 挡越权选中。
    st.sidebar.markdown("""
<style>
[data-testid="stSidebar"] [data-testid="stRadio"] [data-baseweb="radio"]:nth-of-type(n+5) {
    opacity: 0.42 !important;
    cursor: not-allowed !important;
    pointer-events: none !important;
}
[data-testid="stSidebar"] [data-testid="stRadio"] [data-baseweb="radio"]:nth-of-type(n+5) input {
    pointer-events: none !important;
}
</style>
""", unsafe_allow_html=True)
    st.sidebar.caption("🔒 绑定账号后可解锁巩固练习、错题本、助记助学、配置管理与技术支持。")

st.sidebar.markdown("---")

# ============ 账号操作弹窗（参照 bid-buddy-dev 的模态 dialog 方案）============
# 侧栏只放按钮，点击后弹窗填写；弹窗带「确定 / 取消」，关闭(on_dismiss)时清理输入。
# dialog 从 within-sidebar 调用是 Streamlit 官方支持的用法（见 bid-buddy-dev/components/sidebar.py）。
# 公众号二维码图片：绑定弹窗右栏用（关注引导，不参与绑定流程）。
# 用 __file__ 定位而非 cwd —— 云端启动目录不一定是项目根（对齐 bid-buddy-dev 教训）。
_GZH_IMAGE_PATH = Path(__file__).resolve().parent / "resource" / "gzh.png"

st.markdown(
    """
<style>
  /* 🩸 Streamlit 1.57 弹窗三层 DOM（v2.9.35 修正"弹窗背后阴影块"）：
       stDialog(Root, 全屏 fixed)
         └ > div:first-child = DialogContainer —— 整页半透明灰遮罩(内置 align-items:start)
             └ div[role=dialog] —— 白色卡片
       ⚠️ v2.9.34 误把遮罩层当卡片限宽(width:min+margin:auto)，整页灰底缩成卡片背后一个
          偏移灰块（看起来像"阴影"，且卡片 640px 比遮罩 560px 还宽）。
       正确做法：遮罩层保持 width:100% 铺满全屏，居中秋用 align-items:center（覆盖 start）；
                 限宽作用在真正的卡片 div[role=dialog] 上。 */
  div[data-testid="stDialog"] > div:first-child {
    width: 100% !important;
    max-width: none !important;
    margin: 0 !important;
    align-items: center !important;
    justify-content: center !important;
    /* v2.9.36：遮罩调浅。1.57 内置 rgba(0,0,0,0.5) 偏深，
       按用户确认改 0.25 轻灰（参考工程版本默认更浅），页面内容仍清晰可见。 */
    background-color: rgba(0, 0, 0, 0.25) !important;
  }
  /* 限宽作用于白色卡片本身（不是遮罩层）。 */
  div[data-testid="stDialog"] div[role="dialog"] {
    width: min(560px, 92vw) !important;
  }
  /* dialog 内的 section 默认不是 100%，居中后会被内容撑窄、表单错位。 */
  div[data-testid="stDialog"] section {
    width: 100% !important;
  }
  div[data-testid="stDialog"] h2 {
    border-bottom: 1px solid rgba(0, 0, 0, 0.12);
    padding-bottom: 0.5rem;
  }
  /* 绑定弹窗两栏：左表单 / 右公众号二维码，右栏上下居中、图片与文案整体水平居中。
     用 st.container(key='sx_bind_two_col'/'sx_bind_gzh') 生成 .st-key-* 限定作用域，
     避免影响登录弹窗。 */
  .st-key-sx_bind_two_col > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child > [data-testid="stVerticalBlock"] {
    flex: 1 1 auto;
    justify-content: center;
  }
  .st-key-sx_bind_gzh {
    align-items: center !important;
  }
  .st-key-sx_bind_gzh [data-testid="stMarkdownContainer"] {
    margin-bottom: 0 !important;
  }
  .st-key-sx_bind_gzh .sx-gzh-caption {
    margin-top: 0;
    text-align: center;
    font-size: 12px;
    line-height: 1.6;
    color: #808495;
  }
  /* 绑定弹窗需要两栏，单独放宽卡片到 640px（登录/改密码弹窗仍用 560px）。 */
  div[data-testid="stDialog"]:has(.st-key-sx_bind_two_col) div[role="dialog"] {
    width: min(640px, 94vw) !important;
  }
</style>
""",
    unsafe_allow_html=True,
)


def _clear_bind_dialog():
    st.session_state.sx_show_bind = False
    for _k in ("sx_bind_user", "sx_bind_pwd", "sx_bind_pwd2"):
        st.session_state.pop(_k, None)


@st.dialog("🔗 绑定账号", width="large", on_dismiss=_clear_bind_dialog)
def _bind_account_dialog(device_fp: str):
    # 两栏布局：左表单、右公众号二维码（纯展示关注入口，不参与绑定提交）。
    # width="large" 配合 CSS 的 :has(.st-key-sx_bind_two_col) 放宽到 640px，避免表单被挤窄。
    with st.container(key="sx_bind_two_col"):
        _col_form, _col_qr = st.columns([1.5, 1], gap="large")
        with _col_form:
            st.markdown("将当前设备与一个易记的用户名绑定，方便跨设备登录。")
            with st.form("sx_bind_form", clear_on_submit=False):
                _u = st.text_input("用户名", key="sx_bind_user",
                                   placeholder="字母、数字或中文，不区分大小写")
                _p = st.text_input("密码", type="password", key="sx_bind_pwd")
                _p2 = st.text_input("确认密码", type="password", key="sx_bind_pwd2")
                _c_ok, _c_cancel = st.columns(2)
                with _c_ok:
                    _sub = st.form_submit_button("✅ 确定绑定", type="primary", use_container_width=True)
                with _c_cancel:
                    _cancel = st.form_submit_button("取消", use_container_width=True)
        with _col_qr:
            with st.container(key="sx_bind_gzh"):
                if _GZH_IMAGE_PATH.exists():
                    # v2.9.39：不用 st.image(本地路径) —— 它走 /_stcore/media 资源地址，
                    # 云端 1.57 在 dialog 内偶发取不到图片源（前端破图 + 一个 "0"）。
                    # base64 data URI 直接内嵌字节，不依赖媒体服务，本地/云端表现一致。
                    _gzh_b64 = base64.b64encode(_GZH_IMAGE_PATH.read_bytes()).decode("ascii")
                    st.markdown(
                        f'<img src="data:image/png;base64,{_gzh_b64}" width="150" '
                        f'alt="公众号二维码" style="display:block;margin:0 auto">',
                        unsafe_allow_html=True,
                    )
                else:
                    # 图片缺失不能让绑定流程不可用：降级为文字提示并继续。
                    st.caption("二维码加载失败")
                st.markdown(
                    '<div class="sx-gzh-caption">关注公众号，获取备考资讯<br>与工具更新提醒</div>',
                    unsafe_allow_html=True,
                )
    if _cancel:
        _clear_bind_dialog()
        st.rerun()
    if _sub:
        if not _u or not _p:
            st.error("用户名和密码不能为空")
        elif _p != _p2:
            st.error("两次输入的密码不一致")
        else:
            _ok, _msg = _acct_mgr.bind_account(device_fp, _u, _p)
            if _ok:
                # 绑定成功即视为已登录，写入规范化后的账号名
                st.session_state._current_username = _u.strip().lower()
                st.session_state._current_user_bound_fp = device_fp
                _clear_bind_dialog()
                st.success(_msg + " 已自动登录。")
                st.rerun()
            else:
                st.error(_msg)


def _clear_login_dialog():
    st.session_state.sx_show_login = False
    for _k in ("sx_login_user", "sx_login_pwd"):
        st.session_state.pop(_k, None)


@st.dialog("🔑 账号登录", on_dismiss=_clear_login_dialog)
def _login_account_dialog(device_fp: str):
    st.markdown("使用已绑定的用户名和密码登录。")
    with st.form("sx_login_form", clear_on_submit=False):
        _u = st.text_input("用户名", key="sx_login_user",
                           placeholder="输入已绑定的用户名")
        _p = st.text_input("密码", type="password", key="sx_login_pwd")
        _c_ok, _c_cancel = st.columns(2)
        with _c_ok:
            _sub = st.form_submit_button("✅ 登录", type="primary", use_container_width=True)
        with _c_cancel:
            _cancel = st.form_submit_button("取消", use_container_width=True)
    if _cancel:
        _clear_login_dialog()
        st.rerun()
    if _sub:
        if not _u or not _p:
            st.error("用户名和密码不能为空")
        else:
            # login_account 自动登记当前设备指纹到该账号
            _ok, _msg, _uid = _acct_mgr.login_account(
                _u, _p, device_fingerprint=device_fp)
            if _ok and _uid:
                st.session_state._current_username = _u.strip().lower()
                _acct_info = _acct_mgr.get_account_for_user_id(_uid)
                if _acct_info:
                    st.session_state._current_user_bound_fp = _acct_info["bound_device"]
                _clear_login_dialog()
                st.success(_msg)
                _switch_user(_uid)
            else:
                st.error(_msg)


def _clear_pwd_dialog():
    st.session_state.sx_show_pwd = False
    for _k in ("sx_pwd_old", "sx_pwd_new"):
        st.session_state.pop(_k, None)


@st.dialog("🔐 修改密码", on_dismiss=_clear_pwd_dialog)
def _change_password_dialog(uid: str):
    with st.form("sx_pwd_form", clear_on_submit=False):
        _old = st.text_input("原密码", type="password", key="sx_pwd_old")
        _new = st.text_input("新密码", type="password", key="sx_pwd_new")
        _c_ok, _c_cancel = st.columns(2)
        with _c_ok:
            _sub = st.form_submit_button("✅ 更新密码", type="primary", use_container_width=True)
        with _c_cancel:
            _cancel = st.form_submit_button("取消", use_container_width=True)
    if _cancel:
        _clear_pwd_dialog()
        st.rerun()
    if _sub:
        _ok_pw, _msg_pw = _acct_mgr.change_password(uid, _old, _new)
        if _ok_pw:
            _clear_pwd_dialog()
            st.success(_msg_pw)
            st.rerun()
        else:
            st.error(_msg_pw)


# ---- 账号面板（置于导航之后；CSS 让整个容器吸底显示）----
# 参考 bid-buddy-dev 的设计语言重做：渐变头像 + 两列按钮 + 表单弹窗 + 解绑二次确认。
# 关键设计（2026-09-14 升级）：
#   「已登录用户」≠「设备已绑定」。
#   - 已登录用户 = st.session_state._current_username 有值（来自 login/bind）
#   - 设备已绑定 = 当前设备指纹出现在 by_device 中
#   登录成功后会同步把当前设备指纹登记到该账号，下次浏览器自动识别也是该用户。
#   显示策略：已登录 → "用户 wanli" + 绑定的原始指纹 + "可跨设备同步"；
#           未登录 → "访客 xxx"。
# ============ 弹出效率优化（v2.9.33）：账号面板改为 fragment ============
# 痛点：点「绑定账号/账号登录」按钮会触发整页 rerun —— 身份识别、DB 查询、
#       页面内容全部重跑一遍，弹窗才姗姗出现（用户反馈"弹出效率有点低"）。
# 方案：面板抽成 @st.fragment，弹窗触发留在片段内，点按钮只重跑这一小块。
# ⚠️ 坑1：fragment 内不能写 `with st.sidebar.container()`（Streamlit 1.57 报
#     StreamlitFragmentWidgetsNotAllowedOutsideError），必须由外层 container 调用 fragment。
# ⚠️ 坑2：外层仍保留 st.sidebar.container()，DOM 层级不变 → 吸底 CSS 的
#     `stVerticalBlock > :last-child` 依然命中账号面板（已用 AppTest 验证组合可行）。
@st.fragment
def _account_panel():
    """侧栏账号面板（fragment）：身份卡片 + 操作按钮 + 由标志位触发的弹窗。"""
    # _acct_mgr / _bound_acct 已在导航前算好，账号面板直接复用
    _bound_acct = _acct_mgr.get_bound_account(st.session_state._device_fp)

    # 当前用户身份（优先用 session_state 缓存，未登录时按 user_id 反查）
    _current_username = st.session_state.get("_current_username")
    _current_user_bound_fp = st.session_state.get("_current_user_bound_fp", "")
    if not _current_username:
        # session 干净时（如首次访问），按 user_id 反查
        _acct_by_uid = _acct_mgr.get_account_for_user_id(st.session_state._user_id or "")
        if _acct_by_uid:
            _current_username = _acct_by_uid["username"]
            _current_user_bound_fp = _acct_by_uid["bound_device"]
            # 回填 session_state，避免每帧重查
            st.session_state._current_username = _current_username
            st.session_state._current_user_bound_fp = _current_user_bound_fp

    _user_short = st.session_state._user_id or "未分配"
    _is_adm_now = is_admin(st.session_state._user_id)

    # ============ 用户卡片（借鉴 bid-buddy-dev 渐变头像）============
    if _current_username:
        # 已登录：显示 "用户 wanli"，副标题用 ID 而非指纹
        _disp_name = _current_username
        _avatar_letter = "A" if _is_adm_now else "U"   # A = admin / U = user
        _sub_text = (f"管理员 · ID {_user_short}" if _is_adm_now else f"ID {_user_short}")
    else:
        # 未登录（仅访客）
        _disp_name = f"访客 {_user_short[:8]}"
        _avatar_letter = "V"   # 固定 V = visitor（未登录）
        _sub_text = f"ID {_user_short}"

    if _is_adm_now and is_admin_password_default():
        _sub_text += " · 初始密码未改"

    st.markdown(
        f"<div class='sx-user-card'>"
        f"<div style='display:flex;align-items:center;gap:0.5rem;'>"
        f"<div class='sx-user-avatar'>{_avatar_letter}</div>"
        f"<div style='min-width:0;'>"
        f"<div style='font-weight:700;font-size:0.98rem;color:#1f2937;'>"
        f"{_disp_name}</div>"
        f"<div class='sx-user-sub'>{_sub_text}</div>"
        f"</div>"
        f"</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    # ============ 状态化标志：解绑二次确认 ============
    _show_unbind_confirm = st.session_state.get("sx_show_unbind_confirm", False)

    # ============ 账号操作按钮组 ============
    if _current_username:
        # 已登录：两列 [解绑] [退出登录]（位置保持原样）
        with st.container():
            st.markdown("<div class='sx-acct-btns'>", unsafe_allow_html=True)
            c1, c2 = st.columns(2)
            with c1:
                if st.button("解绑", key="btn_unbind", use_container_width=True):
                    st.session_state.sx_show_unbind_confirm = True
                    st.session_state.sx_show_bind = False
                    st.session_state.sx_show_login = False
                    st.rerun()
            with c2:
                if st.button("退出登录", key="btn_switch_acct", use_container_width=True):
                    # 对齐 bid-buddy-dev：退出必须清服务端登录态，刷新后不会被登回。
                    _ok_out, _msg_out, _guest_uid = _acct_mgr.logout_account(
                        st.session_state._device_fp)
                    if _ok_out and _guest_uid:
                        st.session_state.pop("_current_username", None)
                        st.session_state.pop("_current_user_bound_fp", None)
                        st.session_state.sx_show_login = False
                        st.session_state.sx_show_bind = False
                        st.session_state.sx_show_unbind_confirm = False
                        _switch_user(_guest_uid)
                    else:
                        st.error(_msg_out)
            st.markdown("</div>", unsafe_allow_html=True)

        # 解绑二次确认（黄色警告区）
        if _show_unbind_confirm:
            st.markdown(
                "<div class='sx-unbind-confirm'>"
                "⚠️ 解绑后当前设备不再关联账号 <b>{}</b>，账号和密码数据将被清除，"
                "但 <b>题库答题数据保留</b>（需在另一设备登录同名账号才能看到）。"
                "</div>".format(_current_username),
                unsafe_allow_html=True,
            )
            with st.container():
                st.markdown("<div class='sx-acct-btns'>", unsafe_allow_html=True)
                cu1, cu2 = st.columns(2)
                with cu1:
                    if st.button("确认解绑", key="btn_confirm_unbind", type="primary", use_container_width=True):
                        # 解绑账号：清掉账号信息与 session 身份，学习数据保留
                        _ok_un, _msg_un = _acct_mgr.unbind_account(st.session_state._device_fp)
                        st.session_state._current_username = None
                        st.session_state._current_user_bound_fp = ""
                        st.session_state._role = "user"
                        st.session_state.sx_show_unbind_confirm = False
                        st.success(_msg_un if _ok_un else "已解绑")
                        st.rerun()
                with cu2:
                    if st.button("取消", key="btn_cancel_unbind", use_container_width=True):
                        st.session_state.sx_show_unbind_confirm = False
                        st.rerun()
                st.markdown("</div>", unsafe_allow_html=True)

        # ---- 修改密码（已登录用户可见）：点击弹窗，参照 bid-buddy-dev ----
        if st.button("修改密码", key="btn_show_pwd", use_container_width=True):
            st.session_state.sx_show_pwd = True
            st.session_state.sx_show_bind = False
            st.session_state.sx_show_login = False
    else:
        # 未绑定：两列 [绑定账号] [账号登录]
        with st.container():
            st.markdown("<div class='sx-acct-btns'>", unsafe_allow_html=True)
            c1, c2 = st.columns(2)
            with c1:
                if st.button("绑定账号", key="btn_show_bind", use_container_width=True):
                    st.session_state.sx_show_bind = True
                    st.session_state.sx_show_login = False
            with c2:
                if st.button("账号登录", key="btn_show_login", use_container_width=True):
                    st.session_state.sx_show_login = True
                    st.session_state.sx_show_bind = False
            st.markdown("</div>", unsafe_allow_html=True)

    # ============ 账号弹窗渲染（参照 bid-buddy-dev：由标志位触发）============
    # dialog 是 fragment，弹窗内交互不牵动主界面；从 sidebar 内调用是官方支持用法。
    if st.session_state.get("sx_show_bind", False):
        _bind_account_dialog(st.session_state._device_fp)
    if st.session_state.get("sx_show_login", False):
        _login_account_dialog(st.session_state._device_fp)
    if st.session_state.get("sx_show_pwd", False):
        _change_password_dialog(st.session_state._user_id or "")

    # ============ 底部版本号（居中）============
    st.markdown(
        "<div class='sx-footer'>心理咨询师考试背题系统 v2.0</div>",
        unsafe_allow_html=True,
    )


# 外层 container 调用 fragment：保持原 DOM 层级（吸底 CSS 依赖它是侧栏最后一个顶层块），
# 同时让面板内交互（含弹窗）只重跑片段、不再整页重跑。
with st.sidebar.container():
    _account_panel()

# ============================
# 页面路由（隐藏 Streamlit 默认的 pages/ 标签）
# ============================

# 隐藏 Streamlit 默认的多页面导航标签（每次 rerun 都需注入，CSS本身不会导致闪烁）
st.markdown("""
<style>
/* 全局：基础字号从16px提升为18px */
html { font-size: 18px; }
/* 手机竖屏（≤640px）：根字号回落 16px —— 18px 正文在 390~430px 窄屏偏大，
   一屏可见的题干/选项行数太少；16px 恰是 Streamlit 原生比例，全套 rem 排版等比缩小。
   必须写在本条 18px 规则之后（同特异性下后者胜出），PC/平板 >640px 不命中、完全不受影响。 */
@media (max-width: 640px) { html { font-size: 16px; } }
/* Streamlit 内置14px字号元素 → 16px（tab标签、caption等） */
button[data-baseweb="tab"], .stTabs [data-baseweb="tab"] p,
div[data-testid="stTabs"] button[role="tab"],
.st-emotion-cache-16idsys p {
    font-size: 16px !important;
}
/* 隐藏 Streamlit 默认的多页面导航 —— 覆盖 1.42+ 多个版本的选择器 */
[data-testid="stSidebarNav"] { display: none !important; }
[data-testid="stSidebarNavItems"] { display: none !important; }
[data-testid="stSidebarNavSeparator"] { display: none !important; }
</style>
""", unsafe_allow_html=True)

if selected_key == "首页":
    from pages.statistics import show_statistics
    show_statistics()
elif selected_key == "专项训练":
    from pages.specialized import show_specialized
    show_specialized()
elif selected_key == "综合训练":
    from pages.comprehensive import show_comprehensive
    show_comprehensive()
elif selected_key == "模拟考试":
    from pages.mock_exam import show_mock_exam
    show_mock_exam()
elif selected_key == "巩固练习":
    from pages.consolidation import show_consolidation
    show_consolidation()
elif selected_key == "错题本":
    from pages.wrongbook import show_wrongbook
    show_wrongbook()
elif selected_key == "助记助学":
    from pages.mnemonic import show_mnemonic
    show_mnemonic()
elif selected_key == "配置管理":
    from pages.settings import show_settings
    show_settings()
elif selected_key == "技术支持":
    from pages.support import show_support
    show_support()
