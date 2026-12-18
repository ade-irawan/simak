from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.ppepp.domain.entities import StatusTahapan
from app.modules.ppepp.domain.katalog import kunci_tahun


class Dasar(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StandarIn(Dasar):
    kode: str = Field(min_length=1)
    nama: str = Field(min_length=3)
    kategori: str | None = None
    dokumen_sumber: str | None = None
    versi: str | None = None
    is_aktif: bool = True


class StandarPatch(Dasar):
    nama: str | None = None
    kategori: str | None = None
    dokumen_sumber: str | None = None
    versi: str | None = None
    is_aktif: bool | None = None


class LuaranIn(Dasar):
    """Satu jenis luaran dan targetnya per tahun akademik, mis. ``{"2026/2027": "Tersedia"}``."""

    jenis_luaran: str = Field(min_length=1, max_length=4000)
    target: dict[str, str] = Field(default_factory=dict)

    @field_validator("jenis_luaran")
    @classmethod
    def _rapi(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Jenis luaran tidak boleh kosong")
        return v

    @field_validator("target")
    @classmethod
    def _tahun_sah(cls, v: dict[str, str]) -> dict[str, str]:
        hasil: dict[str, str] = {}
        for tahun, nilai in v.items():
            kunci = kunci_tahun(tahun)
            if kunci is None:
                raise ValueError(f"Tahun target '{tahun}' tidak sah; gunakan format 2026/2027")
            if nilai and nilai.strip():
                hasil[kunci] = nilai.strip()
        return hasil


def _teks_atau_none(v: str | None) -> str | None:
    return v.strip() or None if isinstance(v, str) else v


class ButirStandarIn(Dasar):
    nomor: str = Field(min_length=1, max_length=40)
    pernyataan: str = Field(min_length=3)
    kelompok: str | None = None
    lam_id: UUID | None = Field(default=None, description="Kosong = berlaku untuk semua prodi")
    referensi: str | None = None
    status_indikator: str | None = None
    is_aktif: bool = True
    luaran: list[LuaranIn] = Field(default_factory=list)
    instrumen_butir_ids: list[UUID] = Field(default_factory=list, description="Butir instrumen LAM yang dipenuhi")

    @field_validator("kelompok", "referensi", "status_indikator", mode="before")
    @classmethod
    def _rapi(cls, v: str | None) -> str | None:
        return _teks_atau_none(v)

    @field_validator("nomor", mode="before")
    @classmethod
    def _nomor(cls, v: str) -> str:
        return v.strip() if isinstance(v, str) else v


class ButirStandarPatch(Dasar):
    nomor: str | None = Field(default=None, min_length=1, max_length=40)
    pernyataan: str | None = Field(default=None, min_length=3)
    kelompok: str | None = None
    lam_id: UUID | None = None
    referensi: str | None = None
    status_indikator: str | None = None
    is_aktif: bool | None = None
    luaran: list[LuaranIn] | None = Field(default=None, description="Bila diisi, menggantikan seluruh luaran butir")
    instrumen_butir_ids: list[UUID] | None = None

    @field_validator("kelompok", "referensi", "status_indikator", mode="before")
    @classmethod
    def _rapi(cls, v: str | None) -> str | None:
        return _teks_atau_none(v)


class HapusButirIn(Dasar):
    ids: list[UUID] = Field(min_length=1, max_length=500)


class BatalkanSiklusIn(Dasar):
    alasan: str | None = Field(default=None, max_length=500)

    @field_validator("alasan")
    @classmethod
    def _rapi(cls, v: str | None) -> str | None:
        return _teks_atau_none(v)


class SiklusPpeppIn(Dasar):
    nama: str = Field(min_length=3)
    tahun_akademik_id: UUID
    tanggal_mulai: date
    tanggal_selesai: date | None = None
    siklus_sebelumnya_id: UUID | None = None

    @model_validator(mode="after")
    def _rentang(self) -> SiklusPpeppIn:
        if self.tanggal_selesai and self.tanggal_selesai <= self.tanggal_mulai:
            raise ValueError("tanggal_selesai harus setelah tanggal_mulai")
        return self


class PenetapanIn(Dasar):
    butir_standar_id: UUID
    prodi_id: UUID | None = Field(default=None, description="Kosong = berlaku untuk semua prodi")
    nomor_butir: str = Field(min_length=1)
    isi: str = Field(min_length=3)
    indikator: str = Field(min_length=3)
    target_nilai: Decimal | None = None
    target_satuan: str | None = None
    target_deskripsi: str | None = None
    periode_mulai: date | None = None
    periode_selesai: date | None = None
    penanggung_jawab_id: UUID | None = None

    @model_validator(mode="after")
    def _periode(self) -> PenetapanIn:
        if self.periode_mulai and self.periode_selesai and self.periode_selesai < self.periode_mulai:
            raise ValueError("periode_selesai tidak boleh sebelum periode_mulai")
        return self


class PenetapanPatch(Dasar):
    row_version: int
    nomor_butir: str | None = None
    isi: str | None = None
    indikator: str | None = None
    target_nilai: Decimal | None = None
    target_satuan: str | None = None
    target_deskripsi: str | None = None
    periode_mulai: date | None = None
    periode_selesai: date | None = None
    penanggung_jawab_id: UUID | None = None


class TahapanIn(Dasar):
    row_version: int
    status: StatusTahapan
    uraian: str | None = None
    capaian_nilai: Decimal | None = None
    capaian_deskripsi: str | None = None
    temuan: str | None = None
    tindak_lanjut: str | None = None
    tenggat: date | None = None
    bukti_id: list[UUID] = Field(default_factory=list)
