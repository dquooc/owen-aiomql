"""Phiên mới từ nến tổng hợp, không nhập lại lịch sử controller."""

from contextlib import ExitStack, contextmanager
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
import unittest
from unittest.mock import patch

import test_autonomous_decision_pipeline as mau
import test_entry_eligibility as gia
import test_simulated_fills as khop
from aiomql_engine import causal_replay, simulated_intents
from aiomql_engine.autonomous_research_gate import ResearchGateReason as Ma
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.historical_bars import HistoricalSeries
from aiomql_engine.phien_replay import tao_phien
from aiomql_engine.simulated_portfolio import account_portfolio


class KiemTraPhien(unittest.TestCase):
    def setUp(self):
        self.bo = mau.AutonomousDecisionPipelineTests()
        self.bo.setUp()
        self.args = self.bo.inputs()
        self.goc = self.args["state"]
        self.han = gia.at(9)
        bid, _ = gia.market(gia.BUY + ("1.1000",) * 5, cutoff=gia.at(11))
        self.nguon = HistoricalSeries(symbol=bid.symbol, timeframe=bid.timeframe,
                                     price_basis=bid.price_basis, bars=bid.bars)
        self.tham_so = dict(parameters=self.args["event"].key.parameters, as_of=gia.at(10))
        self.nen = khop.SimulatedFillTests()
        self.nen.setUp()
        self.nen.now = gia.at(6)
        self.chuoi = self.nen.series(("1.1000", "1.0990", "1.1050"))

    def tao_cho(self, phien):
        dau = self.args | dict(event=phien.su_kien, bid=phien.bid)
        dau["candidate_result"] = mau.adapt_research_event(
            self.goc, phien.su_kien, bid=phien.bid, ask=dau["ask"], entry_policy=dau["entry_policy"],
            stop_policy=dau["stop_policy"], max_exit_signal_age=mau.FRAME, provenance="synthetic")
        ket_qua = mau.run_decision_pipeline(**dau)
        dk = self.bo.dieu_kien(dau)
        dk["window"] = replace(dk["window"], end_at=self.han)
        cho = mau.pipeline.tao_kich_ban_cho(self.goc, ket_qua, **dk)
        self.assertIsNotNone(cho)
        return cho

    def ket_thuc(self, nguon=None):
        phien = tao_phien(self.goc, nguon or self.nguon, **self.tham_so)
        cho = self.tao_cho(phien)
        return phien.gan_cho(cho).ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đã đối chiếu")

    def tuoi(self, phien, luc):
        return dict(danh_muc=account_portfolio(phien.pham_vi, (), as_of=luc, mark=None),
                    quan_sat=luc, cong_bo=luc, considered_at=luc)

    @contextmanager
    def chan_nghiep_vu(self):
        with ExitStack() as chan:
            for ham in ("strategy_signals._crossover", "causal_replay.evaluate_sma_crossover",
                        "causal_replay.run_sma_replay", "simulated_intents.evaluate_risk",
                        "risk_evaluation.evaluate_risk", "autonomous_decision_pipeline.run_decision_pipeline",
                        "autonomous_decision_pipeline.build_autonomous_intent", "simulated_fills.simulate_fill",
                        "simulated_portfolio.account_portfolio", "autonomous_state.AutonomousState.__post_init__"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            yield

    def test_ghi_tuan_tu_va_chi_thu_cong_o_buoc_moi(self):
        phien = self.ket_thuc()
        tuoi = self.tuoi(phien, gia.at(10))
        self.assertIs(phien.kiem_tra(3, **tuoi).reason, Ma.MISSING_PREDECESSOR)
        with self.chan_nghiep_vu():
            bay = phien.ghi_dau(1)
            tam = bay.ghi_dau(2)
        self.assertEqual(phien.lich_su, ())
        self.assertEqual([d.moc_sau for d in tam.lich_su], [gia.at(7), gia.at(8)])
        self.assertIs(tam.lich_su[0], bay.lich_su[0])
        with self.assertRaises(FrozenInstanceError):
            tam.lich_su[0].moc_sau = self.han
        with patch.object(simulated_intents, "evaluate_risk", wraps=simulated_intents.evaluate_risk) as risk:
            self.assertIs(tam.kiem_tra(3, **self.tuoi(tam, self.han)).reason, Ma.ELIGIBLE)
            self.assertIs(tam.kiem_tra(3, **tuoi).reason, Ma.ELIGIBLE)
            self.assertIs(tam.kiem_tra(4, **tuoi).reason, Ma.MISSING_PREDECESSOR)
            risk.assert_not_called()
        self.assertEqual(len(tam.lich_su), 2)
        self.assertIsNone(self.goc.latest_considered_close_at)

    def test_cam_nhay_lap_dao_va_ghi_dung_han(self):
        phien = self.ket_thuc()
        bay = phien.ghi_dau(1)
        tam = bay.ghi_dau(2)
        for goc, i in ((phien, 2), (phien, True), (phien, -1), (bay, 1), (tam, 1), (tam, 3), (tam, 5)):
            with self.assertRaises(ValueError):
                goc.ghi_dau(i)
        with self.assertRaises(ValueError):
            tam.kiem_tra(5, **self.tuoi(tam, gia.at(11)))

    def test_thieu_hoac_tre_khong_dung_nen_sau_thay_the(self):
        nen = self.nguon.bars
        for doan in (nen[:6] + nen[7:], nen[:6] + (replace(nen[6], available_at=self.han),) + nen[7:],
                     nen[:6] + (replace(nen[6], available_at=gia.at(8)),) + nen[7:]):
            phien = self.ket_thuc(replace(self.nguon, bars=doan))
            with self.assertRaises(ValueError):
                phien.ghi_dau(1)

    def test_khong_ghep_phien_hay_thay_cho(self):
        with patch.object(causal_replay, "run_sma_replay", wraps=causal_replay.run_sma_replay) as tao:
            phien = tao_phien(self.goc, self.nguon, **self.tham_so)
            tao.assert_called_once()
            self.assertEqual(len(tao.call_args.args[0].bars), 10)
        self.assertEqual(len(phien.bid.bars), 6)
        self.assertEqual(len(phien.su_kien.replay.steps), 1)
        cho = self.tao_cho(phien)
        nen = self.nguon.bars
        khac = replace(self.nguon, bars=nen[:6] + (replace(nen[6], high=Decimal("2")),) + nen[7:])
        cung_nhan = tao_phien(self.goc, khac, **self.tham_so)
        with self.assertRaises(ValueError):
            cung_nhan.gan_cho(cho)
        dang = phien.gan_cho(cho)
        for sai in (replace(cho), self.tao_cho(cung_nhan)):
            with self.assertRaises(ValueError):
                dang.ket_thuc(sai, self.chuoi, luc=self.han, ly_do="Sai")
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, self.nen.series(), luc=self.han, ly_do="Có khớp")

    def test_khong_nhap_lich_su_hay_nang_rui_ro(self):
        for muc in (RiskHealth.UNKNOWN, RiskHealth.BREACH):
            goc = replace(self.goc, risk_health=muc)
            with self.assertRaises(ValueError):
                tao_phien(goc, self.nguon, **self.tham_so)
            self.assertIs(goc.risk_health, muc)
        for goc in (replace(self.goc, latest_considered_close_at=self.goc.as_of),
                    replace(self.goc, run_scope="other", last_settled_horizon=self.goc.as_of)):
            with self.assertRaises(ValueError):
                tao_phien(goc, self.nguon, **self.tham_so)

    def test_cong_can_danh_muc_tuoi_dung_phien(self):
        tam = self.ket_thuc().ghi_dau(1).ghi_dau(2)
        tuoi = self.tuoi(tam, gia.at(10))
        khac = self.tuoi(self.ket_thuc(), gia.at(10))
        for sai in (None, khac["danh_muc"], self.goc.portfolio, replace(tuoi["danh_muc"], scope=replace(self.goc.portfolio.scope))):
            with self.assertRaises(ValueError):
                tam.kiem_tra(3, **(tuoi | dict(danh_muc=sai)))
        with self.assertRaises(TypeError):
            tam.kiem_tra(3, **tuoi, risk_health=RiskHealth.KNOWN)

    def test_khong_mo_cong_khi_mat_ca_hai_nen(self):
        nen = self.nguon.bars
        thieu = replace(self.nguon, bars=nen[:6] + nen[8:])
        phien = self.ket_thuc(thieu)
        with self.assertRaises(ValueError):
            phien.kiem_tra(1, **self.tuoi(phien, gia.at(10)))

    def test_audit_va_du_lieu_ngoai_khong_doi_con_tro_rieng(self):
        phien = self.ket_thuc()
        object.__setattr__(self.nguon.bars[6], "available_at", gia.at(10))
        bay = phien.ghi_dau(1)
        self.assertEqual(bay.lich_su[0].cong_bo, gia.at(7))
        doi = replace(bay, lich_su=())
        with self.assertRaises(ValueError):
            doi.ghi_dau(1)
        with patch("aiomql_engine.phien_replay.check_research_event",
                   wraps=mau.pipeline.check_research_event) as cong:
            kq = bay.ghi_dau(2).kiem_tra(3, **self.tuoi(phien, gia.at(10)))
        self.assertIs(kq.reason, Ma.ELIGIBLE)
        tam, _ = cong.call_args.args
        self.assertEqual(tam.processed_fills, self.goc.processed_fills)
        self.assertEqual(tam.portfolio.charged_fees, self.goc.portfolio.charged_fees)
        self.assertEqual(tam.last_settled_horizon, self.goc.last_settled_horizon)
        self.assertIs(tam.risk_health, self.goc.risk_health)
        self.assertTrue(tam.simulation_only)
        self.assertFalse(tam.broker_execution_authorized)
        self.assertEqual(len(tam.lich_su_khong_khop), 1)
        self.assertEqual(tam.lich_su_khong_khop[0].luc, self.han)
        self.assertEqual(tam.lich_su_khong_khop[0].ly_do, "Đã đối chiếu")

    def test_bang_chung_den_tre_va_cho_bi_sua(self):
        phien = tao_phien(self.goc, self.nguon, **self.tham_so)
        cho = self.tao_cho(phien)
        dang = phien.gan_cho(cho)
        tre = self.nen.series(("1.1000", "1.0990"), available={1: gia.at(10)})
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, tre, luc=gia.at(10), ly_do="Muộn")
        object.__setattr__(cho.costs, "commission", Decimal("1.250"))
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Chi phí đổi biểu diễn")

    def test_khong_ghep_danh_muc_giua_hai_nhanh(self):
        phien = tao_phien(self.goc, self.nguon, **self.tham_so)
        cho = self.tao_cho(phien)
        dang = phien.gan_cho(cho)
        mot = dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Một")
        hai = dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Hai")
        tam = mot.ghi_dau(1).ghi_dau(2)
        with self.assertRaises(ValueError):
            tam.kiem_tra(3, **self.tuoi(hai, gia.at(10)))
        with self.assertRaises(ValueError):
            tam.kiem_tra(3, **(self.tuoi(tam, gia.at(10)) | dict(quan_sat=gia.at(8))))

    def test_khong_bo_qua_dot_cong_bo_giu_nguyen_moc_dong(self):
        nen = self.nguon.bars
        # Nến cũ chỉ đến sau phút 8, tạo bước thứ ba mà mốc đóng vẫn là phút 8.
        cu = replace(nen[0], open_at=gia.at(-1), close_at=gia.at(0),
                     available_at=gia.at(8) + mau.TICK)
        nguon = replace(self.nguon, bars=(cu,) + nen)
        replay = causal_replay.run_sma_replay(
            nguon, self.tham_so["parameters"], start_at=gia.at(6), end_at=gia.at(10))
        self.assertEqual([b.latest_visible_bar_at for b in replay.steps],
                         [gia.at(i) for i in (6, 7, 8, 8, 9, 10)])
        self.assertEqual(replay.steps[3].evaluated_at, cu.available_at)
        tam = self.ket_thuc(nguon).ghi_dau(1).ghi_dau(2)
        kq = tam.kiem_tra(4, **self.tuoi(tam, gia.at(10)))
        self.assertIs(kq.status, mau.pipeline.ResearchGateStatus.DEFER)
        self.assertIs(kq.reason, Ma.MISSING_PREDECESSOR)
        self.assertEqual([d.chi_so for d in tam.lich_su], [1, 2])
        with self.assertRaises(ValueError):
            tam.ghi_dau(4)
        with self.chan_nghiep_vu():
            da_ghi = tam.ghi_dau(3)
        self.assertEqual(len(tam.lich_su), 2)
        dau = da_ghi.lich_su[-1]
        self.assertEqual((dau.chi_so, dau.moc_truoc, dau.moc_sau), (3, gia.at(8), gia.at(8)))
        self.assertEqual((dau.moc_dong_nen, dau.cong_bo), (cu.close_at, cu.available_at))
        for i in (2, 3, 4):
            with self.assertRaises(ValueError):
                da_ghi.ghi_dau(i)
        with self.assertRaises(ValueError):
            da_ghi.kiem_tra(4, **self.tuoi(self.ket_thuc(), self.han))
        with self.assertRaises(ValueError):
            da_ghi.kiem_tra(4, **self.tuoi(da_ghi, gia.at(8)))
        with patch("aiomql_engine.phien_replay.check_research_event",
                   wraps=mau.pipeline.check_research_event) as cong:
            kq = da_ghi.kiem_tra(4, **self.tuoi(da_ghi, self.han))
        self.assertIs(kq.reason, Ma.ELIGIBLE)
        trang_thai, _ = cong.call_args.args
        self.assertIs(trang_thai.risk_health, self.goc.risk_health)
        self.assertEqual(trang_thai.processed_fills, self.goc.processed_fills)
        self.assertEqual(trang_thai.portfolio.charged_fees, self.goc.portfolio.charged_fees)
        self.assertEqual(trang_thai.latest_considered_close_at, gia.at(8))
        self.assertEqual(trang_thai.lich_su_khong_khop[-1].luc, self.han)

    def test_dot_cu_khong_nhan_gop_hay_cong_bo_tu_luc_ket_thuc(self):
        nen = self.nguon.bars
        cu = replace(nen[0], open_at=gia.at(-1), close_at=gia.at(0),
                     available_at=self.han - mau.TICK)
        cu_hon = replace(cu, open_at=gia.at(-2), close_at=gia.at(-1))
        # Tách nến phút 9 khỏi đợt đang thử để kiểm tra riêng biên thời gian.
        nen = nen[:8] + (replace(nen[8], available_at=self.han + 2 * mau.TICK),) + nen[9:]
        for them in ((cu_hon, cu), (replace(cu, available_at=self.han),),
                     (replace(cu, available_at=self.han + mau.TICK),),
                     (replace(cu, available_at=gia.at(11)),)):
            with self.subTest(luc=them[0].available_at):
                tam = self.ket_thuc(replace(self.nguon, bars=them + nen)).ghi_dau(1).ghi_dau(2)
                with self.assertRaises(ValueError):
                    tam.ghi_dau(3)
                self.assertEqual(len(tam.lich_su), 2)

    def nguon_hold(self, gia_sau="1.1010"):
        bid, ask = gia.market(gia.BUY + (gia_sau,) * 5, cutoff=gia.at(11))
        return (replace(self.nguon, bars=bid.bars),
                replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis))

    def phien_hold(self, bid, ask, goc=None):
        from aiomql_engine.phien_replay import tao_phien_hold
        return tao_phien_hold(self.goc if goc is None else goc, bid, nguon_ask=ask, **self.tham_so,
                              **{k: self.args[k] for k in ("entry_policy", "stop_policy", "max_exit_signal_age")})

    def den_tam(self, phien):
        cho = self.tao_cho(phien)
        sau = phien.gan_cho(cho).ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu")
        return sau.ghi_dau(1).ghi_dau(2)

    def test_hold_mot_lan_ke_ca_nhanh_khac(self):
        from aiomql_engine.autonomous_plans import PlanReason
        from aiomql_engine.entry_eligibility import EntryEligibilityReason
        phien = self.phien_hold(*self.nguon_hold())
        tam, nhanh = self.den_tam(phien), self.den_tam(phien)
        dau = self.tuoi(tam, gia.at(10))
        alias = tam.ghi_hold
        with ExitStack() as chan:
            for ham in ("autonomous_decision_pipeline.run_decision_pipeline",
                        "autonomous_decision_pipeline.build_autonomous_intent",
                        "autonomous_intent_bridge.build_simulated_intent",
                        "simulated_fills.simulate_fill", "simulated_portfolio.account_portfolio",
                        "causal_replay.run_sma_replay"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            with patch("aiomql_engine.phien_replay.adapt_research_event", wraps=mau.adapt_research_event) as goi:
                bien_nhan = alias(3, **dau)
        self.assertEqual((bien_nhan.chi_so, bien_nhan.moc_truoc, bien_nhan.moc_sau),
                         (3, gia.at(8), self.han))
        self.assertIs(bien_nhan.ly_do, PlanReason.NO_ACTION)
        self.assertIs(bien_nhan.can_cu, EntryEligibilityReason.HOLD_SIGNAL)
        self.assertEqual(bien_nhan.luc_xet, gia.at(10))
        self.assertEqual(bien_nhan.lich_su, tam.lich_su)
        self.assertEqual(goi.call_count, 1)
        for ben in ("bid", "ask"):
            self.assertEqual(goi.call_args.kwargs[ben].as_of, self.han)
        goc = goi.call_args.args[0]
        self.assertIsNone(goc.pending)
        self.assertIs(goc.risk_health, self.goc.risk_health)
        self.assertEqual(goc.processed_fills, self.goc.processed_fills)
        self.assertEqual(goc.portfolio.charged_fees, self.goc.portfolio.charged_fees)
        for goi_lai in (alias, tam.ghi_hold, nhanh.ghi_hold):
            with self.assertRaises(ValueError):
                goi_lai(3, **(dau if goi_lai is alias else self.tuoi(nhanh, self.han)))

    def test_hold_tu_choi_sai_buoc_scope_va_thoi_diem(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold()))
        dung = self.tuoi(tam, self.han)
        for i, dau in ((4, self.tuoi(tam, gia.at(10))), (2, dung), (3, self.tuoi(self.ket_thuc(), self.han)),
                       (3, dung | dict(cong_bo=gia.at(10))), (3, self.tuoi(tam, gia.at(11)))):
            with self.assertRaises(ValueError):
                tam.ghi_hold(i, **dau)
        with self.assertRaises(TypeError):
            tam.ghi_hold(3, **dung, signal="HOLD")
        self.assertEqual(tam.ghi_hold(3, **dung).moc_sau, self.han)

    def test_hold_thieu_ask_tre_gia_cheo_va_tin_hieu_khac(self):
        bid, ask = self.nguon_hold()
        nen = ask.bars[8]
        for thay in ((), (replace(nen, available_at=gia.at(10)),),
                     (replace(nen, low=Decimal("1"), close=Decimal("1")),)):
            sai = replace(ask, bars=ask.bars[:8] + thay + ask.bars[9:])
            tam = self.den_tam(self.phien_hold(bid, sai))
            with self.assertRaises(ValueError):
                tam.ghi_hold(3, **self.tuoi(tam, gia.at(10)))
            self.assertEqual(tam.lich_su[-1].moc_sau, gia.at(8))
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        with self.assertRaises(ValueError):
            tam.ghi_hold(3, **self.tuoi(tam, self.han))

    def test_hold_khong_nang_rui_ro_hay_doi_gia_luc_gan(self):
        bid, ask = self.nguon_hold()
        for muc in (RiskHealth.UNKNOWN, RiskHealth.BREACH):
            goc = replace(self.goc, risk_health=muc)
            with self.assertRaises(ValueError):
                self.phien_hold(bid, ask, goc)
            self.assertIs(goc.risk_health, muc)
        khac = replace(ask.bars[5], high=Decimal("2"))
        phien = self.phien_hold(bid, replace(ask, bars=ask.bars[:5] + (khac,) + ask.bars[6:]))
        cho = self.tao_cho(phien)
        with self.assertRaises(ValueError):
            phien.gan_cho(cho)

    def test_hold_qua_han_va_thieu_tien_nhiem_khong_mat_luot(self):
        bid, ask = self.nguon_hold()
        self.tham_so["as_of"] = gia.at(11)
        phien = self.phien_hold(bid, ask)
        cho = self.tao_cho(phien)
        bay = phien.gan_cho(cho).ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu").ghi_dau(1)
        with self.assertRaises(ValueError):
            bay.ghi_hold(3, **self.tuoi(bay, self.han))
        tam = bay.ghi_dau(2)
        with self.assertRaises(ValueError):
            tam.ghi_hold(3, **self.tuoi(tam, gia.at(11)))
        self.assertEqual(tam.ghi_hold(3, **self.tuoi(tam, self.han)).khoa.latest_close_at, self.han)

    def test_hold_khong_dung_ke_hoach_cua_phien_khac(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold()))
        khac = self.den_tam(self.phien_hold(*self.nguon_hold()))
        diem_goi = "aiomql_engine.phien_replay.adapt_research_event"
        with patch(diem_goi, wraps=mau.adapt_research_event) as goi:
            khac.ghi_hold(3, **self.tuoi(khac, self.han))
        ngoai = mau.adapt_research_event(*goi.call_args.args, **goi.call_args.kwargs)
        for sai in (ngoai, replace(ngoai, plan=None), replace(ngoai, reason="HOLD_SIGNAL")):
            with patch(diem_goi, return_value=sai), self.assertRaises(ValueError):
                tam.ghi_hold(3, **self.tuoi(tam, self.han))
        self.assertEqual(tam.ghi_hold(3, **self.tuoi(tam, self.han)).chi_so, 3)

    def test_hai_hold_cap_nhat_con_tro_va_chan_nhanh_cu(self):
        phien = self.phien_hold(*self.nguon_hold())
        cho = self.tao_cho(phien)
        dang = phien.gan_cho(cho)
        bay = dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu").ghi_dau(1)
        tam, cu, khac = bay.ghi_dau(2), bay.ghi_dau(2), self.den_tam(phien)
        chin = self.tuoi(tam, self.han)
        muoi = self.tuoi(tam, gia.at(10))
        doc = tam.kiem_tra
        self.assertIs(doc(4, **muoi).reason, Ma.MISSING_PREDECESSOR)
        with patch("aiomql_engine.phien_replay.check_research_event", side_effect=AssertionError), patch(
            "aiomql_engine.autonomous_candidate_adapter.check_research_event",
            wraps=mau.pipeline.check_research_event,
        ) as cong_adapter:
            dau = tam.ghi_hold(3, **chin)
        cong_adapter.assert_called_once()
        with self.assertRaises(ValueError):
            phien.gan_cho(cho)
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu")
        self.assertIs(doc(3, **chin).reason, Ma.DUPLICATE_OR_OLDER_CLOSE)
        for nhanh in (cu, khac):
            self.assertIs(nhanh.kiem_tra(3, **self.tuoi(nhanh, self.han)).reason, Ma.DUPLICATE_OR_OLDER_CLOSE)
            with self.assertRaises(ValueError):
                nhanh.ghi_hold(4, **self.tuoi(nhanh, gia.at(10)))
        with self.assertRaises(ValueError):
            bay.ghi_dau(2)
        with self.assertRaises(ValueError):
            tam.ghi_hold(4, **chin)
        with self.assertRaises(ValueError):
            tam.ghi_hold(4, **self.tuoi(khac, gia.at(10)))
        self.assertEqual(tam.lich_su_hold(), (dau,))
        with patch("aiomql_engine.phien_replay.check_research_event",
                   wraps=mau.pipeline.check_research_event) as cong:
            self.assertIs(doc(4, **muoi).reason, Ma.ELIGIBLE)
        self.assertEqual(cong.call_args.args[0].latest_considered_close_at, self.han)
        sau = tam.ghi_hold(4, **muoi)
        self.assertEqual((sau.moc_truoc, sau.moc_sau), (self.han, gia.at(10)))
        self.assertEqual(tam.lich_su_hold(), (dau, sau))
        object.__setattr__(sau, "moc_sau", self.han)
        self.assertEqual(tam.lich_su_hold()[-1].moc_sau, gia.at(10))
        self.assertIs(doc(4, **muoi).reason, Ma.DUPLICATE_OR_OLDER_CLOSE)

    def test_hai_luong_chi_ghi_mot_hold(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        tam = self.den_tam(self.phien_hold(*self.nguon_hold()))
        dau = self.tuoi(tam, self.han)
        hen = Barrier(2, timeout=5)

        def thu_ghi():
            hen.wait()
            try:
                return tam.ghi_hold(3, **dau)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as nhom:
            luot = [nhom.submit(thu_ghi) for _ in range(2)]
            ket_qua = [lan.result() for lan in luot]
        self.assertEqual(ket_qua.count(None), 1)
        self.assertEqual(tam.lich_su_hold(), tuple(k for k in ket_qua if k is not None))

    def test_hold_khong_lui_quan_sat_hoac_tien_moc_khi_cong_chan(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold()))
        muoi = self.tuoi(tam, gia.at(10))
        dau = tam.ghi_hold(3, **muoi)
        with self.assertRaises(ValueError):
            tam.ghi_hold(4, **(muoi | dict(quan_sat=self.han)))
        chan = replace(tam.kiem_tra(4, **muoi), status=mau.pipeline.ResearchGateStatus.DEFER,
                       reason=Ma.RISK_UNKNOWN)
        with patch("aiomql_engine.autonomous_candidate_adapter.check_research_event", return_value=chan):
            with self.assertRaises(ValueError):
                tam.ghi_hold(4, **muoi)
        self.assertEqual(tam.lich_su_hold(), (dau,))
        self.assertIs(tam.kiem_tra(4, **muoi).reason, Ma.ELIGIBLE)

    def test_bao_cao_hai_loai_khong_tieu_thu_buoc(self):
        from dataclasses import fields
        from aiomql_engine.autonomous_plans import PlanReason
        for gia_sau, loai, ly_do in (("1.1010", "HOLD", PlanReason.NO_ACTION),
                                    ("1.1000", "NON_HOLD", PlanReason.UNASSESSED_CANDIDATE)):
            tam = self.den_tam(self.phien_hold(*self.nguon_hold(gia_sau)))
            dau = self.tuoi(tam, gia.at(10))
            with ExitStack() as chan:
                for ham in ("autonomous_decision_pipeline.run_decision_pipeline",
                            "autonomous_decision_pipeline.tao_kich_ban_cho",
                            "autonomous_risk_bridge.evaluate_risk",
                            "phien_replay.gan_kich_ban_cho",
                            "autonomous_decision_pipeline.build_autonomous_intent",
                            "autonomous_intent_bridge.build_simulated_intent",
                            "simulated_intents.evaluate_risk", "risk_evaluation.evaluate_risk",
                            "simulated_fills.simulate_fill", "simulated_portfolio.account_portfolio"):
                    chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
                with patch("aiomql_engine.phien_replay.adapt_research_event", wraps=mau.adapt_research_event) as goi:
                    kq = tam.bao_cao(3, **dau)
                self.assertEqual(tam.bao_cao(3, **dau), kq)
            self.assertEqual([f.name for f in fields(kq)], ["trang_thai", "ly_do"])
            self.assertEqual(kq.trang_thai.value, loai)
            self.assertIs(kq.ly_do, ly_do)
            self.assertEqual(goi.call_count, 1)
            self.assertEqual(goi.call_args.kwargs["ask"].as_of, self.han)
            self.assertEqual(goi.call_args.kwargs["bid"].as_of, self.han)
            self.assertIs(goi.call_args.args[0].portfolio, dau["danh_muc"])
            self.assertEqual(tam.lich_su_hold(), ())
            self.assertIs(tam.kiem_tra(3, **dau).reason, Ma.ELIGIBLE)
            if loai == "HOLD":
                ghi = tam.ghi_hold(3, **dau)
                self.assertIs(tam.bao_cao(3, **dau).ly_do, Ma.DUPLICATE_OR_OLDER_CLOSE)
                self.assertEqual(tam.lich_su_hold(), (ghi,))

    def test_bao_cao_thieu_buoc_cong_chan_va_sai_thoi_diem(self):
        from aiomql_engine.autonomous_candidate_adapter import CandidateAdapterReason
        tam = self.den_tam(self.phien_hold(*self.nguon_hold()))
        dau = self.tuoi(tam, gia.at(10))
        self.assertIs(tam.bao_cao(4, **dau).ly_do, Ma.MISSING_PREDECESSOR)
        for sai in (dau | dict(cong_bo=gia.at(11)), self.tuoi(self.ket_thuc(), self.han), {}):
            self.assertIs(tam.bao_cao(3, **sai).ly_do, CandidateAdapterReason.INVALID_EVIDENCE)
        for ma in (Ma.RISK_UNKNOWN, Ma.RISK_BREACH):
            chan = replace(tam.kiem_tra(3, **dau), status=mau.pipeline.ResearchGateStatus.DEFER, reason=ma)
            with patch("aiomql_engine.autonomous_candidate_adapter.check_research_event", return_value=chan):
                self.assertIs(tam.bao_cao(3, **dau).ly_do, ma)
        self.assertEqual(tam.lich_su_hold(), ())
        self.assertEqual(tam.ghi_hold(3, **dau).moc_truoc, gia.at(8))

    def test_bao_cao_tu_choi_gia_cheo_hoac_cong_bo_sau_luc_danh_gia(self):
        for gia_sau in ("1.1010", "1.1000"):
            bid, ask = self.nguon_hold(gia_sau)
            nen = ask.bars[8]
            for thay in ((), (replace(nen, available_at=gia.at(10)),),
                         (replace(nen, low=Decimal("1"), close=Decimal("1")),)):
                sai = replace(ask, bars=ask.bars[:8] + thay + ask.bars[9:])
                tam = self.den_tam(self.phien_hold(bid, sai))
                kq = tam.bao_cao(3, **self.tuoi(tam, gia.at(10)))
                self.assertEqual(kq.trang_thai.value, "TU_CHOI")
                self.assertEqual(tam.lich_su_hold(), ())
