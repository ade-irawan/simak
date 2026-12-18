"""Katalog standar SPM: aturan murni dan pembacaan draf rekap standar yang dibundel di db/ (tanpa basis data)."""

import io
from collections import Counter
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

from app.core.exceptions import ValidasiGagal
from app.modules.ppepp.application.impor_katalog import baca_berkas, uraikan
from app.modules.ppepp.domain import katalog as k
from app.modules.ppepp.domain.katalog import LamRingkas

DRAF = Path(__file__).resolve().parents[3] / "db" / "standar_spm_v3.xlsx"
LAMSAMA = LamRingkas(uuid4(), "LAMSAMA")
INFOKOM = LamRingkas(uuid4(), "LAM_INFOKOM")
DAFTAR_LAM = [LAMSAMA, INFOKOM]


def test_urai_standar_kode_dan_nama():
    assert k.urai_standar("A PENDIDIKAN") == ("A", "PENDIDIKAN")
    assert k.urai_standar("O\nAkreditasi Unggul") == ("O", "Akreditasi Unggul")
    assert k.urai_standar("F   IKU  PT ") == ("F", "IKU PT")
    assert k.urai_standar("STD-PEN") == ("STD-PEN", "STD-PEN")
    assert k.urai_standar("B. PENELITIAN") == ("B", "PENELITIAN")  # rekap lama menulis titik setelah kode
    assert k.urai_standar("D. Tata Kelola dan Tata Pamong") == ("D", "Tata Kelola dan Tata Pamong")
    with pytest.raises(ValueError):
        k.urai_standar("")
    with pytest.raises(ValueError):
        k.urai_standar("!!! nama")


def test_kunci_tahun_hanya_tahun_akademik_yang_berurutan():
    assert k.kunci_tahun("2026/2027") == "2026/2027"
    assert k.kunci_tahun(" 2026 / 2027 ") == "2026/2027"
    assert k.kunci_tahun("2026/2028") is None
    assert k.kunci_tahun("Target") is None
    assert k.kunci_tahun(None) is None


def test_tahun_akademik_berjalan_dan_rentang():
    assert k.tahun_akademik_dari(2026, 10) == "2026/2027"
    assert k.tahun_akademik_dari(2027, 3) == "2026/2027"  # semester genap (mulai Maret) masih tahun akademik yang sama
    assert k.tahun_akademik_dari(2026, 8) == "2025/2026"  # Agustus masih akhir 2025/2026
    assert k.tahun_akademik_dari(2026, 9) == "2026/2027"  # September = awal semester ganjil
    assert k.rentang_tahun("2026/2027", 3) == ["2026/2027", "2027/2028", "2028/2029"]


def test_cocokkan_lam_dari_nama_lembar_tanpa_peduli_garis_bawah():
    assert k.cocokkan_lam("Akreditasi Unggul LAMSAMA", DAFTAR_LAM) == LAMSAMA
    assert k.cocokkan_lam("Akreditasi Unggul LAMINFOKOM", DAFTAR_LAM) == INFOKOM  # kode di basis data: LAM_INFOKOM
    assert k.cocokkan_lam("lam_infokom", DAFTAR_LAM) == INFOKOM
    assert k.cocokkan_lam("Akreditasi Unggul Prodi BAN-PT", DAFTAR_LAM) is None
    assert k.cocokkan_lam("Akreditasi Unggul Institusi", DAFTAR_LAM) is None


def test_cakupan_lam_butir():
    assert k.prodi_termasuk(None, LAMSAMA.id)  # tanpa LAM = semua prodi
    assert k.prodi_termasuk(LAMSAMA.id, LAMSAMA.id)
    assert not k.prodi_termasuk(LAMSAMA.id, INFOKOM.id)


def test_format_sel_dan_pembersihan_teks():
    assert k.format_sel(0.2, "0%") == "20%"
    assert k.format_sel(0.2, "General") == "0.2"
    assert k.format_sel(5.0) == "5"
    assert k.format_sel(None) == ""
    assert k.bersihkan("a\xa0b  \r\nc \n") == "a b\nc"


