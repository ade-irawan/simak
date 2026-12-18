"""Penamaan, metadata, dan aturan retensi backup. Murni (tanpa I/O) agar mudah diuji."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("Asia/Jakarta")
JENIS = ("harian", "manual", "pra-pulih")
_POLA_NAMA = re.compile(r"^\d{8}-\d{6}-(harian|manual|pra-pulih)$")


def buat_nama(waktu: datetime, jenis: str) -> str:
    """Contoh: 20261021-000000-harian (waktu setempat, WIB)."""
    if jenis not in JENIS:
        raise ValueError(f"Jenis backup tidak dikenal: {jenis}")
    return f"{waktu.astimezone(ZONA):%Y%m%d-%H%M%S}-{jenis}"


def nama_valid(nama: str) -> bool:
    """Nama berasal dari URL, jadi hanya bentuk persis di atas yang diterima (mencegah path traversal)."""
    return bool(_POLA_NAMA.fullmatch(nama))


@dataclass(frozen=True)
class Meta:
    nama: str
    jenis: str
    dibuat_pada: datetime
    oleh: str | None
    versi_app: str
    revisi_alembic: str | None
    ukuran_db: int
    sha256_db: str
    jumlah_objek: int
    ukuran_objek: int
    sertakan_berkas: bool

    def ke_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["dibuat_pada"] = self.dibuat_pada.astimezone(UTC).isoformat()
        return d

    @classmethod
    def dari_dict(cls, d: dict[str, Any]) -> Meta:
        return cls(**{**d, "dibuat_pada": datetime.fromisoformat(d["dibuat_pada"])})


def pilih_hapus(daftar: list[Meta], sekarang: datetime, hari: int) -> list[str]:
    """Nama backup yang lebih tua dari ``hari`` hari. Backup terbaru tidak pernah dihapus, sehingga tetap ada
    cadangan walau penjadwalan sempat berhenti lebih lama dari masa retensi."""
    if not daftar:
        return []
    terbaru = max(daftar, key=lambda m: m.dibuat_pada)
    batas = sekarang - timedelta(days=hari)
    return sorted(m.nama for m in daftar if m.dibuat_pada < batas and m.nama != terbaru.nama)


def berkas_terpakai(objek_per_backup: list[list[dict[str, Any]]]) -> set[str]:
    """Berkas kolam objek yang masih dirujuk minimal satu backup tersisa; sisanya boleh dihapus."""
    return {o["berkas"] for objek in objek_per_backup for o in objek}
