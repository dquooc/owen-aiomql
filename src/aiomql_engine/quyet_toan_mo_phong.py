"""Quyết toán một kịch bản mô phỏng đã khớp, không có tác dụng phụ."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import DecimalException
from enum import StrEnum

from .autonomous_state import AutonomousState, RiskHealth
from .historical_bars import HistoricalSeries
from .khop_kich_ban_cho import chieu_danh_muc
from .post_fill_risk import PostFillRiskAssessment, PostFillRiskLimits, PostFillRiskStatus, assess_post_fill_risk
from .simulated_fills import FillReason, FillStatus
from .simulated_portfolio import ValuationMark
from .simulation_exposure import derive_exposure


class LyDo(StrEnum):
    KHONG_CO_CHO = "KHONG_CO_CHO"
    CHUA_DEN_HAN = "CHUA_DEN_HAN"
    SAI_THOI_DIEM = "SAI_THOI_DIEM"
    DU_LIEU_SAI = "DU_LIEU_SAI"
    DA_GHI_NHAN = "DA_GHI_NHAN"


@dataclass(frozen=True, slots=True)
class KetQuaQuyetToan:
    trang_thai: AutonomousState
    ly_do: LyDo | FillReason
    rui_ro: PostFillRiskAssessment | None = None


def _la_utc(moc: datetime) -> bool:
    return type(moc) is datetime and moc.tzinfo is timezone.utc


def quyet_toan(
    goc: AutonomousState, chuoi: HistoricalSeries, *, luc: datetime,
    quan_sat: datetime, cong_bo: datetime, gia_dinh_gia: ValuationMark | None,
    cong_bo_cong_cu: datetime, tuoi_gia_toi_da: timedelta, gioi_han: PostFillRiskLimits | None,
    xac_nhan_het_cho: bool | None, nguon_phoi_nhiem: str,
) -> KetQuaQuyetToan:
    """Ghi một khớp tại hạn gốc. Mốc quan sát và công bố do bên gọi cung cấp.

    Mỗi lần gọi chỉ xét một lần. Khi chưa khớp hoặc dữ liệu sai, trả lại
    trạng thái đầu vào. Không lập lịch thử lại hay tự cấp quyền quyết định.
    """
    if type(goc) is not AutonomousState:
        raise ValueError("Cần trạng thái mô phỏng.")
    if goc.pending is None:
        return KetQuaQuyetToan(goc, LyDo.KHONG_CO_CHO)
    try:
        AutonomousState.__post_init__(goc)
        if (goc.simulation_only is not True or goc.broker_execution_authorized is not False
                or type(goc.schema_version) is not int or goc.schema_version != 1):
            return KetQuaQuyetToan(goc, LyDo.DU_LIEU_SAI)
        if not _la_utc(luc) or luc < goc.as_of:
            return KetQuaQuyetToan(goc, LyDo.SAI_THOI_DIEM)
        cho = goc.pending
        han = cho.settlement_horizon
        khop, danh_muc = chieu_danh_muc(cho, chuoi, luc=luc, gia_dinh_gia=gia_dinh_gia)
        if khop is None:
            return KetQuaQuyetToan(goc, LyDo.CHUA_DEN_HAN)
        if khop.status is FillStatus.NO_FILL:
            return KetQuaQuyetToan(goc, khop.reason)
        if (not _la_utc(quan_sat) or not _la_utc(cong_bo)
                or not han <= quan_sat <= cong_bo <= luc):
            return KetQuaQuyetToan(goc, LyDo.SAI_THOI_DIEM)

        if gioi_han is not None and type(gioi_han) is not PostFillRiskLimits:
            return KetQuaQuyetToan(goc, LyDo.DU_LIEU_SAI)
        # Bản chiếu đã ghi khớp duy nhất đang chờ. A66 vẫn dùng hạn gốc,
        # còn A77 chỉ đánh giá theo những gì đã biết tại thời điểm gọi.
        phoi_nhiem = derive_exposure(
            danh_muc, instrument=danh_muc.scope.instrument, instrument_available_at=cong_bo_cong_cu,
            assessed_at=luc, portfolio_observed_at=quan_sat, portfolio_available_at=cong_bo,
            max_mark_age=tuoi_gia_toi_da, pending_clear=xac_nhan_het_cho, provenance=nguon_phoi_nhiem,
        )
        rui_ro = assess_post_fill_risk(
            snapshot=danh_muc, assessed_at=luc, portfolio_observed_at=quan_sat,
            portfolio_available_at=cong_bo, exposure=phoi_nhiem, limits=gioi_han,
            opening_allowance=khop.intent.risk_decision if danh_muc.position is not None else None,
        )
        # Chưa có quy tắc cấp lại KNOWN. Không xóa vi phạm đã biết.
        suc_khoe = RiskHealth.UNKNOWN
        if goc.risk_health is RiskHealth.BREACH or rui_ro.status is PostFillRiskStatus.BREACH:
            suc_khoe = RiskHealth.BREACH
        moi = replace(
            goc, pending=None, portfolio=danh_muc, last_settled_horizon=han,
            portfolio_observed_at=quan_sat, portfolio_available_at=cong_bo,
            as_of=luc, risk_health=suc_khoe,
        )
        return KetQuaQuyetToan(moi, LyDo.DA_GHI_NHAN, rui_ro)
    except (ValueError, TypeError, AttributeError, DecimalException, OverflowError):
        return KetQuaQuyetToan(goc, LyDo.DU_LIEU_SAI)
