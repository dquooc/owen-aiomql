"""Phiên replay offline sau NO_FILL thủ công, ghi HOLD hoặc gắn một OPEN mới."""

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
from .autonomous_decision_pipeline import (
    DecisionPipelineReason, gan_kich_ban_cho, run_decision_pipeline, tao_kich_ban_cho,
)
from .autonomous_risk_bridge import RiskBridgeReason
from .risk_evaluation import RiskPolicy
from .simulated_fills import ExecutionPriceModel, FillCostPolicy, FillReason, FillStatus, FillWindow
from .autonomous_plans import DecisionKey, PlanDisposition, PlanReason, TradeAction, _exact
from .autonomous_research_gate import (
    ResearchEvent, ResearchGateReason, ResearchGateResult, ResearchGateStatus, check_research_event,
)
from .autonomous_state import AutonomousState, PendingScenario, RiskHealth
from .dot_cong_bo import ghi_dot_cong_bo
from .historical_bars import HistoricalSeries, HistoricalView, PriceBasis
from .khop_kich_ban_cho import ket_thuc_khong_khop, mo_phong_khop
from .post_fill_risk import PostFillRiskLimits, PostFillRiskStatus
from .quyet_toan_mo_phong import LyDo, quyet_toan
from .simulated_portfolio import PortfolioScope, PortfolioSnapshot, ValuationMark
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


class LyDoMo(StrEnum):
    DA_GAN = "DA_GAN"
    DA_KET_THUC_KHONG_KHOP = "DA_KET_THUC_KHONG_KHOP"
    SAI_CHINH_SACH = "SAI_CHINH_SACH"
    SAI_DIEU_KIEN = "SAI_DIEU_KIEN"
    KHONG_GAN_DUOC = "KHONG_GAN_DUOC"


@dataclass(frozen=True, slots=True)
class KetQuaMo:
    """Khi đã có pending, trả mốc đang giữ kể cả với yêu cầu lặp."""

    ly_do: (LyDoMo | ResearchGateReason | CandidateAdapterReason | EntryEligibilityReason
            | DecisionPipelineReason | RiskBridgeReason)
    chi_so: int | None = None
    moc_sau: datetime | None = None

    @property
    def da_gan(self) -> bool:
        return self.ly_do is LyDoMo.DA_GAN


@dataclass(frozen=True, slots=True)
class BaoCaoBuoc:
    trang_thai: TrangThaiBuoc
    ly_do: LyDoMo | ResearchGateReason | CandidateAdapterReason | EntryEligibilityReason | PlanReason


class TrangThaiChoKhop(StrEnum):
    CHUA_DEN_HAN = "CHUA_DEN_HAN"
    THIEU_NGUON = "THIEU_NGUON"


@dataclass(frozen=True, slots=True)
class XemTruocKhop:
    trang_thai: TrangThaiChoKhop | FillStatus
    ly_do: FillReason | None
    han: datetime


class ThieuBangChung(StrEnum):
    THIEU_NGUON = "THIEU_NGUON"
    THIEU_BAO_PHU = "THIEU_BAO_PHU"


@dataclass(frozen=True, slots=True)
class BienNhanChot:
    ly_do: LyDo | FillReason | ThieuBangChung
    han: datetime | None = None
    suc_khoe: RiskHealth | None = None
    rui_ro: PostFillRiskStatus | None = None


def _du_bao_phu(cho, chuoi):
    # Không lọc theo công bố. A65 tự xét thời điểm công bố của nến sau.
    for i, nen in enumerate(chuoi.bars):
        if nen.open_at > cho.proposed_at:
            if i == 0:
                return False
            truoc = chuoi.bars[i - 1]
            return (truoc.open_at <= cho.proposed_at < truoc.close_at == nen.open_at
                    and truoc.available_at <= cho.settlement_horizon)
    return False


@dataclass(frozen=True, slots=True)
class _BuocMo:
    chi_so: int
    trang_thai: AutonomousState
    da_ket_thuc_khong_khop: bool = False


def _ly_do_khoa(buoc: _BuocMo):
    trang_thai = buoc.trang_thai
    if trang_thai.pending is not None:
        return ResearchGateReason.PENDING_SCENARIO
    if buoc.da_ket_thuc_khong_khop:
        return LyDoMo.DA_KET_THUC_KHONG_KHOP
    if trang_thai.risk_health is RiskHealth.BREACH:
        return ResearchGateReason.RISK_BREACH
    return ResearchGateReason.RISK_UNKNOWN


