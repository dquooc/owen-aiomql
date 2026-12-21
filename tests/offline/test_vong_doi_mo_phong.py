"""Chiếu một kịch bản chờ đã gắn lên danh mục giả lập ban đầu."""

import unittest
from copy import copy
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

import test_autonomous_decision_pipeline as quy_trinh
import test_simulated_fills as du_lieu_nen
import test_khop_kich_ban_cho as mau
from aiomql_engine import autonomous_decision_pipeline as xu_ly
from aiomql_engine.autonomous_plans import TradeAction
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.post_fill_risk import (
    PostFillRiskCheck as KiemTra, PostFillRiskLimits, PostFillRiskStatus as TrangThai, assess_post_fill_risk,
)
from aiomql_engine.simulation_exposure import ExposureReason, derive_exposure
from aiomql_engine.strategy_signals import Signal
from aiomql_engine import simulated_portfolio as a66
from aiomql_engine import khop_kich_ban_cho as mo_phong
from aiomql_engine.simulated_fills import FillReason, FillStatus


class PhepChieu(unittest.TestCase):
    def chieu(self, chuoi, luc):
        return mo_phong.chieu_danh_muc(self.goc.pending, chuoi, luc=luc, gia_dinh_gia=None)

    def danh_gia(self, danh_muc, *, khong_con_cho, han_muc_mo):
        """Giả định riêng cho bản chiếu, không thay đổi pending của controller."""
        luc = danh_muc.as_of
        cong_cu = danh_muc.scope.instrument
        phoi_nhiem = derive_exposure(
            danh_muc, instrument=cong_cu, instrument_available_at=cong_cu.observed_at,
            assessed_at=luc, portfolio_observed_at=luc, portfolio_available_at=luc,
            max_mark_age=quy_trinh.FRAME, pending_clear=khong_con_cho, provenance="synthetic exposure",
        )
        gioi_han = PostFillRiskLimits(
            scope=danh_muc.scope, max_total_risk=Decimal("500"), max_opening_risk=Decimal("500"),
            observed_at=luc, available_at=luc, valid_until=luc,
        )
        return assess_post_fill_risk(
            snapshot=danh_muc, assessed_at=luc, portfolio_observed_at=luc, portfolio_available_at=luc,
            exposure=phoi_nhiem, limits=gioi_han, opening_allowance=han_muc_mo,
        )


