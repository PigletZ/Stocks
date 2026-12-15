"""复盘日志与交易台账服务：笔记 CRUD、交易 CRUD、FIFO 持仓与盈亏统计。"""

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from decimal import Decimal
from typing import Dict, List, Optional

from sqlmodel import Session, select

from . import trade_fees as fees
from .trade_fees import PENDING_FEE, dec, money
from ..models import TradeFeeRecord, ReviewNote, Stock, StockDailyQuote, TradeJournal


class Oversold(ValueError):
    pass


class JournalService:
    """复盘日志 / 交易台账服务"""

    @staticmethod
    def _utc(value):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value

    def _checked_time(self, value):
        from .runtime_state import utc_now
        stamp = self._utc(value)
        if stamp > self._utc(utc_now()):
            raise ValueError('成交时间不能晚于当前时间，请核对北京时间')
        return stamp

    @staticmethod
    def _lock_history(session):
        """将读取持仓校验和写入置于同一个 SQLite 写事务，防止并发卖出各自通过。"""
        connection = session.connection()
        if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")

    def _validate_history(self, session, code, replaced_id=None, candidate=None):
        rows = list(session.exec(select(TradeJournal).where(TradeJournal.stock_code == code)).all())
        rows = [r for r in rows if r.id != replaced_id]
        if candidate is not None and candidate.stock_code == code:
            rows.append(candidate)
        self._validate_rows(rows)

    def _validate_rows(self, rows):
        qty = 0
        for row in sorted(rows, key=lambda r: (self._utc(r.traded_at), r.id or 2**63)):
            if row.direction not in ('buy', 'sell') or not isfinite(row.price) or row.price <= 0 or row.quantity <= 0 or not isfinite(row.fee) or row.fee < 0:
                raise ValueError("交易方向、正价格/数量和非负费用必须有效")
            qty += row.quantity if row.direction == 'buy' else -row.quantity
            if qty < 0:
                raise Oversold(f"该操作会使历史持仓出现超卖，差 {-qty} 股，请先补齐真实买入记录")

    def plan_fills(self, session, items, allow_pending_fees, defer_oversells):
        """A read-only plan for both the preview and the locked commit."""
        from .runtime_state import utc_now
        from . import trade_drafts as drafts
        codes = {item.stock_code for item in items}
        names = self._stock_names(session, codes)
        if codes - set(names):
            raise ValueError('有股票代码未匹配，请核对后再导入')
        existing = defaultdict(list)
        seen = set()

        for trade in session.exec(select(TradeJournal).where(TradeJournal.stock_code.in_(codes))):
            existing[trade.stock_code].append(trade)
            seen.add(drafts.signature(trade))
        waiting = drafts.signatures(session, codes)
        seen.update(waiting)
        deferred = {code: '该股已有草稿，合并后请在待补箱核对' for code in waiting.values()}
        skipped, meta = [], defaultdict(list)
        records = fees.records(session)
        rates = fees.profile()
        now = self._utc(utc_now())
        for index, item in enumerate(items, 1):
            if item.traded_at.tzinfo is None or self._utc(item.traded_at) > now:
                raise ValueError(f'第 {index} 笔成交时间缺少时区或晚于当前时间')
            if abs(Decimal(str(item.price)) * item.quantity - Decimal(str(item.amount))) >= Decimal('0.005'):
                raise ValueError(f'第 {index} 笔成交价乘股数与成交额不一致，请核对原图')
            if item.fee is None and not allow_pending_fees:
                raise ValueError(f'第 {index} 笔费用未核实')
            trade = TradeJournal(stock_code=item.stock_code, direction=item.direction, price=item.price,
                                 quantity=item.quantity, fee=item.fee or 0, traded_at=self._utc(item.traded_at),
                                 note=PENDING_FEE if item.fee is None else '成交截图核对导入')
            signature = drafts.signature(trade)
            if signature in seen:
                skipped.append(index)
                continue
            seen.add(signature)
            mode = item.fee_mode or ('pending' if item.fee is None else 'confirmed')
            if (item.fee is None) != (mode == 'pending'):
                raise ValueError('请核对费用和费用状态')
            meta[trade.stock_code].append((trade, mode, fees.prepare(trade, mode, rates)))

        pending, held, groups = [], [], []
        for code in sorted(meta):
            history, additions = existing[code], meta[code]
            try:
                self._validate_rows(history + [t for t, _, _ in additions])
            except Oversold as error:
                if not defer_oversells:
                    raise ValueError(f'{code} {error}，本批未写入') from None
                deferred.setdefault(code, str(error))
            except ValueError as error:
                raise ValueError(f'{code} {error}，本批未写入') from None
            change = drafts.impact(code, history, additions, records)
            if code in deferred:
                if not defer_oversells:
                    raise ValueError('此股有待补成交，请先核对待补箱')
                held.extend(additions)
                change['after'] = change['before']
            else:
                pending.extend(additions)
            groups.append(dict(code=code, name=names[code], count=len(additions),
                               reason=deferred.get(code), impact=change))
        plan = dict(groups=groups, skipped=skipped, inserted=len(pending), deferred=len(held))
        plan['revision'] = drafts.revision(plan, [i.model_dump(mode='json') for i in items],
            drafts.ledger_key([t for rows in existing.values() for t in rows], records), waiting,
            [parts for entries in meta.values() for _, _, parts in entries])
        return plan, pending, held

    def import_fills(self, session, items, allow_pending_fees, defer_oversells, expected):
        from . import trade_drafts as drafts
        self._lock_history(session)
        plan, pending, held = self.plan_fills(session, items, allow_pending_fees, defer_oversells)
        if plan['revision'] != expected:
            raise ValueError('成交、费率或台账已变化，本次未写入，请重新预览')
        session.add_all([drafts.pack(*entry) for entry in held])
        self._insert_fills(session, pending)
        session.commit()
        result = {'inserted': len(pending), 'skipped': plan['skipped']}
        if defer_oversells:
            result['deferred'] = len(held)
        return result

    def _insert_fills(self, session, pending):
        session.add_all(sorted([row for row, _, _ in pending], key=lambda row: row.traded_at))
        session.flush()
        for trade, mode, parts in pending:
            self._save_fee(session, trade, mode, parts)
        if pending:
            self._check_weights(session)

    @staticmethod
    def _check_weights(session):
        from .holding_risk import expire_weights
        session.flush()
        expire_weights(session)

    # ==================== 复盘笔记 ====================

    def get_note(self, note_date: date, session: Session) -> dict:
        note = session.exec(
            select(ReviewNote).where(ReviewNote.note_date == note_date)
        ).first()
        if not note:
            return {"note_date": note_date.isoformat(), "content": "", "codes": []}
        return {
            "note_date": note.note_date.isoformat(),
            "content": note.content,
            "codes": json.loads(note.codes_json) if note.codes_json else [],
            "updated_at": note.updated_at.isoformat(),
        }

    def upsert_note(self, note_date: date, content: str, codes: List[str], session: Session) -> dict:
        note = session.exec(
            select(ReviewNote).where(ReviewNote.note_date == note_date)
        ).first()
        if note:
            note.content = content
            note.codes_json = json.dumps(codes, ensure_ascii=False)
            note.updated_at = datetime.utcnow()
        else:
            note = ReviewNote(
                note_date=note_date,
                content=content,
                codes_json=json.dumps(codes, ensure_ascii=False),
            )
        session.add(note)
        session.commit()
        return self.get_note(note_date, session)

    def delete_note(self, note_date: date, session: Session) -> bool:
        note = session.exec(
            select(ReviewNote).where(ReviewNote.note_date == note_date)
        ).first()
        if not note:
            return False
        session.delete(note)
        session.commit()
        return True

    def list_note_dates(self, year: int, month: int, session: Session) -> List[str]:
        """指定月份有笔记的日期列表（日历标记用）"""
        start = date(year, month, 1)
        end = date(year + (month == 12), month % 12 + 1, 1)
        rows = session.exec(
            select(ReviewNote.note_date).where(
                ReviewNote.note_date >= start,
                ReviewNote.note_date < end,
                ReviewNote.content != "",
            )
        ).all()
        return [d.isoformat() for d in rows]

    # ==================== 交易台账 ====================

    def list_trades(
        self,
        session: Session,
        code: Optional[str] = None,
        start: Optional[date] = None,
        end: Optional[date] = None,
    ) -> List[dict]:
        stmt = select(TradeJournal).order_by(TradeJournal.traded_at.desc(), TradeJournal.id.desc())
        if code:
            stmt = stmt.where(TradeJournal.stock_code == code)
        if start:
            stmt = stmt.where(TradeJournal.traded_at >= datetime.combine(start, datetime.min.time()) - timedelta(hours=8))
        if end:
            stmt = stmt.where(TradeJournal.traded_at <= datetime.combine(end, datetime.max.time()) - timedelta(hours=8))
        trades = session.exec(stmt).all()
        names = self._stock_names(session, {t.stock_code for t in trades})
        records = fees.records(session)
        return [self._trade_item(t, names.get(t.stock_code, ""), records.get(t.id)) for t in trades]

    @staticmethod
    def _save_fee(session, trade, mode, parts):
        record = session.get(TradeFeeRecord, trade.id) or TradeFeeRecord(trade_id=trade.id, mode=mode)
        record.mode = mode
        record.breakdown = json.dumps(parts) if parts else None
        session.add(record)

    def create_trade(
        self,
        stock_code: str,
        direction: str,
        price: float,
        quantity: int,
        fee: float,
        traded_at: datetime,
        note: Optional[str],
        session: Session,
        fee_mode=None,
    ) -> dict:
        if direction not in ("buy", "sell"):
            raise ValueError("direction 必须是 buy 或 sell")
        if price <= 0 or quantity <= 0:
            raise ValueError("价格和数量必须大于 0")
        self._lock_history(session)
        trade = TradeJournal(
            stock_code=stock_code,
            direction=direction,
            price=price,
            quantity=quantity,
            fee=fee,
            traded_at=self._checked_time(traded_at),
            note=note,
        )
        self._validate_history(session, stock_code, candidate=trade)
        mode = fee_mode or 'confirmed'
        parts = fees.prepare(trade, mode)
        session.add(trade)
        session.flush()
        self._save_fee(session, trade, mode, parts)
        self._check_weights(session)
        session.commit()
        session.refresh(trade)
        names = self._stock_names(session, {stock_code})
        return self._trade_item(trade, names.get(stock_code, ""), session.get(TradeFeeRecord, trade.id))

    def update_trade(self, trade_id: int, session: Session, **fields) -> Optional[dict]:
        self._lock_history(session)
        trade = session.get(TradeJournal, trade_id)
        if not trade:
            return None
        candidate = TradeJournal(**trade.model_dump())
        for k in ("stock_code", "direction", "price", "quantity", "fee", "traded_at", "note"):
            if k in fields and (fields[k] is not None or k == "note"):
                setattr(candidate, k, fields[k])
        candidate.traded_at = self._checked_time(candidate.traded_at)
        record = session.get(TradeFeeRecord, trade_id)
        current = fees.state(trade, record)
        mode = fields.get('fee_mode') or ('confirmed' if candidate.fee != trade.fee else current)
        changed = any(getattr(candidate, k) != getattr(trade, k) for k in ('price','quantity','direction','stock_code'))
        if changed and current == 'estimated' and not fields.get('fee_mode'):
            raise ValueError('成交信息已修改，请重新估算或确认费用')
        if candidate.note == PENDING_FEE and mode != 'pending':
            candidate.note = '成交截图核对导入'
        for code in {trade.stock_code, candidate.stock_code}:
            self._validate_history(session, code, trade_id, candidate)
        if mode != 'legacy' and (mode != current or changed or fields.get('fee_mode') or not record):
            self._save_fee(session, trade, mode, fees.prepare(candidate, mode))
        for k in ("stock_code", "direction", "price", "quantity", "fee", "traded_at", "note"):
            setattr(trade, k, getattr(candidate, k))
        session.add(trade)
        self._check_weights(session)
        session.commit()
        session.refresh(trade)
        names = self._stock_names(session, {trade.stock_code})
        return self._trade_item(trade, names.get(trade.stock_code, ""), session.get(TradeFeeRecord, trade.id))

    def delete_trade(self, trade_id: int, session: Session) -> bool:
        self._lock_history(session)
        trade = session.get(TradeJournal, trade_id)
        if not trade:
            return False
        self._validate_history(session, trade.stock_code, trade_id)
        record = session.get(TradeFeeRecord, trade_id)
        if record:
            session.delete(record)
            session.flush()
        session.delete(trade)
        self._check_weights(session)
        session.commit()
        return True

    def list_trade_dates(self, year: int, month: int, session: Session) -> List[str]:
        """指定月份有交易的日期列表（日历标记用）"""
        start = datetime(year, month, 1) - timedelta(hours=8)
        end = datetime(year + (month == 12), month % 12 + 1, 1) - timedelta(hours=8)
        rows = session.exec(
            select(TradeJournal.traded_at).where(
                TradeJournal.traded_at >= start,
                TradeJournal.traded_at < end,
            )
        ).all()
        return sorted({(d + timedelta(hours=8)).date().isoformat() for d in rows})

    # ==================== 持仓与盈亏（FIFO） ====================

    def _position_before(self, session: Session, code: str, before: datetime) -> int:
        trades = session.exec(
            select(TradeJournal).where(
                TradeJournal.stock_code == code,
                TradeJournal.traded_at < before,
            )
        ).all()
        qty = 0
        for t in trades:
            qty += t.quantity if t.direction == "buy" else -t.quantity
        return max(qty, 0)

    def get_position_map(self, session: Session, before=None) -> Dict[str, dict]:
        """各代码当前持仓（FIFO 成本），供自选股等模块合并展示"""
        cutoff = before or datetime.now(timezone.utc)
        cutoff = self._utc(cutoff)
        trades = session.exec(select(TradeJournal).where(TradeJournal.traded_at < cutoff)
                              .order_by(TradeJournal.traded_at, TradeJournal.id)).all()
        metadata = fees.records(session)
        lots, sales, invalid = fees.match_fifo(trades, metadata)
        confirmed = defaultdict(list)
        for row in trades:
            if row.id in sales and sales[row.id][1] == 'confirmed':
                confirmed[row.stock_code].append(dec(sales[row.id][2]))
        result = {}
        for code, q in lots.items():
            if q and code not in invalid:
                result[code] = {
                    **fees.inventory(q),
                    "realized_pnl": money(sum(confirmed[code])) if confirmed[code] else None,
                }
        return result

    def get_positions(self, session: Session) -> List[dict]:
        """当前持仓（FIFO 成本）+ 最新收盘浮动盈亏"""
        pos_map = self.get_position_map(session)
        codes = set(pos_map.keys())
        names = self._stock_names(session, codes)
        closes = self._latest_closes(session, codes)

        result = []
        for code, pos in pos_map.items():
            qty = pos["quantity"]
            cost = pos["cost_price"]
            close = closes.get(code)
            result.append({
                "code": code,
                "name": names.get(code, ""),
                "quantity": qty,
                "cost_price": cost,
                "close": close,
                **fees.valuation(pos, close),
                "realized_pnl": pos["realized_pnl"],
            })
        result.sort(key=lambda x: -(x["unrealized_pnl"] or 0))
        return result

    def get_stats(self, session: Session) -> dict:
        """整体盈亏统计"""
        from .runtime_state import utc_now
        trades = session.exec(select(TradeJournal).where(TradeJournal.traded_at <= self._utc(utc_now()))
                              .order_by(TradeJournal.traded_at, TradeJournal.id)).all()
        total_fee = sum(dec(t.fee) for t in trades)
        records = fees.records(session)
        states = [fees.state(t, records.get(t.id)) for t in trades]
        _, sales, _ = fees.match_fifo(trades, records)
        count = sum(t.direction == 'sell' for t in trades)
        valid = [p for _, mode, p in sales.values() if mode == 'confirmed']
        estimates = [p for _, mode, p in sales.values() if mode == 'estimated']
        wins = sum(p > 0 for p in valid)
        losses = sum(p < 0 for p in valid)
        return {
            "total_realized": money(sum(map(dec, valid))) if valid or not count else None,
            "estimated_realized": money(sum(map(dec, estimates))) if estimates else None,
            "estimated_sells": len(estimates),
            "pending_sells": len(sales) - len(valid) - len(estimates),
            "confirmed_sells": len(valid),
            "legacy_fees": states.count("legacy"),
            "flat_count": valid.count(0),
            "pending_fees": states.count("pending"),
            "estimated_fees": states.count("estimated"),
            "incomplete_sell_count": count - len(sales),
            "win_count": wins,
            "loss_count": losses,
            "win_rate": round(wins / len(valid) * 100, 1) if valid else None,
            "sell_count": count,
            "buy_count": sum(1 for t in trades if t.direction == "buy"),
            "total_fee": money(total_fee),
        }

    # ==================== 内部工具 ====================

    @staticmethod
    def _stock_names(session: Session, codes) -> Dict[str, str]:
        if not codes:
            return {}
        stocks = session.exec(select(Stock).where(Stock.code.in_(list(codes)))).all()
        return {s.code: s.name for s in stocks}

    @staticmethod
    def _latest_closes(session: Session, codes) -> Dict[str, float]:
        result = {}
        for code in codes:
            row = session.exec(
                select(StockDailyQuote.close)
                .where(StockDailyQuote.stock_code == code)
                .order_by(StockDailyQuote.trade_date.desc())
                .limit(1)
            ).first()
            if row is not None:
                result[code] = row
        return result

    @staticmethod
    def _trade_item(t: TradeJournal, name: str, record=None) -> dict:
        return {
            "id": t.id,
            "code": t.stock_code,
            "name": name,
            "direction": t.direction,
            "price": t.price,
            "quantity": t.quantity,
            "amount": round(t.price * t.quantity, 2),
            "fee": t.fee,
            "fee_mode": fees.state(t, record),
            "fee_details": json.loads(record.breakdown) if record and record.breakdown else None,
            "traded_at": t.traded_at.replace(tzinfo=timezone.utc).isoformat(),
            "note": t.note,
        }
