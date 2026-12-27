"""AI7 · Knyha (LAB-002, 0.2.65): книжкова модель із навчанням на гонці.

Сьомий агент арени навчається на розширених ознаках: 11 базових причинних
ознак (``features``) + 4 книжкові сигнали (`book_rules`: рівні S/R,
свічкові патерни, пробій на обсязі, потік великих гравців за обсягом)
+ один голос «лідера гонки». Двигун — детермінована логістична регресія
stdlib на розширеному наборі ознак.

«Вчиться на кращих результатах гонки» — чесно і без підглядання: на
кожному перетренуванні лідером стає режим-кандидат (класичні правила,
книжкові режими та наївне «завжди вгору»), який на ТРЕНУВАЛЬНОМУ вікні
(те саме, з якого вчиться модель, із ембарго = горизонт) показав
найвищу точність напряму за щонайменше 20 прогнозів; нічиї
розвʼязуються більшим покриттям і сталим порядком кандидатів. Його
сигнал на кожній свічці — додаткова ознака ``leader_vote`` для
наступного блоку. Кандидати — лише режими без навчання (правила),
щоб оцінка на тренуванні не була оптимістичною через in-sample ML;
самі ML-моделі вже входять у набір базових ознак.

Уся конструкція причинна: книжкові сигнали відомі на закритті бару,
лідер обирається тільки за минулим тренуванням, ознаки рядка не
залежать від майбутніх свічок, що й перевіряють тести на префіксах.
"""
from __future__ import annotations

from .book_rules import book_signals
from .features import FEATURE_NAMES
from .logreg import predict_proba as _logreg_proba
from .logreg import train_logistic

BOOK_AGENT_STRATEGY = "book_agent"
BOOK_AGENT_MODEL_VERSION = "book-agent-stdlib-v1"

BOOK_FEATURE_NAMES = ("book_sr", "book_candle", "book_breakout", "book_whale")
LEADER_FEATURE_NAME = "leader_vote"
EXTENDED_FEATURE_NAMES = FEATURE_NAMES + BOOK_FEATURE_NAMES + (LEADER_FEATURE_NAME,)

# Кандидати в лідери «гонки»: режими, чий сигнал на барі причинний і не
# потребує тренування (порядок = тай-брейкер за рівної точності й покриття).
LEADER_CANDIDATES = (
    "momentum", "mean_reversion", "rsi_rule",
    "sr_bounce", "candle_pattern", "volume_breakout", "whale_flow",
    "always_up",
)
_MIN_LEADER_PREDICTIONS = 20

_BOOK_SIGNAL_KEYS = {
    "book_sr": "sr_bounce",
    "book_candle": "candle_pattern",
    "book_breakout": "volume_breakout",
    "book_whale": "whale_flow",
}


def _sign(value: float) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0


def _rule_signal(name: str, feats: dict) -> int | None:
    """Сигнали класичних правил — дзеркало ``baselines._predict`` (без імпорту бази)."""
    if name == "momentum":
        ret = feats.get("ret_1")
        return None if ret is None else (_sign(ret) or None)
    if name == "mean_reversion":
        ret = feats.get("ret_5")
        return None if ret is None else (-_sign(ret) or None)
    if name == "rsi_rule":
        rsi = feats.get("rsi_14")
        if rsi is None:
            return None
        if rsi > 70:
            return -1
        if rsi < 30:
            return 1
        ret = feats.get("ret_1")
        return None if ret is None else (_sign(ret) or None)
    if name == "always_up":
        return 1
    raise ValueError(f"Невідоме правило-кандидат: {name!r}.")


