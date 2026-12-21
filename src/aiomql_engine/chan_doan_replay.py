"""Đối chiếu từng sự kiện replay với cùng một trạng thái mô phỏng."""

from dataclasses import dataclass
from datetime import datetime

from . import autonomous_research_gate as cong
from .autonomous_state import AutonomousState


@dataclass(frozen=True, slots=True)
class BuocReplay:
    evaluated_at: datetime | None
    considered_at: datetime | None
    status: cong.ResearchGateStatus
    reason: cong.ResearchGateReason


@dataclass(frozen=True, slots=True)
class BaoCaoReplay:
    moc_nen: datetime | None
    luc_ket_thuc_thu_cong: datetime | None
    cac_buoc: tuple[BuocReplay, ...]


def _doc_buoc(goc: AutonomousState, su_kien: cong.ResearchEvent) -> BuocReplay:
    try:
        ket_qua = cong.check_research_event(goc, su_kien)
    except AttributeError:
        # Sự kiện thiếu trường có thể làm cổng dừng trước khi trả mã lỗi.
        return BuocReplay(None, None, cong.ResearchGateStatus.SKIP, cong.ResearchGateReason.INVALID_EVENT)
    # Không tra chỉ số hoặc gán thời điểm cho sự kiện bị cổng xác định là sai.
    if ket_qua.reason in (cong.ResearchGateReason.INVALID_EVENT, cong.ResearchGateReason.INVALID_STATE):
        return BuocReplay(None, None, ket_qua.status, ket_qua.reason)
    buoc = su_kien.replay.steps[su_kien.step_index]
    return BuocReplay(buoc.evaluated_at, su_kien.considered_at, ket_qua.status, ket_qua.reason)


def chan_doan_replay(goc: AutonomousState, cac_su_kien: tuple[cong.ResearchEvent, ...]) -> BaoCaoReplay:
    """Giữ thứ tự và các bước lặp. ALLOW chỉ là kết quả tại trạng thái gốc."""
    if type(goc) is not AutonomousState or type(cac_su_kien) is not tuple:
        raise ValueError("Cần trạng thái mô phỏng và một tuple sự kiện.")
    AutonomousState.__post_init__(goc)
    lich_su = goc.lich_su_khong_khop
    return BaoCaoReplay(
        moc_nen=goc.latest_considered_close_at,
        luc_ket_thuc_thu_cong=lich_su[-1].luc if lich_su else None,
        cac_buoc=tuple(_doc_buoc(goc, su_kien) for su_kien in cac_su_kien),
    )
