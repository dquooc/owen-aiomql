"""Chiếu một kịch bản chờ đã gắn lên danh mục giả lập ban đầu."""

import unittest
from decimal import Decimal
from unittest.mock import patch

import test_khop_kich_ban_cho as mau
from aiomql_engine import simulated_portfolio as a66
from aiomql_engine.khop_kich_ban_cho import mo_phong_khop
from aiomql_engine.simulated_fills import FillReason, FillStatus


class KiemTraVongDoi(unittest.TestCase):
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
        self.assertIsNone(danh_muc.equity)
        self.assertFalse(danh_muc.post_fill_risk_validated)

    def chieu(self, chuoi, luc):
        """Luôn tính lại tại hạn gốc, không dùng kết quả lần trước."""
        cho = self.goc.pending
        ket_qua = mo_phong_khop(cho, chuoi, luc=luc)
        if ket_qua is None or ket_qua.status is not FillStatus.FILLED:
            return ket_qua, None

        goc = self.goc.portfolio
        giao_dich = a66.AccountingFill(
            outcome=ket_qua, action=cho.accounting_action, account_scope=goc.account_scope,
        )
        danh_muc = a66.account_portfolio(
            goc.scope, goc.processed_fills + (giao_dich,), as_of=cho.settlement_horizon, mark=None,
        )
        return ket_qua, danh_muc
