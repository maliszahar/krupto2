"""Emergency-recovery reconciliation gate (REC-001, 0.2.15).

After a crash, a power loss or a damaged file, the paper wallet must
not accept NEW entries until its stores have been reconciled against
each other. This module is the pure decision core: main.py collects
the raw facts (wallet snapshot outcome, open position symbols,
protective-order symbols, damaged-line counters) and ``reconcile``
turns them into a blocked/clear verdict with human-readable issues.

Blocking means: the wallet's own integrity audit failed, or a
protective order exists for a symbol with no open position (an orphan
that would fire on nothing — or worse, mask a lost position). Damaged
journal lines are warnings: they lose run history, not money, and
buys do not depend on them. Sells and protective exits are NEVER
gated by recovery — only new entries (buys) wait for a clean verdict.
"""
from __future__ import annotations


def reconcile(*, checked_at: str,
              wallet_error: str | None = None,
              protective_error: str | None = None,
              position_symbols: set[str] | None = None,
              protective_symbols: list[str] | None = None,
              journal_invalid_lines: int = 0,
              prediction_log_invalid_lines: int = 0) -> dict:
    """Turn collected store facts into the recovery verdict."""
    issues: list[str] = []
    warnings: list[str] = []
    positions = set(position_symbols or set())
    protective = list(protective_symbols or [])

    if wallet_error:
        issues.append(f"Гаманець не пройшов перевірку цілісності: {wallet_error}")
    if protective_error:
        # AUD-22 philosophy: an unreadable protective store warns loudly
        # but does not block entries — only VERIFIED orphans block.
        warnings.append(f"Не вдалося прочитати захисні ордери: {protective_error}")
    for symbol in protective:
        if symbol not in positions:
            issues.append(
                f"Захисний ордер для {symbol} без відкритої позиції "
                "(сирота після відновлення — перевірте позиції вручну).")
    if journal_invalid_lines > 0:
        warnings.append(
            f"Журнал прогонів: пошкоджено рядків {journal_invalid_lines} "
            "(нові записи заблоковано до виправлення файлу вручну).")
    if prediction_log_invalid_lines > 0:
        warnings.append(
            f"Журнал прогнозів: пошкоджено рядків {prediction_log_invalid_lines}.")

    blocked = bool(issues)
    return {
        "status": "BLOCKED" if blocked else "OK",
        "blocked": blocked,
        "issues": issues,
        "warnings": warnings,
        "checked_at": checked_at,
        "positions_count": len(positions),
        "protective_orders_count": len(protective),
    }