class KiemTraVongDoi(PhepChieu):
    def setUp(self):
        du_lieu = mau.KiemTraKhopCho()
        du_lieu.setUp()
        self.goc = du_lieu.trang_thai
        self.han = self.goc.pending.settlement_horizon
        self.buoc = du_lieu.buoc
        self.nen = du_lieu.nen
        self.truoc = repr(self.goc)

    def tearDown(self):
        self.assertEqual(repr(self.goc), self.truoc)
        self.assertEqual(self.goc.portfolio.processed_fills, ())
        self.assertIsNone(self.goc.portfolio.position)

    def test_thieu_gia_va_can_cu_mo_khong_du_de_ket_luan(self):
        _, danh_muc = self.chieu(self.nen.series(), self.han)
        danh_gia = self.danh_gia(danh_muc, khong_con_cho=True, han_muc_mo=None)
        self.assertIs(danh_gia.snapshot, danh_muc)
        self.assertIs(danh_gia.exposure.reason, ExposureReason.MISSING_MARK)
        self.assertIs(danh_gia.status, TrangThai.UNKNOWN)
        self.assertEqual(danh_gia.unknown_checks, (
            KiemTra.TOTAL_EXPOSURE_LIMIT, KiemTra.OPENING_RISK_ALLOWANCE,
        ))

    def test_vuot_han_muc_mo_du_thieu_gia(self):
        khop, danh_muc = self.chieu(self.nen.series(), self.han)
        han_muc = khop.intent.risk_decision
        danh_gia = self.danh_gia(danh_muc, khong_con_cho=True, han_muc_mo=han_muc)
        self.assertIs(danh_gia.opening.outcome, khop)
        self.assertEqual(han_muc.allowed_risk, Decimal("200"))
        self.assertEqual(danh_gia.opening_risk, Decimal("202"))
        self.assertIs(danh_gia.status, TrangThai.BREACH)
        self.assertEqual(danh_gia.breaches, (KiemTra.OPENING_RISK_ALLOWANCE,))
        self.assertEqual(danh_gia.unknown_checks, (KiemTra.TOTAL_EXPOSURE_LIMIT,))

    def test_gia_chi_duoc_dung_neu_co_tai_han_goc(self):
        gia = a66.ValuationMark(
            symbol="EURUSD", price_basis=PriceBasis.BID, price=Decimal("1.1022"),
            observed_at=self.han, available_at=self.han, provenance="synthetic-bid",
        )
        chuoi = self.nen.series()
        luc = self.han + self.buoc
        cho = self.goc.pending
        ket_qua, co_gia = mo_phong.chieu_danh_muc(cho, chuoi, luc=luc, gia_dinh_gia=gia)
        tre, chua_co_gia = mo_phong.chieu_danh_muc(
            cho, chuoi, luc=luc, gia_dinh_gia=replace(gia, available_at=luc),
        )
        self.assertEqual(ket_qua, tre)
        self.assertIs(co_gia.mark, gia)
        self.assertEqual(co_gia.equity, Decimal("10018.75"))
        self.assertEqual(chua_co_gia.as_of, self.han)
        self.assertIs(chua_co_gia.valuation_reason, a66.ValuationReason.UNAVAILABLE_MARK)
        self.assertIsNone(chua_co_gia.equity)
        self.assertEqual(chua_co_gia.processed_fills, co_gia.processed_fills)

    def test_bat_buoc_truyen_gia_va_dung_ma(self):
        cho = self.goc.pending
        chuoi = self.nen.series()
        with self.assertRaises(TypeError):
            mo_phong.chieu_danh_muc(cho, chuoi, luc=self.han)
        gia = a66.ValuationMark(
            symbol="OTHER", price_basis=PriceBasis.BID, price=Decimal("1.1022"),
            observed_at=self.han, available_at=self.han, provenance="synthetic-other",
        )
        with self.assertRaises(ValueError):
            mo_phong.chieu_danh_muc(cho, chuoi, luc=self.han, gia_dinh_gia=gia)

    def test_khong_hach_toan_khi_kich_ban_bi_sua(self):
        chuoi = self.nen.series()
        for truong, gia_tri in (
            ("accounting_action", a66.AccountingAction.CLOSE),
            ("settlement_horizon", self.han + self.buoc),
            ("intent_result", None),
        ):
            cho = copy(self.goc.pending)
            object.__setattr__(cho, truong, gia_tri)
            with self.subTest(truong=truong), patch.object(a66, "account_portfolio", side_effect=AssertionError):
                with self.assertRaises(ValueError):
                    mo_phong.chieu_danh_muc(cho, chuoi, luc=self.han, gia_dinh_gia=None)

    def test_truoc_han_chua_hach_toan(self):
        with patch.object(a66, "account_portfolio", side_effect=AssertionError):
            self.assertEqual(self.chieu(self.nen.series(), self.han - self.buoc), (None, None))

    def test_bang_chung_tre_khong_tao_giao_dich(self):
        chuoi = self.nen.series(available={1: self.han + self.buoc})
        with patch.object(a66, "account_portfolio", side_effect=AssertionError):
            ket_qua, danh_muc = self.chieu(chuoi, self.han)
            self.assertEqual(self.chieu(chuoi, self.han + self.buoc), (ket_qua, None))
        self.assertIsNone(danh_muc)
        self.assertIs(ket_qua.status, FillStatus.NO_FILL)
        self.assertIs(ket_qua.reason, FillReason.EVIDENCE_UNAVAILABLE)
        with self.assertRaises(ValueError):
            a66.AccountingFill(outcome=ket_qua, action=self.goc.pending.accounting_action,
                               account_scope=self.goc.account_scope)

    def test_chieu_lai_tu_goc_chi_ghi_mot_lan(self):
        chuoi = self.nen.series(available={1: self.han})
        ket_qua, danh_muc = self.chieu(chuoi, self.han)
        self.assertIs(ket_qua.status, FillStatus.FILLED)
        self.assertIs(ket_qua.intent, self.goc.pending.intent)
        self.assertEqual(self.chieu(chuoi, self.han), (ket_qua, danh_muc))
        self.assertEqual(self.chieu(chuoi, self.han + self.buoc), (ket_qua, danh_muc))
        giao_dich, = danh_muc.processed_fills
        self.assertIs(giao_dich.action, a66.AccountingAction.OPEN)
        self.assertIs(giao_dich.outcome, ket_qua)
        self.assertEqual(danh_muc.as_of, self.han)
        with self.assertRaises(ValueError):
            a66.account_portfolio(self.goc.portfolio.scope, (giao_dich,), as_of=self.han - self.buoc, mark=None)
        self.assertEqual(danh_muc.position.volume, Decimal("0.20"))
        self.assertEqual(danh_muc.position.entry_price, Decimal("1.1012"))
        self.assertEqual(danh_muc.charged_fees, Decimal("1.25"))
        self.assertEqual(danh_muc.balance, Decimal("9998.75"))
        self.assertIs(danh_muc.valuation_reason, a66.ValuationReason.MISSING_MARK)
        self.assertIsNone(danh_muc.equity)
        self.assertFalse(danh_muc.post_fill_risk_validated)


