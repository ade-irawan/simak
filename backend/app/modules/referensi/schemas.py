from __future__ import annotations

import re
from datetime import date
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator, model_validator


class ProdiOut(BaseModel):
    id: UUID
    kode: str
    nama: str
    jenjang: str
    lam: str
    lam_id: UUID


_KODE_TAHUN = re.compile(r"^(\d{4})/(\d{4})$")


def _kode_tahun_sah(v: str | None) -> str | None:
    """'2026/2027' (tahun kedua = tahun pertama + 1); spasi di ujung dan di sekitar garis miring dibuang."""
    if v is None:
        return None
    m = _KODE_TAHUN.match(re.sub(r"\s+", "", v))
    if m is None or int(m.group(2)) != int(m.group(1)) + 1:
        raise ValueError("Kode tahun akademik berbentuk AAAA/AAAA+1, mis. 2026/2027")
    return f"{m.group(1)}/{m.group(2)}"


class TahunAkademikIn(BaseModel):
    kode: str
    tanggal_mulai: date
    tanggal_selesai: date
    is_aktif: bool = False

    _kode = field_validator("kode")(_kode_tahun_sah)

    @model_validator(mode="after")
    def _rentang(self) -> TahunAkademikIn:
        if self.tanggal_selesai <= self.tanggal_mulai:
            raise ValueError("tanggal_selesai harus setelah tanggal_mulai")
        return self


class TahunAkademikPatch(BaseModel):
    kode: str | None = None
    tanggal_mulai: date | None = None
    tanggal_selesai: date | None = None
    is_aktif: bool | None = None

    _kode = field_validator("kode")(_kode_tahun_sah)


class TahunAkademikOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kode: str
    tanggal_mulai: date
    tanggal_selesai: date
    is_aktif: bool


class PengaturanOut(BaseModel):
    kunci: str
    nilai: Any
    deskripsi: str | None = None


class PengaturanIn(BaseModel):
    nilai: Any
