# -*- coding: utf-8 -*-
"""
真实库冒烟测试（deploy/supabase/04_smoke_real_pg.py，2026-10-09 / v2.9.3）

为什么需要它
    scripts/ 下的回归测试全部跑在 SQLite 模式（scripts/_testenv.py 会强制
    EXMSYS_DB_MODE=sqlite），而 scripts/test_pg_dialect.py 只用「假游标」
    验证翻译出来的 SQL 文本、并不真正执行。于是「类型 / 方言」这一类只有在
    真库上才会暴露的问题，本地一律测不出来。

    2026-10-09 的真实事故就是这么漏到云端的：
        psycopg2.errors.DatatypeMismatch:
            column "unstable" is of type integer but expression is of type boolean
    根因：PG 侧的布尔语义列全是 integer（照搬 SQLite 的写法），而 psycopg2 会把
    Python bool 适配成 PG 的 boolean，PostgreSQL 不做 boolean -> integer 隐式转换。
    现在方言层已统一归一化（PgCursor._normalize_params），本脚本用于在真库上
    把每条写入路径再走一遍、确认没有第二个同类问题。

它做什么
    连上真实目标库，用与 utils/data_access.py **逐字一致的 SQL + 参数类型**
    （并经由方言层 PgCursor）把各条写入路径各跑一遍。每个用例独立
    SAVEPOINT、跑完立刻 ROLLBACK TO SAVEPOINT，**全过程不落任何数据、
    也不改动任何现有行**。

怎么用
    py 04_smoke_real_pg.py                     # 读 .streamlit/secrets.toml 的配置
    py 04_smoke_real_pg.py --dsn "postgresql://..."
    py 04_smoke_real_pg.py --schema psych_exm

退出码
    0 = 全部通过    3 = 有用例失败    4 = 连接 / schema / 参考数据不可用

注意
    请务必经由本脚本访问真库做冒烟。**不要**直接跑
    AppTest.from_file("app.py") —— 那会按设备指纹真的建用户、写生产库
    （2026-10-09 已经踩过一次，见设计说明书 v2.9.2）。
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from utils.data_access import detect_pg_dsn, detect_pg_schema, mask_dsn  # noqa: E402
from utils.data_access_pg import PgCursor  # noqa: E402


# ==========================================================================
# 与 utils/data_access.py 逐字一致的写入 SQL
# ==========================================================================

SQL_QS_UPSERT = """
INSERT OR REPLACE INTO question_stats
(question_id, user_id, correct_count, wrong_count, last_answer_time, last_correct,
 answer_history, mastery_level, confidence, unstable,
 self_uncertainty, first_answer_time, exam_type)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SQL_AR_INSERT = """
INSERT INTO answer_records
(user_id, question_id, user_answer, is_correct, mode, session_id, category, timestamp, exam_type)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SQL_WQ_INSERT = "INSERT INTO wrong_questions (question_id, user_id, exam_type) VALUES (?, ?, ?)"
SQL_WQ_DELETE = "DELETE FROM wrong_questions WHERE question_id = ? AND user_id = ?"

SQL_DRAFT_UPSERT = """
INSERT OR REPLACE INTO drafts (id, user_id, prefix, draft_id, data, saved_at, exam_type)
VALUES (?, ?, ?, ?, ?, ?, ?)
"""

SQL_UC_UPSERT = "INSERT OR REPLACE INTO user_config (user_id, key, value) VALUES (?, ?, ?)"
SQL_AC_UPSERT = "INSERT OR REPLACE INTO app_config (key, value) VALUES (?, ?)"

SMOKE_SESSION = "smoke-session"
SMOKE_DRAFT_ID = "__smoke__|spec|smoke0001"


def qs_params(qid, uid, **over):
    """构造 question_stats upsert 的一行参数；默认全用「正常类型」"""
    p = {
        "correct_count": 1, "wrong_count": 0,
        "last_answer_time": "2026-10-09T16:00:00",
        "last_correct": 1,
        "answer_history": json.dumps([True], ensure_ascii=False),
        "mastery_level": 1, "confidence": 0.5, "unstable": 0,
        "self_uncertainty": 0.0,
        "first_answer_time": "2026-10-09T16:00:00",
        "exam_type": "心理学会咨询师三级",
    }
    p.update(over)
    return (qid, uid, p["correct_count"], p["wrong_count"], p["last_answer_time"],
            p["last_correct"], p["answer_history"], p["mastery_level"],
            p["confidence"], p["unstable"], p["self_uncertainty"],
            p["first_answer_time"], p["exam_type"])


def _questions_cols(c):
    """借 PRAGMA table_info（方言层会翻成 information_schema）拿列名"""
    c.execute("PRAGMA table_info(questions)")
    return [r["name"] for r in c.fetchall()]


def _questions_row(c, qid):
    cols = _questions_cols(c)
    c.execute("SELECT * FROM questions WHERE id = ?", (qid,))
    row = c.fetchone()
    assert row is not None, "取不到样例题（题库为空？）"
    return cols, {name: row[name] for name in cols}


def build_cases(ctx):
    """返回 [(用例名, fn(PgCursor) -> None)]"""
    qid, qid2, uid = ctx["qid"], ctx["qid2"], ctx["uid"]
    cases = []

    def add(name, fn):
        cases.append((name, fn))

    # ---------------- A. question_stats（2026-10-09 事故所在）----------------
    add("统计 upsert：基线（int / float / str）",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid)]))

    add("统计 upsert：unstable=False（bool）★ 事故点",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid, unstable=False)]))

    add("统计 upsert：unstable=True（bool）",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid, unstable=True)]))

    add("统计 upsert：last_correct=True（bool）★ 第二处事故点",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid, last_correct=True)]))

    add("统计 upsert：last_correct=False（bool）",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid, last_correct=False)]))

    add("统计 upsert：correct_count / wrong_count 传 bool",
        lambda c: c.executemany(
            SQL_QS_UPSERT,
            [qs_params(qid, uid, correct_count=True, wrong_count=False)]))

    add("统计 upsert：mastery_level 传 bool",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(qid, uid, mastery_level=False)]))

    add("统计 upsert：可空列全为 None",
        lambda c: c.executemany(SQL_QS_UPSERT, [qs_params(
            qid, uid, last_answer_time=None, last_correct=None,
            first_answer_time=None, exam_type=None)]))

    add("统计 upsert：executemany 多行、bool 与 int 混合",
        lambda c: c.executemany(SQL_QS_UPSERT, [
            qs_params(qid, uid, unstable=False, last_correct=True),
            qs_params(qid2, uid, unstable=True, last_correct=False)]))

    # ---------------- B. answer_records ----------------
    add("答题记录：单条 execute 插入",
        lambda c: c.execute(SQL_AR_INSERT, (
            uid, qid, "A", 1, "专项训练", SMOKE_SESSION, "基础心理学",
            "2026-10-09T16:00:00", "心理学会咨询师三级")))

    add("答题记录：is_correct 传 bool（纵深防御）",
        lambda c: c.execute(SQL_AR_INSERT, (
            uid, qid, "A", True, "专项训练", SMOKE_SESSION, "基础心理学",
            "2026-10-09T16:00:00", "心理学会咨询师三级")))

    add("答题记录：executemany 批量",
        lambda c: c.executemany(SQL_AR_INSERT, [
            (uid, qid, "A", 1, "专项训练", SMOKE_SESSION, "基础心理学",
             "2026-10-09T16:00:00", "心理学会咨询师三级"),
            (uid, qid2, "B", 0, "专项训练", SMOKE_SESSION, "基础心理学",
             "2026-10-09T16:00:01", "心理学会咨询师三级")]))

    # ---------------- C. wrong_questions ----------------
    add("错题本：插入",
        lambda c: c.executemany(
            SQL_WQ_INSERT, [(qid, uid, "心理学会咨询师三级")]))

    add("错题本：删除",
        lambda c: c.executemany(SQL_WQ_DELETE, [(qid, uid)]))

    # ---------------- D. drafts ----------------
    add("草稿：INSERT OR REPLACE 新建（主键是字符串 id）",
        lambda c: c.executemany(SQL_DRAFT_UPSERT, [(
            SMOKE_DRAFT_ID, uid, "spec", "smoke0001",
            json.dumps({"exam_type": "冒烟", "questions": []}, ensure_ascii=False),
            "2026-10-09T16:00:00", "心理学会咨询师三级")]))

    add("草稿：同 id 覆盖（走 ON CONFLICT DO UPDATE 分支）",
        lambda c: c.executemany(SQL_DRAFT_UPSERT, [(
            SMOKE_DRAFT_ID, uid, "spec", "smoke0001",
            json.dumps({"exam_type": "冒烟2", "questions": [1]}, ensure_ascii=False),
            "2026-10-09T16:01:00", "心理学会咨询师三级")]))

    # ---------------- E. 配置 ----------------
    add("用户配置：upsert（复合主键 user_id + key）",
        lambda c: c.executemany(SQL_UC_UPSERT, [(uid, "__smoke_key", "1")]))

    add("全局配置：upsert（单主键 key）",
        lambda c: c.executemany(SQL_AC_UPSERT, [("__smoke_key", "1")]))

    # ---------------- F. 题库 ----------------
    def _questions_roundtrip(c):
        cols, vals = _questions_row(c, qid)
        ph = ", ".join("?" for _ in cols)
        c.execute(
            "INSERT OR REPLACE INTO questions ({}) VALUES ({})".format(
                ", ".join(cols), ph),
            tuple(vals[n] for n in cols))

    add("题库：按原值整行写回（PRAGMA + PgRow 取列 + 13 列 upsert）",
        _questions_roundtrip)

    def _questions_bool(c):
        cols, vals = _questions_row(c, qid)
        vals["is_case_background"] = False        # ← 故意传 bool（纵深防御）
        ph = ", ".join("?" for _ in cols)
        c.execute(
            "INSERT OR REPLACE INTO questions ({}) VALUES ({})".format(
                ", ".join(cols), ph),
            tuple(vals[n] for n in cols))

    add("题库：is_case_background 传 bool（纵深防御）", _questions_bool)

    # ---------------- G. 元数据 / 行对象 ----------------
    def _pragma_shape(c):
        c.execute("PRAGMA table_info(question_stats)")
        rows = c.fetchall()
        assert len(rows) == 13, "table_info 行数异常：{}".format(len(rows))
        first = rows[0]
        assert len(first) == 6, \
            "table_info 应保持 SQLite 的 6 列列序，实际 {} 列".format(len(first))
        assert first["name"] == "question_id", \
            "首列应为 question_id，实际 {}".format(first["name"])
        assert first[1] == "question_id", "row[1] 与 row['name'] 不一致"

    add("元数据：PRAGMA table_info 翻译（保持 SQLite 的 6 列列序）", _pragma_shape)

    def _sqlite_master(c):
        # 项目里唯一的用法是「表是否存在」探测（utils/data_access.py:913
        # _assert_schema_ready 用它确认 13 张表就位），翻译层精确覆盖这一种；
        # 这里顺带验证参数顺序（调用方表名在前、schema 在后）。
        c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                  ("questions",))
        assert c.fetchone() is not None, "sqlite_master 翻译未能确认 questions 存在"
        c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                  ("__no_such_table__",))
        assert c.fetchone() is None, "不存在的表不应返回行"

    add("元数据：sqlite_master 翻译（表存在性探测，含参数顺序）", _sqlite_master)

    def _pgrow(c):
        c.execute("SELECT question_id, user_id FROM question_stats LIMIT 1")
        row = c.fetchone()
        assert row is not None, "question_stats 取不到样例行"
        assert row[0] == row["question_id"], "row[0] 与 row['col'] 不一致"
        assert dict(row)["user_id"] == row[1], "dict(row) 映射协议失效"

    add("行对象：PgRow 同时支持 row[0] / row['col'] / dict(row)", _pgrow)

    # ---------------- H. 只读业务查询（load_questions 等关键路径）----------------
    def _case_join(c):
        c.execute("""
            SELECT q.id, q.type, q.case_study_id, cs.title AS case_background
              FROM questions q
              LEFT JOIN case_studies cs ON cs.id = q.case_study_id
             LIMIT 5
        """)
        c.fetchall()

    add("只读：题目 LEFT JOIN 案例背景（load_questions 关键路径）", _case_join)

    def _stats_agg(c):
        c.execute("""
            SELECT exam_type, COUNT(*) AS n, SUM(correct_count) AS cc
              FROM question_stats WHERE user_id = ? GROUP BY exam_type
        """, (uid,))
        c.fetchall()

    add("只读：统计聚合（按考试类型汇总答对/答错）", _stats_agg)

    return cases


def main():
    ap = argparse.ArgumentParser(description="真实库冒烟测试（写入路径全覆盖，逐例回滚）")
    ap.add_argument("--dsn", default="", help="Postgres 连接串（默认读 secrets.toml / .env / 环境变量）")
    ap.add_argument("--schema", default="", help="目标 schema（默认按同一套优先级自动探测）")
    args = ap.parse_args()

    dsn = args.dsn.strip() or detect_pg_dsn()
    sch = args.schema.strip() or detect_pg_schema()

    print("=" * 74)
    print("真实库冒烟测试 —— 各写入路径逐条执行，每例独立 SAVEPOINT 回滚")
    print("=" * 74)
    if not dsn:
        print("✗ 没有找到连接串。请在 .streamlit/secrets.toml / .env 配置，")
        print("  或用 --dsn \"postgresql://...\" 显式指定。")
        return 4
    print("目标   :", mask_dsn(dsn))
    print("schema :", sch)
    print()

    try:
        import psycopg2
    except ImportError:
        print('✗ 未安装 psycopg2。请运行：py -m pip install psycopg2-binary')
        return 4

    try:
        con = psycopg2.connect(dsn)
    except Exception as e:
        print("✗ 连接失败：", str(e)[:200])
        return 4
    con.autocommit = False

    cur0 = con.cursor()
    try:
        cur0.execute('SET search_path TO "{}"'.format(sch))
        cur0.execute("SELECT question_id FROM question_stats LIMIT 2")
        rows = cur0.fetchall()
    except Exception as e:
        print("✗ schema「{}」不可用或无权访问：{}".format(sch, str(e)[:200]))
        con.close()
        return 4

    if len(rows) < 2:
        print("✗ question_stats 样本不足，无法取参考数据（请先导入数据）")
        con.close()
        return 4

    cur0.execute("SELECT user_id FROM question_stats LIMIT 1")
    uid = cur0.fetchone()[0]
    ctx = {"qid": rows[0][0], "qid2": rows[1][0], "uid": uid}
    print("参考数据 : question_id={} / {} , user_id={}".format(
        ctx["qid"], ctx["qid2"], uid))
    print("-" * 74)

    passed, failed = 0, []
    for name, fn in build_cases(ctx):
        raw = con.cursor()
        try:
            raw.execute("SAVEPOINT sp_smoke")
        except Exception as e:
            print("✗ 无法建立保存点，中止：", str(e)[:200])
            con.close()
            return 4
        err = ""
        try:
            fn(PgCursor(con.cursor(), sch))
        except Exception as e:
            diag = getattr(e, "diag", None)
            err = "{}: {}".format(
                type(e).__name__,
                (diag.message_primary if diag and diag.message_primary else e))
        finally:
            try:
                con.cursor().execute("ROLLBACK TO SAVEPOINT sp_smoke")
            except Exception:
                con.rollback()

        if err:
            failed.append((name, err))
            print("❌ {}".format(name))
            print("     {}".format(err[:190]))
        else:
            passed += 1
            print("✅ {}".format(name))

    con.rollback()          # 兜底：整个事务丢弃
    con.close()

    print("-" * 74)
    print("通过 {} 项 / 失败 {} 项".format(passed, len(failed)))
    print("（全部用例均已回滚，未向库中写入任何数据）")
    if failed:
        print("\n失败清单：")
        for name, err in failed:
            print("  - {}  ->  {}".format(name, err[:150]))
        return 3
    print("✅ 冒烟全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
