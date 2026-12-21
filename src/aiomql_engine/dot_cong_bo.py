"""Đối chiếu lịch công bố với nguồn A60 do bên tạo replay giữ trong lần chạy."""

from dataclasses import dataclass
from datetime import datetime, timezone

from .causal_replay import ReplayResult, ReplayStep
from .historical_bars import HistoricalSeries
from .strategy_signals import SmaCrossoverParameters, StrategyDecision


@dataclass(frozen=True, slots=True)
class DotCongBo:
    luc: datetime
    cac_moc_dong: tuple[datetime, ...]
    so_nen_da_co: int
    moc_moi_nhat: datetime


def _utc(moc: datetime) -> bool:
    return type(moc) is datetime and moc.tzinfo is timezone.utc


def _lich(nguon: HistoricalSeries, start_at: datetime, as_of: datetime) -> tuple[int, tuple[DotCongBo, ...]]:
    if type(nguon) is not HistoricalSeries or not _utc(start_at) or not _utc(as_of) or start_at > as_of:
        raise ValueError("Cần chuỗi A60 và khoảng UTC hợp lệ.")
    cac_nen = nguon.view(as_of=as_of).bars
    theo_luc: dict[datetime, list[datetime]] = {}
    for nen in cac_nen:
        theo_luc.setdefault(nen.available_at, []).append(nen.close_at)

    so_nen = 0
    moi_nhat = None
    cac_dot = []
    for luc, cac_moc in sorted(theo_luc.items()):
        # Một nến cũ đến trễ tăng số nến nhưng không lùi mốc đóng mới nhất.
        so_nen += len(cac_moc)
        if moi_nhat is None or cac_moc[-1] > moi_nhat:
            moi_nhat = cac_moc[-1]
        if luc >= start_at:
            cac_dot.append(DotCongBo(luc, tuple(cac_moc), so_nen, moi_nhat))
    return so_nen, tuple(cac_dot)


def ghi_dot_cong_bo(nguon: HistoricalSeries, *, start_at: datetime, as_of: datetime) -> tuple[DotCongBo, ...]:
    """Ghi các đợt trong khoảng đóng UTC, tính cả nến đã có trước khoảng vào tổng."""
    return _lich(nguon, start_at, as_of)[1]


def khop_lich_cong_bo(
    nguon: HistoricalSeries, replay: ReplayResult, *, parameters: SmaCrossoverParameters,
    start_at: datetime, as_of: datetime,
) -> bool:
    """Chỉ so lịch và phạm vi. Không xác thực giá, tín hiệu hay tính đầy đủ của nguồn."""
    so_nen, cac_dot = _lich(nguon, start_at, as_of)
    if type(parameters) is not SmaCrossoverParameters:
        raise ValueError("Cần tham số nghiên cứu của lần chạy.")
    SmaCrossoverParameters.__post_init__(parameters)

    def cung_pham_vi(mau: ReplayResult | StrategyDecision) -> bool:
        if type(mau.parameters) is not SmaCrossoverParameters:
            return False
        SmaCrossoverParameters.__post_init__(mau.parameters)
        return (type(mau.symbol) is str and mau.symbol == nguon.symbol
                and type(mau.timeframe) is type(nguon.timeframe) and mau.timeframe == nguon.timeframe
                and mau.price_basis is nguon.price_basis and mau.parameters == parameters)

    try:
        if (type(replay) is not ReplayResult or type(replay.steps) is not tuple
                or not _utc(replay.start_at) or not _utc(replay.end_at)
                or (replay.start_at, replay.end_at) != (start_at, as_of)
                or not cung_pham_vi(replay)
                or type(replay.source_bar_count) is not int or replay.source_bar_count != so_nen
                or len(replay.steps) != len(cac_dot)):
            return False
        for buoc, dot in zip(replay.steps, cac_dot):
            if type(buoc) is not ReplayStep or type(buoc.decision) is not StrategyDecision:
                return False
            quyet_dinh = buoc.decision
            if (not cung_pham_vi(quyet_dinh)
                    or not _utc(buoc.evaluated_at) or buoc.evaluated_at != dot.luc
                    or not _utc(quyet_dinh.as_of) or quyet_dinh.as_of != dot.luc
                    or not _utc(quyet_dinh.decision_at) or quyet_dinh.decision_at != dot.moc_moi_nhat
                    or type(buoc.newly_available_bar_count) is not int
                    or buoc.newly_available_bar_count != len(dot.cac_moc_dong)
                    or type(quyet_dinh.visible_bar_count) is not int or quyet_dinh.visible_bar_count != dot.so_nen_da_co):
                return False
    except (AttributeError, ValueError):
        return False
    return True
