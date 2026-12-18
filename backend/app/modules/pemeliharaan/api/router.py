"""Backup & pemulihan (Admin IT). ``GET /pemeliharaan/status`` terbuka agar halaman tetap dapat memantau kemajuan
saat basis data sedang diganti (autentikasi bergantung pada basis data)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.permissions import IT, Pemanggil
from app.dependencies import butuh
from app.infrastructure.backup import status
from app.modules.pemeliharaan.application.layanan import LayananPemeliharaan

router = APIRouter(tags=["pemeliharaan"])


class PulihkanIn(BaseModel):
    konfirmasi: str = Field(description="Harus berisi PULIHKAN")
    alasan: str = Field(min_length=5, max_length=500)


def _svc(session: AsyncSession = Depends(get_session)) -> LayananPemeliharaan:
    return LayananPemeliharaan(session)


@router.get("/pemeliharaan/status")
async def status_tugas() -> dict:
    """Kemajuan tugas terkini tanpa data sensitif. Bila Redis tak terjangkau, dianggap tidak ada tugas."""
    try:
        tugas = await asyncio.to_thread(status.baca_tugas)
    except Exception:
        tugas = None
    if tugas:
        tugas = {k: tugas.get(k) for k in ("jenis", "status", "tahap", "nama", "mulai", "diperbarui", "pesan") if tugas.get(k) is not None}
    return {"tugas": tugas}


@router.get("/pemeliharaan/backup")
async def daftar_backup(pemanggil: Pemanggil = Depends(butuh(IT)), svc: LayananPemeliharaan = Depends(_svc)):
    return await svc.daftar(pemanggil)


@router.post("/pemeliharaan/backup", status_code=202)
async def backup_sekarang(pemanggil: Pemanggil = Depends(butuh(IT)), svc: LayananPemeliharaan = Depends(_svc)):
    await svc.backup_manual(pemanggil, pemanggil.nama)
    return {"status": "antre"}


@router.post("/pemeliharaan/backup/{nama}/pulihkan", status_code=202)
async def pulihkan(nama: str, data: PulihkanIn, pemanggil: Pemanggil = Depends(butuh(IT)), svc: LayananPemeliharaan = Depends(_svc)):
    await svc.pulihkan(pemanggil, pemanggil.nama, nama, data.konfirmasi, data.alasan)
    return {"status": "antre"}
