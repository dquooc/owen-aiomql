"""Kiểm tra mốc thời gian của kịch bản chờ bằng dữ liệu giả lập."""

import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

import test_autonomous_decision_pipeline as mau
import test_simulated_fills as nen
from aiomql_engine import autonomous_decision_pipeline as xu_ly
from aiomql_engine import simulated_fills as a65


class KiemTraKhopCho(unittest.TestCase):
    def setUp(self):
        bo_mau = mau.AutonomousDecisionPipelineTests()
        bo_mau.setUp()
        dau_vao = bo_mau.inputs()
        ket_qua = xu_ly.run_decision_pipeline(**dau_vao)
        dieu_kien = bo_mau.dieu_kien(dau_vao)
        self.buoc = timedelta(microseconds=1)
        self.han = dau_vao["decision_at"] + 3 * mau.FRAME
        dieu_kien["window"] = replace(dieu_kien["window"], end_at=self.han)
        cho = xu_ly.tao_kich_ban_cho(dau_vao["state"], ket_qua, **dieu_kien)
        self.trang_thai = xu_ly.gan_kich_ban_cho(dau_vao["state"], cho, event=dau_vao["event"])
        self.cho = self.trang_thai.pending
        self.nen = nen.SimulatedFillTests()
        self.nen.setUp()
        self.nen.now = self.cho.proposed_at
        from aiomql_engine.khop_kich_ban_cho import mo_phong_khop
        self.khop = mo_phong_khop

    def test_truoc_han_khong_goi_a65(self):
        with patch.object(a65, "simulate_fill", side_effect=AssertionError):
            self.assertIsNone(self.khop(self.cho, self.nen.series(), luc=self.han - self.buoc))

    def test_dung_va_sau_han_giu_nguyen_bang_chung(self):
        truoc = repr(self.trang_thai)
        for co_luc, trang_thai in (
            (self.han, a65.FillStatus.FILLED),
            (self.han + self.buoc, a65.FillStatus.NO_FILL),
        ):
            # Nến thứ hai sau đề xuất đã có đúng hạn, không được dùng thay nến đầu.
            chuoi = self.nen.series(available={1: co_luc})
            with patch.object(a65, "simulate_fill", wraps=a65.simulate_fill) as goi:
                dung = self.khop(self.cho, chuoi, luc=self.han)
                sau = self.khop(self.cho, chuoi, luc=self.han + mau.FRAME)
                self.assertEqual(goi.call_count, 2)
            self.assertEqual(dung, sau)
            self.assertIs(dung.status, trang_thai)
            self.assertIs(dung.intent, self.cho.intent)
            self.assertIs(dung.window, self.cho.window)
            self.assertIs(dung.costs, self.cho.costs)
            if trang_thai is a65.FillStatus.NO_FILL:
                self.assertIs(dung.reason, a65.FillReason.EVIDENCE_UNAVAILABLE)
        self.assertEqual(repr(self.trang_thai), truoc)
        self.assertIs(self.trang_thai.pending, self.cho)

    def test_du_lieu_sai_khong_phai_dang_cho(self):
        chuoi = self.nen.series()
        with patch.object(a65, "simulate_fill", side_effect=AssertionError):
            for luc in (self.han.replace(tzinfo=None), self.cho.proposed_at - self.buoc):
                with self.assertRaises(ValueError):
                    self.khop(self.cho, chuoi, luc=luc)
            with self.assertRaises(ValueError):
                self.khop(self.cho, None, luc=self.han - self.buoc)
            object.__setattr__(self.cho, "settlement_horizon", self.han + mau.FRAME)
            with self.assertRaises(ValueError):
                self.khop(self.cho, chuoi, luc=self.han)

    def test_giu_ly_do_sai_pham_vi_cua_a65(self):
        chuoi = self.nen.series(symbol="OTHER")
        ket_qua = self.khop(self.cho, chuoi, luc=self.han)
        self.assertIs(ket_qua.status, a65.FillStatus.NO_FILL)
        self.assertIs(ket_qua.reason, a65.FillReason.SCOPE_MISMATCH)
        self.assertIsNone(ket_qua.fill)
