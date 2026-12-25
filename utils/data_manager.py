"""
数据管理器 - 管理题库、错题库、配置、答题记录、考试记录
            通过 DataAccess 抽象层访问数据（当前使用 SQLite）

单库多租户（2026-09-24 起）：
  全系统只连一个库 data/exmsys.db，不再有「每用户一个 db 文件」。
  用户隔离靠 DataAccess 内部的 user_id / owner_id，路由由 set_current_user() 完成。
"""
import json
import os
import random
import shutil
import time
from collections import Counter
from pathlib import Path
from datetime import datetime

from utils.data_access import (
    get_data_access, SQLITE_DB, PUBLIC_OWNER, DEFAULT_BANK_EXAM_CONFIG,
    bank_registry_id, category_registry_id,
)

# 延迟初始化的 DAO 对象（单库，进程内单例）
_dao = None

# ---- 多用户支持：当前用户（同一库内按 user_id 隔离）----
_current_user_id = None


def set_current_user(user_id: str):
    """切换当前用户（登录/建号后调用）：把用户上下文写入 DAO，并重置缓存。

    单库多租户下不再「切库文件」，而是把 user_id 交给 DataAccess —— 所有读写
    自动带上该用户的条件，用户之间互不可见。

    ⚠️ 幂等设计（2026-09-14）：若当前**已经**是同一用户，则直接返回，
    不重建 DAO、不清缓存。这样 app.py 可以在**每一帧**安全地调用它，用于
    校正跨 session 的模块级全局变量（_current_user_id 会被其他 session 覆盖），
    同时不带来任何额外开销。

    为什么必须每帧校正：_current_user_id 是模块级全局变量，Streamlit 多个
    session（多标签页/多浏览器）共享同一进程，会互相覆盖；且代码热重载会
    把它重置为 None。任一情况都会让后续读库落到「无用户」上下文，表现为"题库为空"。
    """
    global _current_user_id, _dao
    # ⚠️ 2026-10-11：短路条件必须同时校验**单例实际持有的 user_id**。
    # 只比 _current_user_id 会漏掉一类问题：别的 session 直接调
    # get_data_access(user_id=X) 会改掉共享单例的 user_id，而 _current_user_id
    # 没变 → 短路直接 return → 单例永远停在别人的用户上（10-10 串号事故的成因之一）。
    if (_current_user_id == user_id and _dao is not None
            and getattr(_dao, "user_id", None) == (user_id or "")):
        return  # 已就位，保持缓存与 DAO 复用（避免每帧读盘/重建）
    _current_user_id = user_id
    _dao = get_data_access(user_id=user_id)  # 单例；此处顺带同步用户上下文
    invalidate_rerun_cache()
    _invalidate_version_cache()


def sync_session_identity(default=None):
    """按 st.session_state._user_id 重新校正当前用户上下文，返回生效的 user_id。

    🩸 必须在每个 `@st.fragment` 片段入口、以及每个「提交写库」函数开头调用。

    原因：片段（fragment）重跑**不会重新执行 app.py**，因此 app.py 里的
    「每帧 set_current_user」在这类帧里不生效；而 `_current_user_id` 是**模块级全局**，
    同一进程内多个 Streamlit session（多标签页/多浏览器/手机+PC 同时开着）会互相覆盖
    → 片段内的读写会落到**别的用户**身上（2026-10-10：模拟考 210 题写进匿名用户
    91fa45a11dbf，而侧边栏显示的是已登录的 wanli）。
    """
    uid = default
    try:
        import streamlit as st
        uid = st.session_state.get("_user_id") or default
    except Exception:
        pass
    if uid:
        set_current_user(uid)
    return _current_user_id


def get_current_user_id():
    """当前用户 ID（未设置时返回 None）"""
    return _current_user_id


def get_current_db_path():
    """当前数据库位置

    · SQLite 模式：data/exmsys.db 的文件路径
    · Supabase 模式：打码后的连接串（**绝不会把密码打到界面或日志上**）
    """
    from utils.data_access import get_db_mode, detect_pg_dsn, mask_dsn
    if get_db_mode() == "supabase":
        return mask_dsn(detect_pg_dsn())
    return str(SQLITE_DB)


def _get_dao():
    """获取数据访问单例（已绑定当前用户上下文）"""
    global _dao
    if _dao is None:
        _dao = get_data_access(user_id=_current_user_id)
    return _dao


# ---- 题库版本号（全局，per-rerun 缓存）----
# 版本号只在题库写操作（导入/替换/清空）时递增，答题/统计过程不变。
# 改造前是「每次 rerun 都实时读盘」（每次新建连接 + 4 条 PRAGMA + SELECT，
# 实测约 259ms/次，是勾选答案卡顿的头号元凶）。
# 现在缓存到本次 rerun 结束 —— 由 invalidate_rerun_cache() 在每个渲染帧开始时清空。
# 这样做的关键收益：**任何人对题库的改动，别人下一次刷新（rerun）就能看到**。
_version_cache_value = None


def get_questions_version() -> int:
    """获取当前题库数据版本号（供 app.py 检测题库是否变更）"""
    global _version_cache_value
    if _version_cache_value is None:
        _version_cache_value = _get_dao().get_questions_version()
    return _version_cache_value


def _invalidate_version_cache():
    """题库版本号缓存失效（题库写操作 / set_current_user 时调用）"""
    global _version_cache_value
    _version_cache_value = None


# ---- per-rerun 缓存（同一 rerun 内复用全量数据，避免重复 I/O）----
# 注意：这些是**模块级全局变量**，Streamlit 多 session（多标签页/多浏览器）在同一
# 进程内共享，彼此会互相覆盖。因此每个缓存都记录其归属的 user_id（*_user），
# 读取时校验用户一致才复用，避免串号（读到别人的题库/统计）。
_rerun_cache_questions = None
_rerun_cache_questions_user = None
_rerun_cache_stats = {}  # 按 exam_type 分别缓存
_rerun_cache_stats_user = None
_rerun_cache_recent_qids = None  # 最近 N 轮出过的题号计数（跨轮冷却用）
_rerun_cache_recent_qids_user = None
_rerun_cache_version = 0

# 游客（未绑定账号）只读公共题库：用一个不存在的 owner 短码传给 DAO，
# 于是 SQL 的 (owner_id = '__public__' OR owner_id = ?) 只命中公共题。
# 不能改 user_id 本身——答题记录/统计/错题仍要按游客真实 user_id 隔离。
PUBLIC_ONLY_OWNER = "__public_only_guest__"
_public_only = False


def set_public_only(enabled: bool):
    """切换「游客只读公共题库」模式（每帧由 app.py 按账号绑定状态调用）。"""
    global _public_only
    if _public_only != bool(enabled):
        _public_only = bool(enabled)
        invalidate_rerun_cache()  # 模式切换后旧缓存里可能混着私人题，必须重读


def is_public_only() -> bool:
    return _public_only


def _visible_user_id():
    """给 DAO 的题目可见性参数：游客模式传哨兵，正常模式传 None（用当前用户）。"""
    return PUBLIC_ONLY_OWNER if _public_only else None


def invalidate_rerun_cache():
    """每次 Streamlit rerun 开始时调用，清除数据缓存"""
    global _rerun_cache_questions, _rerun_cache_questions_user
    global _rerun_cache_stats, _rerun_cache_stats_user, _rerun_cache_version
    global _rerun_cache_recent_qids, _rerun_cache_recent_qids_user
    global _version_cache_value
    _rerun_cache_questions = None
    _rerun_cache_questions_user = None
    _rerun_cache_stats = {}
    _rerun_cache_stats_user = None
    _rerun_cache_recent_qids = None
    _rerun_cache_recent_qids_user = None
    _rerun_cache_version += 1
    _version_cache_value = None  # 每帧重新读一次题库版本号（跨用户改动可见）


# 数据目录（可用 EXMSYS_DATA_DIR 覆盖，与 data_access 保持一致：
# 云端部署挂载卷、自动化测试用副本时靠它改道）
DATA_DIR = Path(os.environ.get("EXMSYS_DATA_DIR") or
                (Path(__file__).resolve().parent.parent / "data"))
BACKUP_DIR = DATA_DIR / "backup"
DRAFTS_DIR = DATA_DIR / "drafts"

# 题库类型映射（短码 → 显示名）
EXAM_TYPE_LABELS = {
    "心理学会咨询师四级": "心理学会咨询师四级",
    "心理学会咨询师三级": "心理学会咨询师三级",
    "心理协会咨询师初级": "心理协会咨询师初级",
}

# 默认题库
DEFAULT_EXAM_TYPE = "心理学会咨询师四级"

# 默认配置
DEFAULT_CONFIG = {
    "study_per_round": 50,
    "study_single_count": 20,
    "study_multi_count": 10,
    "study_judge_count": 10,
    "spec_per_round": 60,
    "spec_single_count": 30,
    "spec_multi_count": 20,
    "spec_judge_count": 10,
    "comp_per_round": 60,
    "comp_single_count": 30,
    "comp_multi_count": 20,
    "comp_judge_count": 10,
    # 综合训练是否出案例题（复选框开关，v2.8）。
    # comp_case_enabled=True 时，按 comp_case_count 抽取**案例个数**，
    # 每个案例带出其全部子题（子题数不设限制，依题库实际情况）。
    "comp_case_enabled": False,
    "comp_case_count": 1,
    # 巩固练习每轮题数（v2.8.4）。
    # 巩固练习的题源是「不稳固题目」（消退型 / 遗忘预警 / 波动型 / 不确定题目），
    # 先按 4 级优先级选、再按题型排序显示，**各题型数量由题库实况决定**，
    # 因此只配总题数（上限截断），不配各题型配额。
    "consol_per_round": 60,
    # 模拟考试规则（v2.9.26）：按 subject_key 存用户对各科规则的覆盖值。
    # 默认 {} = 全部走系统内置真实试卷（MOCK_EXAM_CONFIG / 题库注册 exam_config）。
    # 结构：{"psychology": {"single_count": 150, ...}, ...}
    "mock_rules": {},
    "wrongbook_extract_count": 50,
    "retention_days_threshold": 5,
    "last_import_files": [],
}

# 模拟考试允许用户在配置管理里覆盖的数值字段。
# 🩸 categories（抽题板块映射）刻意不开放：它决定初级两科能否串题，
# 属题库结构而非"考试规则"，误改会导致卷面错乱。
MOCK_RULE_FIELDS = (
    "time_minutes",
    "single_count", "single_score",
    "multi_count", "multi_score",
    "judge_count", "judge_score",
    "indefinite_count", "indefinite_score",
)