def test_urut_alami_nomor_butir():
    nomor = ["O.07.10b", "O.07.2", "A.01.02b", "O.07.01", "A.01.10"]
    assert sorted(nomor, key=k.kunci_alami) == ["A.01.02b", "A.01.10", "O.07.01", "O.07.2", "O.07.10b"]


def _draf():
    return uraikan(baca_berkas(DRAF.name, DRAF.read_bytes()), DAFTAR_LAM)


def test_draf_rekap_standar_terbaca_utuh():
    butir, galat, baris = _draf()
    assert galat == [] and all(not b.galat for b in butir)
    assert baris == 107 and len(butir) == 95 and sum(len(b.luaran) for b in butir) == 107
    assert Counter(b.standar_kode for b in butir) == {"O": 76, "A": 18, "F": 1}
    assert len({(b.standar_kode, b.nomor) for b in butir}) == 95  # tidak ada nomor ganda
    # lima tahun target pada setiap luaran
    assert all(set(lu.target) == {"2026/2027", "2027/2028", "2028/2029", "2029/2030", "2030/2031"} for b in butir for lu in b.luaran)


def test_draf_cakupan_lam_per_lembar():
    butir, _, _ = _draf()
    hitung = Counter((b.kelompok, b.lam.kode if b.lam else None) for b in butir)
    assert hitung == {
        ("Pendidikan", None): 18,
        ("Akreditasi Unggul Institusi", None): 3,  # Institusi & BAN-PT berlaku untuk semua prodi
        ("Akreditasi Unggul Prodi BAN-PT", None): 18,
        ("Akreditasi Unggul LAMSAMA", "LAMSAMA"): 24,
        ("Akreditasi Unggul LAMINFOKOM", "LAM_INFOKOM"): 31,
        ("IKU PT", None): 1,
    }


def test_draf_baris_lanjutan_menjadi_luaran_butir_yang_sama():
    butir, _, _ = _draf()
    banyak = {b.nomor: len(b.luaran) for b in butir if len(b.luaran) > 1}
    assert banyak == {"O.07.01": 4, "O.07.03": 3, "O.07.08": 2, "O.07.09": 2, "O.07.16": 4, "O.07.21b": 2, "O.07.26": 2}
    o0701 = next(b for b in butir if b.nomor == "O.07.01")
    assert [lu.target["2026/2027"] for lu in o0701.luaran] == ["Tersedia dan Terlaksana", "Tersedia", "Tersedia", "Tersedia"]
    assert o0701.referensi and o0701.status == "IKT"  # J & K digabung sepanjang butir


def test_draf_sel_persen_dan_banyak_baris_terbaca_seperti_di_excel():
    butir, _, _ = _draf()
    o0316 = next(b for b in butir if b.nomor == "O.03.16b")
    assert o0316.luaran[0].target["2028/2029"] == "20%"  # sel 0.2 berformat persen
    f0101 = next(b for b in butir if b.nomor == "F.01.01")
    assert f0101.status == "IKU 1" and "D1 = 80%\nD2 = 40%" in f0101.luaran[0].target["2030/2031"]
    assert next(b for b in butir if b.nomor == "A.01.02b").pernyataan.count("\n") == 4


