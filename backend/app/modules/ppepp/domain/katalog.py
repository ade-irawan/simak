"""Aturan katalog standar SPM yang murni (tanpa I/O): menguraikan sel rekap standar, tahun target, dan cakupan LAM."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

_TAHUN = re.compile(r"^\s*(\d{4})\s*/\s*(\d{4})\s*$")
_KODE_STANDAR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$")


def normalisasi(teks: Any) -> str:
    """Huruf kecil tanpa spasi/tanda baca: dasar pencocokan judul kolom dan kode LAM ('LAM_INFOKOM' == 'LAMINFOKOM')."""
    return re.sub(r"[^a-z0-9]", "", str(teks or "").lower())


def bersihkan(nilai: Any) -> str:
    """Teks sel yang rapi: baris baru seragam, spasi di ujung tiap baris dibuang, kosong menjadi ''."""
    if nilai is None:
        return ""
    teks = str(nilai).replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(b.rstrip() for b in teks.split("\n")).strip()


def format_sel(nilai: Any, format_angka: str | None = None) -> str:
    """Sel angka dibaca seperti yang tampil di Excel: 0.2 berformat persen menjadi '20%'; bilangan bulat tanpa '.0'."""
    if isinstance(nilai, bool) or nilai is None:
        return bersihkan(nilai)
    if isinstance(nilai, int | float):
        if format_angka and "%" in format_angka:
            return f"{nilai * 100:g}%"
        return f"{nilai:g}"
    return bersihkan(nilai)


def kunci_tahun(teks: Any) -> str | None:
    """'2026 / 2027' → '2026/2027'. None bila bukan tahun akademik yang sah (tahun kedua = tahun pertama + 1)."""
    m = _TAHUN.match(str(teks or ""))
    if m is None or int(m.group(2)) != int(m.group(1)) + 1:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def tahun_akademik_dari(tahun: int, bulan: int) -> str:
    """Tahun akademik berjalan: dimulai semester ganjil bulan September dan berakhir Agustus.

    September–Desember = tahun/tahun+1, Januari–Agustus = tahun-1/tahun (2025/2026 = September 2025 – Agustus 2026)."""
    awal = tahun if bulan >= 9 else tahun - 1
    return f"{awal}/{awal + 1}"


def rentang_tahun(awal: str, jumlah: int = 5) -> list[str]:
    mulai = int(awal.split("/")[0])
    return [f"{mulai + i}/{mulai + i + 1}" for i in range(jumlah)]


def urai_standar(teks: str) -> tuple[str, str]:
    """'A PENDIDIKAN' → ('A', 'PENDIDIKAN'); 'B. PENELITIAN' → ('B', 'PENELITIAN'); 'O\\nAkreditasi Unggul' → ('O', 'Akreditasi Unggul')."""
    bagian = bersihkan(teks).split(None, 1)
    if not bagian:
        raise ValueError("Standar kosong.")
    kode = bagian[0].rstrip(".") or bagian[0]  # 'B. PENELITIAN': titik setelah huruf hanyalah tanda baca
    if not _KODE_STANDAR.match(kode):
        raise ValueError(f"Kode standar '{kode}' tidak sah (huruf/angka, titik, strip; maksimal 20 karakter).")
    nama = " ".join(bagian[1].split()) if len(bagian) > 1 else kode
    return kode, nama


@dataclass(frozen=True)
class LamRingkas:
    id: UUID
    kode: str


def cocokkan_lam(teks: str, daftar: list[LamRingkas]) -> LamRingkas | None:
    """LAM yang kodenya termuat dalam ``teks`` (mis. nama lembar 'Akreditasi Unggul LAMSAMA'); None = tidak ada.

    Bila beberapa cocok, kode terpanjang dipilih (agar 'LAM' tidak menelan 'LAMSAMA')."""
    sasaran = normalisasi(teks)
    cocok = [lam for lam in daftar if normalisasi(lam.kode) and normalisasi(lam.kode) in sasaran]
    return max(cocok, key=lambda lam: len(normalisasi(lam.kode))) if cocok else None


def kunci_alami(nomor: str) -> list[tuple[int, int, str]]:
    """Kunci urut alami: 'A.01.02b' < 'A.01.10' < 'O.01.16b' (angka dibandingkan sebagai angka)."""
    kunci: list[tuple[int, int, str]] = []
    for potongan in re.split(r"(\d+)", nomor):
        if potongan.isdigit():
            kunci.append((1, int(potongan), ""))
        elif potongan:
            kunci.append((0, 0, potongan.lower()))
    return kunci


def prodi_termasuk(lam_butir: UUID | None, lam_prodi: UUID) -> bool:
    """Butir tanpa LAM berlaku untuk semua prodi; butir ber-LAM hanya untuk prodi yang memakai LAM itu."""
    return lam_butir is None or lam_butir == lam_prodi
