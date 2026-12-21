"""Đọc kết quả mô phỏng khớp cho kịch bản chờ, không thay đổi trạng thái."""

from datetime import datetime, timezone
from decimal import DecimalException

from . import simulated_fills as a65
from .autonomous_state import PendingScenario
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
