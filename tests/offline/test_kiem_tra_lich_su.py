"""Kiểm tra báo cáo khoảng trống bằng nến tổng hợp A60."""

import unittest
from dataclasses import FrozenInstanceError
from datetime import timedelta

import test_historical_bars as mau
from aiomql_engine.kiem_tra_lich_su import kiem_tra_lich_su


class KiemTraLichSu(unittest.TestCase):
    def setUp(self):
        du_lieu = mau.HistoricalBarTests()
        du_lieu.setUp()
        self.nen = du_lieu.bar
        self.chuoi = du_lieu.series
        self.dau = du_lieu.start
        self.phut = du_lieu.frame

    def test_rong_mot_nen_va_lien_tuc_khong_suy_dien_hai_bien(self):
        moc = self.dau + 30 * self.phut
        for so_nen in (0, 1, 3):
            chuoi = self.chuoi(*(self.nen(i + 5) for i in range(so_nen)))
            bao_cao = kiem_tra_lich_su(chuoi, as_of=moc)
            self.assertEqual(bao_cao.as_of, moc)
            self.assertEqual(bao_cao.so_nen, so_nen)
            self.assertEqual(bao_cao.khoang_trong, ())
            self.assertEqual(bao_cao.tong_thoi_luong, timedelta(0))
            self.assertEqual(bao_cao.do_tre_lon_nhat, timedelta(0) if so_nen else None)

    def test_nhieu_khoang_giu_chinh_xac_thoi_luong(self):
        cuoi = self.dau + 8 * self.phut + timedelta(microseconds=1)
        chuoi = self.chuoi(self.nen(), self.nen(3), self.nen(4),
                           self.nen(open_at=cuoi, close_at=cuoi + self.phut, available_at=cuoi + self.phut))
        bao_cao = kiem_tra_lich_su(chuoi, as_of=cuoi + self.phut)
        self.assertEqual(bao_cao.khoang_trong, (
            (self.dau + self.phut, self.dau + 3 * self.phut),
            (self.dau + 5 * self.phut, cuoi),
        ))
        self.assertEqual(bao_cao.tong_thoi_luong, 5 * self.phut + timedelta(microseconds=1))

    def test_nen_giua_cong_bo_muon_chi_xuat_hien_dung_moc(self):
        moc = self.dau + 6 * self.phut
        truoc = moc - timedelta(microseconds=1)
        trai, phai = self.nen(), self.nen(2)
        chuoi = self.chuoi(trai, self.nen(1, available_at=moc), phai, self.nen(8))
        som = kiem_tra_lich_su(chuoi, as_of=truoc)
        self.assertEqual(som, kiem_tra_lich_su(self.chuoi(trai, phai), as_of=truoc))
        self.assertEqual(som.khoang_trong, ((trai.close_at, phai.open_at),))
        self.assertEqual(som.do_tre_lon_nhat, timedelta(0))
        dung = kiem_tra_lich_su(chuoi, as_of=moc)
        self.assertEqual(dung.so_nen, 3)
        self.assertEqual(dung.khoang_trong, ())
        self.assertEqual(dung.do_tre_lon_nhat, 4 * self.phut)

    def test_khoang_lon_chi_co_mot_cap_moc(self):
        cuoi = self.dau.replace(year=9000)
        nen = self.nen(open_at=cuoi, close_at=cuoi + self.phut, available_at=cuoi + self.phut)
        bao_cao = kiem_tra_lich_su(self.chuoi(self.nen(), nen), as_of=nen.close_at)
        self.assertEqual(bao_cao.khoang_trong, ((self.dau + self.phut, cuoi),))

    def test_bat_bien_va_lap_lai(self):
        chuoi = self.chuoi(self.nen(), self.nen(2))
        truoc = repr(chuoi)
        moc = self.dau + 3 * self.phut
        bao_cao = kiem_tra_lich_su(chuoi, as_of=moc)
        with self.assertRaises(FrozenInstanceError):
            bao_cao.so_nen = 0
        self.assertEqual(bao_cao, kiem_tra_lich_su(chuoi, as_of=moc))
        self.assertEqual(repr(chuoi), truoc)

    def test_bat_buoc_moc_utc_va_chuoi_a60(self):
        with self.assertRaises(TypeError):
            kiem_tra_lich_su(self.chuoi())
        with self.assertRaises(ValueError):
            kiem_tra_lich_su(self.chuoi(), as_of=self.dau.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            kiem_tra_lich_su(None, as_of=self.dau)
