"""Automatic analysis of tickets and replies.

Runs in the background after the ticket is saved (the call-logging request
never waits for it). All results are written to PostgreSQL first; the
dashboard, alerts and reports only ever read the stored results.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import cache
from app.db.tenant import tenant_session
from app.models import AiPrediction, Category, ClassifierModel, OrgSettings, Ticket, TicketComment
from app.modules.ai import classifier, inference, urgency

log = logging.getLogger("propdesk.ai")
MAX_ATTEMPTS = 3


async def category_nodes(db: AsyncSession) -> list[classifier.CategoryNode]:
    rows = (await db.scalars(select(Category).where(Category.active.is_(True)))).all()
    return [classifier.CategoryNode(c.id, c.name, c.description, c.parent_id) for c in rows]


async def org_model(db: AsyncSession, customer_id: str) -> tuple[dict | None, float | None]:
    m = await db.scalar(select(ClassifierModel).where(ClassifierModel.is_active.is_(True)).order_by(ClassifierModel.id.desc()).limit(1))
    if not m:
        return None, None
    return classifier.load_payload((customer_id, m.id), m.payload), m.accuracy


async def analyse_text(db: AsyncSession, customer_id: str, text: str, ai_licensed: bool = True) -> dict:
    """Category, sentiment, urgency and suggested priority for a piece of call notes."""
    nodes = await category_nodes(db)
    model, acc = await org_model(db, customer_id) if ai_licensed else (None, None)
    t0 = time.perf_counter()
    if ai_licensed:
        cls, sent = await asyncio.gather(asyncio.to_thread(classifier.classify, text, nodes, model, acc),
                                         asyncio.to_thread(inference.sentiment, text))
    else:
        cls = classifier.Classification(None, None, 0.0, 0.0, method="not-licensed")
        sent = None
    by_id = {n.id: n for n in nodes}
    default_priority = "Normal"
    if cls.category_id:
        cat = await db.get(Category, cls.subcategory_id or cls.category_id)
        parent = await db.get(Category, cls.category_id)
        default_priority = (cat.default_priority if cat and cat.default_priority else None) or (parent.default_priority if parent else "Normal")
    priority, signals = urgency.suggest_priority(text, default_priority, sent.label if sent else None)
    return {
        "category_id": cls.category_id, "category": by_id[cls.category_id].name if cls.category_id in by_id else None,
        "subcategory_id": cls.subcategory_id, "subcategory": by_id[cls.subcategory_id].name if cls.subcategory_id in by_id else None,
        "confidence": cls.confidence, "sub_confidence": cls.sub_confidence, "alternatives": cls.alternatives,
        "method": cls.method, "version": cls.version,
        "sentiment": sent.label if sent else None, "sentiment_confidence": sent.confidence if sent else None,
        "sentiment_score": sent.score if sent else None, "sentiment_method": sent.method if sent else None,
        "sentiment_version": sent.version if sent else None,
        "priority": priority, "signals": signals, "frustration": urgency.shows_frustration(text),
        "latency_ms": round((time.perf_counter() - t0) * 1000),
    }


def combined_sentiment(items: list[tuple[float, float]]) -> tuple[str, float, float]:
    """items: chronological (score, confidence). Recent interactions weigh more."""
    if not items:
        return "Neutral", 0.0, 0.0
    weights = [1.5 ** i for i in range(len(items))]
    score = sum(w * s for w, (s, _) in zip(weights, items)) / sum(weights)
    conf = sum(w * c for w, (_, c) in zip(weights, items)) / sum(weights)
    label = "Negative" if score <= -0.3 else "Positive" if score >= 0.3 else "Neutral"
    return label, round(score, 3), round(conf, 3)


async def refresh_ticket_sentiment(db: AsyncSession, t: Ticket) -> None:
    rows = (await db.execute(select(TicketComment.sentiment_score, TicketComment.sentiment_confidence)
                             .where(TicketComment.ticket_id == t.id, TicketComment.sentiment_score.is_not(None))
                             .order_by(TicketComment.created_at))).all()
    first = await db.scalar(select(AiPrediction).where(AiPrediction.ticket_id == t.id, AiPrediction.kind == "sentiment",
                                                       AiPrediction.comment_id.is_(None)).order_by(AiPrediction.id).limit(1))
    items = ([(float(first.alternatives[0]["score"]) if first.alternatives else 0.0, first.confidence or 0.0)] if first else []) + \
            [(float(s), float(c or 0)) for s, c in rows]
    if items:
        t.sentiment, t.sentiment_score, t.sentiment_confidence = combined_sentiment(items)


def should_alert(label: str | None, confidence: float | None, text: str, priority: str, threshold: float) -> bool:
    """Negative wording is normal in a fault report, so alert only when the resident also shows
    frustration, or the issue is urgent/high and the model is confident."""
    if label != "Negative" or (confidence or 0) < threshold:
        return False
    return urgency.shows_frustration(text) or priority in ("Urgent", "High")


async def enrich_ticket(database_name: str, customer_id: str, ticket_id: int, ai_licensed: bool = True) -> None:
    from app.modules.allocation import apply_plan, plan_allocation
    from app.modules.notifications import managers_for, notify
    from app.modules.sla import apply_targets
    from app.modules.tickets.common import add_event

    async with await tenant_session(database_name) as db:
        t = await db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
        if not t or t.analysis_status not in ("pending",):
            return
        t.analysis_attempts += 1
        settings = await db.get(OrgSettings, 1)
        threshold = settings.category_min_confidence if settings else 0.45
        try:
            text = f"{t.subject}. {t.description}"
            r = await analyse_text(db, customer_id, text, ai_licensed)
            if ai_licensed:
                db.add(AiPrediction(ticket_id=t.id, kind="category", label=r["subcategory"] or r["category"] or "",
                                    label_id=r["subcategory_id"] or r["category_id"], confidence=r["confidence"], alternatives=r["alternatives"],
                                    method=r["method"], model_version=r["version"], latency_ms=r["latency_ms"],
                                    applied=t.category_source == "pending" and r["category_id"] is not None))
                db.add(AiPrediction(ticket_id=t.id, kind="sentiment", label=r["sentiment"], confidence=r["sentiment_confidence"],
                                    alternatives=[{"score": r["sentiment_score"]}], method=r["sentiment_method"],
                                    model_version=r["sentiment_version"], applied=True))
            db.add(AiPrediction(ticket_id=t.id, kind="urgency", label=r["priority"], alternatives=r["signals"], method="urgency-rules",
                                model_version="v1", applied=t.priority_source == "auto"))
            summary = []
            if t.category_source == "pending":
                if r["category_id"]:
                    t.category_id, t.subcategory_id = r["category_id"], r["subcategory_id"]
                    t.category_source, t.category_confidence = "auto", r["confidence"]
                    t.needs_category_review = r["confidence"] < threshold
                    summary.append(f"Category {r['category']}{' / ' + r['subcategory'] if r['subcategory'] else ''} "
                                   f"({round(r['confidence'] * 100)}% sure{', please check' if t.needs_category_review else ''})")
                else:
                    t.needs_category_review = True
                    summary.append("Category could not be detected; please choose one")
            if r["sentiment"]:
                t.sentiment, t.sentiment_score, t.sentiment_confidence = r["sentiment"], r["sentiment_score"], r["sentiment_confidence"]
                summary.append(f"sentiment {r['sentiment']}")
            t.urgency_signals = r["signals"]
            if t.priority_source == "auto":
                t.priority = r["priority"]
                summary.append(f"priority {r['priority']}" + (f" ({', '.join(r['signals']).lower()})" if r["signals"] else ""))
            add_event(db, t, "analysed", "auto", "Automatic analysis: " + "; ".join(summary) if summary else "Automatic analysis complete",
                      detail={k: r[k] for k in ("category", "subcategory", "confidence", "sentiment", "sentiment_confidence", "priority", "signals", "method")})
            await apply_targets(db, t)
            t.analysis_status = "done"
        except Exception as e:  # noqa: BLE001
            log.exception("Analysis failed for ticket %s: %s", ticket_id, e)
            await db.rollback()
            t = await db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
            t.analysis_attempts = (t.analysis_attempts or 0) + 1
            if t.analysis_attempts < MAX_ATTEMPTS:
                t.analysis_status = "pending"
                await db.commit()
                return
            # Final failure: the ticket still proceeds with staff-entered details.
            t.analysis_status = "failed"
            if t.category_source == "pending":
                t.category_source, t.needs_category_review = "staff", True
            add_event(db, t, "analysed", "system", "Automatic analysis was unavailable; please check the category and priority")
            await apply_targets(db, t)

        if t.status == "new" and t.assignee_id is None:
            plan = await plan_allocation(db, property_id=t.property_id, category_id=t.category_id, subcategory_id=t.subcategory_id,
                                         priority=t.priority, exclude=t.declined_user_ids)
            await apply_plan(db, t, plan)
        managers = await managers_for(db, t.property_id)
        if t.priority == "Urgent":
            await notify(db, managers, "urgent", f"Urgent ticket: {t.number}", f"{t.subject} · {', '.join(t.urgency_signals or [])}",
                         ticket_id=t.id, severity="critical", dedupe=f"urgent:{t.id}")
        if should_alert(t.sentiment, t.sentiment_confidence, f"{t.subject}. {t.description}", t.priority,
                        settings.negative_alert_confidence if settings else 0.7):
            await notify(db, set(managers) | {t.assignee_id}, "negative", f"Unhappy resident: {t.number}",
                         t.subject, ticket_id=t.id, severity="warning", dedupe=f"negative:{t.id}:0")
        await db.commit()
    await cache.bump_version(customer_id)


async def analyse_comment(database_name: str, customer_id: str, comment_id: int, ai_licensed: bool = True) -> None:
    from app.modules.notifications import managers_for, notify
    from app.modules.tickets.common import add_event

    if not ai_licensed:
        return
    async with await tenant_session(database_name) as db:
        c = await db.get(TicketComment, comment_id)
        if not c or c.sentiment:
            return
        try:
            r = await asyncio.to_thread(inference.sentiment, c.body)
        except Exception as e:  # noqa: BLE001
            log.exception("Reply analysis failed: %s", e)
            return
        c.sentiment, c.sentiment_score, c.sentiment_confidence = r.label, r.score, r.confidence
        db.add(AiPrediction(ticket_id=c.ticket_id, comment_id=c.id, kind="sentiment", label=r.label, confidence=r.confidence,
                            alternatives=[{"score": r.score}], method=r.method, model_version=r.version, applied=True))
        t = await db.scalar(select(Ticket).where(Ticket.id == c.ticket_id).with_for_update())
        before = t.sentiment
        await db.flush()
        await refresh_ticket_sentiment(db, t)
        if t.sentiment != before:
            add_event(db, t, "sentiment", "auto", f"Resident sentiment now {t.sentiment} (was {before or 'not set'})",
                      detail={"comment_id": c.id, "reply_sentiment": r.label, "confidence": r.confidence})
        settings = await db.get(OrgSettings, 1)
        if should_alert(r.label, r.confidence, c.body, t.priority, settings.negative_alert_confidence if settings else 0.7):
            await notify(db, set(await managers_for(db, t.property_id)) | {t.assignee_id}, "negative", f"Unhappy resident: {t.number}",
                         c.body[:200], ticket_id=t.id, severity="warning", dedupe=f"negative:{t.id}:{c.id}")
        await db.commit()
    await cache.bump_version(customer_id)


async def analyse_imported(database_name: str, customer_id: str, limit: int = 500) -> int:
    """Sentiment for imported history (category comes from the history itself)."""
    done = 0
    async with await tenant_session(database_name) as db:
        rows = (await db.scalars(select(Ticket).where(Ticket.is_imported.is_(True), Ticket.analysis_status == "skipped",
                                                      Ticket.sentiment.is_(None)).limit(limit))).all()
        if not rows:
            return 0
        results = await asyncio.to_thread(inference.sentiment_batch, [f"{t.subject}. {t.description}" for t in rows])
        for t, r in zip(rows, results):
            t.sentiment, t.sentiment_score, t.sentiment_confidence = r.label, r.score, r.confidence
            db.add(AiPrediction(ticket_id=t.id, kind="sentiment", label=r.label, confidence=r.confidence, alternatives=[{"score": r.score}],
                                method=r.method, model_version=r.version, applied=True))
            done += 1
        await db.commit()
    await cache.bump_version(customer_id)
    return done


async def train_org_model(db: AsyncSession) -> ClassifierModel | None:
    """Trains the category model on this organisation's labelled tickets (history, staff-chosen and corrected)."""
    rows = (await db.execute(select(Ticket.subject, Ticket.description, Ticket.subcategory_id, Ticket.category_id)
                             .where(Ticket.category_source.in_(("import", "staff", "corrected")), Ticket.category_id.is_not(None)))).all()
    parent_of = {c.id: (c.parent_id or c.id) for c in (await db.scalars(select(Category))).all()}
    texts = [f"{s}. {d}" for s, d, _, _ in rows][-3000:]
    labels = [sub or cat for _, _, sub, cat in rows][-3000:]
    nodes = await category_nodes(db)
    by_id = {n.id: n for n in nodes}
    leaves = classifier.leaf_nodes(nodes)

    def zero_shot_all():
        hyps = {str(n.id): classifier._hypothesis(n, by_id) for n in leaves}
        out = []
        for t in texts:
            z = inference.zero_shot(t, hyps)
            if z is None:
                return None
            out.append({int(k): v for k, v in z.probs.items()})
        return out
    zs = await asyncio.to_thread(zero_shot_all) if leaves else None
    result = await asyncio.to_thread(classifier.train, texts, labels, parent_of, zs)
    if not result:
        return None
    await db.execute(update(ClassifierModel).values(is_active=False))
    m = ClassifierModel(samples=result.samples, classes=result.classes, accuracy=result.accuracy, sub_accuracy=result.sub_accuracy,
                        payload=result.payload, notes=result.notes, trained_at=datetime.now(timezone.utc))
    db.add(m)
    await db.flush()
    return m
