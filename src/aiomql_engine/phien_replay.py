"""Phiên thử nghiệm cho một lần mở mới, kết thúc thủ công và kiểm tra cổng."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from . import causal_replay
from .autonomous_decision_pipeline import gan_kich_ban_cho
from .autonomous_plans import DecisionKey, _exact
from .autonomous_research_gate import (
    ResearchEvent, ResearchGateReason, ResearchGateResult, ResearchGateStatus, check_research_event,
)
from .autonomous_state import AutonomousState, PendingScenario
from .dot_cong_bo import ghi_dot_cong_bo
from .historical_bars import HistoricalSeries, HistoricalView, PriceBasis
from .khop_kich_ban_cho import ket_thuc_khong_khop
from .simulated_portfolio import PortfolioScope, PortfolioSnapshot
from .strategy_signals import SmaCrossoverParameters


@dataclass(frozen=True, slots=True)
class DauBuoc:
    chi_so: int
    moc_truoc: datetime
    moc_sau: datetime
    cong_bo: datetime
    ket_thuc_thu_cong: datetime
    moc_dong_nen: datetime | None = None


@dataclass(frozen=True, slots=True)
class SauKetThuc:
    pham_vi: PortfolioScope
    lich_su: tuple[DauBuoc, ...]
    ghi_dau: Callable[[int], "SauKetThuc"]
    kiem_tra: Callable[..., ResearchGateResult]


@dataclass(frozen=True, slots=True)
class DangCho:
    ket_thuc: Callable[..., SauKetThuc]


@dataclass(frozen=True, slots=True)
class PhienReplay:
    bid: HistoricalView
    su_kien: ResearchEvent
    gan_cho: Callable[[PendingScenario], DangCho]


def _can(dung: bool) -> None:
    if not dung:
        raise ValueError("Dữ liệu không phù hợp với phiên hoặc thứ tự replay.")


def _utc(luc: datetime) -> bool:
    return type(luc) is datetime and luc.tzinfo is timezone.utc


def tao_phien(
    goc: AutonomousState, nguon: HistoricalSeries, *, parameters: SmaCrossoverParameters, as_of: datetime,
) -> PhienReplay:
    """Chỉ nhận danh mục phẳng ban đầu. Các thao tác giữ dữ liệu riêng của phiên."""
    _can(type(goc) is AutonomousState and goc.pending is None and not goc.lich_su_khong_khop
         and not goc.processed_fills and goc.last_settled_horizon is None
         and goc.latest_considered_close_at is None and goc.simulation_only is True
         and goc.broker_execution_authorized is False and type(goc.schema_version) is int
         and goc.schema_version == 1 and goc.verified_flat)
    AutonomousState.__post_init__(goc)
    bat_dau = goc.as_of
    _can(type(nguon) is HistoricalSeries and nguon.symbol == goc.symbol
         and nguon.price_basis is PriceBasis.BID and _utc(as_of) and bat_dau < as_of)
    # Chụp riêng phần đã công bố. Không giữ tham chiếu đến chuỗi đầu vào.
    nguon = deepcopy(replace(nguon, bars=nguon.view(as_of=as_of).bars))
    replay = causal_replay.run_sma_replay(nguon, deepcopy(parameters), start_at=bat_dau, end_at=as_of)
    cac_dot = ghi_dot_cong_bo(nguon, start_at=bat_dau, as_of=as_of)
    _can(bool(cac_dot) and cac_dot[0].luc == cac_dot[0].moc_moi_nhat == bat_dau)

    lan_chay, tai_khoan = goc.run_scope, goc.account_scope

    def su_kien(i, luc_xet):
        luc = cac_dot[i].luc
        da_co = nguon.view(as_of=luc).bars
        ban_phat = deepcopy(replace(
            replay, end_at=luc, steps=replay.steps[:i + 1], source_bar_count=len(da_co),
            provenance=tuple(dict.fromkeys(n.provenance for n in da_co)),
        ))
        khoa = DecisionKey(run_scope=lan_chay, symbol=nguon.symbol, timeframe=nguon.timeframe,
                           research_basis=nguon.price_basis, parameters=ban_phat.parameters,
                           latest_close_at=cac_dot[i].moc_moi_nhat)
        return ResearchEvent(key=khoa, account_scope=tai_khoan, replay=ban_phat,
                             step_index=i, considered_at=luc_xet)

    # Không đưa các bước sau thời điểm đề xuất ra ngoài cho pipeline.
    bid = deepcopy(nguon.view(as_of=bat_dau))
    event = su_kien(0, bat_dau)
    ban_goc = _exact((goc, event, bid))

    def gan_cho(cho):
        _can(type(cho) is PendingScenario and _exact((goc, event, bid)) == ban_goc)
        dang = gan_kich_ban_cho(goc, cho, event=event)
        _can(dang.pending is cho and dang.latest_considered_close_at == bat_dau)
        da_gan = _exact(dang)

        def ket_thuc(yeu_cau, chuoi, *, luc, ly_do):
            _can(yeu_cau is cho and _exact(dang) == da_gan and _utc(luc) and luc <= as_of)
            moi = ket_thuc_khong_khop(dang, chuoi, cho=cho, luc=luc, ly_do=ly_do)
            return sau_ket_thuc(deepcopy(moi), deepcopy(moi.portfolio.scope), ())

        return DangCho(ket_thuc)

    def sau_ket_thuc(moi, pham_vi, lich_su):
        han = moi.lich_su_khong_khop[-1].luc
        moc = lich_su[-1].moc_sau if lich_su else moi.latest_considered_close_at

        def ghi_dau(i):
            _can(type(i) is int and i == len(lich_su) + 1 and i < len(cac_dot))
            dot = cac_dot[i]
            _can(dot.luc < han and cac_dot[i - 1].moc_moi_nhat == moc
                 and len(dot.cac_moc_dong) == 1 and dot.moc_moi_nhat <= dot.luc)
            dong = dot.cac_moc_dong[0]
            # Nến cũ chỉ tiến chỉ số công bố. Nến mới phải liền kề mốc đã ghi.
            if dong < moc:
                _can(dot.moc_moi_nhat == moc)
            else:
                _can(dong == dot.moc_moi_nhat == moc + nguon.timeframe)
            dau_buoc = DauBuoc(i, moc, dot.moc_moi_nhat, dot.luc, han, moc_dong_nen=dong)
            return sau_ket_thuc(moi, pham_vi, lich_su + (dau_buoc,))

        def kiem_tra(i, *, danh_muc, quan_sat, cong_bo, considered_at):
            _can(type(i) is int and 0 < i < len(cac_dot) and _utc(considered_at)
                 and _utc(quan_sat) and _utc(cong_bo)
                 and han <= quan_sat <= cong_bo <= considered_at <= as_of
                 and han <= cac_dot[i].luc <= considered_at)
            # Nếu thiếu cả đoạn, tiền nhiệm vẫn có thể trùng mốc dù nến không liền nhau.
            if cac_dot[i - 1].moc_moi_nhat == moc:
                _can(cac_dot[i].cac_moc_dong == (moc + nguon.timeframe,))
            _can(type(danh_muc) is PortfolioSnapshot and danh_muc.scope is pham_vi
                 and _exact(pham_vi) == _exact(moi.portfolio.scope)
                 and danh_muc.processed_fills == moi.processed_fills and danh_muc.as_of == considered_at)
            # Chỉ cổng nhìn thấy trạng thái tạm. Giữ toàn bộ lịch sử và mức rủi ro cũ.
            tam = replace(moi, portfolio=danh_muc, portfolio_observed_at=quan_sat,
                          portfolio_available_at=cong_bo, as_of=considered_at, latest_considered_close_at=moc)
            # Hai đợt công bố khác nhau có thể cùng mốc đóng khi nến cũ đến trễ.
            if i != len(lich_su) + 1:
                return ResearchGateResult(ResearchGateStatus.DEFER, ResearchGateReason.MISSING_PREDECESSOR)
            buoc = su_kien(i, considered_at)
            return check_research_event(tam, buoc)

        return SauKetThuc(pham_vi, lich_su, ghi_dau, kiem_tra)

    return PhienReplay(bid, event, gan_cho)
