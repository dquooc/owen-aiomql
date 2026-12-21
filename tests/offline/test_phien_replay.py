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
                            "phien_replay.run_decision_pipeline", "phien_replay.tao_kich_ban_cho",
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

    def du_lieu_mo(self, tam, luc):
        dau = self.tuoi(tam, luc)
        thong_so = tam.pham_vi.instrument
        phoi_nhiem = mau.derive_exposure(
            dau["danh_muc"], instrument=thong_so, instrument_available_at=thong_so.observed_at,
            assessed_at=luc, portfolio_observed_at=luc, portfolio_available_at=luc,
            max_mark_age=mau.FRAME, pending_clear=True, provenance="synthetic")
        ngan_sach = mau.SimulationRiskBudget(scope=tam.pham_vi, available_risk_budget=Decimal("200"),
                                            observed_at=luc, available_at=luc, valid_until=luc)
        return dict(**dau, exposure=phoi_nhiem, budget=ngan_sach, instrument=thong_so,
                    risk_policy=self.args["risk_policy"], max_account_age=mau.FRAME,
                    **self.bo.dieu_kien(dict(decision_at=luc)))

    def test_mo_gan_dung_y_dinh_khong_khop_lenh(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        dau = self.du_lieu_mo(tam, self.han)
        tuoi = self.tuoi(tam, gia.at(10))
        da_gan = []

        def gan(*args, **kwargs):
            sau = mau.pipeline.gan_kich_ban_cho(*args, **kwargs)
            da_gan.append(sau)
            return sau

        with ExitStack() as chan:
            for ham in ("simulated_fills.simulate_fill", "simulated_portfolio.account_portfolio"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            cong = chan.enter_context(patch("aiomql_engine.phien_replay.gan_kich_ban_cho", side_effect=gan))
            tao = chan.enter_context(patch("aiomql_engine.phien_replay.tao_kich_ban_cho",
                                           wraps=mau.pipeline.tao_kich_ban_cho))
            kq = tam.mo_cho(3, **dau)
        self.assertTrue(kq.da_gan)
        self.assertEqual((kq.chi_so, kq.moc_sau), (3, self.han))
        truoc, ket_qua = tao.call_args.args
        sau, = da_gan
        su_kien = cong.call_args.kwargs["event"]
        cho = sau.pending
        self.assertIs(cho.intent, ket_qua.intent)
        self.assertIs(cho.capture, ket_qua.capture)
        self.assertIs(cho.intent_result.risk_decision, ket_qua.risk_decision)
        # A64 tái kiểm bằng chứng riêng, kể cả biểu diễn Decimal.
        self.assertEqual(mau.pipeline._exact(cho.intent.risk_decision), mau.pipeline._exact(ket_qua.risk_decision))
        self.assertIs(cho.intent.evidence.trade, cho.candidate.trade)
        self.assertIs(cho.intent.evidence.policy, dau["risk_policy"])
        self.assertIs(cho.intent.evidence.instrument, dau["instrument"])
        self.assertIs(cho.capture.account_state.budget, dau["budget"])
        self.assertIs(cho.candidate.key, su_kien.key)
        self.assertIs(cho.candidate.research, su_kien.replay.steps[3].decision)
        self.assertIs(cho.candidate.portfolio_before, dau["danh_muc"])
        self.assertIs(cho.capture.account_state.exposure, dau["exposure"])
        self.assertIs(cho.window, dau["window"])
        self.assertIs(cho.costs, dau["costs"])
        self.assertEqual(sau.latest_considered_close_at, self.han)
        self.assertIs(sau.portfolio, truoc.portfolio)
        self.assertEqual(sau.processed_fills, ())
        self.assertEqual(sau.lich_su_khong_khop, truoc.lich_su_khong_khop)
        self.assertIs(sau.risk_health, truoc.risk_health)
        self.assertIs(tam.kiem_tra(4, **tuoi).reason, Ma.PENDING_SCENARIO)
        self.assertIs(tam.bao_cao(4, **tuoi).ly_do, Ma.PENDING_SCENARIO)
        with self.assertRaises(ValueError):
            tam.ghi_hold(4, **tuoi)
        self.assertEqual(tam.lich_su_hold(), ())

    def test_mo_sai_bang_chung_khong_tien_moc(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        dau = self.du_lieu_mo(tam, self.han)
        khac = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        ns = dau["budget"]
        for ten in dau:
            self.assertFalse(tam.mo_cho(3, **{k: v for k, v in dau.items() if k != ten}).da_gan)
        for sai in (dict(budget=replace(ns, scope=khac.pham_vi)),
                     dict(budget=replace(ns, available_at=gia.at(10), valid_until=gia.at(10))),
                     dict(danh_muc=replace(dau["danh_muc"])), dict(cong_bo=gia.at(10)),
                     dict(costs=replace(dau["costs"], symbol="OTHER")),
                     dict(window=replace(dau["window"], start_at=gia.at(8))),
                     dict(exposure=replace(dau["exposure"], pending_clear=None)),
                     dict(risk_policy=None), dict(max_account_age=-mau.FRAME)):
            with self.subTest(truong=list(sai)):
                self.assertFalse(tam.mo_cho(3, **(dau | sai)).da_gan)
        tu_choi = tam.mo_cho(3, **(dau | dict(budget=replace(ns, available_risk_budget=Decimal(0)))))
        self.assertEqual(tu_choi.ly_do.value, "A63_REJECTED")
        self.assertIs(tam.mo_cho(4, **self.du_lieu_mo(tam, gia.at(10))).ly_do, Ma.MISSING_PREDECESSOR)
        self.assertEqual(tam.lich_su_hold(), ())
        self.assertIs(tam.kiem_tra(3, **self.tuoi(tam, self.han)).reason, Ma.ELIGIBLE)
        self.assertTrue(tam.mo_cho(3, **dau).da_gan)

    def test_mo_sau_hold_va_chan_nhanh_cu(self):
        bid, ask = gia.market(gia.BUY + ("1.1010",) * 3 + ("1.0950",), cutoff=gia.at(10))
        phien = self.phien_hold(replace(self.nguon, bars=bid.bars),
                               replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis))
        tam, cu = self.den_tam(phien), self.den_tam(phien)
        self.assertFalse(tam.mo_cho(3, **self.du_lieu_mo(tam, self.han)).da_gan)
        ghi = tam.ghi_hold(3, **self.tuoi(tam, self.han))
        self.assertFalse(cu.mo_cho(4, **self.du_lieu_mo(cu, gia.at(10))).da_gan)
        kq = tam.mo_cho(4, **self.du_lieu_mo(tam, gia.at(10)))
        self.assertTrue(kq.da_gan)
        self.assertEqual(kq.moc_sau, gia.at(10))
        self.assertEqual(tam.lich_su_hold(), (ghi,))

    def test_mo_tranh_chap_chi_mot_lan(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        phien = self.phien_hold(*self.nguon_hold("1.1000"))
        tam, khac = self.den_tam(phien), self.den_tam(phien)
        hen = Barrier(2, timeout=5)

        def thu(nhanh):
            dau = self.du_lieu_mo(nhanh, self.han)
            hen.wait()
            return nhanh.mo_cho(3, **dau)

        alias = tam.mo_cho
        with ThreadPoolExecutor(max_workers=2) as nhom:
            kq = list(nhom.map(thu, (tam, khac)))
        self.assertEqual(sum(k.da_gan for k in kq), 1)
        self.assertIs(alias(3, **self.du_lieu_mo(tam, self.han)).ly_do, Ma.PENDING_SCENARIO)

    def test_mo_tu_choi_khi_cong_chan_hoac_gia_den_muon(self):
        bid, ask = self.nguon_hold("1.1000")
        tam = self.den_tam(self.phien_hold(bid, ask))
        dau = self.du_lieu_mo(tam, self.han)
        cong = tam.kiem_tra(3, **self.tuoi(tam, self.han))
        tre = replace(ask.bars[8], available_at=gia.at(10))
        muon = self.den_tam(self.phien_hold(bid, replace(ask, bars=ask.bars[:8] + (tre,) + ask.bars[9:])))
        with patch("aiomql_engine.phien_replay.run_decision_pipeline", side_effect=AssertionError):
            for ma in (Ma.RISK_UNKNOWN, Ma.RISK_BREACH):
                chan = replace(cong, status=mau.pipeline.ResearchGateStatus.DEFER, reason=ma)
                with patch("aiomql_engine.autonomous_candidate_adapter.check_research_event", return_value=chan):
                    self.assertIs(tam.mo_cho(3, **dau).ly_do, ma)
            self.assertFalse(muon.mo_cho(3, **self.du_lieu_mo(muon, gia.at(10))).da_gan)
            self.assertFalse(tam.mo_cho(3, **dau, bao_cao=cong).da_gan)
        self.assertEqual(tam.lich_su_hold(), ())
        self.assertTrue(tam.mo_cho(3, **dau).da_gan)

    def test_mo_loi_sau_duyet_rui_ro_van_giu_buoc(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        dau = self.du_lieu_mo(tam, self.han)
        with patch("aiomql_engine.autonomous_decision_pipeline.build_autonomous_intent", return_value=None):
            self.assertIs(tam.mo_cho(3, **dau).ly_do, mau.pipeline.DecisionPipelineReason.INTENT_REJECTED)
        phi_thieu = replace(dau["costs"], commission=None)
        self.assertFalse(tam.mo_cho(3, **(dau | dict(costs=phi_thieu))).da_gan)
        with patch("aiomql_engine.phien_replay.gan_kich_ban_cho", side_effect=lambda goc, *a, **k: goc):
            self.assertEqual(tam.mo_cho(3, **dau).ly_do.value, "KHONG_GAN_DUOC")
        self.assertEqual(tam.lich_su_hold(), ())
        self.assertIs(tam.kiem_tra(3, **self.tuoi(tam, self.han)).reason, Ma.ELIGIBLE)
        self.assertTrue(tam.mo_cho(3, **dau).da_gan)

    def test_mo_mua_xet_muon_giu_moc_dong_va_gia_tai_luc_danh_gia(self):
        gia_nen = gia.BUY + ("1.0990", "1.0990", "1.1100", "1.2000")
        bid, ask = gia.market(gia_nen, cutoff=gia.at(10))
        phien = self.phien_hold(replace(self.nguon, bars=bid.bars),
                               replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis))
        tam = self.den_tam(phien)
        dau = self.du_lieu_mo(tam, gia.at(10))
        with patch("aiomql_engine.phien_replay.gan_kich_ban_cho", wraps=mau.pipeline.gan_kich_ban_cho) as gan:
            kq = tam.mo_cho(3, **dau)
        self.assertTrue(kq.da_gan, kq.ly_do)
        cho = gan.call_args.args[1]
        self.assertIs(cho.candidate.action, mau.pipeline.TradeAction.OPEN_LONG)
        self.assertEqual(cho.candidate.reference.reference_bar, ask.bars[8])
        self.assertEqual(cho.proposed_at, gia.at(10))
        lap = tam.mo_cho(4, **dau)
        self.assertFalse(lap.da_gan)
        self.assertIs(lap.ly_do, Ma.PENDING_SCENARIO)
        self.assertEqual((lap.chi_so, lap.moc_sau), (3, self.han))

    def test_mo_khong_doi_chinh_sach_ke_ca_bieu_dien(self):
        for muc in ("600", "400", "500.0"):
            with self.subTest(muc=muc):
                tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
                dau = self.du_lieu_mo(tam, self.han)
                khac = replace(dau["risk_policy"], max_trade_risk=Decimal(muc))
                kq = tam.mo_cho(3, **(dau | dict(risk_policy=khac)))
                self.assertFalse(kq.da_gan)
                self.assertEqual(kq.ly_do.value, "SAI_CHINH_SACH")
                self.assertIs(tam.kiem_tra(3, **self.tuoi(tam, self.han)).reason, Ma.ELIGIBLE)
                self.assertTrue(tam.mo_cho(3, **dau).da_gan)

    def test_chinh_sach_khong_the_doi_qua_nhanh_hay_tham_chieu_ngoai(self):
        phien = self.phien_hold(*self.nguon_hold("1.1000"))
        tam = self.den_tam(phien)
        goc = self.args["risk_policy"]
        ban_sao = replace(goc)
        self.args["risk_policy"] = replace(goc, max_trade_risk=Decimal("600"))
        cho = self.tao_cho(phien)
        with self.assertRaises(ValueError):
            phien.gan_cho(cho)
        object.__setattr__(goc, "max_trade_risk", Decimal("600"))
        dau = self.du_lieu_mo(tam, self.han)
        self.assertFalse(tam.mo_cho(3, **(dau | dict(risk_policy=goc))).da_gan)
        self.assertTrue(tam.mo_cho(3, **(dau | dict(risk_policy=ban_sao))).da_gan)

    def test_ban_sao_pending_cua_phien_xac_minh_lai_duoc(self):
        from copy import deepcopy
        from aiomql_engine.autonomous_state import AutonomousState
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        dau = self.du_lieu_mo(tam, self.han)
        ban_sao = []

        def sao_chep(gia_tri):
            ket_qua = deepcopy(gia_tri)
            if type(gia_tri) is AutonomousState and gia_tri.pending is not None:
                ban_sao.append(ket_qua)
            return ket_qua

        with patch("aiomql_engine.phien_replay.deepcopy", side_effect=sao_chep):
            self.assertTrue(tam.mo_cho(3, **dau).da_gan)
        sau, = ban_sao
        cho = sau.pending
        self.assertIsNot(sau.portfolio, dau["danh_muc"])
        self.assertIs(cho.candidate.portfolio_before, sau.portfolio)
        self.assertIs(cho.capture.account_state.exposure.snapshot, sau.portfolio)
        self.assertIs(cho.capture.account_state.budget.scope, sau.portfolio.scope)
        self.assertIs(cho.intent_result.risk_decision, cho.capture.assessment.risk_decision)
        self.assertIsNot(cho.capture.policy, dau["risk_policy"])
        object.__setattr__(dau["risk_policy"], "max_trade_risk", Decimal("600"))
        AutonomousState.__post_init__(sau)
        self.assertEqual(cho.capture.policy.max_trade_risk, Decimal("500"))

    def test_mo_dung_cau_hinh_rieng_cua_phien_va_ngan_sach_moi(self):
        self.args["risk_policy"] = replace(self.args["risk_policy"], max_trade_risk=Decimal("420.0"))
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        dau = self.du_lieu_mo(tam, self.han)
        dau["budget"] = replace(dau["budget"], available_risk_budget=Decimal("150"))
        dau["risk_policy"] = replace(dau["risk_policy"])
        self.assertTrue(tam.mo_cho(3, **dau).da_gan)

    def mo_de_xem(self, *, doi_ben=False):
        phien = self.phien_hold(*self.nguon_hold("1.1000"))
        tam, khac = self.den_tam(phien), self.den_tam(phien)
        dau = self.du_lieu_mo(tam, self.han)
        self.nen.now = self.han
        self.nen.frame = mau.FRAME / 4
        phi = self.nen.costs
        if doi_ben:
            phi = replace(phi, price_model=self.nen.api.ExecutionPriceModel.OPPOSITE_SIDE_SPREAD,
                          spread=Decimal("0.0002"))
        self.assertTrue(tam.mo_cho(3, **(dau | dict(costs=phi))).da_gan)
        return tam, khac

    def test_xem_dung_han_va_lap_lai_khong_ghi_so(self):
        from dataclasses import fields
        tam, _ = self.mo_de_xem()
        han = gia.at(10)
        chuoi = self.nen.series(("1.1000", "1.0990"), basis=khop.PriceBasis.BID,
                                available={1: han})
        tam.gan_nguon_khop(chuoi)
        object.__setattr__(chuoi.bars[1], "available_at", han + mau.TICK)
        with ExitStack() as chan:
            for ham in ("simulated_portfolio.account_portfolio", "post_fill_risk.assess_post_fill_risk",
                        "quyet_toan_mo_phong.assess_post_fill_risk", "khop_kich_ban_cho.chieu_danh_muc",
                        "phien_replay.run_decision_pipeline", "phien_replay.gan_kich_ban_cho"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            goi = chan.enter_context(patch("aiomql_engine.simulated_fills.simulate_fill",
                                          wraps=self.nen.api.simulate_fill))
            som = tam.xem_khop(luc=han - mau.TICK)
            self.assertEqual(som.trang_thai, "CHUA_DEN_HAN")
            goi.assert_not_called()
            kq = tam.xem_khop(luc=han)
            self.assertIs(kq.trang_thai, self.nen.api.FillStatus.FILLED)
            self.assertIs(kq.ly_do, self.nen.api.FillReason.NEXT_ELIGIBLE_OPEN)
            self.assertEqual(kq.han, han)
            self.assertEqual([f.name for f in fields(kq)], ["trang_thai", "ly_do", "han"])
            with self.assertRaises(FrozenInstanceError):
                kq.han = self.han
            self.assertEqual(tam.xem_khop(luc=han + mau.TICK), kq)
            self.assertEqual(goi.call_count, 2)
            truoc, sau = goi.call_args_list
            self.assertIs(truoc.args[0], sau.args[0])
            for ten in ("window", "costs"):
                self.assertIs(truoc.kwargs[ten], sau.kwargs[ten])
        self.assertEqual(tam.lich_su_hold(), ())
        self.assertIs(tam.kiem_tra(4, **self.tuoi(tam, han)).reason, Ma.PENDING_SCENARIO)

    def test_xem_khong_thay_nen_dau_tien_cong_bo_muon(self):
        tam, _ = self.mo_de_xem()
        han = gia.at(10)
        # Nến thứ hai mở sau khi nến đầu đã đóng nhưng công bố sớm hơn.
        chuoi = self.nen.series(("1.0990", "1.0980"), offsets=(1, 2), basis=khop.PriceBasis.BID,
                                available={0: han + mau.TICK})
        self.assertLess(chuoi.bars[1].available_at, han)
        tam.gan_nguon_khop(chuoi)
        kq = tam.xem_khop(luc=han)
        self.assertIs(kq.trang_thai, self.nen.api.FillStatus.NO_FILL)
        self.assertIs(kq.ly_do, self.nen.api.FillReason.EVIDENCE_UNAVAILABLE)
        self.assertEqual(tam.xem_khop(luc=gia.at(11)), kq)

    def test_gan_nguon_mot_lan_dung_nhanh_va_mo_hinh_doi_ben(self):
        tam, khac = self.mo_de_xem(doi_ben=True)
        han = gia.at(10)
        self.assertEqual(tam.xem_khop(luc=han).trang_thai, "THIEU_NGUON")
        chuoi = self.nen.series(("1.0990",), offsets=(1,))
        hong = replace(chuoi)
        object.__setattr__(hong, "bars", chuoi.bars * 2)
        for sai in (None, hong, self.nen.series(symbol="GBPUSD"), self.nen.series(basis=khop.PriceBasis.BID)):
            with self.assertRaises(ValueError):
                tam.gan_nguon_khop(sai)
        with self.assertRaises(ValueError):
            khac.gan_nguon_khop(chuoi)
        alias = tam.gan_nguon_khop
        alias(chuoi)
        for gan in (alias, tam.gan_nguon_khop, khac.gan_nguon_khop):
            with self.assertRaises(ValueError):
                gan(self.nen.series(("1.2000",), offsets=(1,)))
        self.assertIs(tam.xem_khop(luc=han).trang_thai, self.nen.api.FillStatus.FILLED)

    def test_xem_thieu_pending_sai_thoi_gian_va_thieu_nen(self):
        tam = self.den_tam(self.phien_hold(*self.nguon_hold("1.1000")))
        trong = self.nen.series((), basis=khop.PriceBasis.BID)
        with self.assertRaises(ValueError):
            tam.gan_nguon_khop(trong)
        with self.assertRaises(ValueError):
            tam.xem_khop(luc=gia.at(10))
        self.assertTrue(tam.mo_cho(3, **self.du_lieu_mo(tam, self.han)).da_gan)
        tam.gan_nguon_khop(trong)
        for sai in (None, self.han.replace(tzinfo=None), self.han - mau.TICK):
            with self.assertRaises(ValueError):
                tam.xem_khop(luc=sai)
        self.assertIs(tam.xem_khop(luc=gia.at(10)).ly_do, self.nen.api.FillReason.NO_ELIGIBLE_BAR)

    def test_tranh_gan_nguon_giu_dung_mot_ban_va_khong_thay_ket_qua(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        tam, khac = self.mo_de_xem()
        chuoi = self.nen.series(("1.2000",), offsets=(1,), basis=khop.PriceBasis.BID)
        hen = Barrier(2, timeout=5)

        def gan(ham):
            hen.wait()
            try:
                ham(chuoi)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as nhom:
            self.assertEqual(sum(nhom.map(gan, (tam.gan_nguon_khop, tam.gan_nguon_khop))), 1)
        with self.assertRaises(ValueError):
            khac.xem_khop(luc=gia.at(10))
        kq = tam.xem_khop(luc=gia.at(10))
        self.assertIs(kq.trang_thai, self.nen.api.FillStatus.NO_FILL)
        self.assertIs(kq.ly_do, self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
        self.assertIs(tam.mo_cho(3).ly_do, Ma.PENDING_SCENARIO)
        self.assertEqual(tam.xem_khop(luc=gia.at(11)), kq)

    def dau_vao_chot(self, tam):
        from aiomql_engine.post_fill_risk import PostFillRiskLimits
        han = gia.at(10)
        return dict(luc=han, quan_sat=han, cong_bo=han, gia_dinh_gia=None,
                    cong_bo_cong_cu=tam.pham_vi.instrument.observed_at, tuoi_gia_toi_da=mau.FRAME,
                    gioi_han=PostFillRiskLimits(scope=tam.pham_vi, max_total_risk=Decimal("500"),
                                               max_opening_risk=Decimal("500"), observed_at=han,
                                               available_at=han, valid_until=gia.at(12)),
                    xac_nhan_het_cho=True, nguon_phoi_nhiem="synthetic exposure")

    def nguon_chot(self, gia_mo="1.1002"):
        # Hai nến 15 giây liền kề và một nến hoàn toàn sau hạn.
        return self.nen.series(("1.1000", gia_mo, "2.0000"), offsets=(0, 1, 5), basis=khop.PriceBasis.BID)

    def test_chot_tre_khong_can_xem_truoc_va_khoa_moi_nhanh(self):
        from aiomql_engine.quyet_toan_mo_phong import quyet_toan, LyDo
        tam, cu = self.mo_de_xem()
        chuoi = self.nguon_chot()
        tam.gan_nguon_khop(chuoi)
        han = gia.at(10)
        dau = self.dau_vao_chot(tam) | dict(quan_sat=han + mau.TICK, cong_bo=han + 2*mau.TICK,
                                          luc=han + 3*mau.TICK)
        ket_qua = []

        def tinh(*args, **kwargs):
            kq = quyet_toan(*args, **kwargs)
            ket_qua.append(kq)
            return kq

        with patch("aiomql_engine.phien_replay.quyet_toan", side_effect=tinh) as goi:
            self.assertIs(cu.chot_khop(**dau).ly_do, LyDo.KHONG_CO_CHO)
            bien_nhan = tam.chot_khop(**dau)
            self.assertIs(tam.chot_khop(**dau).ly_do, LyDo.KHONG_CO_CHO)
            goi.assert_called_once()
        truoc = goi.call_args.args[0]
        sau = ket_qua[0].trang_thai
        self.assertIs(bien_nhan.ly_do, LyDo.DA_GHI_NHAN)
        self.assertIs(bien_nhan.suc_khoe, RiskHealth.UNKNOWN)
        self.assertEqual(sau.last_settled_horizon, han)
        self.assertEqual(sau.portfolio.as_of, han)
        self.assertEqual((sau.portfolio_observed_at, sau.portfolio_available_at, sau.as_of),
                         (dau["quan_sat"], dau["cong_bo"], dau["luc"]))
        self.assertEqual(sau.latest_considered_close_at, self.han)
        self.assertEqual(sau.lich_su_khong_khop, truoc.lich_su_khong_khop)
        self.assertIsNone(sau.pending)
        giao_dich, = sau.processed_fills
        self.assertIs(giao_dich.outcome.intent, truoc.pending.intent)
        self.assertIs(giao_dich.outcome.costs, truoc.pending.costs)
        self.assertEqual(giao_dich.outcome.fill.source_open_price, Decimal("1.1002"))
        self.assertEqual(sau.portfolio.charged_fees, Decimal("1.25"))
        self.assertEqual(sau.portfolio.balance, truoc.portfolio.balance - Decimal("1.25"))
        for nhanh in (tam, cu):
            self.assertIs(nhanh.mo_cho(3).ly_do, Ma.RISK_UNKNOWN)
            self.assertIs(nhanh.bao_cao(4).ly_do, Ma.RISK_UNKNOWN)
            self.assertIs(nhanh.kiem_tra(4, **self.tuoi(nhanh, han)).reason, Ma.RISK_UNKNOWN)
            with self.assertRaises(ValueError):
                nhanh.ghi_hold(4, **self.tuoi(nhanh, han))
            with self.assertRaises(ValueError):
                nhanh.gan_nguon_khop(chuoi)
            with self.assertRaises(ValueError):
                nhanh.xem_khop(luc=han)

    def test_chot_tu_choi_nguon_thieu_khoang_hoac_nen_truoc_tre(self):
        for cach in ("thieu", "ho", "tre"):
            tam, _ = self.mo_de_xem()
            chuoi = self.nguon_chot()
            a, b, c = chuoi.bars
            if cach == "thieu":
                doan = (b, c)
            elif cach == "ho":
                doan = (a, replace(b, open_at=b.close_at, close_at=b.close_at + self.nen.frame,
                                   available_at=b.close_at + self.nen.frame), c)
            else:
                doan = (replace(a, available_at=gia.at(11)), b, c)
            tam.gan_nguon_khop(replace(chuoi, bars=doan))
            xem = tam.xem_khop(luc=gia.at(10))
            self.assertIs(xem.trang_thai, self.nen.api.FillStatus.FILLED)
            with patch("aiomql_engine.simulated_portfolio.account_portfolio", side_effect=AssertionError):
                self.assertEqual(tam.chot_khop(**self.dau_vao_chot(tam)).ly_do.value, "THIEU_BAO_PHU")
            self.assertIs(tam.mo_cho(3).ly_do, Ma.PENDING_SCENARIO)

    def test_chot_chua_den_han_va_du_lieu_sai_giu_pending(self):
        from aiomql_engine.simulated_portfolio import ValuationMark
        tam, cu = self.mo_de_xem()
        dau = self.dau_vao_chot(tam)
        han = dau["luc"]
        self.assertEqual(tam.chot_khop(**dau).ly_do.value, "THIEU_NGUON")
        tam.gan_nguon_khop(self.nguon_chot())
        xem = tam.xem_khop(luc=han)
        gia_tre = ValuationMark(symbol="EURUSD", price_basis=khop.PriceBasis.ASK, price=Decimal("1.1001"),
                                 observed_at=han, available_at=han + mau.TICK, provenance="synthetic")
        with patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=AssertionError), patch(
            "aiomql_engine.simulated_portfolio.account_portfolio", side_effect=AssertionError
        ):
            som = tam.chot_khop(**(dau | dict(luc=han - mau.TICK)))
            self.assertEqual(som.ly_do.value, "CHUA_DEN_HAN")
            for sai in (dict(luc=han.replace(tzinfo=None)), dict(quan_sat=han - mau.TICK),
                         dict(cong_bo=han + mau.TICK), dict(gia_dinh_gia=gia_tre),
                         dict(gioi_han=replace(dau["gioi_han"], scope=cu.pham_vi)),
                         dict(nguon_phoi_nhiem=""), dict(xac_nhan_het_cho=1)):
                with self.subTest(truong=list(sai)):
                    self.assertNotEqual(tam.chot_khop(**(dau | sai)).ly_do.value, "DA_GHI_NHAN")
            for them in (dict(xem=xem), dict(chuoi=self.nguon_chot()), dict(goc=None)):
                with self.assertRaises(TypeError):
                    tam.chot_khop(**dau, **them)
        self.assertEqual(tam.xem_khop(luc=han), xem)
        self.assertEqual(tam.chot_khop(**dau).ly_do.value, "DA_GHI_NHAN")

    def test_chot_khong_bo_qua_nen_muon_hoac_no_fill(self):
        for tre in (True, False):
            tam, _ = self.mo_de_xem()
            han = gia.at(10)
            chuoi = self.nen.series(("1.1000", "1.1002" if tre else "1.2000", "1.0990"),
                                    basis=khop.PriceBasis.BID, available={1: han + mau.TICK} if tre else {})
            tam.gan_nguon_khop(chuoi)
            dau = self.dau_vao_chot(tam) | dict(luc=gia.at(11))
            with patch("aiomql_engine.simulated_portfolio.account_portfolio", side_effect=AssertionError):
                kq = tam.chot_khop(**dau)
            ma = self.nen.api.FillReason
            self.assertIs(kq.ly_do, ma.EVIDENCE_UNAVAILABLE if tre else ma.PRICE_IMPROVEMENT_UNSUPPORTED)
            self.assertIs(tam.mo_cho(3).ly_do, Ma.PENDING_SCENARIO)
            self.assertEqual(tam.lich_su_hold(), ())

    def test_chot_dong_thoi_tinh_lai_va_giu_breach(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from aiomql_engine import quyet_toan_mo_phong as qt
        tam, _ = self.mo_de_xem()
        tam.gan_nguon_khop(self.nguon_chot("1.0990"))
        dau = self.dau_vao_chot(tam)
        tam.xem_khop(luc=gia.at(10))
        hen = Barrier(2, timeout=5)
        alias = tam.chot_khop

        def thu(ham):
            hen.wait()
            return ham(**dau)

        with patch("aiomql_engine.simulated_fills.simulate_fill", wraps=self.nen.api.simulate_fill) as a65, patch(
            "aiomql_engine.simulated_portfolio.account_portfolio", wraps=account_portfolio
        ) as a66, patch.object(qt, "assess_post_fill_risk", wraps=qt.assess_post_fill_risk) as a77:
            with ThreadPoolExecutor(max_workers=2) as nhom:
                kq = list(nhom.map(thu, (alias, tam.chot_khop)))
            for ham in (a65, a66, a77):
                ham.assert_called_once()
        self.assertCountEqual([k.ly_do for k in kq], [qt.LyDo.DA_GHI_NHAN, qt.LyDo.KHONG_CO_CHO])
        self.assertIs(tam.mo_cho(4).ly_do, Ma.RISK_BREACH)
        self.assertEqual(len(a77.call_args.kwargs["snapshot"].processed_fills), 1)

    def test_chot_gia_cu_hoac_trong_gioi_han_deu_khong_cap_known(self):
        from aiomql_engine.post_fill_risk import PostFillRiskStatus
        from aiomql_engine.simulated_portfolio import ValuationMark
        han = gia.at(10)
        for luc_gia, du_kien in ((han, PostFillRiskStatus.WITHIN_DECLARED_MODEL),
                                 (han - mau.TICK, PostFillRiskStatus.UNKNOWN)):
            tam, _ = self.mo_de_xem()
            tam.gan_nguon_khop(self.nguon_chot())
            gia_mark = ValuationMark(symbol="EURUSD", price_basis=khop.PriceBasis.ASK,
                                     price=Decimal("1.1001"), observed_at=luc_gia,
                                     available_at=han, provenance="synthetic mark")
            dau = self.dau_vao_chot(tam) | dict(gia_dinh_gia=gia_mark, tuoi_gia_toi_da=mau.TICK * 0)
            kq = tam.chot_khop(**dau)
            self.assertIs(kq.rui_ro, du_kien)
            self.assertIs(kq.suc_khoe, RiskHealth.UNKNOWN)
            self.assertIs(tam.mo_cho(4).ly_do, Ma.RISK_UNKNOWN)

    def test_chot_ho_tro_de_xuat_giua_nen_va_cam_tai_tao_cho(self):
        phien = self.phien_hold(*self.nguon_hold("1.1000"))
        cho = self.tao_cho(phien)
        dang = phien.gan_cho(cho)
        sau = dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu")
        tam = sau.ghi_dau(1).ghi_dau(2)
        self.assertTrue(tam.mo_cho(3, **self.du_lieu_mo(tam, self.han)).da_gan)
        self.nen.now = self.han - mau.TICK
        self.nen.frame = mau.FRAME / 4
        tam.gan_nguon_khop(self.nguon_chot())
        self.assertEqual(tam.chot_khop(**self.dau_vao_chot(tam)).ly_do.value, "DA_GHI_NHAN")
        with self.assertRaises(ValueError):
            phien.gan_cho(cho)
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Đối chiếu")
        with self.assertRaises(ValueError):
            sau.ghi_dau(1)

    def test_ket_thuc_mo_giu_lich_su_danh_muc_va_khoa_phien(self):
        from aiomql_engine.khop_kich_ban_cho import ket_thuc_khong_khop
        tam, cu = self.mo_de_xem()
        chuoi = self.nguon_chot("1.2000")
        tam.gan_nguon_khop(chuoi)
        luc = gia.at(11)
        dong = tam.ket_thuc_mo
        da_dong = []

        def luu(*args, **kwargs):
            sau = ket_thuc_khong_khop(*args, **kwargs)
            da_dong.append(sau)
            return sau

        with ExitStack() as chan:
            for ham in ("simulated_portfolio.account_portfolio", "phien_replay.quyet_toan",
                        "phien_replay.run_decision_pipeline", "phien_replay.gan_kich_ban_cho"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            goi = chan.enter_context(patch("aiomql_engine.phien_replay.ket_thuc_khong_khop", side_effect=luu))
            self.assertIs(dong(luc=luc, ly_do="Đã kiểm tra"), self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
            for ham in (dong, tam.ket_thuc_mo, cu.ket_thuc_mo):
                with self.assertRaises(ValueError):
                    ham(luc=luc, ly_do="Lặp")
            goi.assert_called_once()
        truoc, nguon = goi.call_args.args
        self.assertIsNot(nguon, chuoi)
        sau, = da_dong
        self.assertIsNone(sau.pending)
        self.assertEqual(sau.lich_su_khong_khop[:-1], truoc.lich_su_khong_khop)
        self.assertEqual(len(sau.lich_su_khong_khop), 2)
        dau = sau.lich_su_khong_khop[-1]
        self.assertIs(dau.cho, truoc.pending)
        self.assertEqual((dau.luc, dau.ly_do), (luc, "Đã kiểm tra"))
        self.assertEqual(dau.bang_chung.bars, chuoi.bars[:2])
        self.assertIs(sau.portfolio, truoc.portfolio)
        self.assertEqual(sau.processed_fills, ())
        self.assertEqual(sau.portfolio.charged_fees, Decimal(0))
        self.assertIs(sau.risk_health, truoc.risk_health)
        self.assertEqual(sau.last_settled_horizon, truoc.last_settled_horizon)
        self.assertEqual(sau.latest_considered_close_at, self.han)
        for nhanh in (tam, cu):
            kq = nhanh.mo_cho(4)
            self.assertEqual(kq.ly_do.value, "DA_KET_THUC_KHONG_KHOP")
            self.assertEqual((kq.chi_so, kq.moc_sau), (3, self.han))
            self.assertIs(nhanh.bao_cao(4).ly_do, kq.ly_do)
            with self.assertRaises(ValueError):
                nhanh.kiem_tra(4, **self.tuoi(nhanh, gia.at(10)))
            with self.assertRaises(ValueError):
                nhanh.ghi_hold(4, **self.tuoi(nhanh, gia.at(10)))
            with self.assertRaises(ValueError):
                nhanh.gan_nguon_khop(chuoi)
            self.assertEqual(nhanh.chot_khop(**self.dau_vao_chot(tam)).ly_do.value, "KHONG_CO_CHO")

    def test_ket_thuc_mo_can_dung_nhanh_nguon_ly_do_va_han(self):
        tam, cu = self.mo_de_xem()
        han = gia.at(10)
        with self.assertRaises(ValueError):
            tam.ket_thuc_mo(luc=han, ly_do="Chưa gắn nguồn")
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        with self.assertRaises(TypeError):
            tam.ket_thuc_mo(luc=han, ly_do="Thay", chuoi=self.nguon_chot())
        for nhanh, luc, ly_do in ((cu, han, "Sai nhánh"), (tam, han - mau.TICK, "Sớm"),
                                   (tam, han.replace(tzinfo=None), "Sai múi giờ"),
                                   (tam, han, "  "), (tam, han, None)):
            with self.assertRaises(ValueError):
                nhanh.ket_thuc_mo(luc=luc, ly_do=ly_do)
            self.assertIs(tam.mo_cho(3).ly_do, Ma.PENDING_SCENARIO)
        self.assertIs(tam.ket_thuc_mo(luc=han, ly_do="Đúng hạn"),
                      self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)

    def test_ket_thuc_mo_tu_choi_thieu_nen_tre_ho_va_ly_do_khac(self):
        han = gia.at(10)
        for loai in ("trong", "thieu", "ho", "truoc_tre", "sau_tre", "gia_sai", "khop"):
            with self.subTest(loai=loai):
                tam, _ = self.mo_de_xem()
                chuoi = self.nguon_chot("1.2000")
                a, b, _ = chuoi.bars
                tre = han + mau.TICK
                doan = {"trong": (), "thieu": (b,), "ho": (a, replace(b, open_at=b.close_at,
                        close_at=b.close_at + self.nen.frame, available_at=b.close_at + self.nen.frame)),
                        "truoc_tre": (replace(a, available_at=tre), b),
                        "sau_tre": (a, replace(b, available_at=tre)),
                        "gia_sai": (a, replace(b, open=Decimal(0), low=Decimal(0))),
                        "khop": self.nguon_chot().bars}[loai]
                tam.gan_nguon_khop(replace(chuoi, bars=doan))
                with self.assertRaises(ValueError):
                    tam.ket_thuc_mo(luc=tre, ly_do="Đối chiếu")
                self.assertIs(tam.mo_cho(3).ly_do, Ma.PENDING_SCENARIO)
                self.assertEqual(tam.lich_su_hold(), ())

    def test_ket_thuc_mo_tranh_chap_quyet_toan_va_goi_lap(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from aiomql_engine.quyet_toan_mo_phong import LyDo

        for khop_that in (True, False):
            tam, _ = self.mo_de_xem()
            tam.gan_nguon_khop(self.nguon_chot("1.1002" if khop_that else "1.2000"))
            hen = Barrier(3, timeout=5)
            dong = tam.ket_thuc_mo

            def thu(ham):
                hen.wait()
                if ham is None:
                    return tam.chot_khop(**self.dau_vao_chot(tam)).ly_do
                try:
                    return ham(luc=gia.at(10), ly_do="Đã đối chiếu")
                except ValueError:
                    return None

            with ThreadPoolExecutor(max_workers=3) as nhom:
                a, b, chot = nhom.map(thu, (dong, tam.ket_thuc_mo, None))
            if khop_that:
                self.assertEqual((a, b, chot), (None, None, LyDo.DA_GHI_NHAN))
            else:
                ma = self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED
                self.assertCountEqual((a, b), (ma, None))
                self.assertIn(chot, (LyDo.KHONG_CO_CHO, ma))
            self.assertIs(tam.chot_khop(**self.dau_vao_chot(tam)).ly_do, LyDo.KHONG_CO_CHO)

    def test_ket_thuc_mo_sau_hold_giu_moc_va_chan_tai_tao(self):
        bid, ask = gia.market(gia.BUY + ("1.1010",) * 3 + ("1.0950",), cutoff=gia.at(10))
        phien = self.phien_hold(replace(self.nguon, bars=bid.bars),
                               replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis))
        cho = self.tao_cho(phien)
        dang = phien.gan_cho(cho)
        cu = dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Lần đầu")
        tam = cu.ghi_dau(1).ghi_dau(2)
        dau_hold = tam.ghi_hold(3, **self.tuoi(tam, self.han))
        self.nen.now = gia.at(10)
        self.nen.frame = mau.FRAME / 4
        dau = self.du_lieu_mo(tam, gia.at(10)) | dict(costs=self.nen.costs)
        self.assertTrue(tam.mo_cho(4, **dau).da_gan)
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        tam.ket_thuc_mo(luc=gia.at(11), ly_do="Đã kiểm tra sau HOLD")
        self.assertEqual(tam.lich_su_hold(), (dau_hold,))
        lap = tam.mo_cho(4, **dau)
        self.assertFalse(lap.da_gan)
        self.assertEqual((lap.chi_so, lap.moc_sau), (4, gia.at(10)))
        with self.assertRaises(ValueError):
            phien.gan_cho(cho)
        with self.assertRaises(ValueError):
            dang.ket_thuc(cho, self.chuoi, luc=self.han, ly_do="Lặp")
        with self.assertRaises(ValueError):
            cu.ghi_dau(1)

    def test_loi_doc_ly_do_q05_van_giu_pending(self):
        tam, _ = self.mo_de_xem()
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        luc = gia.at(10)

        class DauLoi:
            @property
            def ly_do_a65(self):
                raise ValueError("Không đọc được lý do A65")

        class KetQuaLoi:
            processed_fills = ()
            pending = None
            lich_su_khong_khop = (DauLoi(),)

        with patch("aiomql_engine.phien_replay.ket_thuc_khong_khop", return_value=KetQuaLoi()):
            with self.assertRaisesRegex(ValueError, "Không đọc được"):
                tam.ket_thuc_mo(luc=luc, ly_do="Đối chiếu")
        self.assertIs(tam.bao_cao(4).ly_do, Ma.PENDING_SCENARIO)
        self.assertIs(tam.ket_thuc_mo(luc=luc, ly_do="Đã xác minh"),
                      self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
        self.assertEqual(tam.bao_cao(4).ly_do.value, "DA_KET_THUC_KHONG_KHOP")

    def test_filled_sau_no_fill_cu_lay_dung_ly_do_khoa(self):
        from aiomql_engine.quyet_toan_mo_phong import quyet_toan, LyDo
        for gia_mo, ma in (("1.1002", Ma.RISK_UNKNOWN), ("1.0990", Ma.RISK_BREACH)):
            tam, cu = self.mo_de_xem()
            tam.gan_nguon_khop(self.nguon_chot(gia_mo))
            with patch("aiomql_engine.phien_replay.quyet_toan", wraps=quyet_toan) as goi:
                kq = tam.chot_khop(**self.dau_vao_chot(tam))
            self.assertIs(kq.ly_do, LyDo.DA_GHI_NHAN)
            self.assertEqual(len(goi.call_args.args[0].lich_su_khong_khop), 1)
            for nhanh in (tam, cu):
                self.assertIs(nhanh.bao_cao(4).ly_do, ma)
                self.assertIs(nhanh.mo_cho(4).ly_do, ma)
                self.assertIs(nhanh.kiem_tra(4, **self.tuoi(nhanh, gia.at(10))).reason, ma)
                with self.assertRaises(ValueError):
                    nhanh.ket_thuc_mo(luc=gia.at(10), ly_do="Đã khớp")

    def test_chay_lai_tu_replay_den_ket_thuc_khong_phu_thuoc_nen_sau_han(self):
        from aiomql_engine.quyet_toan_mo_phong import LyDo
        from aiomql_engine.simulated_fills import FillReason, FillStatus

        luc_mo, han = gia.at(10), gia.at(11)
        bid, ask = gia.market(gia.BUY + ("1.1010",) * 3 + ("1.0950",), cutoff=luc_mo)
        mua = replace(self.nguon, bars=bid.bars)
        ban = replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis)
        self.nen.now = luc_mo
        self.nen.frame = mau.FRAME / 4

        def chay(nguon, trang_thai):
            tam = self.den_tam(self.phien_hold(mua, ban))
            ghi = tam.ghi_hold(3, **self.tuoi(tam, self.han))
            dau = self.du_lieu_mo(tam, luc_mo) | dict(costs=self.nen.costs)
            mo = tam.mo_cho(4, **dau)
            self.assertTrue(mo.da_gan)
            self.assertEqual([(d.chi_so, d.moc_sau) for d in (*tam.lich_su, ghi, mo)],
                             [(i, gia.at(i + 6)) for i in range(1, 5)])
            tam.gan_nguon_khop(nguon)
            xem = tam.xem_khop(luc=han)
            self.assertEqual((xem.trang_thai, xem.han), (trang_thai, han))
            if trang_thai is FillStatus.FILLED:
                tham_so = self.dau_vao_chot(tam) | dict(luc=han, quan_sat=han, cong_bo=han)
                chot = tam.chot_khop(**tham_so)
                self.assertEqual((chot.ly_do, chot.han), (LyDo.DA_GHI_NHAN, han))
            else:
                chot = tam.ket_thuc_mo(luc=han, ly_do="Đã đối chiếu tại hạn")
                self.assertIs(chot, FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)
            return tam.lich_su, tam.lich_su_hold(), mo, xem, chot, tam.bao_cao(4)

        for gia_mo, trang_thai in (("1.0950", FillStatus.FILLED), ("1.2000", FillStatus.NO_FILL)):
            with self.subTest(trang_thai=trang_thai):
                nguon = self.nguon_chot(gia_mo)
                goc = chay(nguon, trang_thai)
                self.assertEqual(chay(nguon, trang_thai), goc)
                # Chỉ đổi giá nến cuối, công bố sau hạn của OPEN.
                cuoi = nguon.bars[-1]
                self.assertGreater(cuoi.available_at, han)
                gia_moi = Decimal("0.9000")
                moi = replace(cuoi, open=gia_moi, high=gia_moi, low=gia_moi, close=gia_moi)
                doi = replace(nguon, bars=nguon.bars[:-1] + (moi,))
                self.assertEqual(chay(doi, trang_thai), goc)

    def test_dot_lien_ke_cong_bo_sau_q05_van_bi_khoa(self):
        from aiomql_engine.dot_cong_bo import ghi_dot_cong_bo
        from aiomql_engine.phien_replay import LyDoMo, TrangThaiBuoc

        han = gia.at(10)
        cong_bo = han + mau.TICK
        self.tham_so["as_of"] = cong_bo

        # Nến đóng phút 10 đến muộn một nhịp. Nến phút 11 nằm ngoài cutoff.
        def tre_mot_nhip(nguon):
            nen = replace(nguon.bars[9], available_at=cong_bo)
            return replace(nguon, bars=nguon.bars[:9] + (nen,) + nguon.bars[10:])

        bid, ask = map(tre_mot_nhip, self.nguon_hold("1.1000"))
        phien = self.phien_hold(bid, ask)
        tam, cu = self.den_tam(phien), self.den_tam(phien)
        self.nen.now = self.han
        self.nen.frame = mau.FRAME / 4
        dau = self.du_lieu_mo(tam, self.han) | dict(costs=self.nen.costs)
        mo = tam.mo_cho(3, **dau)
        self.assertTrue(mo.da_gan)
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        self.assertEqual(tam.xem_khop(luc=han).han, han)
        ma = tam.ket_thuc_mo(luc=han, ly_do="Đã đối chiếu tại hạn")
        self.assertIs(ma, self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)

        i = mo.chi_so + 1
        for nguon in (bid, ask):
            truoc = ghi_dot_cong_bo(nguon, start_at=self.goc.as_of, as_of=han)
            sau = ghi_dot_cong_bo(nguon, start_at=self.goc.as_of, as_of=cong_bo)
            self.assertEqual(len(truoc), i)
            self.assertEqual(truoc[-1].moc_moi_nhat, mo.moc_sau)
            self.assertEqual(sau[:-1], truoc)
            self.assertEqual((sau[i].luc, sau[i].cac_moc_dong), (cong_bo, (han,)))

        for nhanh in (tam, cu):
            du_lieu = self.tuoi(nhanh, cong_bo)
            bao_cao = nhanh.bao_cao(i, **du_lieu)
            self.assertIs(bao_cao.trang_thai, TrangThaiBuoc.BI_CHAN)
            self.assertIs(bao_cao.ly_do, LyDoMo.DA_KET_THUC_KHONG_KHOP)
            with self.assertRaises(ValueError):
                nhanh.kiem_tra(i, **du_lieu)
            self.assertEqual(nhanh.bao_cao(i, **du_lieu), bao_cao)

    def cho_tiep_noi(self, *, bo_bid=False, bo_ask=False, tre_ask=False, cheo=False, gia_ke=None):
        han = gia.at(10)
        self.tham_so["as_of"] = gia.at(11)
        self.args["entry_policy"] = replace(self.args["entry_policy"], max_bar_delay=mau.TICK)
        bid, ask = self.nguon_hold("1.1000")

        def sua(nguon, bo, tre, gia_cheo):
            nen = nguon.bars[9]
            if gia_ke is not None:
                nen = replace(nen, open=gia_ke, high=gia_ke, low=gia_ke, close=gia_ke)
            if bo:
                return replace(nguon, bars=nguon.bars[:9] + nguon.bars[10:])
            if gia_cheo:
                nen = replace(nen, low=Decimal("1.09"), close=Decimal("1.09"))
            nen = replace(nen, available_at=han + (2 if tre else 1) * mau.TICK)
            return replace(nguon, bars=nguon.bars[:9] + (nen,) + nguon.bars[10:])

        phien = self.phien_hold(sua(bid, bo_bid, False, False), sua(ask, bo_ask, tre_ask, cheo))
        tam, cu = self.den_tam(phien), self.den_tam(phien)
        self.nen.now = self.han
        self.nen.frame = mau.FRAME / 4
        dau = self.du_lieu_mo(tam, self.han) | dict(costs=self.nen.costs)
        self.assertTrue(tam.mo_cho(3, **dau).da_gan)
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        tam.ket_thuc_mo(luc=han, ly_do="Đã đối chiếu")
        return tam, cu

    def test_tiep_noi_dung_luc_giu_khoa_va_chi_thu_cong(self):
        from aiomql_engine.phien_replay import LyDoMo
        from aiomql_engine.autonomous_research_gate import check_research_event

        from aiomql_engine.khop_kich_ban_cho import ket_thuc_khong_khop

        da_dong = []

        def luu(*args, **kwargs):
            sau = ket_thuc_khong_khop(*args, **kwargs)
            da_dong.append(sau)
            return sau

        with patch("aiomql_engine.phien_replay.ket_thuc_khong_khop", side_effect=luu):
            tam, cu = self.cho_tiep_noi()
        goc = da_dong[-1]
        han = gia.at(10)
        luc = han + mau.TICK
        with self.chan_nghiep_vu(), patch("aiomql_engine.phien_replay.check_research_event",
                                         side_effect=AssertionError), patch(
                "aiomql_engine.phien_replay.run_decision_pipeline", side_effect=AssertionError):
            for nhanh, moc in ((tam, han), (tam, luc.replace(tzinfo=None)),
                               (cu, luc), (tam, gia.at(12))):
                with self.assertRaises(ValueError):
                    nhanh.tiep_noi(luc=moc)
            moi = tam.tiep_noi(luc=luc)
        self.assertEqual((moi.chi_so, moi.moc), (3, self.han))
        for nhanh in (tam, cu):
            with self.assertRaises(ValueError):
                nhanh.tiep_noi(luc=luc)
            self.assertIs(nhanh.bao_cao(4).ly_do, LyDoMo.DA_KET_THUC_KHONG_KHOP)
            with self.assertRaises(ValueError):
                nhanh.ghi_hold(4, **self.tuoi(nhanh, luc))
        for i, dau in ((3, self.tuoi(moi, luc)), (5, self.tuoi(moi, luc)),
                       (4, self.tuoi(moi, han)), (4, self.tuoi(cu, luc))):
            with self.assertRaises(ValueError):
                moi.kiem_tra(i, **dau)
        with patch("aiomql_engine.phien_replay.check_research_event", wraps=check_research_event) as cong:
            self.assertIs(moi.kiem_tra(4, **self.tuoi(moi, luc)).reason, Ma.ELIGIBLE)
        tam_xet, buoc = cong.call_args.args
        self.assertEqual(buoc.replay.end_at, luc)
        self.assertIs(tam_xet.lich_su_khong_khop, goc.lich_su_khong_khop)
        self.assertEqual(len(tam_xet.lich_su_khong_khop), 2)
        self.assertEqual(tam_xet.lich_su_khong_khop[-1].cho.capture.policy, self.args["risk_policy"])
        self.assertEqual(tam_xet.portfolio.balance, goc.portfolio.balance)
        self.assertEqual(tam_xet.last_settled_horizon, goc.last_settled_horizon)
        self.assertEqual(tam_xet.latest_considered_close_at, self.han)
        self.assertEqual(tam_xet.processed_fills, ())
        self.assertEqual(tam_xet.portfolio.charged_fees, Decimal(0))
        self.assertIs(tam_xet.risk_health, self.goc.risk_health)
        self.assertIsNone(tam_xet.pending)

    def test_tiep_noi_khong_lay_nen_sau_bu_khoang_ho_hay_gia_sai(self):
        for loi in ("bo_bid", "bo_ask", "tre_ask", "cheo"):
            with self.subTest(loi=loi):
                tam, _ = self.cho_tiep_noi(**{loi: True})
                with self.assertRaises(ValueError):
                    tam.tiep_noi(luc=gia.at(11))

    def test_tiep_noi_dung_moc_open_sau_hold_khi_cong_bo_dung_han(self):
        han = gia.at(11)
        self.tham_so["as_of"] = han
        bid, ask = gia.market(gia.BUY + ("1.1010",) * 3 + ("1.0950",) * 2, cutoff=han)
        phien = self.phien_hold(replace(self.nguon, bars=bid.bars),
                                replace(self.nguon, bars=ask.bars, price_basis=ask.price_basis))
        tam = self.den_tam(phien)
        ghi = tam.ghi_hold(3, **self.tuoi(tam, self.han))
        self.nen.now = gia.at(10)
        self.nen.frame = mau.FRAME / 4
        dau = self.du_lieu_mo(tam, gia.at(10)) | dict(costs=self.nen.costs)
        self.assertTrue(tam.mo_cho(4, **dau).da_gan)
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        tam.ket_thuc_mo(luc=han, ly_do="Đã đối chiếu sau HOLD")
        moi = tam.tiep_noi(luc=han)
        self.assertEqual((moi.chi_so, moi.moc), (4, gia.at(10)))
        self.assertIs(moi.kiem_tra(5, **self.tuoi(moi, han)).reason, Ma.ELIGIBLE)
        self.assertEqual(tam.lich_su_hold(), (ghi,))

    def test_tiep_noi_khong_nhan_dot_truoc_luc_ket_thuc(self):
        self.tham_so["as_of"] = gia.at(11)
        tam, _ = self.mo_de_xem()
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        tam.ket_thuc_mo(luc=gia.at(10) + mau.TICK, ly_do="Đối chiếu muộn")
        # Không nhảy qua đợt phút 10 để lấy đợt phút 11.
        with self.assertRaises(ValueError):
            tam.tiep_noi(luc=gia.at(11))

    def test_tiep_noi_chi_mot_lan_khi_tranh_chap(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        tam, _ = self.cho_tiep_noi()
        hen = Barrier(2, timeout=5)

        def thu(ham):
            hen.wait()
            try:
                return ham(luc=gia.at(10) + mau.TICK)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as nhom:
            ket_qua = list(nhom.map(thu, (tam.tiep_noi, tam.tiep_noi)))
        self.assertEqual(sum(k is not None for k in ket_qua), 1)

    def test_tiep_noi_cam_pending_va_filled(self):
        for gia_mo, suc_khoe in (("1.1002", RiskHealth.UNKNOWN), ("1.0990", RiskHealth.BREACH)):
            tam, _ = self.mo_de_xem()
            tam.gan_nguon_khop(self.nguon_chot(gia_mo))
            with self.assertRaises(ValueError):
                tam.tiep_noi(luc=gia.at(10))
            self.assertIs(tam.chot_khop(**self.dau_vao_chot(tam)).suc_khoe, suc_khoe)
            with self.assertRaises(ValueError):
                tam.tiep_noi(luc=gia.at(10))

    def test_tiep_noi_chi_cho_doi_thoi_diem_danh_muc(self):
        from aiomql_engine.simulated_portfolio import ValuationStatus

        tam, _ = self.cho_tiep_noi()
        luc = gia.at(10) + mau.TICK
        moi = tam.tiep_noi(luc=luc)
        dau = self.tuoi(moi, luc + mau.TICK)
        goc = dau["danh_muc"]
        for truong, gia_tri in (("balance", goc.balance + 1), ("equity", goc.equity + 1),
                                ("charged_fees", Decimal("1")), ("valuation_status", ValuationStatus.VALUED),
                                ("charged_fees", Decimal("0.00"))):
            with self.subTest(truong=truong, gia_tri=gia_tri):
                # Giữ nguyên phạm vi, sổ và thời điểm, chỉ sửa một trường sau khi tạo.
                sai = replace(goc)
                object.__setattr__(sai, truong, gia_tri)
                with self.assertRaises(ValueError):
                    moi.kiem_tra(4, **(dau | dict(danh_muc=sai)))
        self.assertIs(moi.kiem_tra(4, **dau).reason, Ma.ELIGIBLE)

    def test_khong_nhap_trang_thai_ket_thuc_vao_phien_moi(self):
        from aiomql_engine.khop_kich_ban_cho import ket_thuc_khong_khop
        from aiomql_engine.quyet_toan_mo_phong import LyDo, quyet_toan

        bid, ask = self.nguon_hold("1.1000")
        self.tham_so["as_of"] = gia.at(11)

        def tao(goc):
            return tao_phien(goc, bid, **self.tham_so)

        def tao_co_hold(goc):
            return self.phien_hold(bid, ask, goc)

        # Cùng nguồn và hạn, trạng thái ban đầu hợp lệ với cả hai cách tạo.
        for ham in (tao, tao_co_hold):
            self.assertIsNotNone(ham(self.goc))

        # Chỉ giữ kết quả thật tại biên Q05 và quyết toán, không dựng lại lịch sử.
        da_dong = []

        def dong(*args, **kwargs):
            sau = ket_thuc_khong_khop(*args, **kwargs)
            da_dong.append(sau)
            return sau

        def chot(*args, **kwargs):
            kq = quyet_toan(*args, **kwargs)
            da_dong.append(kq.trang_thai)
            return kq

        tam, _ = self.mo_de_xem()
        tam.gan_nguon_khop(self.nguon_chot("1.2000"))
        with patch("aiomql_engine.phien_replay.ket_thuc_khong_khop", side_effect=dong):
            ma = tam.ket_thuc_mo(luc=gia.at(10), ly_do="Đã kiểm tra")
            self.assertIs(ma, self.nen.api.FillReason.PRICE_IMPROVEMENT_UNSUPPORTED)

        tam, _ = self.mo_de_xem()
        tam.gan_nguon_khop(self.nguon_chot())
        with patch("aiomql_engine.phien_replay.quyet_toan", side_effect=chot):
            self.assertIs(tam.chot_khop(**self.dau_vao_chot(tam)).ly_do, LyDo.DA_GHI_NHAN)

        khong_khop, da_khop = da_dong
        self.assertEqual(len(khong_khop.lich_su_khong_khop), 2)
        self.assertEqual(khong_khop.processed_fills, ())
        self.assertEqual(len(da_khop.processed_fills), 1)
        self.assertIs(da_khop.risk_health, RiskHealth.UNKNOWN)
        with patch.object(causal_replay, "run_sma_replay", side_effect=AssertionError) as replay:
            for cu in da_dong:
                self.assertIsNone(cu.pending)
                self.assertLess(cu.as_of, self.tham_so["as_of"])
                for ham in (tao, tao_co_hold):
                    with self.assertRaises(ValueError):
                        ham(cu)
            replay.assert_not_called()
        self.assertIs(da_khop.risk_health, RiskHealth.UNKNOWN)

    def test_q12_ghi_mot_hold_dung_moc_va_ly_do(self):
        from aiomql_engine.autonomous_plans import PlanReason
        from aiomql_engine.entry_eligibility import EntryEligibilityReason

        tam, cu = self.cho_tiep_noi()
        luc = gia.at(10) + mau.TICK
        moi = tam.tiep_noi(luc=luc)
        dau = self.tuoi(moi, luc + mau.TICK)
        ghi = moi.ghi_hold
        self.assertEqual(moi.con_tro, (3, self.han))
        with ExitStack() as chan:
            for ham in ("phien_replay.run_decision_pipeline", "phien_replay.gan_kich_ban_cho",
                        "autonomous_decision_pipeline.build_autonomous_intent",
                        "autonomous_intent_bridge.build_simulated_intent", "simulated_fills.simulate_fill",
                        "simulated_portfolio.account_portfolio", "causal_replay.run_sma_replay"):
                chan.enter_context(patch("aiomql_engine." + ham, side_effect=AssertionError))
            with patch("aiomql_engine.phien_replay.adapt_research_event", wraps=mau.adapt_research_event) as goi:
                bien_nhan = ghi(4, **dau)
        goi.assert_called_once()
        trang_thai, buoc = goi.call_args.args
        self.assertEqual(trang_thai.portfolio, dau["danh_muc"])
        self.assertEqual(len(trang_thai.lich_su_khong_khop), 2)
        self.assertIs(trang_thai.risk_health, self.goc.risk_health)
        self.assertEqual(buoc.replay.end_at, luc)
        for ben in ("bid", "ask"):
            self.assertEqual(goi.call_args.kwargs[ben].as_of, luc)
        self.assertIs(bien_nhan.ly_do, PlanReason.NO_ACTION)
        self.assertIs(bien_nhan.can_cu, EntryEligibilityReason.HOLD_SIGNAL)
        self.assertEqual((bien_nhan.moc_truoc, bien_nhan.moc_sau, bien_nhan.luc_xet),
                         (self.han, gia.at(10), dau["considered_at"]))
        self.assertEqual(moi.con_tro, (4, gia.at(10)))
        self.assertEqual(moi.hold_da_ghi(), bien_nhan)
        self.assertIs(moi.kiem_tra(4, **dau).reason, Ma.DUPLICATE_OR_OLDER_CLOSE)
        for ham, i in ((ghi, 4), (moi.ghi_hold, 5), (tam.ghi_hold, 4), (cu.ghi_hold, 4)):
            with self.assertRaises(ValueError):
                ham(i, **dau)
        for nhanh in (tam, cu):
            self.assertEqual(nhanh.lich_su_hold(), ())
            with self.assertRaises(ValueError):
                nhanh.tiep_noi(luc=luc)
        object.__setattr__(bien_nhan, "chi_so", 9)
        self.assertEqual(moi.con_tro, (4, gia.at(10)))

    def test_q12_tu_choi_khong_mat_luot(self):
        from aiomql_engine.autonomous_research_gate import ResearchGateResult, ResearchGateStatus

        tam, _ = self.cho_tiep_noi()
        luc = gia.at(10) + mau.TICK
        moi = tam.tiep_noi(luc=luc)
        dau = self.tuoi(moi, luc)
        sai = replace(dau["danh_muc"], charged_fees=Decimal("0.00"))
        for i, du_lieu in ((5, dau), (3, dau), (4, self.tuoi(tam, luc)),
                           (4, self.tuoi(moi, gia.at(10))), (4, dau | dict(danh_muc=sai)),
                           (4, dau | dict(danh_muc=None)), (4, dau | dict(cong_bo=luc + mau.TICK))):
            with self.assertRaises(ValueError):
                moi.ghi_hold(i, **du_lieu)
        for ly_do in (Ma.RISK_UNKNOWN, Ma.RISK_BREACH):
            chan = ResearchGateResult(ResearchGateStatus.DEFER, ly_do)
            with patch("aiomql_engine.autonomous_candidate_adapter.check_research_event", return_value=chan):
                with self.assertRaises(ValueError):
                    moi.ghi_hold(4, **dau)
        self.assertIsNone(moi.hold_da_ghi())
        self.assertEqual(moi.con_tro, (3, self.han))
        self.assertEqual(moi.ghi_hold(4, **dau).chi_so, 4)

    def test_q12_khong_bien_tin_hieu_mua_thanh_hold(self):
        from aiomql_engine.autonomous_research_gate import check_research_event
        from aiomql_engine.strategy_signals import Signal

        tam, _ = self.cho_tiep_noi(gia_ke=Decimal("1.1100"))
        luc = gia.at(10) + mau.TICK
        moi = tam.tiep_noi(luc=luc)
        dau = self.tuoi(moi, luc)
        with patch("aiomql_engine.phien_replay.check_research_event", wraps=check_research_event) as cong:
            self.assertIs(moi.kiem_tra(4, **dau).reason, Ma.ELIGIBLE)
        buoc = cong.call_args.args[1]
        self.assertIs(buoc.replay.steps[4].decision.signal, Signal.BUY)
        with self.assertRaises(ValueError):
            moi.ghi_hold(4, **dau)
        self.assertEqual(moi.con_tro, (3, self.han))
        self.assertIsNone(moi.hold_da_ghi())

    def test_q12_hai_luong_chi_ghi_mot_lan(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        tam, _ = self.cho_tiep_noi()
        luc = gia.at(10) + mau.TICK
        moi = tam.tiep_noi(luc=luc)
        dau = self.tuoi(moi, luc)
        hen = Barrier(2, timeout=5)

        def thu(ghi):
            hen.wait()
            try:
                return ghi(4, **dau)
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as nhom:
            ket_qua = list(nhom.map(thu, (moi.ghi_hold, moi.ghi_hold)))
        self.assertCountEqual(ket_qua, [None, moi.hold_da_ghi()])
        self.assertEqual(moi.con_tro, (4, gia.at(10)))