def get_retention_threshold():
    """获取遗忘预警阈值（距上次答对 > 此天数触发预警）"""
    config = load_config()
    return config.get("retention_days_threshold", 5)


# 模拟考试固定配置（实际考试模型，不可配置）
MOCK_EXAM_CONFIG = {
    "psychology": {
        "name": "心理学综合",
        "time_minutes": 120,  # 9:30—11:30 = 2小时
        "single_count": 150,
        "single_score": 0.4,
        "multi_count": 50,
        "multi_score": 0.6,
        "judge_count": 50,
        "judge_score": 0.2,
        "indefinite_count": 0,
        "indefinite_score": 0,
    },
    "counseling": {
        "name": "咨询实务",
        "time_minutes": 120,  # 13:00—15:00 = 2小时
        "single_count": 140,
        "single_score": 0.4,
        "multi_count": 60,
        "multi_score": 0.6,
        "judge_count": 0,
        "judge_score": 0,
        "indefinite_count": 10,
        "indefinite_score": 0.8,
    },
    # ------------------------------------------------------------------
    # 心理协会咨询师初级（2026-12-02 按真实试卷改为「双科制」）
    #
    # 计分口径（考试说明）：
    #   单选 1 分；多选答对 1 分、漏选 0.5 分、错选/多选/不选 0 分；
    #   案例分析（不定项）答对 2 分、漏选/错选/多选/不选 0 分。
    #   => 基础知识 75x1 + 15x1 + 5x2 = 100；操作技能 50x1 + 30x1 + 10x2 = 100。
    #
    # 题量口径（用户 2026-12-02 纠正）：总题数按**实际作答条目**算，案例题按小问数计：
    #   基础知识 95 题（单选 1-75 / 多选 76-90 / 案例 91-95，1 道案例大题含 5 小问）
    #   操作技能 90 题（单选 1-50 / 多选 51-80 / 案例 81-90，2 道案例大题含 10 小问）
    #
    # 字段约定：
    #   indefinite_count = 案例**小问数**（抽题/计分/总题数口径）
    #   case_count       = 案例**整题数**（仅用于文案说明）
    #   categories       = 抽题只允许的知识板块（两科不能互相串题）
    #   multi_partial_score = 多选题「纯漏选」得分（四级不设此键 = 不启用）
    #   dynamic_max_score   = 满分按实际卷面计算；案例题暂未导入时自动降为 90/80，
    #                         案例导入后无需改代码即恢复 100 分。
    # ------------------------------------------------------------------
    "junior_basic": {
        "name": "基础知识",
        "time_minutes": 120,
        "single_count": 75,
        "single_score": 1,
        "multi_count": 15,
        "multi_score": 1,
        "judge_count": 0,
        "judge_score": 0,
        "indefinite_count": 5,       # 1 道案例题 x 5 小问（第 91-95 题）
        "indefinite_score": 2,       # 每小问 2 分
        "case_count": 1,
        "categories": [
            "基础心理学", "人格心理学", "社会心理学", "发展心理学", "积极心理学",
            "健康心理学", "病理心理学", "心理测量学", "咨询心理学", "咨询伦理学",
        ],
        "multi_partial_score": 0.5,
        "dynamic_max_score": True,
    },
    "junior_skill": {
        "name": "操作技能",
        "time_minutes": 120,
        "single_count": 50,
        "single_score": 1,
        "multi_count": 30,
        "multi_score": 1,
        "judge_count": 0,
        "judge_score": 0,
        "indefinite_count": 10,      # 2 道案例题凑齐 10 小问（第 81-90 题）
        "indefinite_score": 2,
        "case_count": 2,
        # 用户确认映射：心理评估技能 = 心理诊断技能；心理测验技能 = 心理测量学
        "categories": [
            "心理咨询技能", "心理诊断技能", "心理测量学", "咨询伦理学",
        ],
        "multi_partial_score": 0.5,
        "dynamic_max_score": True,
    },
    # legacy：旧初级单科模型（200 单选 + 100 多选）。UI 已无入口，
    # 仅为兼容历史草稿/历史考试记录里的 subject_key 保留；勿删（测试脚本有断言）。
    "junior_psychology": {
        "name": "心理学综合",
        "time_minutes": 120,
        "single_count": 200,
        "single_score": 0.2,
        "multi_count": 100,
        "multi_score": 0.6,
        "judge_count": 0,
        "judge_score": 0,
        "indefinite_count": 0,
        "indefinite_score": 0,
    },
}


def get_mock_exam_config(subject_key, exam_type=None):
    """解析模拟考科目配置：内置真实试卷优先，新题库读注册表 exam_config。

    · 现有三个题库（四级 / 三级 / 初级）继续走 MOCK_EXAM_CONFIG，行为完全不变；
    · 管理员新建的题库用伪科目 "__custom__"，配置来自 exam_banks.exam_config；
    · 找不到配置返回 None，由调用方按老路径兜底。
    """
    if subject_key in MOCK_EXAM_CONFIG:
        return MOCK_EXAM_CONFIG[subject_key]
    if subject_key != "__custom__" or not exam_type:
        return None
    try:
        bank = get_exam_bank(exam_type)
        raw = (bank or {}).get("exam_config") or ""
        data = json.loads(raw) if raw else {}
        if not isinstance(data, dict) or not data:
            return None
        cfg = dict(DEFAULT_BANK_EXAM_CONFIG)
        cfg.update(data)
        cfg["name"] = bank.get("name") or exam_type
        return cfg
    except Exception:
        return None


def get_exam_subjects(exam_type=None):
    """当前题库要渲染的模拟考科目列表（旧题库保持原行为）。"""
    if exam_type == "心理协会咨询师初级":
        return ["junior_basic", "junior_skill"]
    if get_mock_exam_config("__custom__", exam_type):
        return ["__custom__"]
    # 四级与三级沿用两科制；未知题库也按两科兜底，避免改动既有 UI 行为
    return ["psychology", "counseling"]


def get_default_bank_exam_config(categories=None):
    """新建题库的默认考试规则（返回可直接 json.dumps 的 dict）。"""
    cfg = dict(DEFAULT_BANK_EXAM_CONFIG)
    cfg["categories"] = list(categories or [])
    return cfg


def resolve_mock_rule(subject_key, exam_type=None, config=None):
    """模拟考试最终规则：系统默认（内置试卷 / 题库注册） + 用户个人覆盖。

    v2.9.26：模拟考试规则开放到用户「配置管理」。这里统一收口，供
    mock_exam.py 的 _exam_cfg 调用，保证开始页 / 答题页 / 计分页读同一份。
      · 底：内置 MOCK_EXAM_CONFIG（四级/初级真实试卷）或题库注册 exam_config；
      · 覆盖：config["mock_rules"][subject_key] 中 MOCK_RULE_FIELDS 的数值字段；
      · 不覆盖：categories（题库结构）、name、case_count 等展示/结构字段。
    """
    base = get_mock_exam_config(subject_key, exam_type)
    if not base:
        base = MOCK_EXAM_CONFIG.get(subject_key, {})
    cfg = dict(base)
    rules = (config or {}).get("mock_rules") or {}
    override = rules.get(subject_key) or {}
    if isinstance(override, dict):
        for key in MOCK_RULE_FIELDS:
            if key in override:
                cfg[key] = override[key]
    return cfg


