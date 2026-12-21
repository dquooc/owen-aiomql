"""Phiên thử nghiệm cho một lần mở mới, kết thúc thủ công và kiểm tra cổng."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from threading import Lock

from . import causal_replay
from .autonomous_candidate_adapter import CandidateAdapterReason, adapt_research_event
from .entry_eligibility import EntryEligibilityPolicy, EntryEligibilityReason
from .entry_stop_pricing import FixedStopPolicy
from .autonomous_decision_pipeline import gan_kich_ban_cho
from .autonomous_plans import DecisionKey, PlanDisposition, PlanReason, _exact
from .autonomous_research_gate import (
    ResearchEvent, ResearchGateReason, ResearchGateResult, ResearchGateStatus, check_research_event,
)
from .autonomous_state import AutonomousState, PendingScenario
from .dot_cong_bo import ghi_dot_cong_bo
from .historical_bars import HistoricalSeries, HistoricalView, PriceBasis
from .khop_kich_ban_cho import ket_thuc_khong_khop
from .simulated_portfolio import PortfolioScope, PortfolioSnapshot
from .strategy_signals import Signal, SignalReason, SmaCrossoverParameters


@dataclass(frozen=True, slots=True)
class DauBuoc:
    chi_so: int
    moc_truoc: datetime
    moc_sau: datetime
    cong_bo: datetime
    ket_thuc_thu_cong: datetime
    moc_dong_nen: datetime | None = None


@dataclass(frozen=True, slots=True)
class BienNhanHold:
    chi_so: int
    moc_truoc: datetime
    moc_sau: datetime
    khoa: DecisionKey
    luc_xet: datetime
    ly_do: PlanReason
    can_cu: EntryEligibilityReason
    lich_su: tuple[DauBuoc, ...]


class TrangThaiBuoc(StrEnum):
    BI_CHAN = "BI_CHAN"
    TU_CHOI = "TU_CHOI"
    HOLD = "HOLD"
    NON_HOLD = "NON_HOLD"


@dataclass(frozen=True, slots=True)
class BaoCaoBuoc:
    trang_thai: TrangThaiBuoc
    ly_do: ResearchGateReason | CandidateAdapterReason | EntryEligibilityReason | PlanReason


@dataclass(frozen=True, slots=True)
class SauKetThuc:
    pham_vi: PortfolioScope
    lich_su: tuple[DauBuoc, ...]
    ghi_dau: Callable[[int], "SauKetThuc"]
    kiem_tra: Callable[..., ResearchGateResult]
    ghi_hold: Callable[..., BienNhanHold] | None = None
    lich_su_hold: Callable[[], tuple[BienNhanHold, ...]] | None = None
    bao_cao: Callable[..., BaoCaoBuoc] | None = None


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
    return _tao_phien(goc, nguon, parameters, as_of, None)


def tao_phien_hold(
    goc: AutonomousState, nguon: HistoricalSeries, *, parameters: SmaCrossoverParameters,
    as_of: datetime, nguon_ask: HistoricalSeries, entry_policy: EntryEligibilityPolicy,
    stop_policy: FixedStopPolicy, max_exit_signal_age: timedelta,
) -> PhienReplay:
    """Giữ riêng ASK và chính sách để ghi từng HOLD sau khi kết thúc thủ công."""
    _can(type(nguon_ask) is HistoricalSeries and nguon_ask.price_basis is PriceBasis.ASK
         and type(nguon) is HistoricalSeries and nguon_ask.symbol == nguon.symbol
         and nguon_ask.timeframe == nguon.timeframe and type(entry_policy) is EntryEligibilityPolicy
         and type(stop_policy) is FixedStopPolicy and type(max_exit_signal_age) is timedelta
         and max_exit_signal_age >= timedelta(0))
    HistoricalSeries.__post_init__(nguon_ask)
    EntryEligibilityPolicy.__post_init__(entry_policy)
    FixedStopPolicy.__post_init__(stop_policy)
    ask = replace(nguon_ask, bars=nguon_ask.view(as_of=as_of).bars)
    cau_hinh = deepcopy((ask, entry_policy, stop_policy, max_exit_signal_age))
    return _tao_phien(goc, nguon, parameters, as_of, cau_hinh)


def _kiem_tra_gia(bid, ask, chinh_sach, luc_xet, toi_thieu):
    # A75.1 trả HOLD trước khi xét độ tươi, tính liên tục và giá tham chiếu.
    so_nen = chinh_sach.continuity_bars or toi_thieu
    _can(bool(ask.bars) and len(bid.bars) >= so_nen)
    gan_day = bid.bars[-so_nen:]
    ban, mua = gan_day[-1], ask.bars[-1]
    _can(all(a.close_at == b.open_at for a, b in zip(gan_day, gan_day[1:]))
         and ban.close_at == mua.close_at and 0 < ban.close <= mua.close
         and luc_xet - ban.close_at <= min(chinh_sach.max_signal_age, chinh_sach.max_reference_age)
         and all(n.available_at - n.close_at <= chinh_sach.max_bar_delay for n in (*gan_day, mua)))


def _tao_phien(goc, nguon, parameters, as_of, cau_hinh):
    khoa_ghi = Lock()
    cac_hold: list[BienNhanHold] = []
    nhanh_chinh = None

    def lich_su_hold():
        with khoa_ghi:
            return deepcopy(tuple(cac_hold))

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
        with khoa_ghi:
            _can(not cac_hold)
            return gan_ban_dau(cho)

    def gan_ban_dau(cho):
        _can(type(cho) is PendingScenario and _exact((goc, event, bid)) == ban_goc)
        if cau_hinh:
            gia_dau = cau_hinh[0].view(as_of=bat_dau).bars
            _can(bool(gia_dau) and _exact(gia_dau[-1]) == _exact(cho.candidate.reference.reference_bar))
        dang = gan_kich_ban_cho(goc, cho, event=event)
        _can(dang.pending is cho and dang.latest_considered_close_at == bat_dau)
        da_gan = _exact(dang)

        def ket_thuc(yeu_cau, chuoi, *, luc, ly_do):
            with khoa_ghi:
                _can(not cac_hold)
                _can(yeu_cau is cho and _exact(dang) == da_gan and _utc(luc) and luc <= as_of)
                moi = ket_thuc_khong_khop(dang, chuoi, cho=cho, luc=luc, ly_do=ly_do)
                return sau_ket_thuc(deepcopy(moi), deepcopy(moi.portfolio.scope), ())

        return DangCho(ket_thuc)

    def sau_ket_thuc(moi, pham_vi, lich_su):
        han = moi.lich_su_khong_khop[-1].luc
        moc = lich_su[-1].moc_sau if lich_su else moi.latest_considered_close_at

        nhanh = object()

        def ghi_dau(i):
            with khoa_ghi:
                _can(not cac_hold)
                return ghi_buoc_cu(i)

        def ghi_buoc_cu(i):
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

        def chuan_bi(i, *, danh_muc, quan_sat, cong_bo, considered_at):
            _can(type(i) is int and 0 < i < len(cac_dot) and _utc(considered_at)
                 and _utc(quan_sat) and _utc(cong_bo)
                 and han <= quan_sat <= cong_bo <= considered_at <= as_of
                 and han <= cac_dot[i].luc <= considered_at)
            _can(not cac_hold or nhanh_chinh is nhanh)
            truoc = cac_hold[-1] if cac_hold else None
            moc_xet = truoc.moc_sau if truoc else moc
            chi_so = truoc.chi_so if truoc else len(lich_su)
            _can(truoc is None or (i > chi_so and quan_sat >= truoc.luc_xet))
            # Nếu thiếu cả đoạn, tiền nhiệm vẫn có thể trùng mốc dù nến không liền nhau.
            if cac_dot[i - 1].moc_moi_nhat == moc_xet:
                _can(cac_dot[i].cac_moc_dong == (moc_xet + nguon.timeframe,))
            _can(type(danh_muc) is PortfolioSnapshot and danh_muc.scope is pham_vi
                 and _exact(pham_vi) == _exact(moi.portfolio.scope)
                 and danh_muc.processed_fills == moi.processed_fills and danh_muc.as_of == considered_at)
            # Chỉ cổng nhìn thấy trạng thái tạm. Giữ toàn bộ lịch sử và mức rủi ro cũ.
            tam = replace(moi, portfolio=danh_muc, portfolio_observed_at=quan_sat,
                          portfolio_available_at=cong_bo, as_of=considered_at, latest_considered_close_at=moc_xet)
            # Hai đợt công bố khác nhau có thể cùng mốc đóng khi nến cũ đến trễ.
            if i != chi_so + 1:
                return tam, None
            return tam, su_kien(i, considered_at)

        def kiem_tra(i, *, danh_muc, quan_sat, cong_bo, considered_at):
            with khoa_ghi:
                if cac_hold and type(i) is int and 0 < i <= cac_hold[-1].chi_so:
                    return ResearchGateResult(ResearchGateStatus.SKIP, ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE)
                tam, buoc = chuan_bi(i, danh_muc=danh_muc, quan_sat=quan_sat,
                                     cong_bo=cong_bo, considered_at=considered_at)
                if buoc is None:
                    return ResearchGateResult(ResearchGateStatus.DEFER, ResearchGateReason.MISSING_PREDECESSOR)
                return check_research_event(tam, buoc)

        def danh_gia(tam, buoc):
            # Chỉ adapter xét cổng. Hai phía giá cùng dừng ở thời điểm đánh giá.
            ask, chinh_sach, dung_lo, tuoi_tho = cau_hinh
            luc = cac_dot[buoc.step_index].luc
            gia_ban = nguon.view(as_of=luc)
            gia_mua = ask.view(as_of=luc)
            kq = adapt_research_event(
                tam, buoc, bid=gia_ban, ask=gia_mua, entry_policy=chinh_sach,
                stop_policy=dung_lo, max_exit_signal_age=tuoi_tho, provenance=gia_ban.bars[-1].provenance,
            )
            if kq.gate.status is not ResearchGateStatus.ALLOW or kq.reason is CandidateAdapterReason.INVALID_EVIDENCE:
                return kq
            tin = buoc.replay.steps[buoc.step_index].decision
            ke_hoach = kq.plan
            _can(ke_hoach is not None and ke_hoach.research is tin and ke_hoach.key is buoc.key)
            if ke_hoach.disposition is PlanDisposition.REJECTED:
                _can(type(kq.reason) is EntryEligibilityReason)
                return kq
            _can(tam.verified_flat and tam.portfolio.equity is not None and tam.portfolio.equity > 0)
            if ke_hoach.disposition is PlanDisposition.CANDIDATE:
                _can((tin.signal is Signal.BUY or tin.signal is Signal.SELL)
                     and kq.reason is CandidateAdapterReason.CANDIDATE
                     and ke_hoach.reason is PlanReason.UNASSESSED_CANDIDATE and ke_hoach.candidate is not None)
            else:
                _can(tin.signal is Signal.HOLD and tin.reason is SignalReason.NO_CROSSOVER
                     and kq.reason is EntryEligibilityReason.HOLD_SIGNAL
                     and ke_hoach.disposition is PlanDisposition.HOLD and ke_hoach.reason is PlanReason.NO_ACTION
                     and ke_hoach.candidate is None)
                _kiem_tra_gia(gia_ban, gia_mua, chinh_sach, buoc.considered_at, tin.parameters.long_window + 1)
            return kq

        def bao_cao(i, **du_lieu):
            """Đọc hai mã trên cùng ảnh chụp, không ghi mốc hay cấp quyền."""
            with khoa_ghi:
                if cac_hold and type(i) is int and 0 < i <= cac_hold[-1].chi_so:
                    return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE)
                try:
                    tam, buoc = chuan_bi(i, **du_lieu)
                    if buoc is None:
                        return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, ResearchGateReason.MISSING_PREDECESSOR)
                    kq = danh_gia(tam, buoc)
                    if kq.gate.status is not ResearchGateStatus.ALLOW:
                        return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, kq.gate.reason)
                    if kq.reason is CandidateAdapterReason.INVALID_EVIDENCE or kq.plan.disposition is PlanDisposition.REJECTED:
                        return BaoCaoBuoc(TrangThaiBuoc.TU_CHOI, kq.reason)
                    loai = TrangThaiBuoc.HOLD if kq.plan.disposition is PlanDisposition.HOLD else TrangThaiBuoc.NON_HOLD
                    return BaoCaoBuoc(loai, kq.plan.reason)
                except (ValueError, TypeError, AttributeError, ArithmeticError):
                    return BaoCaoBuoc(TrangThaiBuoc.TU_CHOI, CandidateAdapterReason.INVALID_EVIDENCE)

        def ghi_hold(i, **du_lieu):
            # Nhánh ghi thành công đầu tiên giữ quyền tiến mốc của phiên.
            nonlocal nhanh_chinh
            with khoa_ghi:
                tam, buoc = chuan_bi(i, **du_lieu)
                _can(buoc is not None and tam.verified_flat)
                tin = buoc.replay.steps[i].decision
                _can(tin.signal is Signal.HOLD and tin.reason is SignalReason.NO_CROSSOVER)
                kq = danh_gia(tam, buoc)
                _can(kq.gate.status is ResearchGateStatus.ALLOW and kq.reason is EntryEligibilityReason.HOLD_SIGNAL
                     and kq.plan is not None and kq.plan.disposition is PlanDisposition.HOLD)
                dau = BienNhanHold(i, tam.latest_considered_close_at, tin.decision_at, buoc.key,
                                   buoc.considered_at, kq.plan.reason, kq.reason, lich_su)
                ban_sao = deepcopy(dau)
                cac_hold.append(dau)
                nhanh_chinh = nhanh
                return ban_sao

        if cau_hinh:
            return SauKetThuc(pham_vi, deepcopy(lich_su), ghi_dau, kiem_tra, ghi_hold, lich_su_hold, bao_cao)
        return SauKetThuc(pham_vi, lich_su, ghi_dau, kiem_tra)

    return PhienReplay(bid, event, gan_cho)