def _xlsx(lembar: dict[str, list[list[object]]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for nama, baris in lembar.items():
        ws = wb.create_sheet(nama)
        for r in baris:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


JUDUL = ["Standar", "Butir Standar", "Pernyataan Isi Standar", "Jenis Luaran", "2026/2027", "Referensi", "Status Indikator Kinerja"]


def test_templat_hanya_membaca_lembar_data_bukan_contoh():
    isi = _xlsx(
        {
            "data": [JUDUL, ["X Standar X", "X.1", "Pernyataan X satu", "Luaran", "Ada", "Ref", "IKU"]],
            "contoh": [JUDUL, ["Y Standar Y", "Y.1", "Contoh jangan diimpor", "Luaran", "Ada", "", ""]],
        }
    )
    butir, galat, _ = uraikan(baca_berkas("t.xlsx", isi), DAFTAR_LAM)
    assert galat == [] and [b.nomor for b in butir] == ["X.1"]
    assert butir[0].kelompok is None  # lembar 'data' bukan nama kelompok


def test_tanpa_lembar_data_semua_lembar_bernama_menjadi_kelompok():
    isi = _xlsx(
        {
            "Kelompok LAMSAMA": [JUDUL, ["X Standar X", "X.1", "Pernyataan X satu", "L", "Ada", "", ""]],
            "Kelompok Lain": [JUDUL, ["X", "X.2", "Pernyataan X dua", "L", "Ada", "", ""]],  # standar ditulis kodenya saja
            "petunjuk": [["Bukan data"]],
        }
    )
    butir, galat, _ = uraikan(baca_berkas("t.xlsx", isi), DAFTAR_LAM)
    assert galat == [] and [(b.nomor, b.kelompok, b.lam == LAMSAMA) for b in butir] == [
        ("X.1", "Kelompok LAMSAMA", True),
        ("X.2", "Kelompok Lain", False),
    ]


def test_baris_bermasalah_dilaporkan_dengan_nomor_barisnya():
    isi = _xlsx(
        {
            "data": [
                JUDUL,
                ["", "X.1", "Tanpa standar di atasnya", "L", "", "", ""],  # baris 2
                ["X Standar X", "X.2", "Pernyataan X dua", "L", "", "", ""],
                ["", "X.3", "p", "L", "", "", ""],  # baris 4: pernyataan terlalu pendek
                ["", "", "", "", "Ada", "", ""],  # baris 5: target tanpa jenis luaran
                ["", "", "Pernyataan di baris lanjutan", "L", "", "", ""],  # baris 6
            ]
        }
    )
    butir, galat, _ = uraikan(baca_berkas("t.xlsx", isi), DAFTAR_LAM)
    assert [(g.baris, g.kolom) for g in galat] == [(2, "Standar")]
    sah = [b.nomor for b in butir if not b.galat]
    assert sah == ["X.2"]
    salah = {b.nomor: [(g.baris, g.kolom) for g in b.galat] for b in butir if b.galat}
    assert salah == {"X.3": [(4, "Pernyataan Isi Standar"), (5, "Jenis Luaran"), (6, "Butir Standar")]}


def test_rekap_lama_memakai_judul_indikator_kinerja_dan_reference():
    judul = [
        "Standar",
        "Butir Standar",
        "Pernyataan Isi Standar",
        "Indikator Kinerja",
        "Target Capaian",
        "",
        "",
        "Reference",
        "Status Indikator Kinerja",
    ]
    tahun = ["", "", "", "", "2023/2024", "2024/2025", "2025/2026", "", ""]
    isi = _xlsx(
        {
            "Penelitian": [
                judul,
                tahun,
                [
                    "B. PENELITIAN",
                    "B.09.02",
                    "Dekan memastikan luaran penelitian",
                    "Kegiatan penelitian DTPS",
                    "RI > a",
                    "RI > b",
                    "RI > c",
                    "IAPS\nC.4.4.b",
                    "IKT",
                ],
            ]
        }
    )
    butir, galat, _ = uraikan(baca_berkas("lama.xlsx", isi), DAFTAR_LAM)
    assert galat == [] and [g for b in butir for g in b.galat] == []
    (b,) = butir
    assert (b.standar_kode, b.standar_nama, b.kelompok, b.lam) == ("B", "PENELITIAN", "Penelitian", None)  # tanpa LAM = semua prodi
    assert (b.referensi, b.status) == ("IAPS\nC.4.4.b", "IKT")
    assert [(lu.jenis, lu.target) for lu in b.luaran] == [
        ("Kegiatan penelitian DTPS", {"2023/2024": "RI > a", "2024/2025": "RI > b", "2025/2026": "RI > c"})
    ]


def test_judul_tak_dikenali_ditolak():
    with pytest.raises(ValidasiGagal):
        uraikan(baca_berkas("t.xlsx", _xlsx({"data": [["a", "b"], [1, 2]]})), DAFTAR_LAM)
