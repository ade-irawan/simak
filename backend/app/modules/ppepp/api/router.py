from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from app.core.exceptions import ValidasiGagal
from app.core.permissions import IT, SF, SP, A, D, K, Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.dependencies import butuh, get_uow
from app.modules.ppepp.api.schemas import (
    BatalkanSiklusIn,
    ButirStandarIn,
    ButirStandarPatch,
    HapusButirIn,
    PenetapanIn,
    PenetapanPatch,
    SiklusPpeppIn,
    StandarIn,
    StandarPatch,
    TahapanIn,
)
from app.modules.ppepp.application.impor_katalog import ImporKatalog
from app.modules.ppepp.application.layanan import LayananPpepp
from app.modules.ppepp.application.templat_katalog import buat_templat

router = APIRouter(tags=["ppepp"])
BATAS_IMPOR_BYTE = 5 * 1024 * 1024


def _svc(uow: UnitOfWork = Depends(get_uow)) -> LayananPpepp:
    return LayananPpepp(uow)


# ---- katalog standar SPM ----
@router.get("/standar-spm")
async def daftar_standar(_: Pemanggil = Depends(butuh(D, K, SP, SF, A, IT)), svc: LayananPpepp = Depends(_svc)):
    """Katalog standar mutu (isi pernyataan, luaran, target) terbuka dibaca semua peran; menulis hanya SF (dan validasi Dekan)."""
    return await svc.daftar_standar()


@router.post("/standar-spm", status_code=201)
async def buat_standar(data: StandarIn, pemanggil: Pemanggil = Depends(butuh(SF)), svc: LayananPpepp = Depends(_svc)):
    return await svc.buat_standar(pemanggil, data)


@router.patch("/standar-spm/{standar_id}")
async def ubah_standar(standar_id: UUID, data: StandarPatch, pemanggil: Pemanggil = Depends(butuh(SF)), svc: LayananPpepp = Depends(_svc)):
    return await svc.ubah_standar(pemanggil, standar_id, data)