def expert_signal_maps(columns: dict, labeled: list) -> dict[str, dict[int, int]]:
    """Причинні сигнали кандидатів у лідери по барах розмічених рядків.

    Ключ — індекс бару; відсутній ключ = режим на цій свічці мовчить.
    Книжкові сигнали беруться з усієї серії (вони причинні за баром),
    правила — з ознак розмічених рядків.
    """
    book = book_signals(columns)
    experts: dict[str, dict[int, int]] = {name: {} for name in LEADER_CANDIDATES}
    for index, feats, _actual in labeled:
        for name in ("momentum", "mean_reversion", "rsi_rule"):
            vote = _rule_signal(name, feats)
            if vote is not None:
                experts[name][index] = vote
        experts["always_up"][index] = 1
    for name in ("sr_bounce", "candle_pattern", "volume_breakout", "whale_flow"):
        series = book[name]
        for index, _feats, _actual in labeled:
            if index < len(series) and series[index] is not None:
                experts[name][index] = series[index]
    return experts


def book_feature_maps(columns: dict) -> dict[str, list[float]]:
    """Книжкові ознаки по барах серії: ±1.0 як є, тиша режиму — 0.0."""
    book = book_signals(columns)
    return {
        feature: [float(value) if value is not None else 0.0
                  for value in book[signal]]
        for feature, signal in _BOOK_SIGNAL_KEYS.items()
    }


def select_leader(experts: dict[str, dict[int, int]], train_rows: list) -> str | None:
    """Найкращий режим-кандидат на тренувальному вікні (лише минуле).

    Точність напряму серед прогнозів режиму; потрібно щонайменше
    ``_MIN_LEADER_PREDICTIONS`` прогнозів, інакше кандидат не допускається.
    Тай-брейк: точність → покриття → сталий порядок кандидатів.
    """
    best_key: tuple[float, int, int] | None = None
    best_name: str | None = None
    for order, name in enumerate(LEADER_CANDIDATES):
        series = experts.get(name) or {}
        scored = 0
        correct = 0
        for index, _feats, actual in train_rows:
            vote = series.get(index)
            if vote in (1, -1):
                scored += 1
                if vote == actual:
                    correct += 1
        if scored < _MIN_LEADER_PREDICTIONS:
            continue
        key = (correct / scored, scored, -order)
        if best_key is None or key > best_key:
            best_key = key
            best_name = name
    return best_name


def enrich_features(feats: dict, index: int, book_maps: dict,
                    experts: dict, leader: str | None) -> dict:
    """Базові ознаки бару + книжкові + голос лідера (0.0, коли тиша)."""
    enriched = dict(feats)
    for feature in BOOK_FEATURE_NAMES:
        series = book_maps.get(feature) or []
        enriched[feature] = series[index] if index < len(series) else 0.0
    vote = (experts.get(leader) or {}).get(index) if leader else None
    enriched[LEADER_FEATURE_NAME] = float(vote) if vote in (1, -1) else 0.0
    return enriched


def enrich_rows(rows: list, book_maps: dict, experts: dict, leader: str | None) -> list:
    return [
        (index, enrich_features(feats, index, book_maps, experts, leader), actual)
        for index, feats, actual in rows
    ]


def train_book_agent(train_rows: list, book_maps: dict, experts: dict):
    """Навчити AI7 на тренуванні: лідер гонки → розширені ознаки → логістика.

    Повертає ``(модель, імʼя лідера)`` — лідер потрібен, щоб на
    наступному блоці підмішувати в ознаки саме його голос; змінюється
    він лише на перетренуваннях, тож минулі прогнози не перепиcуються.
    """
    leader = select_leader(experts, train_rows)
    enriched = enrich_rows(train_rows, book_maps, experts, leader)
    model = train_logistic(
        [(feats, actual) for _index, feats, actual in enriched],
        EXTENDED_FEATURE_NAMES)
    return model, leader


def predict_book_agent_proba(model, feats: dict, index: int, book_maps: dict,
                             experts: dict, leader: str | None) -> float | None:
    """P(UP) для бару: ознаки збагачуються книжковими й голосом лідера."""
    return _logreg_proba(
        model, enrich_features(feats, index, book_maps, experts, leader))
