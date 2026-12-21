"""Chẩn đoán cổng nghiên cứu trên một trạng thái mô phỏng cố định."""

from copy import copy
from dataclasses import FrozenInstanceError, replace
import unittest
from unittest.mock import patch

import test_ket_thuc_khong_khop as mau
import test_autonomous_research_gate as bo_cong
from aiomql_engine import autonomous_research_gate as cong
from aiomql_engine.autonomous_research_gate import ResearchGateReason as LyDo, ResearchGateStatus as KetQua
from aiomql_engine.autonomous_state import RiskHealth
from aiomql_engine.chan_doan_replay import chan_doan_replay


class ChanDoanReplay(unittest.TestCase):
    def setUp(self):
        self.mau = mau.KetThucKhongKhop()
        self.mau.setUp()
        self.bo = self.mau.bo
        moi = mau.ket_thuc_khong_khop(self.mau.goc, self.mau.nen, **self.mau.tham_so)
        self.goc = self.mau.danh_muc_tuoi(moi, bo_cong.at(10))
        self.hop_le = self.mau.su_kien_ke(self.goc, bo_cong.at(9))

    def test_hai_nhom_bi_chan_va_doi_chung_tren_cung_trang_thai(self):
        gia = mau.quy_trinh.fixtures.entry_fixtures
        bid, _ = gia.market(gia.BUY + ("1.1000",) * 4, cutoff=self.goc.as_of)
        chuoi = bo_cong.HistoricalSeries(symbol=bid.symbol, timeframe=bid.timeframe,
                                        price_basis=bid.price_basis, bars=bid.bars)
        replay = bo_cong.run_sma_replay(chuoi, self.hop_le.key.parameters,
                                         start_at=bo_cong.at(6), end_at=self.goc.as_of)
        su_kien = tuple(self.bo.event(replay, i, considered_at=self.goc.as_of) for i in range(1, 5))
        with patch.object(cong, "check_research_event", wraps=cong.check_research_event) as kiem_tra:
            bao_cao = chan_doan_replay(self.goc, su_kien + (self.hop_le,))
        self.assertEqual(kiem_tra.call_count, 5)
        self.assertTrue(all(lan.args[0] is self.goc for lan in kiem_tra.call_args_list))
        self.assertEqual(bao_cao.moc_nen, bo_cong.at(6))
        self.assertEqual(bao_cao.luc_ket_thuc_thu_cong, bo_cong.at(9))
        self.assertEqual([d.evaluated_at for d in bao_cao.cac_buoc],
                         [bo_cong.at(i) for i in (7, 8, 9, 10, 9)])
        self.assertTrue(all(d.considered_at == bo_cong.at(10) for d in bao_cao.cac_buoc))
        self.assertEqual([(d.status, d.reason) for d in bao_cao.cac_buoc],
                         [(KetQua.SKIP, LyDo.BEFORE_MANUAL_RELEASE)] * 2
                         + [(KetQua.DEFER, LyDo.MISSING_PREDECESSOR)] * 2
                         + [(KetQua.ALLOW, LyDo.ELIGIBLE)])

    def test_sai_su_kien_khong_lo_du_lieu_hay_lam_mat_buoc_sau(self):
        dung = self.hop_le
        thieu = copy(dung)
        object.__delattr__(thieu, "step_index")
        sai = ("noi-dung-rieng", thieu, replace(dung, step_index=-1), replace(dung, step_index=True),
               replace(dung, considered_at=dung.considered_at.replace(tzinfo=None)))
        bao_cao = chan_doan_replay(self.goc, sai + (dung,))
        for dong in bao_cao.cac_buoc[:-1]:
            self.assertEqual((dong.status, dong.reason), (KetQua.SKIP, LyDo.INVALID_EVENT))
            self.assertIsNone(dong.evaluated_at)
            self.assertIsNone(dong.considered_at)
        self.assertIs(bao_cao.cac_buoc[-1].reason, LyDo.ELIGIBLE)
        for chuoi in ("noi-dung-rieng", dung.account_scope, self.mau.tham_so["ly_do"], "EURUSD"):
            self.assertNotIn(chuoi, repr(bao_cao))

    def test_khong_sua_rui_ro_hay_chay_nghiep_vu(self):
        with (
            patch("aiomql_engine.autonomous_decision_pipeline.run_decision_pipeline", side_effect=AssertionError),
            patch("aiomql_engine.autonomous_decision_pipeline.build_autonomous_intent", side_effect=AssertionError),
            patch("aiomql_engine.simulated_fills.simulate_fill", side_effect=AssertionError),
        ):
            for muc, ma in ((RiskHealth.UNKNOWN, LyDo.RISK_UNKNOWN), (RiskHealth.BREACH, LyDo.RISK_BREACH)):
                goc = replace(self.goc, risk_health=muc)
                truoc = repr(goc)
                bao_cao = chan_doan_replay(goc, (self.hop_le, self.hop_le))
                self.assertEqual([d.reason for d in bao_cao.cac_buoc], [ma, ma])
                self.assertEqual(repr(goc), truoc)
                with self.assertRaises(FrozenInstanceError):
                    bao_cao.cac_buoc[0].reason = LyDo.ELIGIBLE
                with self.assertRaises(FrozenInstanceError):
                    bao_cao.moc_nen = None

    def test_dau_vao_va_chua_co_lich_su(self):
        for goc, su_kien in ((None, ()), (self.goc, [])):
            with self.assertRaises(ValueError):
                chan_doan_replay(goc, su_kien)
        bao_cao = chan_doan_replay(self.bo.flat_state(6), ())
        self.assertEqual(bao_cao.cac_buoc, ())
        self.assertIsNone(bao_cao.moc_nen)
        self.assertIsNone(bao_cao.luc_ket_thuc_thu_cong)
