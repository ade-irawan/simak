"""Tugas pemeliharaan: backup otomatis tengah malam, backup manual, dan pemulihan dari backup."""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import select

from app.core import audit
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.permissions import IT, D, Peran
from app.infrastructure.backup import status
from app.infrastructure.backup.layanan import GalatBackup, GalatFatal, LayananBackup
from app.modules.notifikasi import public as notifikasi
from app.modules.pengguna import public as pengguna
from app.worker.celery_app import celery
from app.worker.runtime import jalankan

logger = logging.getLogger(__name__)
BATAS_BACKUP_DETIK = 2 * 3600
BATAS_PULIH_DETIK = 3 * 3600


async def _beri_tahu(peran: Peran, jenis: str, judul: str, isi: str) -> None:
    """Notifikasi dalam aplikasi; kegagalannya (mis. basis data sedang rusak) tidak boleh menutupi galat aslinya."""
    try:
        async with get_session_factory()() as session:
            for u in await pengguna.penerima(session, peran):
                await notifikasi.kirim(session, u.id, jenis, judul, isi, "/backup")
            await session.commit()
    except Exception:
        logger.exception("Gagal mengirim notifikasi pemeliharaan")


def _jalankan_backup(jenis: str, oleh: str | None) -> str | None:
    layanan = LayananBackup()
    try:
        with status.kunci_kerja(BATAS_BACKUP_DETIK):
            status.mulai_tugas(jenis="backup", kategori=jenis, tahap="mulai", oleh=oleh)
            try:
                meta = layanan.buat(jenis, oleh, tahap=lambda t: status.atur_tugas(tahap=t))
            except Exception as exc:
                pesan = str(exc) if isinstance(exc, GalatBackup) else "Terjadi kesalahan tak terduga; lihat log worker."
                logger.exception("Backup %s gagal", jenis)
                layanan.catat_riwayat("backup", "gagal", jenis=jenis, oleh=oleh, galat=pesan)
                status.atur_tugas(status="gagal", tahap="gagal", pesan=pesan)
                jalankan(lambda: _beri_tahu(IT, "backup.gagal", "Backup gagal", pesan))
                return None
            status.atur_tugas(status="selesai", tahap="selesai", nama=meta.nama)
            return meta.nama
    except status.SedangBerjalan:
        logger.warning("Backup %s dilewati: operasi pemeliharaan lain masih berjalan.", jenis)
        return None


@celery.task(name="simak.backup_harian")
def backup_harian() -> str | None:
    if not get_settings().backup_aktif:
        return None
    return _jalankan_backup("harian", None)


@celery.task(name="simak.backup_manual")
def backup_manual(oleh: str | None = None) -> str | None:
    return _jalankan_backup("manual", oleh)


async def _catat_pulih(nama: str, pengaman: str, oleh_id: str | None, oleh_nama: str | None, alasan: str | None) -> None:
    """Menulis audit ke basis data hasil pemulihan dan memberi tahu Dekan (akuntabilitas: Admin IT tidak punya akses konten)."""
    async with get_session_factory()() as session:
        ada = None
        if oleh_id:
            ada = (await session.execute(select(pengguna.Pengguna.id).where(pengguna.Pengguna.id == UUID(oleh_id)))).scalar_one_or_none()
        await audit.catat(
            session,
            "pemeliharaan.pulih",
            pengguna_id=ada,
            peran=Peran.ADMIN_IT,
            entitas="backup",
            detail={"backup": nama, "pengaman": pengaman, "alasan": alasan, "oleh": oleh_nama},
        )
        for u in await pengguna.penerima(session, D):
            await notifikasi.kirim(
                session,
                u.id,
                "pemeliharaan.pulih",
                "Data sistem dipulihkan dari backup",
                f"{oleh_nama or 'Admin IT'} memulihkan data dari backup {nama}. Alasan: {alasan or '-'}",
                "/audit",
            )
        await session.commit()


@celery.task(name="simak.pulihkan")
def pulihkan(nama: str, oleh_id: str | None = None, oleh_nama: str | None = None, alasan: str | None = None) -> bool:
    layanan = LayananBackup()
    try:
        with status.kunci_kerja(BATAS_PULIH_DETIK):
            status.mulai_tugas(jenis="pulih", nama=nama, tahap="mulai", oleh=oleh_nama)
            status.atur_mode(True, BATAS_PULIH_DETIK)
            mode_dibiarkan = False
            try:
                _, pengaman = layanan.pulihkan(nama, oleh_nama, tahap=lambda t: status.atur_tugas(tahap=t))
                status.atur_tugas(tahap="mencatat hasil")
                jalankan(lambda: _catat_pulih(nama, pengaman.nama, oleh_id, oleh_nama, alasan))
                status.atur_tugas(status="selesai", tahap="selesai", pengaman=pengaman.nama)
                return True
            except GalatFatal as exc:
                mode_dibiarkan = True  # basis data tidak utuh: biarkan pengguna melihat pesan pemeliharaan
                status.atur_tugas(status="gagal", tahap="gagal", pesan=str(exc))
                return False
            except Exception as exc:
                pesan = str(exc) if isinstance(exc, GalatBackup) else "Terjadi kesalahan tak terduga; lihat log worker."
                logger.exception("Pemulihan %s gagal", nama)
                layanan.catat_riwayat("pulihkan", "gagal", nama=nama, oleh=oleh_nama, galat=pesan)
                status.atur_tugas(status="gagal", tahap="gagal", pesan=pesan)
                return False
            finally:
                if not mode_dibiarkan:
                    status.atur_mode(False)
    except status.SedangBerjalan:
        logger.warning("Pemulihan %s ditolak: operasi pemeliharaan lain masih berjalan.", nama)
        return False