def ensure_dirs():
    """确保数据和备份目录存在"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


# 模拟考出题规则（v2.8）：**完全走内置 `MOCK_EXAM_CONFIG`**，系统配置里不再暴露
# 模拟考题数与时长。原因：模拟考试模拟的是真实试卷（心理学综合 150/50/50、
# 咨询实务 140/60/0+10 案例、初级 200/100/0，时长 120 分钟/科），
# 让用户改会造成"配置与实际不符"的困惑。如需调整请直接改本文件的固定模型。
# 历史实现 `get_mock_exam_config()` 已于 v2.8 移除。


# ============================
# 题库管理
# ============================

def load_questions():
    """加载用户可见题库（公共题库 ∪ 自己的私人题库），per-rerun 缓存

    缓存按 user_id 校验：若缓存来自别的用户（模块级全局变量被其他 session
    覆盖），则强制重读，避免串号或读到空题库。
    """
    global _rerun_cache_questions, _rerun_cache_questions_user
    if _rerun_cache_questions is not None and _rerun_cache_questions_user == _current_user_id:
        return _rerun_cache_questions
    _rerun_cache_questions = _get_dao().load_questions(user_id=_visible_user_id())
    _rerun_cache_questions_user = _current_user_id
    return _rerun_cache_questions


def import_questions(questions, owner_id=None, mode="append", exam_type=None):
    """导入题目（按 owner 作用域 upsert，不再全量重建题库）

    Args:
        questions: 解析出的题目列表（含 md5）
        owner_id: 目标 owner。None = 当前用户的私人题库；
                  PUBLIC_OWNER（'__public__'）= 公共题库，仅管理员使用。
        mode: 'append' 只新增与更新（默认，安全）；'replace' 额外删除未匹配到的旧题。
        exam_type: 题目未自带 exam_type 时的兜底题库类型。

    Returns:
        {"added": n, "updated": n, "unchanged": n, "removed": n, "skipped": n, "log": [...]}
    """
    report = _get_dao().import_questions(questions, owner_id=owner_id, mode=mode, exam_type=exam_type)
    invalidate_rerun_cache()
    _invalidate_version_cache()
    return report


def clear_questions(owner_id=None, exam_type=None):
    """清空指定 owner 的题库，返回删除行数

    owner_id=None → 只清空当前用户自己的题（公共题库不受影响）；
    owner_id=PUBLIC_OWNER → 清空公共题库（管理员专用，影响所有用户）。
    """
    n = _get_dao().clear_questions(owner_id=owner_id, exam_type=exam_type)
    invalidate_rerun_cache()
    _invalidate_version_cache()
    return n


def count_questions(owner_id=None, exam_type=None, category=None):
    """统计指定 owner 的题目数（owner_id=PUBLIC_OWNER 可查公共题库）

    category 为板块短码，用于管理员后台显示每个知识板块的题目数。
    """
    return _get_dao().count_questions(owner_id=owner_id, exam_type=exam_type,
                                      category=category)


def count_questions_by(*fields):
    """一次性分组统计题目数（管理后台批量展示用）。

    单字段返回 {值: 数量}，多字段返回 {(值1, 值2, ...): 数量}。
    """
    return _get_dao().count_questions_by(*fields)


def get_admin_overview_stats(days=14):
    """管理后台概览：用户增长 + 答题使用趋势（只读聚合）。"""
    return _get_dao().get_admin_overview_stats(days=days)


def get_question_count(exam_type=None):
    """获取题库统计，可按 exam_type 过滤"""
    qs = load_questions()
    if exam_type:
        qs = [q for q in qs if q.get("exam_type") == exam_type]
    return {
        "total": len(qs),
        "single": sum(1 for q in qs if q["type"] == "single"),
        "multi": sum(1 for q in qs if q["type"] == "multi"),
        "judge": sum(1 for q in qs if q["type"] == "judge"),
        "案例题": sum(1 for q in qs if q["type"] == "案例题"),
    }


def get_questions_by_type(question_type, exam_type=None):
    """按题型获取题目，可按 exam_type 过滤"""
    qs = load_questions()
    if exam_type:
        qs = [q for q in qs if q.get("exam_type") == exam_type]
    return [q for q in qs if q["type"] == question_type]


def get_available_exam_types():
    """获取可见题库 [(code, label), ...]：注册表 ∪ questions 里实际出现的题库。

    注册表由管理员界面维护，因此「已建立但还没导入题目的空题库」也会出现。
    DAO 侧对尚未跑注册表 DDL 的老库有兜底，不会让应用起不来。
    """
    return _get_dao().get_available_exam_types(user_id=_visible_user_id())


# ============================
# 题库注册表（管理员界面）
# ============================

def list_exam_banks(include_all=False, public_only=False):
    """可见题库列表；include_all=True 仅管理员可用，列出所有用户创建的题库。

    public_only=True 只返回公共基础题库，供管理后台使用（用户私人题库不归管理员管）。
    """
    return _get_dao().list_exam_banks(user_id=_visible_user_id(), include_all=include_all,
                                      public_only=public_only)


def get_exam_bank(exam_type, owner_id=None):
    """取一个题库注册行（含考试配置），不存在返回 {}。"""
    return _get_dao().get_exam_bank(exam_type, owner_id=owner_id,
                                    user_id=_visible_user_id())


def upsert_exam_bank(bank):
    """新建/覆盖题库注册行。"""
    result = _get_dao().upsert_exam_bank(bank)
    _invalidate_version_cache()
    invalidate_rerun_cache()
    return result


def delete_exam_bank(exam_type, owner_id):
    """删除题库自身数据（题目/案例/板块/注册）；**用户数据一行不动**。

    用户记录里指向这些题的 question_id 会变成「已下架题目」，由页面层显示占位。
    """
    result = _get_dao().delete_exam_bank(exam_type, owner_id)
    _invalidate_version_cache()
    invalidate_rerun_cache()
    return result


def list_exam_categories(exam_type=None, owner_id=None, include_all=False):
    return _get_dao().list_exam_categories(
        exam_type=exam_type, owner_id=owner_id,
        user_id=_visible_user_id(), include_all=include_all)


def upsert_exam_category(category):
    return _get_dao().upsert_exam_category(category)


def delete_exam_category(exam_type, owner_id, category):
    return _get_dao().delete_exam_category(exam_type, owner_id, category)


def backfill_exam_registry():
    """把现有题库/板块补进注册表（幂等，不覆盖管理员改过的配置）。"""
    result = _get_dao().backfill_exam_registry()
    _invalidate_version_cache()
    invalidate_rerun_cache()
    return result


def export_exam_bank_data(exam_type, owner_id):
    """导出题库全部数据（删除前留档）。"""
    return _get_dao().export_exam_bank_data(exam_type, owner_id)


def export_user_data(user_id):
    """导出用户全部数据（删除前留档）。"""
    return _get_dao().export_user_data(user_id)


def delete_user_data(user_id):
    """彻底删除用户及其所有数据（管理员专用）。"""
    result = _get_dao().delete_user_data(user_id)
    _invalidate_version_cache()
    invalidate_rerun_cache()
    return result


def get_questions_by_exam_type(exam_type):
    """获取指定 exam_type 的全部题目"""
    qs = load_questions()
    return [q for q in qs if q.get("exam_type") == exam_type]


# ============================
# 案例题管理
# ============================

def load_case_studies(exam_type=None, subject_key=None):
    """加载案例（可按 exam_type / 科目 subject_key 过滤）；游客只读公共案例。"""
    return _get_dao().load_case_studies(
        exam_type=exam_type, subject_key=subject_key, user_id=_visible_user_id())


def save_case_studies(case_studies, owner_id=None):
    """批量保存案例背景（owner_id=None 表示当前用户自己的题库）"""
    return _get_dao().save_case_studies(case_studies, owner_id=owner_id)


def get_case_sub_questions(case_id):
    """获取某个案例的全部子题"""
    return _get_dao().get_case_sub_questions(case_id)


def _group_case_questions(questions):
    """把题池内的案例题按 case_study_id 归组（组内按 index_num 排序）

    返回: dict {case_study_id: [子题, ...]}，只含真正有子题的案例
    """
    pool = {}
    for q in questions:
        if q.get("type") != "案例题":
            continue
        cid = q.get("case_study_id")
        if cid:
            pool.setdefault(cid, []).append(q)
    for cid in pool:
        pool[cid].sort(key=lambda x: x.get("index_num", 0) or 0)
    return pool


def get_case_group_count(exam_type=None, questions=None):
    """统计题池内的**案例个数**（一个案例 = 一组子题）"""
    if questions is None:
        questions = [
            q for q in load_questions()
            if not exam_type or q.get("exam_type") == exam_type
        ]
    return len(_group_case_questions(questions))


def extract_case_questions(case_count, exam_type=None, questions=None):
    """按「案例个数」抽取案例题（综合训练 / 模拟考试共用）

    - case_count: 目标**案例个数**（不是一个案例题，而是"几个案例"）。
      例：case_count=1 → 抽 1 个案例，该案例下有多少子题就带出多少子题，
      **不对子题数量做限制**（2026-09-28 用户明确）。
      <=0 时返回空列表。
    - 抽取规则：把候选题池中的案例随机打乱，取前 case_count 个案例的**全部**子题。
    - 只取**本次题池内**的案例，避免抽到当前题库/板块之外的案例题。
    - 返回: list[dict] 案例子题，按案例内 index_num 排序；每项带 case_background。
    """
    if not case_count or case_count <= 0:
        return []

    # 题池：显式传入的优先（-- 综合/专项按 exam_type 过滤后的题集）
    if questions is None:
        questions = [
            q for q in load_questions()
            if not exam_type or q.get("exam_type") == exam_type
        ]

    pool_cases = _group_case_questions(questions)
    if not pool_cases:
        return []

    # 案例元信息（背景文本）从 case_studies 取，用于回填缺失的 case_background
    meta = {cs["id"]: cs for cs in load_case_studies(exam_type=exam_type)}
    case_ids = list(pool_cases.keys())
    random.shuffle(case_ids)

    # 按"案例个数"取：取够 case_count 个案例即停，子题数不限
    selected_subs = []
    for cid in case_ids[:case_count]:
        selected_subs.extend(pool_cases[cid])

    # 回填案例背景（子题记录本身已带 case_background，缺失时从 case_studies 补）
    for sub in selected_subs:
        if not sub.get("case_background"):
            cs = meta.get(sub.get("case_study_id"), {})
            sub["case_background"] = cs.get("title", "")
    return selected_subs


# ============================
# 智能去重
# ============================

def dedup_import(existing_questions, new_questions):
    """
    智能去重导入
    返回: (合并后题库, added_count, skipped_count, 详细日志)
    """
    existing_md5s = {q["md5"] for q in existing_questions}
    added = 0
    skipped = 0
    log = []

    for q in new_questions:
        if q["md5"] in existing_md5s:
            skipped += 1
            log.append(f"  ⏭️ 跳过重复题: [{q['source_file']}] 第{q['index']}题 - {q['question'][:30]}...")
        else:
            existing_questions.append(q)
            existing_md5s.add(q["md5"])
            added += 1

    return existing_questions, added, skipped, log


# ============================
# 错题库管理
# ============================

def load_wrong_questions(exam_type=None):
    """加载错题库（通过 DataAccess 抽象层）
    
    Args:
        exam_type: 考试类型过滤。None 时返回全部。
    """
    return _get_dao().load_wrong_questions(exam_type=exam_type)


def save_wrong_questions(wrong_list, exam_type=None):
    """保存错题库（通过 DataAccess 抽象层）
    
    Args:
        wrong_list: 错题 ID 列表（元素可以是 str 或 (qid, exam_type) 元组）
        exam_type: 考试类型。若 wrong_list 元素是 str，则此参数用于自动填充。
    """
    _get_dao().save_wrong_questions(wrong_list, exam_type=exam_type)


def add_wrong_record(question_id, user_answer):
    """
    记录错题 - 以最后一次答题为准
    新规则：答错次数 >= 答对次数 才记入错题本
    错题库仅存储 question_id 列表，统计数字统一从 question_stats 表读取

    实现上委托给 batch_update_wrong_and_stats，确保错题库和统计在同一事务内更新。
    """
    batch_update_wrong_and_stats(
        wrong_qids=[(question_id, user_answer)],
        correct_qids=[],
        stats_updates=[(question_id, False)],
    )


def add_correct_record(question_id):
    """
    记录答对 - 以最后一次答题为准
    新规则：答对后若 答错次数 < 答对次数，从错题本移除
    错题库仅存储 question_id 列表

    实现上委托给 batch_update_wrong_and_stats，确保错题库和统计在同一事务内更新。
    """
    batch_update_wrong_and_stats(
        wrong_qids=[],
        correct_qids=[question_id],
        stats_updates=[(question_id, True)],
    )


# ============================
# 批量操作 - 减少数据库 I/O 次数，提升性能
# ============================

def _extract_qids_from_wrong_list(wrong_list):
    """兼容新旧格式：从错题库提取 question_id 列表"""
    if not wrong_list:
        return []
    if isinstance(wrong_list[0], dict):
        # 旧格式：[{"question_id": "...", "wrong_count": N, ...}]
        return [w["question_id"] for w in wrong_list]
    # 新格式：["qid1", "qid2", ...]
    return wrong_list


def batch_update_wrong_and_stats(wrong_qids, correct_qids, stats_updates,
                                      uncertain_map=None, exam_record=None,
                                      user_id=None, exam_type=None,
                                      answer_records=None,
                                      mock_exam_record=None, delete_draft_key=None):
    """
    批量更新错题库和题目答题统计（委托 DAO 单事务完成）。
    新规则：答错次数 >= 答对次数 → 记入错题本
    - wrong_qids: list of (question_id, user_answer) 本次答错的
    - correct_qids: list of question_id 本次答对的
    - stats_updates: list of (question_id, is_correct) 需要更新统计的
    - uncertain_map: dict {qid: bool} 答题者自评不确定性标记
    - exam_record: 可选，考试记录 dict，在同一事务内写入
    - user_id: 可选，**显式指定归属用户**（提交页必传 st.session_state._user_id）。
      不传则用当前上下文 —— 那是模块级全局，可能被同进程其他 session 覆盖（串号）。
    - exam_type: 可选，exam_records / mock_exam_records / answer_records 的题库归属
      （缺省时由 DAO 回退 DEFAULT_EXAM_TYPE 或按题目自身的 exam_type 推断）
    - answer_records / mock_exam_record / delete_draft_key: 可选，同事务内一并写入，
      把「提交试卷」的 4 次连接/事务压成 1 次。

    返回值：本次写库后**受影响题目**的统计 {question_id: stats}，字段与
    load_question_stats 同形 —— 交给 refresh_stats_cache_after_submit() 增量刷新页面缓存。
    """
    global _rerun_cache_stats
    _updated = _get_dao().batch_update_wrong_and_stats(
        wrong_qids, correct_qids, stats_updates,
        uncertain_map=uncertain_map,
        exam_record=exam_record,
        exam_type=exam_type,
        user_id=user_id,
        answer_records=answer_records,
        mock_exam_record=mock_exam_record,
        delete_draft_key=delete_draft_key,
    )
    # 🩸 必须清空统计缓存：片段重跑不会执行 app.py 里的 invalidate_rerun_cache()，
    # 缓存会跨片段帧存活 → 不清的话提交后的「刷新统计缓存」读到的还是旧值。
    _rerun_cache_stats = {}
    return _updated


def refresh_stats_cache_after_submit(session_state, cache_key, exam_type_key,
                                     exam_type, updated_stats, user_id=None):
    """提交后刷新**页面级**统计缓存：能用增量就增量，拿不到才回退全量重读。

    四个答题页（模拟考 / 专项训练 / 巩固练习 / 错题本）提交后都要刷新自己的
    stats_cache —— 结果页依赖它，否则每题回查一次库。原来是 `load_question_stats()`
    全量重读（该用户该题库上千行 + 逐行 json.loads，云端实测 0.3~0.6 秒）。

    现在 batch_update_wrong_and_stats 直接把「本次刚写进库的那 N 条统计」返回，
    字段与全量读同形（含动态算出的 retention_due），所以：
      · 缓存存在 + exam_type 一致 + 有增量 → 只 update 这 N 条
        （与全量读等价：本次写库只改动了这 N 条，其余行没动）
      · 缓存缺失 / 题库不一致 / 没有增量 → 回退全量重读（行为与改造前完全一致）
    """
    cache = session_state.get(cache_key)
    if cache is not None and session_state.get(exam_type_key) == exam_type and updated_stats:
        cache.update(updated_stats)
        return cache
    session_state[cache_key] = load_question_stats(exam_type=exam_type, user_id=user_id)
    session_state[exam_type_key] = exam_type
    return session_state[cache_key]


def _recalc_mastery_fields(stats_entry):
    """
    根据答题统计重新计算掌握度等级、置信度、不稳定标记
    直接修改传入的 stats_entry 字典
    """
    cc = stats_entry.get("correct_count", 0)
    wc = stats_entry.get("wrong_count", 0)
    total = cc + wc
    history = stats_entry.get("answer_history", [])

    if total == 0:
        stats_entry["mastery_level"] = 0
        stats_entry["confidence"] = 0.0
        stats_entry["unstable"] = False
        stats_entry["retention_due"] = False
        return

    accuracy = cc / total if total > 0 else 0

    # ---- 掌握度等级 ----
    if accuracy >= 0.9 and total >= 5 and len(history) >= 3 and all(history[-3:]):
        level = 5
    elif accuracy >= 0.8 and total >= 3:
        level = 4
    elif accuracy >= 0.6:
        level = 3
    elif total > 2:
        level = 2
    else:
        level = 1

    stats_entry["mastery_level"] = level

    # ---- 置信度 (0.0–1.0) ----
    sample_factor = min(total / 10, 1.0)
    changes = sum(1 for i in range(1, len(history)) if history[i] != history[i - 1])
    stability = 1.0 - min(changes / max(len(history), 1), 1.0)
    confidence = round(sample_factor * 0.6 + stability * 0.4, 2)
    stats_entry["confidence"] = confidence

    # ---- 不稳定检测 ----
    has_correct = any(h for h in history)
    last_wrong = len(history) > 0 and not history[-1]
    changes_count = sum(1 for i in range(1, len(history)) if history[i] != history[i - 1])
    unstable = False
    if has_correct and last_wrong and changes_count < 2:
        unstable = True  # 消退型
    elif changes_count >= 2:
        unstable = True  # 波动型
    stats_entry["unstable"] = unstable


def batch_add_answer_records(records, exam_type=None, user_id=None):
    """
    批量追加答题过程记录（通过 DataAccess 抽象层）

    user_id: 可选，显式指定归属用户（提交页必传），避免进程级全局被其他 session 覆盖。
    """
    _get_dao().batch_add_answer_records(records, exam_type=exam_type, user_id=user_id)


def get_top_wrong_questions(count=50, exam_type=None, user_id=None):
    """
    获取答错次数最多的N道题（含完整题目信息）
    改为直接调用 DAO 的 SQL 层排序+Limit，避免三重全量加载
    返回: list[tuple(question_dict, wrong_count)]

    user_id: 可选，显式指定归属用户（片段/fragment 内调用必传 —— 片段帧不执行 app.py，
    全局身份可能被同进程其他 session 覆盖）。
    """
    items = _get_dao().get_all_wrong_with_stats(exam_type, limit=count, user_id=user_id)
    result = []
    for item in items:
        q = {
            "id": item["question_id"],
            "question": item["question"],
            "type": item["type"],
            "options": item["options"],
            "answer": item["answer"],
            "explanation": item.get("explanation", ""),
            "category": item.get("category", ""),
            "exam_type": exam_type or "心理学会咨询师四级",
            "case_study_id": item.get("case_study_id"),
            "case_background": item.get("case_background", ""),
        }
        result.append((q, item["wrong_count"]))
    return result


def remove_wrong_question(question_id):
    """从错题库移除某题（兼容新旧格式）"""
    wrong_qids = _extract_qids_from_wrong_list(load_wrong_questions())
    if question_id in wrong_qids:
        wrong_qids.remove(question_id)
    save_wrong_questions(wrong_qids)


def clear_all_wrong():
    """清空错题库"""
    save_wrong_questions([])


def get_wrong_stats(exam_type=None, user_id=None):
    """获取错题统计，可按 exam_type 过滤
    委托 DAO 层单连接 SQL JOIN 版本，避免三重全量加载

    user_id: 可选，显式指定归属用户（片段内调用必传）。"""
    return _get_dao().get_wrong_stats(exam_type, user_id=user_id)


def get_all_wrong_with_stats(exam_type=None):
    """
    获取所有错题，附带答题统计，按易错程度排序
    排序规则：(wrong_count - correct_count) 由大到小
    可按 exam_type 过滤
    统计数字统一从 question_stats 表读取
    返回: list[dict]，每项包含完整题目信息 + wrong_count / correct_count / diff
    """
    wrong_qids = _extract_qids_from_wrong_list(load_wrong_questions())
    questions = load_questions()
    q_map = {q["id"]: q for q in questions}
    stats = load_question_stats()

    type_labels = {"single": "单选", "multi": "多选", "judge": "判断", "案例题": "案例题", "indefinite": "不定项"}

    result = []
    for qid in wrong_qids:
        if qid not in q_map:
            continue
        q = q_map[qid]
        if exam_type and q.get("exam_type") != exam_type:
            continue
        s = stats.get(qid, {})
        wc = s.get("wrong_count", 0)
        cc = s.get("correct_count", 0)
        diff = wc - cc

        result.append({
            "question_id": qid,
            "question": q["question"],
            "type": q["type"],
            "type_label": type_labels.get(q["type"], q["type"]),
            "options": q.get("options", {}),
            "answer": q["answer"],
            "explanation": q.get("explanation", ""),
            "category": q.get("category", infer_category(q.get("source_file", ""))),
            "case_study_id": q.get("case_study_id"),
            "case_background": q.get("case_background") or "",
            "wrong_count": wc,
            "correct_count": cc,
            "diff": diff,
        })

    # 按 (wrong_count - correct_count) 降序排列
    result.sort(key=lambda x: x["diff"], reverse=True)
    return result


def get_top_wrong_by_history(top_n=20, exam_type=None):
    """
    高频错题 TOP N（历史口径）：当前题库所有答过的题中，
    按历史累计答错次数降序取前 N 题（含已移出错题本的题）——
    与首页统计「高频错题 TOP 20」口径一致，供错题本模块展示完整题目+解析。
    排序：wrong_count 降序 → (wrong_count - correct_count) 降序 → 题号升序（保证稳定）。
    返回: list[dict]，每项包含完整题目信息 + wrong_count / correct_count / diff
    """
    stats = load_question_stats(exam_type=exam_type)
    # 所有答错次数 > 0 的题（不限当前错题本，含已移出的题）
    candidates = [qid for qid, s in stats.items() if s.get("wrong_count", 0) > 0]
    if not candidates:
        return []

    def _rank_key(qid):
        s = stats.get(qid, {})
        wc = s.get("wrong_count", 0)
        cc = s.get("correct_count", 0)
        return (-wc, -(wc - cc), qid)

    candidates.sort(key=_rank_key)

    questions = load_questions()
    q_map = {q["id"]: q for q in questions}
    type_labels = {"single": "单选", "multi": "多选", "judge": "判断", "案例题": "案例题", "indefinite": "不定项"}

    result = []
    for qid in candidates:
        if len(result) >= top_n:
            break
        q = q_map.get(qid)
        if q is None:
            continue  # 题目已被删除（如私人题库被移除），跳过防断链（不占名额）
        s = stats.get(qid, {})
        wc = s.get("wrong_count", 0)
        cc = s.get("correct_count", 0)
        result.append({
            "question_id": qid,
            "question": q["question"],
            "type": q["type"],
            "type_label": type_labels.get(q["type"], q["type"]),
            "options": q.get("options", {}),
            "answer": q["answer"],
            "explanation": q.get("explanation", ""),
            "category": q.get("category", infer_category(q.get("source_file", ""))),
            "case_study_id": q.get("case_study_id"),
            "case_background": q.get("case_background") or "",
            "wrong_count": wc,
            "correct_count": cc,
            "diff": wc - cc,
        })
    return result


# ============================
# 配置管理
# ============================

def load_config():
    """加载配置（通过 DataAccess 抽象层）"""
    return _get_dao().load_config()


def save_config(config):
    """保存配置（通过 DataAccess 抽象层）"""
    _get_dao().save_config(config)


# ============================
# 知识板块推断
# ============================

CATEGORY_MAP = {
    # 咨询实务模块（5个）
    "咨询实务1": "心理咨询会谈技术",
    "咨询实务2": "情绪调节与压力管理",
    "咨询实务3": "心理危机识别",
    "咨询实务4": "家庭教育与心理健康科普",
    "咨询实务5": "心理咨询专业伦理与相关法律规范",
    # 基础理论模块（6个）
    "基础理论1": "心理学导论",
    "基础理论2": "社会心理学",
    "基础理论3": "人格心理学",
    "基础理论4": "发展心理学",
    "基础理论5": "异常心理学",
    "基础理论6": "咨询心理学",
}

# 模拟考试两大科目的超类 → 具体模块映射
SUPER_CATEGORY_MAP = {
    "心理学综合": [
        "心理学导论", "社会心理学", "人格心理学",
        "发展心理学", "异常心理学", "咨询心理学",
    ],
    "咨询实务": [
        "心理咨询会谈技术", "情绪调节与压力管理",
        "心理危机识别", "家庭教育与心理健康科普",
        "心理咨询专业伦理与相关法律规范",
        # 三级题库板块
        "心理咨询通用技术", "心理测量与心理评估",
        "认知行为咨询方法", "人本主义咨询方法",
        "团体心理辅导", "心理咨询伦理", "心理危机干预",
    ],
}

# 掌握度等级标签（0-5）
MASTERY_LABELS = {
    0: "未学习",
    1: "初识",
    2: "学习中",
    3: "基本掌握",
    4: "掌握",
    5: "熟练",
}


def infer_category(source_file):
    """
    根据 source_file 推断知识板块（细化到具体模块）
    文件名格式如: 【咨询实务1】心理咨询会谈技术.docx 或 【基础理论3】人格心理学.docx
    返回具体模块名: "心理学导论" | "社会心理学" | "人格心理学" | ...
    """
    if not source_file:
        return "其他"
    for key, cat in CATEGORY_MAP.items():
        if key in source_file:
            return cat
    return "其他"


def get_category_count():
    """获取各知识板块的题目统计"""
    qs = load_questions()
    cats = {}
    for q in qs:
        cat = q.get("category", infer_category(q.get("source_file", "")))
        cats[cat] = cats.get(cat, 0) + 1
    return cats


def get_category_training_stats(questions):
    """
    获取每个知识板块的答题统计（用于专项训练首页展示）
    返回: dict {板块名: {"total": N, "answered": N, "correct": N, "wrong": N}}
      - total: 该板块总题数
      - answered: 已答过至少一次的题数（correct_count + wrong_count > 0）
      - correct: 已答题中不在错题库的题数（已掌握）
      - wrong: 已答题中仍在错题库的题数
      保证: answered = correct + wrong（每道已答题只归入一边）
    """
    stats = load_question_stats()
    wrong_list = load_wrong_questions()

    # 构建 qid -> category 映射
    qid_to_cat = {}
    for q in questions:
        qid_to_cat[q.get("id", "")] = q.get("category", "其他")

    # 构建错题 qid 集合（O(1) 查找）
    wrong_qids = set(_extract_qids_from_wrong_list(wrong_list))

    # 初始化结果
    result = {}
    for q in questions:
        cat = q.get("category", "其他")
        if cat not in result:
            result[cat] = {"total": 0, "answered": 0, "correct": 0, "wrong": 0}
        result[cat]["total"] += 1

    # 单次遍历：基于同一数据源统一判定 answered / correct / wrong
    for qid, s in stats.items():
        cat = qid_to_cat.get(qid)
        if cat is None:
            continue
        if cat not in result:
            result[cat] = {"total": 0, "answered": 0, "correct": 0, "wrong": 0}
        # 有答题记录才算已答
        if s.get("correct_count", 0) + s.get("wrong_count", 0) > 0:
            result[cat]["answered"] += 1
            # 对/错由错题库判定（保证二选一，无重叠无遗漏）
            if qid in wrong_qids:
                result[cat]["wrong"] += 1
            else:
                result[cat]["correct"] += 1

    return result


# ============================
# 答题过程记录（每题的全量记录）
# ============================

def load_answer_records(exam_type=None):
    """加载答题过程记录（通过 DataAccess 抽象层）"""
    return _get_dao().load_answer_records(exam_type=exam_type)


def save_answer_records(records):
    """保存答题过程记录（通过 DataAccess 抽象层）"""
    _get_dao().save_answer_records(records)


def add_answer_record(question_id, user_answer, is_correct, mode="study", session_id=""):
    """
    记录每次答题的过程，无论对错（通过 DataAccess 抽象层）
    """
    _get_dao().batch_add_answer_records([{
        "question_id": question_id,
        "user_answer": user_answer,
        "is_correct": is_correct,
        "mode": mode,
        "session_id": session_id,
    }])


# ============================
# 考试记录
# ============================

def load_exam_records(exam_type=None):
    """加载考试记录（通过 DataAccess 抽象层）
    
    Args:
        exam_type: 考试类型过滤。None 时返回全部。
    """
    return _get_dao().load_exam_records(exam_type=exam_type)


def save_exam_record(record, exam_type=None):
    """保存一条考试记录（通过 DataAccess 抽象层）"""
    _get_dao().append_exam_record(record, exam_type=exam_type)


# ============================
# 背题历史记录（每次背题会话的持久化）
# ============================

def load_study_records(exam_type=None):
    """加载背题历史记录（通过 DataAccess 抽象层）"""
    return _get_dao().load_study_records(exam_type=exam_type)


def save_study_record(record, exam_type=None):
    """保存一条背题历史记录（通过 DataAccess 抽象层）"""
    _get_dao().append_study_record(record, exam_type=exam_type)


def update_study_record(session_id, update_data):
    """更新指定背题会话的记录（通过 DataAccess 抽象层）"""
    _get_dao().update_study_record(session_id, update_data)


def find_study_record(session_id):
    """查找指定会话的背题记录（通过 DataAccess 抽象层）"""
    return _get_dao().find_study_record(session_id)


# ============================
# 模拟考试记录（固定两科，不可配置）
# ============================


def load_mock_exam_records(exam_type=None):
    """加载模拟考试记录（通过 DataAccess 抽象层）
    
    Args:
        exam_type: 考试类型过滤。None 时返回全部。
    """
    return _get_dao().load_mock_exam_records(exam_type=exam_type)


def save_mock_exam_record(record, exam_type=None, user_id=None):
    """保存一条模拟考试记录（通过 DataAccess 抽象层）"""
    _get_dao().append_mock_exam_record(record, exam_type=exam_type, user_id=user_id)


# ============================
# 备份
# ============================

def backup_data():
    """备份数据

    · SQLite 模式：把整个 exmsys.db 复制到 data/backup/
    · 云端 PostgreSQL 模式（Supabase / Neon / Aiven 等）：**不做本地文件备份**
      （数据在云上，本地根本没有库文件）。这里只返回时间戳，
      界面按托管商给不同提示（各家免费版的备份策略不同，见 pages/settings.py）。
    """
    ensure_dirs()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    from utils.data_access import get_db_mode
    if get_db_mode() == "supabase":
        return timestamp
    src = Path(SQLITE_DB)
    if src.exists():
        dst = BACKUP_DIR / f"{timestamp}_exmsys.db"
        shutil.copy2(src, dst)
    return timestamp


# ============================
# 题目抽取工具
# ============================

# 2026-12-24 用户确认简化：主抽题收敛为「错题/上次答错 → 从未答过 → 最久未答优先(LRU)」。
# 波动/消退/自评不确定等掌握度属性不再参与通用抽题，集中在「巩固练习」专项处理；
# 配额表与跨轮冷却不再是主抽题机制。下列常量与辅助函数仅保留供历史验证脚本兼容。
_PRIORITY_TIER_RATIOS = {1: 0.30, 2: 0.12, 3: 0.22, 4: 0.28, 5: 0.08}
_PRIORITY_COOLDOWN_ROUNDS = 3
_PRIORITY_COOLDOWN_FACTOR = 0.45


def _load_recent_question_ids(rounds=_PRIORITY_COOLDOWN_ROUNDS):
    """取最近 rounds 轮出过的题号→出现轮数（跨轮冷却用）。

    ⚠️ 只在真实应用上下文（_dao 已初始化）才查库；离线单元测试里 _dao=None，
    直接返回空 Counter，保证 _priority_sample 可纯函数离线运行。
    结果按 user_id 做 per-rerun 缓存，一次抽题的 4 次题型调用只查一次库。
    任何异常都降级为「无冷却」，绝不让抽题因统计查询失败而崩。
    """
    global _rerun_cache_recent_qids, _rerun_cache_recent_qids_user
    if _dao is None:
        return {}
    if (_rerun_cache_recent_qids is not None
            and _rerun_cache_recent_qids_user == _current_user_id):
        return _rerun_cache_recent_qids
    try:
        if hasattr(_dao, "load_recent_question_ids"):
            rows = _dao.load_recent_question_ids(rounds=rounds)
        else:
            # 兼容旧 DAO：只在确实存在该方法时走轻量查询
            return {}
        cnt = Counter()
        for qid, times in rows:
            if qid:
                cnt[qid] += int(times or 1)
        _rerun_cache_recent_qids = cnt
        _rerun_cache_recent_qids_user = _current_user_id
        return cnt
    except Exception:
        return {}


def _allocate_priority_quotas(sizes: dict, total: int, ratios: dict) -> dict:
    """按 ratios 把 total 个名额分给各档，受各档题量 sizes 约束，空档额度自动重分配。"""
    quotas = {k: 0 for k in sizes}
    remaining = max(0, int(total))
    active = {k for k in sizes if sizes[k] > 0}
    while remaining > 0 and active:
        rsum = sum(ratios.get(k, 1.0) for k in active) or 1.0
        gave = 0
        for k in list(active):
            raw = remaining * ratios.get(k, 1.0) / rsum
            take = min(sizes[k] - quotas[k], int(raw))
            if take > 0:
                quotas[k] += take
                gave += take
        if gave == 0:
            # 名额小于各档配额取整值时（如单题型只抽 1 题），按「配额占比最高」
            # 补 1，而不是按剩余容量最大 —— 后者会让低顺位的大档反超高顺位档，
            # 与六档顺序语义冲突（实测：上次答错 1 题 vs 掌握不牢 2 题时，
            # 旧兜底把唯一名额给了第 4 档）。容量只作同权重时的次级排序。
            k = max(active, key=lambda x: (ratios.get(x, 1.0), sizes[x] - quotas[x]))
            quotas[k] += 1
            gave = 1
        remaining -= gave
        active = {k for k in active if quotas[k] < sizes[k]}
    return quotas


def _weighted_sample_without_replacement(items: list, k: int, weight_fn) -> list:
    """按 weight_fn 做不放回加权随机抽样（Efraimidis-Spirakis 算法）。

    为什么不用「排序取前 N」：确定性全序会把整轮锁定在同一个
    (正确率, 作答次数) 窄带（用户实测一轮 60 题全是 8 次），
    连续几轮看似在换题，实际始终在同一批特征里打转。
    加权随机让每道题都有非零机会，同时高权重题显著更易入选。
    """
    if k <= 0 or not items:
        return []
    keyed = []
    for q in items:
        wt = max(1e-6, float(weight_fn(q)))
        keyed.append((random.random() ** (1.0 / wt), q))
    keyed.sort(key=lambda x: x[0], reverse=True)
    return [q for _, q in keyed[:min(k, len(keyed))]]


def _priority_sample(question_list, count, wrong_ids=None, stats=None, recent_qids=None):
    """
    三段式出题优先级（2026-12-24 用户确认简化，替代原六档+配额+冷却）：

      1) 错题本（wrong_count > 0 且 wrong_count >= correct_count）→ 上次答错
         （last_correct is False）：绝对优先、按档序全量先抽，受 count 硬上限截断；
      2) 从未答过（correct == 0 且 wrong == 0）：优先补齐覆盖盲区；
      3) 其余：按「距上次答题时间」最久未答优先（LRU 轮转）。

    【为什么这么简化】波动/消退/自评不确定等掌握度属性集中在「巩固练习」处理，
    通用抽题（模拟考/综合练习/专项训练）不再重复解释这些属性。
    【为什么不会锁死】LRU 按 last_answer_time 精确时间戳升序，答完即刷新该时间戳，
    这题自动排到队尾，下一轮自然轮到其他题，无需配额表与跨轮冷却系数即可全覆盖。
    【为什么不用确定性全序】同档内做随机打散、时间戳并列时随机，避免把整轮锁在
    同一批题里（历史上「排序取前 N」曾出现一轮 60 题全是答过 8 次的题）。
    【count 语义】本函数返回长度上限，任何档位都不得撑破；第 1 段的「全量」
    指「优先取完、抽到名额用尽为止」，超出的留到下一轮。
    """
    if not question_list or count <= 0:
        return []
    if stats is None:
        stats = load_question_stats()

    # 1) 三段归类（互斥）
    wrong_book, last_wrong, fresh, rest = [], [], [], []
    for q in question_list:
        s = stats.get(q.get("id", ""), {}) or {}
        c, w = int(s.get("correct_count") or 0), int(s.get("wrong_count") or 0)
        if w > 0 and w >= c:
            wrong_book.append(q)                       # 第 1 段：错题本
        elif s.get("last_correct") is False:
            last_wrong.append(q)                       # 第 1 段：上次答错
        elif c == 0 and w == 0:
            fresh.append(q)                            # 第 2 段：从未答过
        else:
            rest.append(q)                             # 第 3 段：其余按 LRU

    def _last_ts(q):
        s = stats.get(q.get("id", ""), {}) or {}
        t = s.get("last_answer_time") or s.get("first_answer_time")
        if not t:
            return 0.0
        try:
            return datetime.fromisoformat(str(t)).timestamp()
        except (ValueError, TypeError, OverflowError):
            return 0.0

    # 2) 按段序抽取；段内随机打散，避免确定性全序锁死
    selected = []
    remaining = int(count)
    for bucket in (wrong_book, last_wrong, fresh):
        if remaining <= 0:
            break
        take = min(remaining, len(bucket))
        if take > 0:
            random.shuffle(bucket)
            selected.extend(bucket[:take])
            remaining -= take

    # 3) 剩余名额：最久未答优先，时间戳并列时随机打散
    if remaining > 0 and rest:
        rest.sort(key=lambda q: (_last_ts(q), random.random()))
        selected.extend(rest[:remaining])

    return selected


def _balanced_sample_by_type(questions_by_cat, total_count, wrong_ids=None, stats=None):
    """
    从各子类别中均匀分配配额抽取题目（含优先级排序）
    - questions_by_cat: {类别名: [题目列表]}
    - 每类别分配 base = total_count // n 道，前 extra 个类别多 1 道
    - 配额未用完时从剩余题目中补齐（仍按优先级）
    """
    if total_count <= 0:
        return []

    # 过滤非空类别
    active = {cat: qs for cat, qs in questions_by_cat.items() if qs}
    if not active:
        return []

    cats = list(active.keys())
    random.shuffle(cats)
    n = len(cats)

    base = total_count // n
    extra = total_count % n

    selected = []
    selected_ids = set()
    remaining = total_count

    # 第一轮：每类别分配配额
    for i, cat in enumerate(cats):
        available = active[cat]
        quota = base + (1 if i < extra else 0)
        quota = min(quota, len(available), remaining)

        if quota > 0:
            picked = _priority_sample(available, quota, wrong_ids, stats)
            selected.extend(picked)
            for q in picked:
                selected_ids.add(q.get("id", ""))
            remaining -= quota

    # 第二轮：配额未用完，从各板块剩余题目中补齐
    if remaining > 0:
        leftover = []
        for cat in cats:
            for q in active[cat]:
                if q.get("id", "") not in selected_ids:
                    leftover.append(q)
        extra_picked = _priority_sample(leftover, min(remaining, len(leftover)), wrong_ids, stats)
        selected.extend(extra_picked)

    return selected


_MOCK_DECK_CONFIG_KEY = "mock_decks"


def _load_mock_decks(user_id=None):
    """读取当前用户的模拟考试洗牌袋状态（存 user_config 单键，不新建表）"""
    try:
        raw = _get_dao().get_user_config_value(_MOCK_DECK_CONFIG_KEY, {}, user_id=user_id)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_mock_decks(decks, user_id=None):
    """持久化模拟考试洗牌袋状态"""
    _get_dao().set_user_config_value(_MOCK_DECK_CONFIG_KEY, decks, user_id=user_id)


def _deck_refill(pool_ids, need, remaining, drawn):
    """补足牌堆：先补本周期从未抽过的牌，全部抽过才开启新周期。

    保证「每道题在本周期内至多出现一次」；即使 need 不能整除题库大小，
    也不会在覆盖全池之前提前重复某几道题。
    """
    while len(remaining) < need:
        in_remain = set(remaining)
        in_drawn = set(drawn)
        never = [qid for qid in pool_ids if qid not in in_remain and qid not in in_drawn]
        if never:
            random.shuffle(never)
            remaining = remaining + never
            continue
        # 本周期已全部抽过：剩余牌保留在前，其余牌重新洗牌，开启新周期
        drawn = []
        rest = [qid for qid in pool_ids if qid not in in_remain]
        random.shuffle(rest)
        remaining = remaining + rest
        break
    return remaining, drawn


def _deck_state(decks, dk, id_map):
    """规范化牌堆状态：{'remaining': [...], 'drawn': [...]}，兼容旧列表格式"""
    raw = decks.get(dk)
    if isinstance(raw, dict):
        rem_raw, drawn_raw = raw.get("remaining") or [], raw.get("drawn") or []
    elif isinstance(raw, list):
        rem_raw, drawn_raw = raw, []
    else:
        rem_raw, drawn_raw = [], []
    seen = set()
    remaining = []
    for qid in rem_raw:
        if qid in id_map and qid not in seen:
            seen.add(qid)
            remaining.append(qid)
    drawn = []
    for qid in drawn_raw:
        if qid in id_map and qid not in seen:
            seen.add(qid)
            drawn.append(qid)
    return remaining, drawn


def draw_from_mock_deck(items, need, deck_key, deck_subkey="", user_id=None):
    """洗牌袋轮转随机：仅用于模拟考试，不读任何答题统计、不掺优先级。

    每个（用户 × 题库 × 科目 × 题型/案例）维护一副牌：
      - 牌堆保存本周期尚未抽过的 ID（随机顺序），另记录本周期已抽过的 ID；
      - 每次从牌头取 need 张并移出牌堆；
      - 剩余不足 need 时先补本周期从未抽过的牌，全池抽完才重新洗牌开新周期；
      - 题库增删后按当前题源过滤牌堆，已删除题目自动失效。

    这样既是纯随机、又不会在少数几轮里锁死在同一批题上。
    """
    need = int(need or 0)
    if not items or need <= 0:
        return []
    id_map = {}
    for it in items:
        qid = str(it.get("id", ""))
        if qid:
            id_map[qid] = it
    pool_ids = list(id_map.keys())
    need = min(need, len(pool_ids))
    if need <= 0:
        return []

    decks = _load_mock_decks(user_id)
    dk = f"{deck_key}|{deck_subkey}" if deck_subkey else str(deck_key)
    remaining, drawn = _deck_state(decks, dk, id_map)
    remaining, drawn = _deck_refill(pool_ids, need, remaining, drawn)
    chosen = remaining[:need]
    decks[dk] = {"remaining": remaining[need:], "drawn": drawn + chosen}
    try:
        _save_mock_decks(decks, user_id)
    except Exception:
        pass  # 牌堆持久化失败不阻断本次考试，下次自动重建
    return [id_map[qid] for qid in chosen]


def draw_case_deck(cases, need_subs, deck_key, sub_count_fn, user_id=None):
    """按案例单位从洗牌袋抽案例，累计子题数达到 need_subs 为止（一次读写完成）。

    与客观题共用一个用户级牌堆状态，子键为 `<deck_key>|cases`。
    同样遵守「本周期不重复」的轮转规则，保证多轮模考的案例覆盖铺开。
    """
    need_subs = int(need_subs or 0)
    id_map = {str(cs["id"]): cs for cs in cases}
    pool_ids = list(id_map.keys())
    if not pool_ids or need_subs <= 0:
        return []
    sub_counts = {cid: int(sub_count_fn(cs) or 0) for cid, cs in id_map.items()}
    total_available = sum(sub_counts.values())
    if total_available <= 0:
        return []
    need_subs = min(need_subs, total_available)
    decks = _load_mock_decks(user_id)
    dk = f"{deck_key}|cases"
    remaining, drawn = _deck_state(decks, dk, id_map)
    selected = []
    total_subs = 0
    picked_ids = set()
    while total_subs < need_subs:
        if not remaining:
            remaining, drawn = _deck_refill(pool_ids, 1, remaining, drawn)
        cid = remaining.pop(0)
        n = sub_counts.get(cid, 0)
        if n <= 0 or cid in picked_ids:
            continue
        picked_ids.add(cid)
        drawn.append(cid)
        selected.append(id_map[cid])
        total_subs += n
    decks[dk] = {"remaining": remaining, "drawn": drawn}
    try:
        _save_mock_decks(decks, user_id)
    except Exception:
        pass
    return selected


def clear_mock_decks(deck_key=None, user_id=None):
    """清空模拟考试洗牌袋（换题库/管理员重置时使用；deck_key=None 清空全部）"""
    decks = _load_mock_decks(user_id)
    if deck_key is None:
        decks.clear()
    else:
        for k in list(decks.keys()):
            if k == str(deck_key) or k.startswith(f"{deck_key}|"):
                decks.pop(k, None)
    _save_mock_decks(decks, user_id)


def extract_questions(questions, dan_count=40, duo_count=30, pan_count=30,
                      indefinite_count=0, shuffle_types=False, stats=None,
                      priority=True, deck_key=None, user_id=None):
    """
    从题库中按题型比例抽取题目。

    - priority=True（默认，专项训练/综合训练）：走 `_priority_sample` 三段式优先级
      （错题/上次答错 → 从未答过 → 最久未答 LRU），count 是每题型硬上限。
    - priority=False（模拟考试）：完全不读答题统计，走 `draw_from_mock_deck`
      洗牌袋轮转随机；deck_key 为空时退化为每轮独立 `random.sample`。
    - 默认按 单选→多选→判断→案例题 顺序排列（不混排）
    - shuffle_types=True 时打乱题型顺序（保持同类题内部连续）
    - stats: 可选，预加载的答题统计，仅 priority=True 时使用
    - user_id: 洗牌袋所属用户；None 时取当前上下文用户
    """
    singles = [q for q in questions if q["type"] == "single"]
    multis = [q for q in questions if q["type"] == "multi"]
    judges = [q for q in questions if q["type"] == "judge"]
    indefinites = [q for q in questions if q["type"] == "案例题"]

    if not priority:
        uid = user_id if user_id is not None else get_current_user_id()

        def _pick(group, num, subkey):
            if deck_key:
                return draw_from_mock_deck(group, num, deck_key, subkey, user_id=uid)
            return random.sample(group, min(num, len(group)))

        selected_s = _pick(singles, dan_count, "single")
        selected_m = _pick(multis, duo_count, "multi")
        selected_j = _pick(judges, pan_count, "judge")
        selected_i = _pick(indefinites, indefinite_count, "案例题")
    else:
        # 复用已加载的统计（避免重复 I/O）
        if stats is None:
            stats = load_question_stats()
        selected_s = _priority_sample(singles, min(dan_count, len(singles)), None, stats)
        selected_m = _priority_sample(multis, min(duo_count, len(multis)), None, stats)
        selected_j = _priority_sample(judges, min(pan_count, len(judges)), None, stats)
        selected_i = _priority_sample(indefinites, min(indefinite_count, len(indefinites)), None, stats)

    if shuffle_types:
        blocks = []
        if selected_s:
            blocks.append(("single", selected_s))
        if selected_m:
            blocks.append(("multi", selected_m))
        if selected_j:
            blocks.append(("judge", selected_j))
        if selected_i:
            blocks.append(("案例题", selected_i))
        random.shuffle(blocks)
        selected = []
        for _, block in blocks:
            selected.extend(block)
    else:
        selected = selected_s + selected_m + selected_j + selected_i

    return selected


# ============================
# 题目答题统计（每道题存储答对和答错次数）
# ============================


def load_question_stats(exam_type=None, user_id=None):
    """加载题目答题统计（通过 DataAccess 抽象层，per-rerun 缓存按 exam_type 隔离）

    缓存同时按 user_id 校验，防止模块级全局缓存被其他 session 覆盖后
    读到别的用户的统计（串号）。

    user_id: 显式指定归属用户时**绕过进程级全局缓存**直接查库（提交页刷新缓存用），
    避免读到被其他 session 污染的缓存。
    """
    global _rerun_cache_stats, _rerun_cache_stats_user
    if user_id is not None and user_id != _current_user_id:
        return _get_dao().load_question_stats(exam_type=exam_type, user_id=user_id)
    # 防御性初始化：如果缓存被意外设为 None，自动恢复为空字典
    if _rerun_cache_stats is None:
        _rerun_cache_stats = {}
    # 用户切换（含跨 session 覆盖）时，丢弃旧用户的统计缓存
    if _rerun_cache_stats_user != _current_user_id:
        _rerun_cache_stats = {}
        _rerun_cache_stats_user = _current_user_id
    cache_key = exam_type or "__all__"
    if cache_key in _rerun_cache_stats:
        return _rerun_cache_stats[cache_key]
    _rerun_cache_stats[cache_key] = _get_dao().load_question_stats(exam_type=exam_type)
    return _rerun_cache_stats[cache_key]


def save_question_stats(stats, exam_type=None):
    """保存题目答题统计（通过 DataAccess 抽象层）"""
    global _rerun_cache_stats
    _get_dao().save_question_stats(stats, exam_type=exam_type)
    # 写入后清除缓存，确保下次读到最新数据
    _rerun_cache_stats = {}

def get_question_stats(question_id):
    """获取某道题的答题统计"""
    stats = load_question_stats()
    return stats.get(question_id, {"correct_count": 0, "wrong_count": 0, "last_answer_time": None, "last_correct": None})


def get_all_question_stats():
    """获取所有题的答题统计"""
    return load_question_stats()


def clear_question_stats(question_id=None):
    """清空答题统计（指定ID或全部）"""
    if question_id:
        stats = load_question_stats()
        stats.pop(question_id, None)
        save_question_stats(stats)
    else:
        save_question_stats({})


def load_uncertain_questions(exam_type=None, user_id=None):
    """加载所有标记为不确定的题目，按 self_uncertainty 降序

    user_id: 可选，显式指定归属用户。
      🩸 助记助学的「不确定题目」是 **fragment**（`_render_uncertain_tab`）渲染的，
      片段帧不执行 app.py → 必须显式传 user_id，否则会读到被其他 session 覆盖后的
      全局身份（= 别人的不确定题目列表）。2026-10-11 已实测复现。
    """
    return _get_dao().load_uncertain_questions(exam_type=exam_type, user_id=user_id)


def clear_uncertain_mark(question_id, user_id=None):
    """清除某道题的不确定标记（设置 self_uncertainty = 0）

    user_id: 可选，显式指定归属用户（同上：该操作由 fragment 内的回调触发）。
    """
    _get_dao().clear_uncertain_mark(question_id, user_id=user_id)


# ============================
# 专项训练 - 按知识板块抽取题目
# ============================

def extract_questions_by_category(questions, category, dan_count=30, duo_count=20, pan_count=10,
                                  case_count=0):
    """
    从指定知识板块中按题型抽取题目（含优先级排序：错题 > 新题 > 旧题）
    - category: 知识板块名称（如"心理学导论"）
    - dan_count: 单选题数
    - duo_count: 多选题数
    - pan_count: 判断题数
    - case_count: 案例题数（>0 且该板块有案例题时追加到卷末）
    返回: list[dict] 按 单选→多选→判断→案例题 顺序排列
    """
    # 筛选指定板块的题目
    cat_questions = [
        q for q in questions
        if q.get("category", "") == category
    ]

    if not cat_questions:
        return []

    # 预加载辅助数据
    stats = load_question_stats()

    singles = [q for q in cat_questions if q["type"] == "single"]
    multis = [q for q in cat_questions if q["type"] == "multi"]
    judges = [q for q in cat_questions if q["type"] == "judge"]

    selected_s = _priority_sample(singles, min(dan_count, len(singles)), None, stats)
    selected_m = _priority_sample(multis, min(duo_count, len(multis)), None, stats)
    selected_j = _priority_sample(judges, min(pan_count, len(judges)), None, stats)

    # 案例题：按案例单位抽取（只在本板块题池内找案例）
    selected_c = extract_case_questions(
        case_count,
        exam_type=(cat_questions[0].get("exam_type") if cat_questions else None),
        questions=cat_questions,
    ) if case_count and case_count > 0 else []

    return selected_s + selected_m + selected_j + selected_c


def get_all_categories(questions):
    """
    获取所有知识板块及其题数统计
    返回: dict {板块名: {total, single, multi, judge, case}}
    - total 含案例题；single/multi/judge/case 四类之和 == total
    """
    cats = {}
    for q in questions:
        cat = q.get("category", "其他")
        if cat not in cats:
            cats[cat] = {"total": 0, "single": 0, "multi": 0, "judge": 0, "case": 0}
        cats[cat]["total"] += 1
        if q["type"] == "single":
            cats[cat]["single"] += 1
        elif q["type"] == "multi":
            cats[cat]["multi"] += 1
        elif q["type"] == "judge":
            cats[cat]["judge"] += 1
        elif q["type"] == "案例题":
            cats[cat]["case"] += 1
    return cats


def extract_questions_by_super(questions, super_category, dan_count=30, duo_count=20, pan_count=30,
                                indefinite_count=0, shuffle_types=False):
    """
    按超类（心理学综合/咨询实务）从题库中按题型抽取题目
    - 各子知识板块均匀分配配额，避免题库大的板块挤压小板块
    - 板块内按优先级排序：错题 > 新题 > 旧题
    - super_category: "心理学综合" 或 "咨询实务"
    """
    sub_categories = SUPER_CATEGORY_MAP.get(super_category, [])
    if not sub_categories:
        return []

    # 筛选属于该超类的所有题目
    filtered = [
        q for q in questions
        if q.get("category", "") in sub_categories
    ]
    if not filtered:
        return []

    # 预加载辅助数据（所有题型复用同一份）
    stats = load_question_stats()

    # 按题型分到各板块
    singles_by_cat = {}
    multis_by_cat = {}
    judges_by_cat = {}
    indefinites_by_cat = {}

    for q in filtered:
        cat = q.get("category", "")
        if q["type"] == "single":
            singles_by_cat.setdefault(cat, []).append(q)
        elif q["type"] == "multi":
            multis_by_cat.setdefault(cat, []).append(q)
        elif q["type"] == "judge":
            judges_by_cat.setdefault(cat, []).append(q)
        elif q["type"] == "案例题":
            indefinites_by_cat.setdefault(cat, []).append(q)

    # 确保所有子类别都有 key（即使该类别没有该题型）
    for cat in sub_categories:
        singles_by_cat.setdefault(cat, [])
        multis_by_cat.setdefault(cat, [])
        judges_by_cat.setdefault(cat, [])
        indefinites_by_cat.setdefault(cat, [])

    selected_s = _balanced_sample_by_type(singles_by_cat, min(dan_count, sum(len(v) for v in singles_by_cat.values())), None, stats)
    selected_m = _balanced_sample_by_type(multis_by_cat, min(duo_count, sum(len(v) for v in multis_by_cat.values())), None, stats)
    selected_j = _balanced_sample_by_type(judges_by_cat, min(pan_count, sum(len(v) for v in judges_by_cat.values())), None, stats)
    selected_i = _balanced_sample_by_type(indefinites_by_cat, min(indefinite_count, sum(len(v) for v in indefinites_by_cat.values())), None, stats)

    if shuffle_types:
        blocks = []
        if selected_s:
            blocks.append(("single", selected_s))
        if selected_m:
            blocks.append(("multi", selected_m))
        if selected_j:
            blocks.append(("judge", selected_j))
        if selected_i:
            blocks.append(("案例题", selected_i))
        random.shuffle(blocks)
        selected = []
        for _, block in blocks:
            selected.extend(block)
    else:
        selected = selected_s + selected_m + selected_j + selected_i

    return selected



def _sanitize_answer(text):
    """清洗答案中的不可见/干扰字符（零宽空格、BOM等），防止 Word 文档导入时的格式污染"""
    if not text:
        return ""
    # 移除零宽空格和其他常见不可见干扰字符
    text = text.replace("\u200b", "")  # zero-width space
    text = text.replace("\u200c", "")  # zero-width non-joiner
    text = text.replace("\u200d", "")  # zero-width joiner
    text = text.replace("\u200e", "")  # left-to-right mark
    text = text.replace("\u200f", "")  # right-to-left mark
    text = text.replace("\ufeff", "")  # BOM / zero-width no-break space
    text = text.replace("\ufe0f", "")  # variation selector
    # 不换行空格 → 普通空格
    text = text.replace("\u00a0", " ")
    return text


def check_answer(question_type, user_answer, correct_answer):
    """
    判断答案是否正确
    返回: (是否正确, 详细信息)
    """
    user_answer = _sanitize_answer(user_answer)
    correct_answer = _sanitize_answer(correct_answer)
    if question_type in ("single", "judge"):
        return user_answer.strip().upper() == correct_answer.strip().upper()
    elif question_type in ("multi", "案例题"):
        user_set = set(user_answer.strip().upper().replace(" ", ""))
        correct_set = set(correct_answer.strip().upper().replace(" ", ""))
        return user_set == correct_set
    return False


def get_answer_display(question_type, correct_answer, options):
    """
    获取正确答案的显示文本
    """
    if question_type == "judge":
        return "正确" if correct_answer == "A" else "错误"
    elif question_type in ("multi", "案例题"):
        parts = []
        for k in correct_answer:
            if k in options:
                parts.append(f"{k}: {options[k]}")
        return "、".join(parts)
    else:
        return f"{correct_answer}: {options.get(correct_answer, '')}"


# ============================
# 草稿系统（答题中途保存/恢复）
# ============================

def _ensure_drafts_dir():
    """确保草稿目录存在"""
    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)


def save_draft(prefix, draft_id, data, exam_type=None, user_id=None):
    """保存/覆盖答题草稿（通过 DataAccess 抽象层）

    user_id: 可选，显式指定归属用户。
      🩸 手动「💾 保存」按钮走的是 `on_click=` 回调，而 Streamlit 的**回调先于
      片段体执行**（2026-10-11 实证：CALLBACK → FRAGMENT_BODY）→ 片段入口的
      sync_session_identity() 还没跑到。因此保存函数内必须**自己先 sync** 并显式传入，
      否则会把草稿写到被其他 session 覆盖过的全局身份下（别人的 user_id）。
    """
    _get_dao().save_draft(prefix, draft_id, data, exam_type=exam_type, user_id=user_id)


def load_drafts(prefix, exam_type=None, user_id=None):
    """加载指定前缀的所有草稿（通过 DataAccess 抽象层）"""
    return _get_dao().load_drafts(prefix, exam_type=exam_type, user_id=user_id)


def delete_draft(prefix, draft_id, user_id=None):
    """删除指定草稿（通过 DataAccess 抽象层）"""
    _get_dao().delete_draft(prefix, draft_id, user_id=user_id)


# ============================
# 掌握度分布分析
# ============================

def get_mastery_distribution(questions, exam_type=None):
    """
    计算各知识板块的掌握度分布。
    返回:
      {
        "by_category": {cat: {total, mastery_counts, studied_rate, avg_mastery, retention_due, unstable}},
        "retention_list": [{question_id, question, category, days_since_correct, mastery_level}],
        "unstable_list": [{question_id, question, category, unstable_type, history, confidence, mastery_level}],
      }
    """
    from datetime import datetime as dt

    if exam_type:
        questions = [q for q in questions if q.get("exam_type") == exam_type]

    stats = load_question_stats()
    now = dt.now()

    # 初始化各板块
    cats = {}
    qid_to_cat = {}
    for q in questions:
        cat = q.get("category", "其他")
        qid_to_cat[q.get("id", "")] = cat
        if cat not in cats:
            cats[cat] = {"total": 0, "mastery_counts": [0] * 6,
                         "retention_due": 0, "unstable": 0}

    for q in questions:
        qid = q.get("id", "")
        cat = qid_to_cat.get(qid, "其他")
        if cat in cats:
            cats[cat]["total"] += 1

    retention_list = []
    unstable_list = []

    # 一次遍历计算所有统计
    for q in questions:
        qid = q.get("id", "")
        cat = qid_to_cat.get(qid, "其他")
        s = stats.get(qid)

        # 掌握度等级（从 stats 读取，batch_update 已预计算）
        level = s.get("mastery_level", 0) if s else 0
        if cat in cats:
            cats[cat]["mastery_counts"][level] += 1

        # retention_due（动态值）
        if s and s.get("retention_due"):
            if cat in cats:
                cats[cat]["retention_due"] += 1
            days_since = 0
            last_time = s.get("last_answer_time")
            if last_time:
                try:
                    days_since = (now - dt.fromisoformat(last_time)).days
                except (ValueError, TypeError):
                    pass
            retention_list.append({
                "question_id": qid,
                "question": q.get("question", "")[:50],
                "category": cat,
                "days_since_correct": days_since,
                "mastery_level": level,
            })

        # unstable
        if s and s.get("unstable"):
            if cat in cats:
                cats[cat]["unstable"] += 1
            history = s.get("answer_history", [])
            unstable_type = "消退型" if any(history) and (len(history) > 0 and not history[-1]) else "波动型"
            changes = sum(1 for i in range(1, len(history)) if history[i] != history[i - 1])
            if not any(history):
                unstable_type = "全错"
            elif not history[-1] and changes < 2:
                unstable_type = "消退型"
            unstable_list.append({
                "question_id": qid,
                "question": q.get("question", "")[:50],
                "category": cat,
                "unstable_type": unstable_type,
                "history": history,
                "confidence": s.get("confidence", 0.0),
                "mastery_level": level,
            })

    # 后处理：计算 studied_rate, avg_mastery
    by_category = {}
    for cat, d in cats.items():
        total = d["total"]
        counts = d["mastery_counts"]
        studied = sum(counts[1:])
        studied_rate = studied / total * 100 if total > 0 else 0
        avg_mastery = sum(i * counts[i] for i in range(6)) / max(total, 1)
        by_category[cat] = {
            "total": total,
            "mastery_counts": counts,
            "studied_rate": studied_rate,
            "avg_mastery": round(avg_mastery, 1),
            "retention_due": d["retention_due"],
            "unstable": d["unstable"],
        }

    # 排序：retention_list 按天数降序，unstable_list 按置信度升序
    retention_list.sort(key=lambda x: x["days_since_correct"], reverse=True)
    unstable_list.sort(key=lambda x: x["confidence"])

    return {
        "by_category": by_category,
        "retention_list": retention_list,
        "unstable_list": unstable_list,
    }


def clear_exam_records(exam_type: str) -> dict:
    """清空指定题库的所有答题记录（保留题目不变）

    清除范围：answer_records, question_stats, wrong_questions,
              exam_records, mock_exam_records, study_records, drafts

    Args:
        exam_type: 题库类型，如 "心理协会咨询师初级"

    Returns:
        dict: 各表删除的行数
    """
    return _get_dao().clear_exam_records(exam_type)


# ---- 技术支持留言（v2.9.37，全局共享）----
def list_support_messages(limit: int = 100) -> list:
    """按时间倒序返回技术支持留言（所有用户共享同一批）。"""
    return _get_dao().list_support_messages(limit)


def add_support_message(content: str, user_id=None, username=None) -> dict:
    """新增一条技术支持留言。

    🩸 身份显式传参，不依赖 DAO 单例内部的 current_user：
    写库必须落到确定的 user_id（对齐答题页提交的口径），避免单例上下文
    在 fragment/多用户场景串台。user_id/username 仅用于署名展示。
    """
    return _get_dao().add_support_message(user_id, username, content)


def like_support_message(message_id) -> None:
    """留言点赞 +1（不防重复，与 bid-buddy-dev 口径一致）。"""
    return _get_dao().like_support_message(message_id)