@dataclass(frozen=True, slots=True)
class NhanhTiepNoi:
    """Giữ mốc OPEN ban đầu. Con trỏ hiện tại chỉ tiến khi ghi HOLD thành công."""

    chi_so: int
    moc: datetime
    pham_vi: PortfolioScope
    kiem_tra: Callable[..., ResearchGateResult]
    ghi_hold: Callable[..., BienNhanHold] | None = None
    hold_da_ghi: Callable[[], BienNhanHold | None] | None = None

    @property
    def con_tro(self) -> tuple[int, datetime]:
        dau = self.hold_da_ghi() if self.hold_da_ghi else None
        return (dau.chi_so, dau.moc_sau) if dau else (self.chi_so, self.moc)


@dataclass(frozen=True, slots=True)
class SauKetThuc:
    pham_vi: PortfolioScope
    lich_su: tuple[DauBuoc, ...]
    ghi_dau: Callable[[int], "SauKetThuc"]
    kiem_tra: Callable[..., ResearchGateResult]
    ghi_hold: Callable[..., BienNhanHold] | None = None
    lich_su_hold: Callable[[], tuple[BienNhanHold, ...]] | None = None
    bao_cao: Callable[..., BaoCaoBuoc] | None = None
    mo_cho: Callable[..., KetQuaMo] | None = None
    gan_nguon_khop: Callable[[HistoricalSeries], None] | None = None
    xem_khop: Callable[..., XemTruocKhop] | None = None
    chot_khop: Callable[..., BienNhanChot] | None = None
    ket_thuc_mo: Callable[..., FillReason] | None = None
    tiep_noi: Callable[..., NhanhTiepNoi] | None = None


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
    chinh_sach_goc = None
    dang_mo: _BuocMo | None = None
    da_tiep_noi = False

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
            _can(not cac_hold and dang_mo is None)
            return gan_ban_dau(cho)

    def gan_ban_dau(cho):
        nonlocal chinh_sach_goc
        _can(type(cho) is PendingScenario and _exact((goc, event, bid)) == ban_goc)
        if cau_hinh:
            gia_dau = cau_hinh[0].view(as_of=bat_dau).bars
            _can(bool(gia_dau) and _exact(gia_dau[-1]) == _exact(cho.candidate.reference.reference_bar))
        dang = gan_kich_ban_cho(goc, cho, event=event)
        _can(dang.pending is cho and dang.latest_considered_close_at == bat_dau)
        da_gan = _exact(dang)
        if cau_hinh:
            # Giữ biểu diễn của lần gắn thành công đầu tiên, kể cả khi tách nhánh.
            _can(type(cho.capture.policy) is RiskPolicy)
            mau = _exact(cho.capture.policy)
            _can(chinh_sach_goc is None or mau == chinh_sach_goc)
            chinh_sach_goc = mau

        def ket_thuc(yeu_cau, chuoi, *, luc, ly_do):
            with khoa_ghi:
                _can(not cac_hold and dang_mo is None)
                _can(yeu_cau is cho and _exact(dang) == da_gan and _utc(luc) and luc <= as_of)
                moi = ket_thuc_khong_khop(dang, chuoi, cho=cho, luc=luc, ly_do=ly_do)
                return sau_ket_thuc(deepcopy(moi), deepcopy(moi.portfolio.scope), ())

        return DangCho(ket_thuc)

    def sau_ket_thuc(moi, pham_vi, lich_su):
        han = moi.lich_su_khong_khop[-1].luc
        moc = lich_su[-1].moc_sau if lich_su else moi.latest_considered_close_at

        nhanh = object()
        nguon_khop = None

        def ghi_dau(i):
            with khoa_ghi:
                _can(not cac_hold and dang_mo is None)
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
            _can(dang_mo is None and (not cac_hold or nhanh_chinh is nhanh))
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
                if dang_mo is not None:
                    ly_do = _ly_do_khoa(dang_mo)
                    # Cổng lõi không có mã cho phiên đã kết thúc thủ công.
                    _can(ly_do is not LyDoMo.DA_KET_THUC_KHONG_KHOP)
                    return ResearchGateResult(ResearchGateStatus.DEFER, ly_do)
                if cac_hold and type(i) is int and 0 < i <= cac_hold[-1].chi_so:
                    return ResearchGateResult(ResearchGateStatus.SKIP, ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE)
                tam, buoc = chuan_bi(i, danh_muc=danh_muc, quan_sat=quan_sat,
                                     cong_bo=cong_bo, considered_at=considered_at)
                if buoc is None:
                    return ResearchGateResult(ResearchGateStatus.DEFER, ResearchGateReason.MISSING_PREDECESSOR)
                return check_research_event(tam, buoc)

        def du_lieu_gia(buoc):
            ask, chinh_sach, dung_lo, tuoi_tho = cau_hinh
            luc = cac_dot[buoc.step_index].luc
            return dict(bid=nguon.view(as_of=luc), ask=ask.view(as_of=luc), entry_policy=chinh_sach,
                        stop_policy=dung_lo, max_exit_signal_age=tuoi_tho)

        def danh_gia(tam, buoc, gia):
            # Adapter xét cổng trước khi dựng kế hoạch.
            gia_ban, gia_mua, chinh_sach = gia["bid"], gia["ask"], gia["entry_policy"]
            kq = adapt_research_event(tam, buoc, **gia, provenance=gia_ban.bars[-1].provenance)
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
                if dang_mo is not None:
                    return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, _ly_do_khoa(dang_mo))
                if cac_hold and type(i) is int and 0 < i <= cac_hold[-1].chi_so:
                    return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE)
                try:
                    tam, buoc = chuan_bi(i, **du_lieu)
                    if buoc is None:
                        return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, ResearchGateReason.MISSING_PREDECESSOR)
                    kq = danh_gia(tam, buoc, du_lieu_gia(buoc))
                    if kq.gate.status is not ResearchGateStatus.ALLOW:
                        return BaoCaoBuoc(TrangThaiBuoc.BI_CHAN, kq.gate.reason)
                    if kq.reason is CandidateAdapterReason.INVALID_EVIDENCE or kq.plan.disposition is PlanDisposition.REJECTED:
                        return BaoCaoBuoc(TrangThaiBuoc.TU_CHOI, kq.reason)
                    loai = TrangThaiBuoc.HOLD if kq.plan.disposition is PlanDisposition.HOLD else TrangThaiBuoc.NON_HOLD
                    return BaoCaoBuoc(loai, kq.plan.reason)
                except (ValueError, TypeError, AttributeError, ArithmeticError):
                    return BaoCaoBuoc(TrangThaiBuoc.TU_CHOI, CandidateAdapterReason.INVALID_EVIDENCE)

        def xac_minh_hold(i, tam, buoc):
            _can(buoc is not None and tam.verified_flat)
            tin = buoc.replay.steps[i].decision
            _can(tin.signal is Signal.HOLD and tin.reason is SignalReason.NO_CROSSOVER)
            kq = danh_gia(tam, buoc, du_lieu_gia(buoc))
            _can(kq.gate.status is ResearchGateStatus.ALLOW and kq.reason is EntryEligibilityReason.HOLD_SIGNAL
                 and kq.plan is not None and kq.plan.disposition is PlanDisposition.HOLD)
            return BienNhanHold(i, tam.latest_considered_close_at, tin.decision_at, buoc.key,
                               buoc.considered_at, kq.plan.reason, kq.reason, lich_su)

        def ghi_hold(i, **du_lieu):
            # Nhánh ghi thành công đầu tiên giữ quyền tiến mốc của phiên.
            nonlocal nhanh_chinh
            with khoa_ghi:
                tam, buoc = chuan_bi(i, **du_lieu)
                dau = xac_minh_hold(i, tam, buoc)
                ban_sao = deepcopy(dau)
                cac_hold.append(dau)
                nhanh_chinh = nhanh
                return ban_sao

        def xet_mo(i, *, exposure, budget, instrument, risk_policy, max_account_age, window, costs, **du_lieu):
            nonlocal dang_mo, nhanh_chinh
            tam, buoc = chuan_bi(i, **du_lieu)
            if buoc is None:
                return KetQuaMo(ResearchGateReason.MISSING_PREDECESSOR)
            gia = du_lieu_gia(buoc)
            kq = danh_gia(tam, buoc, gia)
            if kq.gate.status is not ResearchGateStatus.ALLOW:
                return KetQuaMo(kq.gate.reason)
            if kq.reason is not CandidateAdapterReason.CANDIDATE:
                return KetQuaMo(kq.reason)
            _can(tam.verified_flat and kq.plan.disposition is PlanDisposition.CANDIDATE)
            ung_vien = kq.plan.candidate
            _can(ung_vien.action is TradeAction.OPEN_LONG or ung_vien.action is TradeAction.OPEN_SHORT)
            if type(risk_policy) is not RiskPolicy or _exact(risk_policy) != chinh_sach_goc:
                return KetQuaMo(LyDoMo.SAI_CHINH_SACH)
            _can(budget.scope is pham_vi and exposure.snapshot is tam.portfolio)
            if (type(window) is not FillWindow or type(costs) is not FillCostPolicy
                    or window.start_at != buoc.considered_at or window.end_at <= window.start_at
                    or costs.symbol != tam.symbol):
                return KetQuaMo(LyDoMo.SAI_DIEU_KIEN)

            ket_qua = run_decision_pipeline(
                tam, kq, event=buoc, **gia, exposure=exposure, budget=budget,
                instrument=instrument, risk_policy=risk_policy, decision_at=buoc.considered_at,
                max_account_age=max_account_age,
            )
            if ket_qua.reason is not DecisionPipelineReason.INTENT_CREATED:
                return KetQuaMo(ket_qua.reason)
            cho = tao_kich_ban_cho(tam, ket_qua, window=window, costs=costs)
            if cho is None or cho.candidate is not ung_vien or cho.intent is not ket_qua.intent:
                return KetQuaMo(LyDoMo.SAI_DIEU_KIEN)
            sau = gan_kich_ban_cho(tam, cho, event=buoc)
            if sau.pending is not cho or sau.latest_considered_close_at != buoc.key.latest_close_at:
                return KetQuaMo(LyDoMo.KHONG_GAN_DUOC)
            # Chỉ công bố một lần sau khi đã sao chép trọn trạng thái và mốc của phiên.
            bien_nhan = KetQuaMo(LyDoMo.DA_GAN, i, sau.latest_considered_close_at)
            ban_sao = deepcopy(sau)
            if _exact(ban_sao.pending.capture.policy) != chinh_sach_goc:
                return KetQuaMo(LyDoMo.SAI_CHINH_SACH)
            dang_mo = _BuocMo(i, ban_sao)
            nhanh_chinh = nhanh
            return bien_nhan

        def mo_cho(i, **du_lieu):
            """Chỉ gắn OPEN mô phỏng. Không nhận báo cáo hoặc intent từ bên ngoài."""
            with khoa_ghi:
                if dang_mo is not None:
                    return KetQuaMo(_ly_do_khoa(dang_mo), dang_mo.chi_so,
                                     dang_mo.trang_thai.latest_considered_close_at)
                try:
                    return xet_mo(i, **du_lieu)
                except (ValueError, TypeError, AttributeError, ArithmeticError):
                    return KetQuaMo(CandidateAdapterReason.INVALID_EVIDENCE)

        def cho_hien_tai():
            _can(dang_mo is not None and nhanh_chinh is nhanh)
            _can(dang_mo.trang_thai.pending is not None)
            return dang_mo.trang_thai.pending

        def gan_nguon_khop(chuoi):
            """Gắn một lần nguồn thực thi tổng hợp cho OPEN của nhánh đã ghi."""
            nonlocal nguon_khop
            with khoa_ghi:
                cho = cho_hien_tai()
                _can(nguon_khop is None and type(chuoi) is HistoricalSeries)
                HistoricalSeries.__post_init__(chuoi)
                ban_sao = deepcopy(chuoi)
                HistoricalSeries.__post_init__(ban_sao)
                ben = cho.candidate.reference.price_basis
                if cho.costs.price_model is ExecutionPriceModel.OPPOSITE_SIDE_SPREAD:
                    ben = PriceBasis.ASK if ben is PriceBasis.BID else PriceBasis.BID
                _can(ban_sao.symbol == cho.intent.symbol and ban_sao.price_basis is ben)
                # Giữ thứ tự gốc để A65 xét nến đầu trước khi kiểm tra lúc công bố.
                nguon_khop = ban_sao

        def xem_khop(*, luc):
            """Chỉ đọc kết quả theo hạn gốc, không ghi sổ hoặc giải phóng pending."""
            with khoa_ghi:
                cho = cho_hien_tai()
                _can(_utc(luc) and luc >= cho.proposed_at)
                han_khop = cho.settlement_horizon
                if luc < han_khop:
                    return XemTruocKhop(TrangThaiChoKhop.CHUA_DEN_HAN, None, han_khop)
                if nguon_khop is None:
                    return XemTruocKhop(TrangThaiChoKhop.THIEU_NGUON, None, han_khop)
                kq = mo_phong_khop(cho, nguon_khop, luc=luc)
                return XemTruocKhop(kq.status, kq.reason, han_khop)

        def ket_thuc_mo(*, luc, ly_do):
            """Kết thúc OPEN theo Q05, không mở lại quyền xét bước tiếp theo."""
            nonlocal dang_mo
            with khoa_ghi:
                cho = cho_hien_tai()
                _can(nguon_khop is not None)
                goc_mo = dang_mo.trang_thai
                sau = ket_thuc_khong_khop(goc_mo, nguon_khop, cho=cho, luc=luc, ly_do=ly_do)
                # Giữ trạng thái cuối trong phiên để cả các nhánh cũ vẫn bị khóa.
                ma = sau.lich_su_khong_khop[-1].ly_do_a65
                dang_mo = _BuocMo(dang_mo.chi_so, sau, da_ket_thuc_khong_khop=True)
                return ma

        def tiep_noi(*, luc):
            """Cấp một lần từ Q05. Nhánh cũ vẫn giữ nguyên khóa dang_mo."""
            nonlocal da_tiep_noi
            with khoa_ghi:
                _can(not da_tiep_noi and nhanh_chinh is nhanh and dang_mo is not None
                     and dang_mo.da_ket_thuc_khong_khop)
                goc = dang_mo.trang_thai
                i = dang_mo.chi_so + 1
                moc = goc.latest_considered_close_at
                _can(goc.pending is None and goc.risk_health is RiskHealth.KNOWN
                     and _utc(luc) and i < len(cac_dot))
                dot = cac_dot[i]
                _can(goc.lich_su_khong_khop[-1].luc <= dot.luc <= luc <= as_of
                     and cac_dot[i - 1].moc_moi_nhat == moc
                     and dot.cac_moc_dong == (moc + nguon.timeframe,))
                # ASK đến sau lúc BID được xét không thể bổ sung cho bước này.
                bid = nguon.view(as_of=dot.luc)
                ask, chinh_sach, _, _ = cau_hinh
                _kiem_tra_gia(bid, ask.view(as_of=dot.luc), chinh_sach, luc,
                              replay.parameters.long_window + 1)
                pham_vi_moi = deepcopy(goc.portfolio.scope)

                dau_hold = None

                def chuan_bi_buoc_ke(j, *, danh_muc, quan_sat, cong_bo, considered_at):
                    _can(type(j) is int and j == i and _utc(quan_sat) and _utc(cong_bo)
                         and _utc(considered_at) and luc <= quan_sat <= cong_bo <= considered_at <= as_of)
                    _can(type(danh_muc) is PortfolioSnapshot and danh_muc.scope is pham_vi_moi
                         and _exact(pham_vi_moi) == _exact(goc.portfolio.scope)
                         and _utc(danh_muc.as_of) and danh_muc.as_of == considered_at)
                    PortfolioSnapshot.__post_init__(danh_muc)
                    # Chỉ cập nhật phạm vi đã xác thực và thời điểm trên danh mục Q05.
                    doi_chieu = replace(goc.portfolio, scope=pham_vi_moi, as_of=considered_at)
                    _can(_exact(danh_muc) == _exact(doi_chieu))
                    tam = replace(goc, portfolio=doi_chieu, portfolio_observed_at=quan_sat,
                                  portfolio_available_at=cong_bo, as_of=considered_at)
                    return tam, su_kien(i, considered_at)

                def kiem_tra_buoc_ke(j, *, danh_muc, quan_sat, cong_bo, considered_at):
                    with khoa_ghi:
                        if dau_hold is not None:
                            _can(type(j) is int and j == i)
                            return ResearchGateResult(ResearchGateStatus.SKIP,
                                                      ResearchGateReason.DUPLICATE_OR_OLDER_CLOSE)
                        tam, buoc = chuan_bi_buoc_ke(j, danh_muc=danh_muc, quan_sat=quan_sat,
                                                     cong_bo=cong_bo, considered_at=considered_at)
                        return check_research_event(tam, buoc)

                def hold_da_ghi():
                    with khoa_ghi:
                        return deepcopy(dau_hold)

                def ghi_hold_ke(j, **du_lieu):
                    nonlocal dau_hold
                    with khoa_ghi:
                        _can(dau_hold is None)
                        tam, buoc = chuan_bi_buoc_ke(j, **du_lieu)
                        dau = xac_minh_hold(i, tam, buoc)
                        ban_sao = deepcopy(dau)
                        # Một lần ghi giữ cả mốc và lý do, tách khỏi lịch sử nhánh cũ.
                        dau_hold = dau
                        return ban_sao

                ket_qua = NhanhTiepNoi(dang_mo.chi_so, moc, pham_vi_moi, kiem_tra_buoc_ke,
                                       ghi_hold_ke, hold_da_ghi)
                da_tiep_noi = True
                return ket_qua

        def chot_khop(*, luc, quan_sat, cong_bo, gia_dinh_gia, cong_bo_cong_cu,
                      tuoi_gia_toi_da, gioi_han, xac_nhan_het_cho, nguon_phoi_nhiem):
            """Tính lại từ nguồn riêng và đóng phiên sau một lần ghi sổ thành công."""
            nonlocal dang_mo
            with khoa_ghi:
                if dang_mo is None or nhanh_chinh is not nhanh or dang_mo.trang_thai.pending is None:
                    return BienNhanChot(LyDo.KHONG_CO_CHO)
                goc_mo = dang_mo.trang_thai
                cho = goc_mo.pending
                han_goc = cho.settlement_horizon
                if not _utc(luc) or luc < cho.proposed_at:
                    return BienNhanChot(LyDo.SAI_THOI_DIEM)
                if luc < han_goc:
                    return BienNhanChot(LyDo.CHUA_DEN_HAN)
                if nguon_khop is None:
                    return BienNhanChot(ThieuBangChung.THIEU_NGUON)
                if not _du_bao_phu(cho, nguon_khop):
                    return BienNhanChot(ThieuBangChung.THIEU_BAO_PHU)
                if (not all(_utc(t) for t in (quan_sat, cong_bo, cong_bo_cong_cu))
                        or not han_goc <= quan_sat <= cong_bo <= luc
                        or not goc_mo.portfolio.scope.instrument.observed_at <= cong_bo_cong_cu <= luc):
                    return BienNhanChot(LyDo.SAI_THOI_DIEM)
                if gia_dinh_gia is not None and (
                    type(gia_dinh_gia) is not ValuationMark or not _utc(gia_dinh_gia.available_at)
                    or gia_dinh_gia.available_at > han_goc
                ):
                    return BienNhanChot(LyDo.DU_LIEU_SAI)
                if gioi_han is not None and (
                    type(gioi_han) is not PostFillRiskLimits or gioi_han.scope is not pham_vi
                    or _exact(pham_vi) != _exact(goc_mo.portfolio.scope)
                    or not all(_utc(t) for t in (gioi_han.observed_at, gioi_han.available_at, gioi_han.valid_until))
                    or not gioi_han.observed_at <= gioi_han.available_at <= min(luc, gioi_han.valid_until)
                ):
                    return BienNhanChot(LyDo.DU_LIEU_SAI)
                if (type(nguon_phoi_nhiem) is not str or not nguon_phoi_nhiem.strip()
                        or nguon_phoi_nhiem != nguon_phoi_nhiem.strip()
                        or (xac_nhan_het_cho is not None and type(xac_nhan_het_cho) is not bool)):
                    return BienNhanChot(LyDo.DU_LIEU_SAI)

                kq = quyet_toan(
                    goc_mo, nguon_khop, luc=luc, quan_sat=quan_sat, cong_bo=cong_bo,
                    gia_dinh_gia=gia_dinh_gia, cong_bo_cong_cu=cong_bo_cong_cu,
                    tuoi_gia_toi_da=tuoi_gia_toi_da, gioi_han=gioi_han,
                    xac_nhan_het_cho=xac_nhan_het_cho, nguon_phoi_nhiem=nguon_phoi_nhiem,
                )
                if kq.ly_do is not LyDo.DA_GHI_NHAN:
                    return BienNhanChot(kq.ly_do)
                sau = kq.trang_thai
                # Giữ chỉ số để mọi nhánh cũ tiếp tục bị khóa sau khi pending đã được xóa.
                bien_nhan = BienNhanChot(kq.ly_do, han_goc, sau.risk_health, kq.rui_ro.status)
                dang_mo = _BuocMo(dang_mo.chi_so, deepcopy(sau))
                return bien_nhan

        if cau_hinh:
            return SauKetThuc(pham_vi, deepcopy(lich_su), ghi_dau, kiem_tra, ghi_hold,
                               lich_su_hold, bao_cao, mo_cho, gan_nguon_khop, xem_khop, chot_khop, ket_thuc_mo, tiep_noi)
        return SauKetThuc(pham_vi, lich_su, ghi_dau, kiem_tra)

    return PhienReplay(bid, event, gan_cho)
