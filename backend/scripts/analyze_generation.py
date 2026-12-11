"""
事后分析脚本：从数据库中提取生成任务的完整时间线和质量指标
用法: python analyze_generation.py <task_id>
"""
import sys, json
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.db.session import SessionLocal
from app.models.generation import GenerationTask, GenerationTaskEvent, AgentLog, ReviewReport, LearningGoal
from app.models.course import Course, CourseSlide, CourseTestItem, LearningPath, PracticeGuide
from sqlalchemy import select

OUT = Path(__file__).parent / "benchmark_results"
OUT.mkdir(exist_ok=True)


def fmt_dur(seconds):
    if seconds is None:
        return "N/A"
    if seconds >= 60:
        return f"{seconds/60:.1f}min"
    return f"{seconds:.1f}s"


def analyze(task_id):
    db = SessionLocal()
    try:
        task = db.get(GenerationTask, task_id)
        if not task:
            print(f"Task {task_id} not found")
            return None

        print(f"{'='*70}")
        print(f"  任务 {task_id} 分析报告")
        print(f"{'='*70}")
        print(f"状态: {task.status}")
        print(f"进度: {float(task.progress)*100:.1f}%")
        print(f"创建: {task.created_at}")
        print(f"更新: {task.updated_at}")
        print(f"结果课程: {task.result_course_id}")
        print(f"总运行时长: {(task.updated_at - task.created_at).total_seconds():.1f}s "
              f"({(task.updated_at - task.created_at).total_seconds()/60:.1f} min)")

        # === 事件时间线 ===
        events = db.scalars(
            select(GenerationTaskEvent)
            .where(GenerationTaskEvent.task_id == task_id)
            .order_by(GenerationTaskEvent.id)
        ).all()
        print(f"\n--- 事件时间线 ({len(events)} events) ---")
        t0 = task.created_at
        for e in events:
            rel = (e.created_at - t0).total_seconds()
            meta = ""
            if e.public_metadata:
                m = json.dumps(e.public_metadata, ensure_ascii=False)
                # 提取失败原因
                for key in ["reason_code", "error_message", "message", "detail", "reason"]:
                    if key in e.public_metadata:
                        meta = f" meta={str(e.public_metadata[key])[:150]}"
                        break
                if not meta:
                    meta = f" meta={m[:120]}"
            print(f"  [{rel:8.1f}s] {e.event_type:22s} stage={str(e.stage_code):20s}"
                  f" reason={str(e.reason_code) or '-':20s}{meta}")

        # === Agent 日志（分阶段计时） ===
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task_id)
            .order_by(AgentLog.id)
        ).all()
        print(f"\n--- Agent 执行记录 ({len(logs)} agents) ---")
        agent_durations = {}
        for lg in logs:
            dur = None
            if lg.started_at and lg.ended_at:
                dur = (lg.ended_at - lg.started_at).total_seconds()
            agent_durations[lg.agent_key] = dur
            err = f" ERR={lg.error_message[:100]}" if lg.error_message else ""
            out_len = len(json.dumps(lg.output_data, ensure_ascii=False)) if lg.output_data else 0
            print(f"  {lg.agent_key:22s} {str(lg.status):10s} "
                  f"dur={fmt_dur(dur):>8s} output={out_len:>7d}B{err}")

        # === 阶段耗时（从事件推导） ===
        stage_starts = {}
        stage_ends = {}
        for e in events:
            if e.event_type == "stage_started" and e.stage_code:
                stage_starts.setdefault(e.stage_code, e.created_at)
            if e.event_type in ("checkpoint_saved",) and e.stage_code:
                stage_ends[e.stage_code] = e.created_at
        print(f"\n--- 阶段耗时（stage_started -> 下一阶段开始） ---")
        stage_list = list(stage_starts.keys())
        for i, stage in enumerate(stage_list):
            start = stage_starts[stage]
            if i + 1 < len(stage_list):
                end = stage_starts[stage_list[i+1]]
            else:
                end = task.updated_at
            dur = (end - start).total_seconds()
            rel = (start - t0).total_seconds()
            print(f"  {stage:22s} 开始@{rel:8.1f}s  耗时={fmt_dur(dur):>8s}")

        # === 课程质量 ===
        quality = {}
        course_id = task.result_course_id
        if course_id:
            course = db.get(Course, course_id)
            if course:
                slides = db.scalars(select(CourseSlide).where(CourseSlide.course_id == course_id).order_by(CourseSlide.slide_no)).all()
                tests = db.scalars(select(CourseTestItem).where(CourseTestItem.course_id == course_id)).all()
                guides = db.scalars(select(PracticeGuide).where(PracticeGuide.course_id == course_id)).all()
                lp = db.scalar(select(LearningPath).where(LearningPath.course_id == course_id))
                rr = db.scalar(select(ReviewReport).where(ReviewReport.course_id == course_id))

                total_chars = 0
                for s in slides:
                    if s.title: total_chars += len(s.title)
                    if s.content_md: total_chars += len(s.content_md)
                    if s.content_html: total_chars += len(s.content_html)

                quality = {
                    "course_title": course.title or "",
                    "course_status": course.status,
                    "course_summary": (course.summary or "")[:100],
                    "slides": len(slides),
                    "test_items": len(tests),
                    "practice_guides": len(guides),
                    "has_learning_path": bool(lp),
                    "has_review_report": bool(rr),
                    "estimated_chars": total_chars,
                }
                print(f"\n--- 课程质量 (course_id={course_id}) ---")
                print(f"  课程标题: {course.title}")
                print(f"  课程状态: {course.status}")
                print(f"  课件页数: {len(slides)}")
                print(f"  测试题数: {len(tests)}")
                print(f"  练习指南: {len(guides)}")
                print(f"  学习路径: {'有' if lp else '无'}")
                print(f"  审核报告: {'有' if rr else '无'}")
                print(f"  预估总字数: {total_chars:,}")
                if rr:
                    print(f"  审核状态: {rr.review_status}")
                    print(f"  风险等级: {rr.risk_level}")
                    if rr.hallucination_risk is not None:
                        print(f"  幻觉风险: {float(rr.hallucination_risk):.2%}")
                    if rr.knowledge_coverage is not None:
                        print(f"  知识覆盖: {float(rr.knowledge_coverage):.2%}")
                    if rr.difficulty_match is not None:
                        print(f"  难度匹配: {float(rr.difficulty_match):.2%}")
                    if rr.summary:
                        print(f"  审核摘要: {str(rr.summary)[:200]}")
                if slides:
                    print(f"  首页示例: [{slides[0].slide_no}] {slides[0].title}")
                    print(f"    内容片段: {(slides[0].content_md or '')[:150]}")
                if tests:
                    print(f"  测试题示例: {tests[0].question[:100]}")

        summary = {
            "task_id": task_id,
            "status": task.status,
            "created_at": task.created_at.isoformat(),
            "updated_at": task.updated_at.isoformat(),
            "total_seconds": (task.updated_at - task.created_at).total_seconds(),
            "course_id": course_id,
            "event_count": len(events),
            "agent_durations": agent_durations,
            "stage_starts": {k: v.isoformat() for k, v in stage_starts.items()},
            "quality": quality,
            "failure_reason": None,
        }
        # 提取失败原因
        for e in reversed(events):
            if e.event_type == "task_failed":
                if e.public_metadata:
                    summary["failure_reason"] = json.dumps(e.public_metadata, ensure_ascii=False)[:300]
                elif e.reason_code:
                    summary["failure_reason"] = e.reason_code
                break

        outfile = OUT / f"analysis_task_{task_id}.json"
        with open(outfile, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2, default=str)
        print(f"\n分析已保存: {outfile}")
        return summary
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        analyze(int(sys.argv[1]))
    else:
        print("Usage: python analyze_generation.py <task_id>")
