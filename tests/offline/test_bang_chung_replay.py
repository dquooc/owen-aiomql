"""Kiểm chứng giới hạn của bằng chứng A62 trước khi cho phép tiến mốc nến."""

from dataclasses import replace
from decimal import Decimal
import unittest

import test_chan_doan_replay as mau
import test_entry_eligibility as gia
from aiomql_engine.causal_replay import run_sma_replay
from aiomql_engine.historical_bars import HistoricalSeries
from aiomql_engine.autonomous_research_gate import check_research_event, ResearchGateReason


class BangChungReplay(unittest.TestCase):
    def setUp(self):
        self.bo = mau.ChanDoanReplay()
        self.bo.setUp()
        self.goc = self.bo.goc
        bid, _ = gia.market(gia.BUY + ("1.1000",), cutoff=self.goc.as_of)
        self.chuoi = HistoricalSeries(symbol=bid.symbol, timeframe=bid.timeframe,
                                     price_basis=bid.price_basis, bars=bid.bars)
        self.nen = bid.bars[-1]
        self.dau = self.goc.lich_su_khong_khop[-1]

    def replay(self, nen):
        chuoi = replace(self.chuoi, bars=self.chuoi.bars[:-1] + (nen,))
        return run_sma_replay(chuoi, self.bo.hop_le.key.parameters,
                              start_at=self.goc.latest_considered_close_at, end_at=self.dau.luc)

    def test_hai_nen_khac_nhau_cho_cung_ban_replay(self):
        doi = replace(self.nen, high=self.nen.high + Decimal("0.0001"))
        self.assertNotEqual(doi, self.nen)
        self.assertEqual(self.replay(doi), self.replay(self.nen))
        # Hai nến khớp lệnh ở fixture này thuộc phía giá khác với nến nghiên cứu.
        self.assertIsNot(self.dau.bang_chung.price_basis, self.chuoi.price_basis)

    def test_thoi_diem_cong_bo_quyet_dinh_buoc_co_truoc_khi_ket_thuc(self):
        dung_han = self.replay(replace(self.nen, available_at=self.dau.luc))
        som = self.replay(self.nen)
        self.assertEqual(dung_han.steps[0], som.steps[0])
        self.assertEqual(dung_han.provenance, som.provenance)
        self.assertEqual(dung_han.steps[1].evaluated_at, self.dau.luc)
        self.assertLess(som.steps[1].evaluated_at, self.dau.luc)
        for replay, ma in ((som, ResearchGateReason.BEFORE_MANUAL_RELEASE),
                           (dung_han, ResearchGateReason.ELIGIBLE)):
            su_kien = self.bo.bo.event(replay, 1, considered_at=self.goc.as_of)
            self.assertIs(check_research_event(self.goc, su_kien).reason, ma)
        self.assertEqual(self.goc.latest_considered_close_at, self.dau.cho.candidate.key.latest_close_at)

    def test_replay_gop_gia_hai_dot_cong_bo_van_hop_le_ve_cau_truc(self):
        nen_tam = replace(self.nen, open_at=self.nen.close_at,
                          close_at=self.nen.close_at + self.nen.timeframe,
                          available_at=self.nen.close_at + self.nen.timeframe)
        chuoi = replace(self.chuoi, bars=self.chuoi.bars + (nen_tam,))
        goc = run_sma_replay(chuoi, self.bo.hop_le.key.parameters,
                             start_at=self.goc.latest_considered_close_at, end_at=self.dau.luc)
        sau, bay, tam = goc.steps
        self.assertLess(bay.evaluated_at, tam.evaluated_at)
        # Bỏ phút 7 và khai cả hai nến đến phút 8. A62 vẫn nhận cấu trúc này.
        gia_lap = replace(goc, steps=(sau, replace(tam, newly_available_bar_count=2)))
        su_kien = self.bo.bo.event(gia_lap, 1, considered_at=self.goc.as_of)
        self.assertEqual(sau.latest_visible_bar_at, self.goc.latest_considered_close_at)
        self.assertIs(check_research_event(self.goc, su_kien).reason, ResearchGateReason.BEFORE_MANUAL_RELEASE)
