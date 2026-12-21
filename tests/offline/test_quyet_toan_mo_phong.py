"""Kiểm tra quyết toán tại hạn gốc với dữ liệu tổng hợp."""

from copy import copy
from dataclasses import replace
from decimal import Decimal
import unittest
from unittest.mock import patch

import test_autonomous_research_gate as cong
import test_vong_doi_mo_phong as mau
from aiomql_engine import khop_kich_ban_cho as khop
from aiomql_engine import quyet_toan_mo_phong as xu_ly
from aiomql_engine.autonomous_research_gate import check_research_event, ResearchGateReason, ResearchGateStatus
from aiomql_engine.autonomous_state import ControllerPhase, RiskHealth
from aiomql_engine.historical_bars import PriceBasis
from aiomql_engine.post_fill_risk import PostFillRiskStatus, PostFillRiskLimits
from aiomql_engine.simulated_fills import FillReason
from aiomql_engine.simulated_portfolio import ValuationMark
from aiomql_engine.quyet_toan_mo_phong import quyet_toan, LyDo


class KiemTraQuyetToan(unittest.TestCase):
    def setUp(self):
        self.mo = mau.KiemTraVongDoi()
        self.mo.setUp()
        self.goc = self.mo.goc
        self.han = self.mo.han
        self.nen = self.mo.nen.series()
        self.truoc = repr(self.goc)

    def tearDown(self):
        self.assertEqual(repr(self.goc), self.truoc)

    def tham_so(self, goc):
        han = goc.pending.settlement_horizon
        pham_vi = goc.portfolio.scope
        return dict(
            luc=han, quan_sat=han, cong_bo=han, gia_dinh_gia=None,
            cong_bo_cong_cu=pham_vi.instrument.observed_at, tuoi_gia_toi_da=cong.FRAME,
            xac_nhan_het_cho=True, nguon_phoi_nhiem="synthetic exposure",
            gioi_han=PostFillRiskLimits(scope=pham_vi, max_total_risk=Decimal("500"),
                                       max_opening_risk=Decimal("500"), observed_at=han,
                                       available_at=han, valid_until=han),
        )

    def test_mo_vuot_han_muc_chi_ghi_mot_lan(self):
        tham_so = self.tham_so(self.goc)
        kq = quyet_toan(self.goc, self.nen, **tham_so)
        moi = kq.trang_thai
        self.assertIs(kq.ly_do, LyDo.DA_GHI_NHAN)
        self.assertIs(moi.phase, ControllerPhase.SETTLED)
        self.assertIsNone(moi.pending)
        self.assertIs(moi.risk_health, RiskHealth.BREACH)
        self.assertIs(kq.rui_ro.status, PostFillRiskStatus.BREACH)
        self.assertIs(kq.rui_ro.snapshot, moi.portfolio)
        self.assertEqual(moi.latest_considered_close_at, self.goc.latest_considered_close_at)
        self.assertEqual(moi.last_settled_horizon, self.han)
        self.assertEqual(moi.portfolio.charged_fees, Decimal("1.25"))
        giao_dich, = moi.processed_fills
        self.assertIs(giao_dich.outcome.intent, self.goc.pending.intent)
        self.assertEqual(quyet_toan(self.goc, self.nen, **tham_so), kq)
        with patch.object(khop.a65, "simulate_fill", side_effect=AssertionError):
            lap = quyet_toan(moi, self.nen, **tham_so)
        self.assertIs(lap.trang_thai, moi)
        self.assertIs(lap.ly_do, LyDo.KHONG_CO_CHO)

    def test_dong_het_van_chua_ro(self):
        dong = mau.KiemTraDongToanBo()
        dong.setUp()
        kq = quyet_toan(dong.goc, dong.chuoi_bid(dong.han, "1.0994"), **self.tham_so(dong.goc))
        moi = kq.trang_thai
        self.assertIsNone(moi.pending)
        self.assertIsNone(moi.portfolio.position)
        self.assertEqual(len(moi.processed_fills), 2)
        self.assertIs(moi.processed_fills[0], dong.goc.processed_fills[0])
        self.assertEqual(moi.portfolio.charged_fees, Decimal("2.50"))
        self.assertIs(kq.rui_ro.status, PostFillRiskStatus.UNKNOWN)
        self.assertIs(moi.risk_health, RiskHealth.UNKNOWN)
        self.assertFalse(moi.verified_flat)

    def test_chua_den_han_va_khong_khop(self):
        tham_so = self.tham_so(self.goc)
        with patch.object(khop.a65, "simulate_fill", side_effect=AssertionError):
            som = quyet_toan(self.goc, self.nen, **(tham_so | dict(luc=self.han - self.mo.buoc)))
        self.assertIs(som.ly_do, LyDo.CHUA_DEN_HAN)
        self.assertIs(som.trang_thai, self.goc)
        tre = self.han + self.mo.buoc
        for chuoi, ly_do in (
            (self.mo.nen.series(available={1: tre}), FillReason.EVIDENCE_UNAVAILABLE),
            (self.mo.nen.series(symbol="OTHER"), FillReason.SCOPE_MISMATCH),
        ):
            with (
                patch.object(khop.a65, "simulate_fill", wraps=khop.a65.simulate_fill) as mo_phong,
                patch.object(khop.a66, "account_portfolio", side_effect=AssertionError),
                patch.object(xu_ly, "derive_exposure", side_effect=AssertionError),
                patch.object(xu_ly, "assess_post_fill_risk", side_effect=AssertionError),
            ):
                kq = quyet_toan(self.goc, chuoi, **(tham_so | dict(luc=tre)))
            self.assertIs(kq.trang_thai, self.goc)
            mo_phong.assert_called_once()
            self.assertIs(kq.ly_do, ly_do)
            self.assertIsNone(kq.rui_ro)

    def test_khop_goi_dung_cac_buoc_mot_lan(self):
        with (
            patch.object(khop.a65, "simulate_fill", wraps=khop.a65.simulate_fill) as mo_phong,
            patch.object(khop.a66, "account_portfolio", wraps=khop.a66.account_portfolio) as ke_toan,
            patch.object(xu_ly, "derive_exposure", wraps=xu_ly.derive_exposure) as phoi_nhiem,
            patch.object(xu_ly, "assess_post_fill_risk", wraps=xu_ly.assess_post_fill_risk) as danh_gia,
        ):
            kq = quyet_toan(self.goc, self.nen, **self.tham_so(self.goc))
        self.assertIs(kq.ly_do, LyDo.DA_GHI_NHAN)
        for ham in (mo_phong, ke_toan, phoi_nhiem, danh_gia):
            ham.assert_called_once()
        self.assertIs(phoi_nhiem.call_args.args[0], kq.trang_thai.portfolio)
        self.assertIs(danh_gia.call_args.kwargs["snapshot"], kq.trang_thai.portfolio)

    def test_khong_khop_van_hoan_su_kien_hop_le(self):
        bo = cong.AutonomousResearchGateTests()
        bo.setUp()
        su_kien = bo.event(bo.replay(), 1, considered_at=self.han)
        # Đối chứng độc lập có cùng mốc nến và danh mục mới tại hạn.
        doi_chung = bo.flat_state(9, watermark=self.goc.latest_considered_close_at)
        self.assertEqual(doi_chung.as_of, self.han)
        bo.assert_gate(doi_chung, su_kien, ResearchGateStatus.ALLOW, ResearchGateReason.ELIGIBLE)
        chuoi = self.mo.nen.series(available={1: self.han + self.mo.buoc})
        kq = quyet_toan(self.goc, chuoi, **self.tham_so(self.goc))
        self.assertIs(kq.ly_do, FillReason.EVIDENCE_UNAVAILABLE)
        self.assertIs(kq.trang_thai.pending, self.goc.pending)
        bo.assert_gate(kq.trang_thai, su_kien, ResearchGateStatus.DEFER, ResearchGateReason.PENDING_SCENARIO)

    def test_xac_nhan_khong_chap_nhan_so_hay_chuoi(self):
        for gia_tri in (0, 1, "True", "False"):
            with self.subTest(gia_tri=gia_tri):
                tham_so = self.tham_so(self.goc) | dict(xac_nhan_het_cho=gia_tri)
                kq = quyet_toan(self.goc, self.nen, **tham_so)
                self.assertIs(kq.ly_do, LyDo.DU_LIEU_SAI)
                self.assertIs(kq.trang_thai, self.goc)

    def test_thoi_diem_sai_khong_tu_dien(self):
        for thay_doi in (dict(quan_sat=None), dict(cong_bo=None), dict(quan_sat=self.han - self.mo.buoc),
                         dict(cong_bo=self.han + self.mo.buoc), dict(luc=self.han.replace(tzinfo=None))):
            kq = quyet_toan(self.goc, self.nen, **(self.tham_so(self.goc) | thay_doi))
            self.assertIs(kq.trang_thai, self.goc)
            self.assertIs(kq.ly_do, LyDo.SAI_THOI_DIEM)

    def test_du_lieu_sai_giu_nguyen_cho(self):
        kq = quyet_toan(self.goc, None, **self.tham_so(self.goc))
        self.assertIs(kq.trang_thai, self.goc)
        self.assertIs(kq.ly_do, LyDo.DU_LIEU_SAI)

    def test_cong_bo_tre_khong_lam_moi_danh_muc(self):
        bo = cong.AutonomousResearchGateTests()
        bo.setUp()
        su_kien = bo.event(bo.replay(batch=True), 1)
        han = su_kien.considered_at
        cho = self.goc.pending
        goc = replace(self.goc, pending=replace(cho, window=replace(cho.window, end_at=han),
                                               settlement_horizon=han))
        gia = ValuationMark(symbol="EURUSD", price_basis=PriceBasis.BID, price=Decimal("1.1022"),
                            observed_at=han, available_at=han, provenance="synthetic")
        tre = han + self.mo.buoc
        tham_so = self.tham_so(goc) | dict(gia_dinh_gia=gia, cong_bo=tre, luc=tre)
        moi = quyet_toan(goc, self.nen, **tham_so).trang_thai
        self.assertEqual((moi.last_settled_horizon, moi.portfolio.as_of, moi.portfolio_observed_at), (han, han, han))
        self.assertEqual((moi.portfolio_available_at, moi.as_of), (tre, tre))
        su_kien = replace(su_kien, considered_at=tre)
        self.assertIs(check_research_event(moi, su_kien).reason, ResearchGateReason.RISK_BREACH)
        # Cô lập kiểm tra độ mới ngay cả khi giả định rủi ro đã được xác nhận.
        gia_dinh = replace(moi, risk_health=RiskHealth.KNOWN)
        self.assertIs(check_research_event(gia_dinh, su_kien).reason, ResearchGateReason.PORTFOLIO_UNAVAILABLE)

    def test_khong_tu_cap_quyen_khi_trong_gioi_han(self):
        nen = self.mo.nen.series(prices=("1.1000", "1.1009"))
        gia = ValuationMark(symbol="EURUSD", price_basis=PriceBasis.BID, price=Decimal("1.1011"),
                            observed_at=self.han, available_at=self.han, provenance="synthetic")
        for xac_nhan, du_kien in ((None, PostFillRiskStatus.UNKNOWN),
                                  (False, PostFillRiskStatus.UNKNOWN),
                                  (True, PostFillRiskStatus.WITHIN_DECLARED_MODEL)):
            tham_so = self.tham_so(self.goc) | dict(gia_dinh_gia=gia, xac_nhan_het_cho=xac_nhan)
            kq = quyet_toan(self.goc, nen, **tham_so)
            self.assertIs(kq.rui_ro.exposure.pending_clear, xac_nhan)
            self.assertIs(kq.rui_ro.status, du_kien)
            self.assertIs(kq.trang_thai.risk_health, RiskHealth.UNKNOWN)
            self.assertEqual(len(kq.trang_thai.processed_fills), 1)

    def test_khong_chap_nhan_bang_chung_bi_sua(self):
        cho = copy(self.goc.pending)
        goc = replace(self.goc, pending=cho)
        object.__setattr__(cho, "settlement_horizon", self.han + self.mo.buoc)
        kq = quyet_toan(goc, self.nen, **self.tham_so(self.goc))
        self.assertIs(kq.trang_thai, goc)
        self.assertIs(kq.ly_do, LyDo.DU_LIEU_SAI)

    def test_quan_sat_sau_han_va_cong_bo_muon_hon(self):
        quan_sat = self.han + self.mo.buoc
        cong_bo = quan_sat + self.mo.buoc
        luc = cong_bo + self.mo.buoc
        tham_so = self.tham_so(self.goc) | dict(quan_sat=quan_sat, cong_bo=cong_bo, luc=luc)
        moi = quyet_toan(self.goc, self.nen, **tham_so).trang_thai
        self.assertEqual((moi.portfolio.as_of, moi.last_settled_horizon), (self.han, self.han))
        self.assertEqual((moi.portfolio_observed_at, moi.portfolio_available_at, moi.as_of),
                         (quan_sat, cong_bo, luc))

    def test_khong_ghi_khi_sai_ma_dinh_gia(self):
        gia = ValuationMark(symbol="OTHER", price_basis=PriceBasis.BID, price=Decimal("1.1022"),
                            observed_at=self.han, available_at=self.han, provenance="synthetic")
        tham_so = self.tham_so(self.goc) | dict(gia_dinh_gia=gia)
        kq = quyet_toan(self.goc, self.nen, **tham_so)
        self.assertIs(kq.ly_do, LyDo.DU_LIEU_SAI)
        self.assertIs(kq.trang_thai, self.goc)
        self.assertIsNone(kq.rui_ro)