class KiemTraDongToanBo(PhepChieu):
    def setUp(self):
        bo_mau = quy_trinh.AutonomousDecisionPipelineTests()
        bo_mau.setUp()
        dau_vao = bo_mau.inputs(quy_trinh.fixtures.exit_fixtures.LONG_EXIT, position=Signal.BUY)
        ket_qua = xu_ly.run_decision_pipeline(**dau_vao)
        dieu_kien = bo_mau.dieu_kien(dau_vao)
        self.han = dau_vao["decision_at"] + 3 * quy_trinh.FRAME
        cua_so = replace(dieu_kien["window"], end_at=self.han)
        cho = xu_ly.tao_kich_ban_cho(dau_vao["state"], ket_qua, window=cua_so, costs=dieu_kien["costs"])
        self.goc = xu_ly.gan_kich_ban_cho(dau_vao["state"], cho, event=dau_vao["event"])
        self.assertIsNotNone(self.goc.pending)
        self.truoc = repr(self.goc)

    def chuoi_bid(self, co_luc, gia):
        nen = du_lieu_nen.SimulatedFillTests()
        nen.setUp()
        nen.now = self.goc.pending.proposed_at
        return nen.series(prices=("1.1000", gia, "1.1040"), basis=PriceBasis.BID,
                          available={1: co_luc})

    def tearDown(self):
        self.assertEqual(repr(self.goc), self.truoc)
        self.assertEqual(len(self.goc.processed_fills), 1)
        self.assertEqual(self.goc.portfolio.position.volume, Decimal("0.09"))
        self.assertEqual(self.goc.portfolio.mark.price, Decimal("1.1022"))


    def test_dong_dung_khoi_luong_va_khong_nhan_doi_phi(self):
        chuoi = self.chuoi_bid(self.han, "1.0994")
        ket_qua, danh_muc = self.chieu(chuoi, self.han)
        self.assertIs(ket_qua.status, FillStatus.FILLED)
        self.assertIs(self.goc.pending.candidate.action, TradeAction.CLOSE_FULL)
        self.assertEqual(ket_qua.volume, self.goc.portfolio.position.volume)
        self.assertEqual(ket_qua.volume, Decimal("0.09"))
        self.assertEqual(ket_qua.fill.fill_price, Decimal("1.0992"))
        mo, dong = danh_muc.processed_fills
        self.assertIs(mo, self.goc.processed_fills[0])
        self.assertIs(mo.action, a66.AccountingAction.OPEN)
        self.assertIs(dong.action, a66.AccountingAction.CLOSE)
        self.assertIs(dong.outcome, ket_qua)
        self.assertEqual(dong.account_scope, self.goc.account_scope)
        self.assertIs(danh_muc.scope, self.goc.portfolio.scope)
        self.assertIsNone(danh_muc.position)
        self.assertEqual(danh_muc.realized_gross_pnl, Decimal("-18"))
        self.assertEqual(danh_muc.charged_fees - self.goc.portfolio.charged_fees, Decimal("1.25"))
        self.assertEqual(danh_muc.charged_fees, Decimal("2.50"))
        self.assertEqual(danh_muc.balance, Decimal("9979.50"))
        self.assertEqual(danh_muc.equity, danh_muc.balance)
        for luc in (self.han, self.han + quy_trinh.FRAME):
            self.assertEqual(self.chieu(chuoi, luc), (ket_qua, danh_muc))

    def test_bang_chung_dong_tre_giu_vi_the_cu(self):
        chuoi = self.chuoi_bid(self.han + quy_trinh.TICK, "1.0994")
        with patch.object(a66, "account_portfolio", side_effect=AssertionError):
            ket_qua, danh_muc = self.chieu(chuoi, self.han)
            self.assertEqual(self.chieu(chuoi, self.han + quy_trinh.FRAME), (ket_qua, None))
        self.assertIs(ket_qua.status, FillStatus.NO_FILL)
        self.assertIs(ket_qua.reason, FillReason.EVIDENCE_UNAVAILABLE)
        self.assertIsNone(ket_qua.fill)
        self.assertIsNone(danh_muc)
        self.assertEqual(self.goc.portfolio.charged_fees, Decimal("1.25"))

    def test_khong_dong_khi_gia_tot_hon_de_xuat(self):
        chuoi = self.chuoi_bid(self.han, "1.1034")
        ket_qua, danh_muc = self.chieu(chuoi, self.han)
        self.assertIs(ket_qua.status, FillStatus.NO_FILL)
        self.assertIs(ket_qua.reason, FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
        self.assertIsNone(danh_muc)

    def test_dong_het_khong_con_can_cu_mo(self):
        _, danh_muc = self.chieu(self.chuoi_bid(self.han, "1.0994"), self.han)
        self.assertIsNone(danh_muc.position)
        han_muc_cu = danh_muc.processed_fills[0].outcome.intent.risk_decision
        for xac_nhan in (None, True):
            danh_gia = self.danh_gia(danh_muc, khong_con_cho=xac_nhan, han_muc_mo=han_muc_cu)
            self.assertIs(danh_gia.status, TrangThai.UNKNOWN)
            self.assertIsNone(danh_gia.opening)
            self.assertIsNone(danh_gia.opening_risk)
            self.assertIn(KiemTra.OPENING_RISK_LIMIT, danh_gia.unknown_checks)
            self.assertIn(KiemTra.OPENING_RISK_ALLOWANCE, danh_gia.unknown_checks)
            if xac_nhan is None:
                self.assertIs(danh_gia.exposure.reason, ExposureReason.PENDING_UNCERTAINTY)
                self.assertIsNone(danh_gia.existing_risk)
            else:
                self.assertIs(danh_gia.exposure.reason, ExposureReason.FLAT_COMPLETE_LEDGER)
                self.assertEqual(danh_gia.existing_risk, Decimal("0"))
                self.assertNotIn(KiemTra.TOTAL_EXPOSURE_LIMIT, danh_gia.unknown_checks)
