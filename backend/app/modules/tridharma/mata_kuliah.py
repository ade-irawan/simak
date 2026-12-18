"""Mata kuliah per kurikulum: templat dan impor CSV/XLSX.

Mata kuliah adalah sumber angka grafik pemantauan kurikulum (total SKS, beban per semester, jenis, kelengkapan RPS) dan
bukti instrumen. Satu berkas dimuat untuk satu kurikulum yang dipilih pengguna, sehingga tidak perlu kolom kurikulum.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.exceptions import ValidasiGagal
from app.core.permissions import Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.infrastructure.documents.templat_impor import TIPE_CSV, TIPE_XLSX, buat_csv, buat_xlsx
from app.modules.tridharma import models as m
from app.modules.tridharma.registry import SPEC
from app.modules.tridharma.schemas import MataKuliahIn
from app.modules.tridharma.service import LayananDataInti
from app.modules.tridharma.templat import kolom_dari_skema

BATAS_BARIS = 2000
_YA = {"ya", "y", "iya"}
_TIDAK = {"tidak", "t"}


def _galat_validasi(exc: ValidationError) -> list[dict[str, str]]:
    return [{"kolom": ".".join(str(x) for x in e["loc"]), "pesan": e["msg"]} for e in exc.errors()]


def validasi_mata_kuliah(data: dict[str, Any]) -> MataKuliahIn:
    """Validasi penuh satu mata kuliah; kegagalan dilaporkan per kolom (422)."""
    try:
        return MataKuliahIn.model_validate(data)
    except ValidationError as exc:
        raise ValidasiGagal("Isian mata kuliah tidak sah.", details=_galat_validasi(exc)) from exc


def _rapikan_baris(mentah: dict[str, Any]) -> dict[str, Any]:
    """Sel kosong dilewati agar bawaan skema berlaku; angka murni pada kolom teks (mis. kode 101) dijadikan teks;
    'ya'/'tidak' diterima untuk kolom ada_rps."""
    hasil: dict[str, Any] = {}
    for kolom, nilai in mentah.items():
        if isinstance(nilai, str):
            nilai = nilai.strip()
        if nilai in ("", None):
            continue
        if kolom in ("kode", "nama") and not isinstance(nilai, str):
            nilai = str(int(nilai)) if isinstance(nilai, float) and nilai.is_integer() else str(nilai)
        elif kolom == "ada_rps" and isinstance(nilai, str):
            kecil = nilai.lower()
            nilai = True if kecil in _YA else False if kecil in _TIDAK else nilai
        hasil[kolom] = nilai
    return hasil


class ImporMataKuliah:
    def __init__(self, uow: UnitOfWork):
        self.uow, self.session = uow, uow.session
        self.kurikulum = LayananDataInti(SPEC["kurikulum"], uow)

    async def _kurikulum_boleh_tulis(self, pemanggil: Pemanggil, kurikulum_id: UUID) -> Any:
        kur = await self.kurikulum._muat(kurikulum_id)
        await self.kurikulum._wajib_tulis(pemanggil, {kur.prodi_id}, kur)
        return kur

    async def templat(self, pemanggil: Pemanggil, kurikulum_id: UUID, format: str) -> tuple[bytes, str, str]:
        kur = await self._kurikulum_boleh_tulis(pemanggil, kurikulum_id)
        kolom = kolom_dari_skema(MataKuliahIn, kode_prodi="", kode_tahun="")
        if format == "csv":
            return buat_csv(kolom), TIPE_CSV, "templat-impor-mata-kuliah.csv"
        catatan = [
            f"Berkas ini mengisi mata kuliah untuk kurikulum '{kur.nama}' ({kur.tahun_berlaku}). Pilih kurikulum lain bila perlu.",
            "Kode mata kuliah harus unik pada kurikulum; kode yang sudah ada dilaporkan sebagai baris bermasalah (ubah lewat tombol Ubah).",
            "Kolom ada_rps: TRUE bila rencana pembelajaran semester sudah tersedia.",
        ]
        contoh = [["MK102", "Kalkulus II", 3, 2, "wajib", "FALSE"]]
        return buat_xlsx("Mata kuliah", kolom, catatan=catatan, contoh_tambahan=contoh), TIPE_XLSX, "templat-impor-mata-kuliah.xlsx"

    async def impor(self, pemanggil: Pemanggil, kurikulum_id: UUID, nama: str, isi: bytes, *, atomik: bool) -> dict[str, Any]:
        await self._kurikulum_boleh_tulis(pemanggil, kurikulum_id)
        baris_mentah = LayananDataInti._baca_berkas(nama, isi)
        if len(baris_mentah) > BATAS_BARIS:
            raise ValidasiGagal(f"Maksimal {BATAS_BARIS} baris per impor.")
        berhasil, gagal = 0, []
        for no, mentah in enumerate(baris_mentah, start=2):  # baris 1 = judul
            try:
                data = MataKuliahIn.model_validate(_rapikan_baris(mentah)).model_dump()
                async with self.session.begin_nested():
                    self.session.add(m.MataKuliah(kurikulum_id=kurikulum_id, **data))
                    await self.session.flush()
                berhasil += 1
            except ValidationError as exc:
                gagal.extend({"baris": no, **g} for g in _galat_validasi(exc))
            except IntegrityError:
                gagal.append({"baris": no, "kolom": "kode", "pesan": "Kode mata kuliah sudah ada pada kurikulum ini."})
        if gagal and atomik:
            await self.session.rollback()
            return {"status": "dibatalkan", "baris_berhasil": 0, "baris_gagal": gagal}
        await audit.catat(
            self.session,
            "mata_kuliah.impor",
            pemanggil=pemanggil,
            entitas="kurikulum",
            entitas_id=kurikulum_id,
            detail={"berhasil": berhasil, "gagal": len(gagal)},
        )
        await self.session.commit()
        return {"status": "selesai", "baris_berhasil": berhasil, "baris_gagal": gagal}
