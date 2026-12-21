"""Mô tả khoảng trống và độ trễ công bố của nến khả dụng tại một mốc UTC."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

from .historical_bars import HistoricalSeries


@dataclass(frozen=True, slots=True, kw_only=True)
class BaoCaoLichSu:
    """Mỗi khoảng gồm thời điểm đóng nến trước và mở nến sau."""

    as_of: datetime
    so_nen: int
    khoang_trong: tuple[tuple[datetime, datetime], ...]
    tong_thoi_luong: timedelta
    do_tre_lon_nhat: timedelta | None


def kiem_tra_lich_su(chuoi: HistoricalSeries, *, as_of: datetime) -> BaoCaoLichSu:
    """Chỉ xét phần giữa các nến khả dụng, không suy đoán lịch giao dịch."""
    if type(chuoi) is not HistoricalSeries:
        raise ValueError("Cần chuỗi nến lịch sử A60.")
    cac_nen = chuoi.view(as_of=as_of).bars
    khoang_trong = tuple(
        (truoc.close_at, sau.open_at)
        for truoc, sau in pairwise(cac_nen)
        if truoc.close_at < sau.open_at
    )
    return BaoCaoLichSu(
        as_of=as_of,
        so_nen=len(cac_nen),
        khoang_trong=khoang_trong,
        tong_thoi_luong=sum((cuoi - dau for dau, cuoi in khoang_trong), timedelta(0)),
        do_tre_lon_nhat=max((nen.available_at - nen.close_at for nen in cac_nen), default=None),
    )