@router.post("/standar-spm/{standar_id}/butir", status_code=201)
async def tambah_butir_standar(
    standar_id: UUID, data: ButirStandarIn, pemanggil: Pemanggil = Depends(butuh(SF)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.tambah_butir_standar(pemanggil, standar_id, data)


@router.patch("/butir-standar/{butir_id}")
async def ubah_butir_standar(
    butir_id: UUID, data: ButirStandarPatch, pemanggil: Pemanggil = Depends(butuh(SF)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.ubah_butir_standar(pemanggil, butir_id, data)


@router.post("/butir-standar/hapus")
async def hapus_butir_standar(data: HapusButirIn, pemanggil: Pemanggil = Depends(butuh(SF)), svc: LayananPpepp = Depends(_svc)):
    """Hapus massal butir terpilih. Butir yang sudah dipakai pada penetapan PPEPP dilewati dan dilaporkan."""
    return await svc.hapus_butir_standar(pemanggil, data.ids)


@router.get("/standar-spm/impor/templat")
async def templat_impor_katalog(
    format: str = Query("xlsx", pattern="^(xlsx|csv)$"),
    _: Pemanggil = Depends(butuh(SF)),
    uow: UnitOfWork = Depends(get_uow),
):
    isi, tipe, nama_berkas = await buat_templat(uow.session, format)
    return Response(isi, media_type=tipe, headers={"Content-Disposition": f'attachment; filename="{nama_berkas}"'})


@router.post("/standar-spm/impor")
async def impor_katalog(
    berkas: UploadFile = File(...),
    atomik: bool = Query(False, description="True = batalkan semuanya bila ada baris bermasalah"),
    pemanggil: Pemanggil = Depends(butuh(SF)),
    uow: UnitOfWork = Depends(get_uow),
):
    """Impor XLSX/CSV. Hanya MENAMBAH: butir yang nomornya sudah ada tidak diubah, butir lain tidak disentuh."""
    isi = await berkas.read(BATAS_IMPOR_BYTE + 1)
    if len(isi) > BATAS_IMPOR_BYTE:
        raise ValidasiGagal("Berkas impor terlalu besar (maks 5 MB).")
    return await ImporKatalog(uow).impor(pemanggil, berkas.filename or "impor.xlsx", isi, atomik=atomik)


@router.post("/standar-spm/{standar_id}/validasi")
async def validasi_standar(standar_id: UUID, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.validasi_standar(pemanggil, standar_id)


# ---- siklus PPEPP & penetapan (P1) ----
@router.get("/siklus-ppepp")
async def daftar_siklus(_: Pemanggil = Depends(butuh(D, K, SP, SF)), svc: LayananPpepp = Depends(_svc)):
    return await svc.daftar_siklus()


@router.post("/siklus-ppepp", status_code=201)
async def buat_siklus(data: SiklusPpeppIn, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.buat_siklus(pemanggil, data)


@router.get("/siklus-ppepp/{siklus_id}/penetapan")
async def daftar_penetapan(
    siklus_id: UUID, prodi_id: UUID | None = None, pemanggil: Pemanggil = Depends(butuh(D, K, SP, SF)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.daftar_penetapan(pemanggil, siklus_id, prodi_id)


@router.post("/siklus-ppepp/{siklus_id}/penetapan", status_code=201)
async def tambah_penetapan(siklus_id: UUID, data: PenetapanIn, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.tambah_penetapan(pemanggil, siklus_id, data)


@router.patch("/penetapan/{penetapan_id}")
async def ubah_penetapan(
    penetapan_id: UUID, data: PenetapanPatch, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.ubah_penetapan(pemanggil, penetapan_id, data)


@router.delete("/penetapan/{penetapan_id}")
async def batalkan_penetapan(penetapan_id: UUID, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.batalkan_penetapan(pemanggil, penetapan_id)


@router.post("/siklus-ppepp/{siklus_id}/tetapkan")
async def tetapkan(siklus_id: UUID, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.tetapkan(pemanggil, siklus_id)


@router.post("/siklus-ppepp/{siklus_id}/selesai")
async def selesai(siklus_id: UUID, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.selesaikan(pemanggil, siklus_id)


@router.post("/siklus-ppepp/{siklus_id}/batalkan")
async def batalkan_siklus(
    siklus_id: UUID, data: BatalkanSiklusIn | None = None, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.batalkan_siklus(pemanggil, siklus_id, data.alasan if data else None)


@router.get("/siklus-ppepp/{siklus_id}/dampak")
async def dampak_siklus(siklus_id: UUID, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.dampak_siklus(pemanggil, siklus_id)


@router.delete("/siklus-ppepp/{siklus_id}")
async def hapus_siklus(
    siklus_id: UUID, dengan_isian: bool = False, pemanggil: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.hapus_siklus(pemanggil, siklus_id, dengan_isian)


@router.get("/siklus-ppepp/{siklus_id}/rekap")
async def rekap(siklus_id: UUID, _: Pemanggil = Depends(butuh(D)), svc: LayananPpepp = Depends(_svc)):
    return await svc.rekap(siklus_id)


# ---- tahapan P2–P5 ----
@router.get("/penetapan/{penetapan_id}/tahapan")
async def tahapan(
    penetapan_id: UUID, prodi_id: UUID | None = None, pemanggil: Pemanggil = Depends(butuh(D, K, SP, SF)), svc: LayananPpepp = Depends(_svc)
):
    return await svc.tahapan(pemanggil, penetapan_id, prodi_id)


@router.put("/penetapan/{penetapan_id}/tahapan/{tahap}")
async def isi_tahapan(
    penetapan_id: UUID,
    tahap: str,
    data: TahapanIn,
    prodi_id: UUID | None = None,
    pemanggil: Pemanggil = Depends(butuh(K, SP, SF)),
    svc: LayananPpepp = Depends(_svc),
):
    return await svc.isi_tahapan(pemanggil, penetapan_id, tahap, prodi_id, data)
