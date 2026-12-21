"""Đối chiếu lịch A62 với các nến tổng hợp mà bên tạo replay giữ."""

from dataclasses import FrozenInstanceError, replace
from unittest.mock import patch
import unittest

import test_historical_bars as mau
from aiomql_engine.causal_replay import run_sma_replay
from aiomql_engine.strategy_signals import SmaCrossoverParameters
from aiomql_engine.dot_cong_bo import ghi_dot_cong_bo, khop_lich_cong_bo


class KiemTraDotCongBo(unittest.TestCase):
    def setUp(self):
        self.bo = mau.HistoricalBarTests()
        self.bo.setUp()
        self.moc = lambda i: self.bo.start + i * self.bo.frame
        self.nguon = self.bo.series(*(self.bo.bar(i) for i in range(8)))
        self.tham_so = SmaCrossoverParameters(short_window=3, long_window=5)
        self.khoang = dict(start_at=self.moc(6), as_of=self.moc(8))
        self.replay = run_sma_replay(self.nguon, self.tham_so, start_at=self.moc(6), end_at=self.moc(8))

    def khop(self, nguon, replay):
        return khop_lich_cong_bo(nguon, replay, parameters=self.tham_so, **self.khoang)

    def test_dung_hai_bien_va_nen_cong_bo_muon(self):
        nen = self.bo.bar
        nguon = self.bo.series(nen(0), nen(1, available_at=self.moc(8)), nen(5), nen(6),
                              nen(7, available_at=self.moc(8) + self.bo.microsecond))
        cac_dot = ghi_dot_cong_bo(nguon, **self.khoang)
        self.assertEqual([d.luc for d in cac_dot], [self.moc(i) for i in (6, 7, 8)])
        self.assertEqual([d.so_nen_da_co for d in cac_dot], [2, 3, 4])
        self.assertEqual(cac_dot[-1].cac_moc_dong, (self.moc(2),))
        self.assertEqual(cac_dot[-1].moc_moi_nhat, self.moc(7))
        with self.assertRaises(FrozenInstanceError):
            cac_dot[-1].luc = self.moc(9)
        self.assertEqual(ghi_dot_cong_bo(self.bo.series(), **self.khoang), ())

    def test_phan_biet_gop_gia_va_cong_bo_dong_thoi(self):
        sau, bay, tam = self.replay.steps
        gop = replace(self.replay, steps=(sau, replace(tam, newly_available_bar_count=2)))
        self.assertFalse(self.khop(self.nguon, gop))
        self.assertFalse(self.khop(self.nguon, replace(self.replay, steps=self.replay.steps[1:])))
        nen = self.nguon.bars
        cung_luc = self.bo.series(*nen[:6], replace(nen[6], available_at=self.moc(8)), nen[7])
        self.assertFalse(self.khop(cung_luc, self.replay))
        self.assertTrue(self.khop(cung_luc, gop))
        self.assertEqual(ghi_dot_cong_bo(cung_luc, **self.khoang)[-1].cac_moc_dong,
                         (self.moc(7), self.moc(8)))

    def test_tu_choi_lech_nguon_tham_so_va_khoang(self):
        self.assertFalse(self.khop(self.bo.series(*self.nguon.bars[1:]), self.replay))
        khac = self.bo.series(*(replace(n, symbol="OTHER") for n in self.nguon.bars), symbol="OTHER")
        self.assertFalse(self.khop(khac, self.replay))
        self.assertFalse(self.khop(self.nguon, replace(self.replay, end_at=self.moc(9))))
        self.assertFalse(khop_lich_cong_bo(self.nguon, self.replay, **self.khoang,
                                          parameters=replace(self.tham_so, short_window=2)))
        self.assertFalse(self.khop(self.nguon, None))
        with self.assertRaises(ValueError):
            ghi_dot_cong_bo(self.nguon, start_at=self.moc(6), as_of=self.moc(5))
        with self.assertRaises(ValueError):
            ghi_dot_cong_bo(self.nguon, start_at=self.moc(6).replace(tzinfo=None), as_of=self.moc(8))

    def test_khong_tinh_tin_hieu_hay_giu_nen_tuong_lai(self):
        rong = self.bo.series(*self.nguon.bars, self.bo.bar(8, provenance="future-only"))
        truoc = repr(rong)
        with (
            patch("aiomql_engine.causal_replay.evaluate_sma_crossover", side_effect=AssertionError),
            patch("aiomql_engine.strategy_signals._crossover", side_effect=AssertionError),
            patch("aiomql_engine.autonomous_decision_pipeline.run_decision_pipeline", side_effect=AssertionError),
            patch("aiomql_engine.autonomous_decision_pipeline.build_autonomous_intent", side_effect=AssertionError),
            patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=AssertionError),
        ):
            self.assertTrue(self.khop(rong, self.replay))
            cac_dot = ghi_dot_cong_bo(rong, **self.khoang)
            self.assertEqual(cac_dot, ghi_dot_cong_bo(self.nguon, **self.khoang))
            self.assertNotIn("future-only", repr(cac_dot))
            self.assertNotIn("Decimal", repr(cac_dot))
        self.assertEqual(repr(rong), truoc)

    def test_lech_mot_micro_giay_va_gioi_han_doi_chieu_gia(self):
        sau, bay, tam = self.replay.steps
        tre = bay.evaluated_at + self.bo.microsecond
        sua = replace(bay, evaluated_at=tre, decision=replace(bay.decision, as_of=tre))
        self.assertFalse(self.khop(self.nguon, replace(self.replay, steps=(sau, sua, tam))))
        nen = self.nguon.bars
        doi_gia = self.bo.series(*nen[:-1], replace(nen[-1], high=nen[-1].high + 1))
        # Cùng lịch không chứng minh cùng giá hoặc cùng lần chạy.
        self.assertTrue(self.khop(doi_gia, self.replay))

    def test_chi_co_nen_khoi_dong_van_doi_chieu_so_luong(self):
        nguon = self.bo.series(*self.nguon.bars[:5])
        replay = run_sma_replay(nguon, self.tham_so, start_at=self.moc(6), end_at=self.moc(8))
        self.assertEqual(replay.steps, ())
        self.assertTrue(self.khop(nguon, replay))
        self.assertFalse(self.khop(self.bo.series(), replay))
