"""Đọc mô phỏng khớp và kết thúc thủ công kịch bản không khớp."""

from dataclasses import replace
from datetime import datetime, timezone
from decimal import DecimalException

from . import simulated_fills as a65
from . import simulated_portfolio as a66
from .autonomous_state import AutonomousState, DauVetKhongKhop, PendingScenario
from .historical_bars import HistoricalSeries


def mo_phong_khop(
    cho: PendingScenario, chuoi: HistoricalSeries, *, luc: datetime,
) -> a65.FillOutcome | None:
    """Trả None khi chưa đến hạn, sau đó trả nguyên kết quả A65.

    Thời điểm đánh giá phải là UTC và không trước đề xuất. Dữ liệu sai
    cấu trúc gây ValueError. Bên gọi cung cấp chuỗi đầy đủ theo thứ tự mở nến.
    """
    if (type(cho) is not PendingScenario or type(chuoi) is not HistoricalSeries
            or type(luc) is not datetime or luc.tzinfo is not timezone.utc):
        raise ValueError("Cần kịch bản chờ, chuỗi lịch sử và thời điểm UTC.")
    try:
        PendingScenario.__post_init__(cho)
        if luc < cho.proposed_at:
            raise ValueError("Thời điểm đánh giá trước đề xuất.")
        if luc < cho.settlement_horizon:
            HistoricalSeries.__post_init__(chuoi)
            return None
    except (AttributeError, TypeError, DecimalException, OverflowError):
        raise ValueError("Dữ liệu mô phỏng không hợp lệ.") from None

    # A65 chọn nến đầu tiên rồi kiểm tra bằng chứng theo hạn gốc.
    return a65.simulate_fill(cho.intent, chuoi, window=cho.window, costs=cho.costs)


def chieu_danh_muc(
    cho: PendingScenario, chuoi: HistoricalSeries, *, luc: datetime, gia_dinh_gia: a66.ValuationMark | None,
) -> tuple[a65.FillOutcome | None, a66.PortfolioSnapshot | None]:
    """Chiếu từ danh mục gốc tại hạn của kịch bản, không quyết toán trạng thái.

    Trước hạn trả (None, None). Khi không khớp, giữ nguyên kết quả A65
    và không tạo danh mục mới. Chỉ A66 sử dụng giá định giá khi có khớp.
    """
    ket_qua = mo_phong_khop(cho, chuoi, luc=luc)
    if ket_qua is None or ket_qua.status is not a65.FillStatus.FILLED:
        return ket_qua, None

    goc = cho.candidate.portfolio_before
    giao_dich = a66.AccountingFill(
        outcome=ket_qua, action=cho.accounting_action, account_scope=goc.account_scope,
    )
    danh_muc = a66.account_portfolio(
        goc.scope, goc.processed_fills + (giao_dich,), as_of=cho.settlement_horizon, mark=gia_dinh_gia,
    )
    return ket_qua, danh_muc


def ket_thuc_khong_khop(
    goc: AutonomousState, chuoi: HistoricalSeries, *, cho: PendingScenario, luc: datetime, ly_do: str,
) -> AutonomousState:
    """Kết thúc thủ công đúng đối tượng đang chờ. Bên gọi phải giữ trạng thái mới nhất."""
    if (type(goc) is not AutonomousState or type(cho) is not PendingScenario or goc.pending is not cho
            or goc.simulation_only is not True or goc.broker_execution_authorized is not False
            or type(chuoi) is not HistoricalSeries):
        raise ValueError("Cần đúng kịch bản hiện hành và chuỗi thực thi.")
    AutonomousState.__post_init__(goc)
    HistoricalSeries.__post_init__(chuoi)
    # Không lọc theo ngày công bố trước khi chọn, tránh bỏ qua nến đầu đến trễ.
    for i, nen in enumerate(chuoi.bars):
        if nen.open_at > cho.proposed_at:
            if i == 0:
                break
            bang_chung = replace(chuoi, bars=chuoi.bars[i - 1:i + 1])
            dau = DauVetKhongKhop(cho=cho, luc=luc, ly_do=ly_do, bang_chung=bang_chung)
            return replace(goc, pending=None, as_of=luc,
                           lich_su_khong_khop=goc.lich_su_khong_khop + (dau,))
    raise ValueError("Thiếu nến chứng minh lần mở đầu tiên sau đề xuất.")
