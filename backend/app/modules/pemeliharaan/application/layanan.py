"""Use case pemeliharaan sistem untuk Admin IT: lihat daftar backup, backup manual, dan pemulihan.

Pekerjaan beratnya (pg_dump, pg_restore, salin berkas) berjalan di worker Celery; di sini hanya pemeriksaan,
pencatatan audit, dan pengiriman tugas.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import audit
from app.core.config import get_settings
from app.core.exceptions import KonflikStatus, PermintaanTidakSah, TidakDitemukan, ValidasiGagal
from app.core.permissions import IT, Pemanggil
from app.infrastructure.antrean import kirim_tugas
from app.infrastructure.backup import status
from app.infrastructure.backup.layanan import GalatBackup, LayananBackup

FRASA_KONFIRMASI = "PULIHKAN"


async def _redis[T](fn: Callable[[], T], bawaan: T) -> T:
    """Status ada di Redis; bila tak terjangkau, daftar backup tetap dapat ditampilkan."""
    try:
        return await asyncio.to_thread(fn)
    except Exception:
        return bawaan


class LayananPemeliharaan:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.backup = LayananBackup()

    async def daftar(self, pemanggil: Pemanggil) -> dict[str, Any]:
        pemanggil.wajib(IT)
        cfg = get_settings()
        daftar = await asyncio.to_thread(self.backup.daftar)
        riwayat = await asyncio.to_thread(self.backup.riwayat)
        return {
            "data": [m.ke_dict() for m in daftar],
            "tugas": await _redis(status.baca_tugas, None),
            "sedang_bekerja": await _redis(status.sedang_bekerja, False),
            "riwayat": riwayat,
            "pengaturan": {
                "aktif": cfg.backup_aktif,
                "jadwal": "Setiap hari pukul 00:00 WIB",
                "retensi_hari": cfg.backup_retensi_hari,
                "sertakan_berkas": cfg.backup_sertakan_berkas,
            },
        }

    async def backup_manual(self, pemanggil: Pemanggil, nama_pengguna: str) -> None:
        pemanggil.wajib(IT)
        if await _redis(status.sedang_bekerja, False):
            raise KonflikStatus("Backup atau pemulihan lain sedang berjalan.")
        if kirim_tugas("simak.backup_manual", nama_pengguna, antrean="periodik") is None:
            raise KonflikStatus("Antrean tugas tidak dapat dijangkau; coba lagi sebentar.")
        await audit.catat(self.session, "pemeliharaan.backup_manual", pemanggil=pemanggil, entitas="backup")
        await self.session.commit()

    async def pulihkan(self, pemanggil: Pemanggil, nama_pengguna: str, nama: str, konfirmasi: str, alasan: str) -> None:
        pemanggil.wajib(IT)
        if konfirmasi.strip() != FRASA_KONFIRMASI:
            raise ValidasiGagal(f"Ketik {FRASA_KONFIRMASI} untuk mengonfirmasi.", details=[{"kolom": "konfirmasi"}])
        try:
            await asyncio.to_thread(self.backup.periksa_pulih, nama)
        except GalatBackup as exc:
            if "tidak ditemukan" in str(exc):
                raise TidakDitemukan(str(exc)) from exc
            raise PermintaanTidakSah(str(exc)) from exc
        if await _redis(status.sedang_bekerja, False):
            raise KonflikStatus("Backup atau pemulihan lain sedang berjalan.")
        # Dicatat sebelum berjalan: pemulihan menimpa log ini, tetapi riwayat berkas dan audit pascapulih tetap menyimpannya.
        await audit.catat(
            self.session, "pemeliharaan.pulih_diminta", pemanggil=pemanggil, entitas="backup", detail={"backup": nama, "alasan": alasan}
        )
        await self.session.commit()
        if kirim_tugas("simak.pulihkan", nama, str(pemanggil.id), nama_pengguna, alasan, antrean="periodik") is None:
            raise KonflikStatus("Antrean tugas tidak dapat dijangkau; coba lagi sebentar.")
