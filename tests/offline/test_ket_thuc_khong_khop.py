"""Kết thúc thủ công với nến tổng hợp và cổng nghiên cứu thật."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
import unittest
from unittest.mock import patch

import test_autonomous_decision_pipeline as quy_trinh
import test_autonomous_research_gate as cong
import test_vong_doi_mo_phong as mau
from aiomql_engine import simulated_fills as a65
from aiomql_engine.autonomous_research_gate import ResearchGateReason, ResearchGateStatus
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.khop_kich_ban_cho import ket_thuc_khong_khop, mo_phong_khop
from aiomql_engine.simulated_fills import FillReason


class KetThucKhongKhop(unittest.TestCase):
    def setUp(self):
        self.bo = cong.AutonomousResearchGateTests()
        self.bo.setUp()
        self.mo = mau.KiemTraVongDoi()
        self.mo.setUp()
        self.goc = self.mo.goc
        self.han = self.mo.han
        self.gia = ("1.1000", "1.0990", "1.1050")
        self.nen = self.mo.nen.series(self.gia)
        self.tham_so = dict(cho=self.goc.pending, luc=self.han, ly_do="Đã đối chiếu nến đầu")

    def test_luu_dung_bang_chung_va_moc_thao_tac(self):
        tre = self.han + self.mo.buoc
        chuoi = self.mo.nen.series(self.gia, available={2: tre + self.mo.buoc})
        moi = ket_thuc_khong_khop(self.goc, chuoi, **(self.tham_so | dict(luc=tre)))
        dau, = moi.lich_su_khong_khop
        self.assertIs(dau.cho, self.goc.pending)
        self.assertEqual(dau.bang_chung.bars, chuoi.bars[:2])
        self.assertIs(dau.ly_do_a65, FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
        self.assertEqual(dau.ly_do, self.tham_so["ly_do"])
        self.assertEqual(dau.luc, tre)
        self.assertEqual(moi.as_of, tre)
        self.assertIsNone(moi.pending)
        self.assertFalse(moi.verified_flat)
        self.assertEqual(self.goc.lich_su_khong_khop, ())
        with self.assertRaises(FrozenInstanceError):
            dau.ly_do = ""
        self.assertIs(replace(moi, provenance="bước sau").lich_su_khong_khop[0], dau)

    def test_khong_dong_vi_the_hay_thay_doi_so_cai(self):
        dong = mau.KiemTraDongToanBo()
        dong.setUp()
        goc = dong.goc
        moi = ket_thuc_khong_khop(goc, dong.chuoi_bid(dong.han, "1.1034"),
                                  cho=goc.pending, luc=dong.han, ly_do="Đối chiếu đóng")
        self.assertIs(moi.portfolio, goc.portfolio)
        self.assertEqual(len(moi.processed_fills), 1)
        self.assertIsNotNone(moi.portfolio.position)
        self.assertEqual(str(moi.portfolio.charged_fees), "1.25")
        for ten in ("last_settled_horizon", "latest_considered_close_at", "portfolio_observed_at",
                    "portfolio_available_at", "risk_health"):
            self.assertEqual(getattr(moi, ten), getattr(goc, ten))

    def test_khong_lap_lai_hoac_dung_yeu_cau_cu(self):
        moi = ket_thuc_khong_khop(self.goc, self.nen, **self.tham_so)
        khac = replace(self.goc, pending=replace(self.goc.pending))
        for goc in (moi, khac):
            with self.assertRaises(ValueError):
                ket_thuc_khong_khop(goc, self.nen, **self.tham_so)
        with self.assertRaises(ValueError):
            replace(moi, pending=self.goc.pending)
        with self.assertRaises(ValueError):
            replace(moi, lich_su_khong_khop=moi.lich_su_khong_khop * 2)

    def test_ly_do_va_thoi_diem_bat_buoc(self):
        for doi in (dict(ly_do="  "), dict(ly_do=None), dict(luc=self.han - self.mo.buoc),
                    dict(luc=self.han.replace(tzinfo=None))):
            with self.assertRaises(ValueError):
                ket_thuc_khong_khop(self.goc, self.nen, **(self.tham_so | doi))

    def test_khong_nhan_ket_qua_tu_ben_ngoai_hay_bang_chung_thieu(self):
        tao = self.mo.nen.series
        for chuoi in (mo_phong_khop(self.goc.pending, self.nen, luc=self.han),
                      tao(), tao(()), tao(self.gia, symbol="OTHER"),
                      tao(self.gia, available={1: self.han + self.mo.buoc}),
                      tao(self.gia, offsets=(0, 4, 5)), tao(self.gia[1:], offsets=(1, 2)),
                      tao(self.gia[:2], offsets=(0, 2))):
            with self.assertRaises(ValueError):
                ket_thuc_khong_khop(self.goc, chuoi, **self.tham_so)

    def test_cong_van_chan_khi_thieu_danh_muc_moi_hoac_rui_ro(self):
        bo = cong.AutonomousResearchGateTests()
        bo.setUp()
        su_kien = self.su_kien_ke(replace(self.goc, as_of=self.han), self.han)
        for muc, ly_do in ((RiskHealth.KNOWN, ResearchGateReason.PORTFOLIO_UNAVAILABLE),
                           (RiskHealth.UNKNOWN, ResearchGateReason.RISK_UNKNOWN),
                           (RiskHealth.BREACH, ResearchGateReason.RISK_BREACH)):
            goc = replace(self.goc, risk_health=muc)
            moi = ket_thuc_khong_khop(goc, self.nen, **self.tham_so)
            self.assertIs(moi.risk_health, muc)
            bo.assert_gate(moi, su_kien, ResearchGateStatus.DEFER, ly_do)

    def test_giu_ca_hai_dau_vet_va_chan_yeu_cau_cu(self):
        mot = ket_thuc_khong_khop(self.goc, self.nen, **self.tham_so)
        bo = quy_trinh.AutonomousDecisionPipelineTests()
        bo.setUp()
        # Danh mục mới do fixture cung cấp riêng cho lần quyết định sau.
        dau_vao = bo.inputs(quy_trinh.fixtures.entry_fixtures.BUY * 2)
        goc = replace(dau_vao["state"], lich_su_khong_khop=mot.lich_su_khong_khop)
        dau_vao["state"] = goc
        ket_qua = quy_trinh.run_decision_pipeline(**dau_vao)
        dieu_kien = bo.dieu_kien(dau_vao)
        han = goc.as_of + 3 * quy_trinh.FRAME
        dieu_kien["window"] = replace(dieu_kien["window"], end_at=han)
        cho = quy_trinh.pipeline.tao_kich_ban_cho(goc, ket_qua, **dieu_kien)
        dang_cho = quy_trinh.pipeline.gan_kich_ban_cho(goc, cho, event=dau_vao["event"])
        self.mo.nen.now = goc.as_of
        chuoi = self.mo.nen.series(self.gia)
        with self.assertRaises(ValueError):
            ket_thuc_khong_khop(dang_cho, chuoi, **(self.tham_so | dict(luc=han)))
        hai = ket_thuc_khong_khop(dang_cho, chuoi, cho=cho, luc=han, ly_do="Lần hai")
        cu, moi = hai.lich_su_khong_khop
        self.assertIs(cu, mot.lich_su_khong_khop[0])
        self.assertIs(moi.cho, cho)

    def test_xac_minh_lai_chuoi_va_chi_goi_a65_mot_lan(self):
        sai = copy(self.nen)
        object.__setattr__(sai, "bars", self.nen.bars[::-1])
        with patch.object(a65, "simulate_fill", wraps=a65.simulate_fill) as khop:
            with self.assertRaises(ValueError):
                ket_thuc_khong_khop(self.goc, sai, **self.tham_so)
            khop.assert_not_called()
            moi = ket_thuc_khong_khop(self.goc, self.nen, **self.tham_so)
            with self.assertRaises(ValueError):
                ket_thuc_khong_khop(moi, self.nen, **self.tham_so)
            khop.assert_called_once()
            self.assertIs(khop.call_args.args[0], self.goc.pending.intent)
            self.assertIs(khop.call_args.kwargs["window"], self.goc.pending.window)
            self.assertIs(khop.call_args.kwargs["costs"], self.goc.pending.costs)

    def test_giu_pham_vi_nghien_cuu_khi_chua_tung_khop(self):
        bo = cong.AutonomousResearchGateTests()
        bo.setUp()
        moi = ket_thuc_khong_khop(self.goc, self.nen, **self.tham_so)
        khac = bo.event(bo.replay(short_window=2), 1, considered_at=self.han)
        bo.assert_gate(moi, khac, ResearchGateStatus.SKIP, ResearchGateReason.SCOPE_MISMATCH)

    def su_kien_ke(self, moi, luc, *, cua_so=3):
        """Công bố nến kế tiếp đúng lúc yêu cầu, không thêm bước trung gian."""
        mau_gia = quy_trinh.fixtures
        gia = mau_gia.exit_fixtures.LONG_EXIT if moi.processed_fills else mau_gia.entry_fixtures.BUY
        bid, _ = mau_gia.entry_fixtures.market(gia + ("1.1000",), cutoff=luc)
        chuoi = cong.HistoricalSeries(
            symbol=bid.symbol, timeframe=bid.timeframe, price_basis=bid.price_basis,
            bars=bid.bars[:-1] + (replace(bid.bars[-1], available_at=luc),),
        )
        replay = cong.run_sma_replay(
            chuoi, cong.SmaCrossoverParameters(short_window=cua_so, long_window=5),
            start_at=cong.at(6), end_at=luc,
        )
        self.assertEqual(replay.steps[-2].latest_visible_bar_at, moi.latest_considered_close_at)
        self.assertEqual(replay.steps[-1].evaluated_at, luc)
        return self.bo.event(replay, len(replay.steps) - 1, considered_at=moi.as_of)

    def danh_muc_tuoi(self, moi, luc):
        self.assertIs(moi.risk_health, RiskHealth.KNOWN)
        danh_muc = mau.a66.account_portfolio(
            moi.portfolio.scope, moi.processed_fills, as_of=luc, mark=moi.portfolio.mark,
        )
        return replace(moi, portfolio=danh_muc, as_of=luc, portfolio_observed_at=luc,
                       portfolio_available_at=luc)

    def test_khong_mo_lai_buoc_cu_chi_vi_xet_muon(self):
        luc = self.han + cong.FRAME
        moi = ket_thuc_khong_khop(self.goc, self.nen, **(self.tham_so | dict(luc=luc)))
        tuoi = self.danh_muc_tuoi(moi, luc + cong.FRAME)
        cu = self.su_kien_ke(tuoi, luc - cong.TICK)
        self.bo.assert_gate(tuoi, cu, ResearchGateStatus.SKIP, ResearchGateReason.BEFORE_MANUAL_RELEASE)
        for moc in (luc, tuoi.as_of):
            self.bo.assert_gate(tuoi, self.su_kien_ke(tuoi, moc),
                                ResearchGateStatus.ALLOW, ResearchGateReason.ELIGIBLE)

    def test_khong_nhay_qua_buoc_trung_gian(self):
        moi = ket_thuc_khong_khop(self.goc, self.nen, **self.tham_so)
        tuoi = self.danh_muc_tuoi(moi, self.han)
        su_kien = self.bo.event(self.bo.replay(), 3)
        self.bo.assert_gate(tuoi, su_kien, ResearchGateStatus.DEFER, ResearchGateReason.MISSING_PREDECESSOR)
        self.assertEqual(tuoi.latest_considered_close_at, self.goc.latest_considered_close_at)

    def test_sau_fill_va_khong_khop_van_giu_luong_cu(self):
        dong = mau.KiemTraDongToanBo()
        dong.setUp()
        moi = ket_thuc_khong_khop(dong.goc, dong.chuoi_bid(dong.han, "1.1034"),
                                  cho=dong.goc.pending, luc=dong.han, ly_do="Đã đối chiếu")
        tuoi = self.danh_muc_tuoi(moi, dong.han)
        self.assertIs(tuoi.processed_fills[0], dong.goc.processed_fills[0])
        self.assertEqual(tuoi.portfolio.charged_fees, dong.goc.portfolio.charged_fees)
        self.assertEqual(tuoi.last_settled_horizon, dong.goc.last_settled_horizon)
        self.bo.assert_gate(tuoi, self.su_kien_ke(tuoi, dong.han),
                            ResearchGateStatus.ALLOW, ResearchGateReason.ELIGIBLE)
        self.bo.assert_gate(tuoi, self.su_kien_ke(tuoi, dong.han, cua_so=2),
                            ResearchGateStatus.SKIP, ResearchGateReason.SCOPE_MISMATCH)
