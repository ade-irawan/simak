"""Impor katalog standar SPM dari XLSX/CSV. Sifatnya MENAMBAH: butir yang nomornya sudah ada tidak diubah.

Dua tata letak dikenali, keduanya lewat judul kolom (urutan kolom bebas):

* **templat** — satu lembar ``data`` dengan satu baris judul (``Standar``, ``Butir Standar``, ... , tahun-tahun target);
* **rekap standar** — tata letak draf rekap: dua baris judul (``Target Capaian`` di baris 1, tahun di baris 2),
  satu lembar per kelompok (nama lembar menjadi *kelompok*), sel Standar/Butir yang digabung.

Baris dengan ``Butir Standar`` kosong adalah *baris lanjutan*: luaran tambahan (a, b, c, …) milik butir di atasnya.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.exceptions import ValidasiGagal
from app.core.permissions import Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.modules.ppepp.domain import katalog as aturan
from app.modules.ppepp.domain.katalog import LamRingkas
from app.modules.ppepp.infrastructure.models import ButirStandarSpm, LuaranButirSpm, StandarSpm
from app.modules.referensi import public as referensi

MAKS_BARIS = 2000
_MAKS_BARIS_MENTAH = 20000  # pagar bila lembar memformat jutaan baris kosong
_LEMBAR_ABAIKAN = {"petunjuk", "contoh", "referensi", "standar", "lam"}

# judul kolom (dinormalisasi) → nama bidang
_ALIAS: dict[str, str] = {
    "standar": "standar",
    "butirstandar": "butir",
    "butir": "butir",
    "nomorbutir": "butir",
    "nomor": "butir",
    "pernyataanisistandar": "pernyataan",
    "pernyataan": "pernyataan",
    "isistandar": "pernyataan",
    "jenisluaran": "luaran",
    "luaran": "luaran",
    "indikatorkinerja": "luaran",  # rekap lama menamai kolom luaran 'Indikator Kinerja'
    "referensi": "referensi",
    "reference": "referensi",
    "statusindikatorkinerja": "status",
    "statusindikator": "status",
    "kelompok": "kelompok",
    "lam": "lam",
}
_SEMUA_PRODI = {"", "semua", "semuaprodi", "-", "all"}


@dataclass
class Lembar:
    nama: str | None
    baris: list[list[str]]  # sel sudah berupa teks rapi; nomor baris Excel = indeks + 1


@dataclass
class GalatBaris:
    lembar: str | None
    baris: int
    kolom: str
    pesan: str

    def dict(self) -> dict[str, Any]:
        return {"lembar": self.lembar, "baris": self.baris, "kolom": self.kolom, "pesan": self.pesan}


@dataclass
class LuaranMentah:
    jenis: str
    target: dict[str, str]


@dataclass
class ButirMentah:
    lembar: str | None
    baris: int
    standar_kode: str
    standar_nama: str
    nomor: str
    pernyataan: str
    kelompok: str | None
    lam: LamRingkas | None
    referensi: str | None
    status: str | None
    luaran: list[LuaranMentah] = field(default_factory=list)
    galat: list[GalatBaris] = field(default_factory=list)


# ---------------------------------------------------------------- pembacaan berkas
def baca_berkas(nama: str, isi: bytes) -> list[Lembar]:
    if nama.lower().endswith(".csv"):
        try:
            teks = isi.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValidasiGagal("CSV harus berkode UTF-8.") from exc
        return [Lembar(None, [[aturan.bersihkan(c) for c in r] for r in csv.reader(io.StringIO(teks))])]
    try:
        buku = load_workbook(io.BytesIO(isi), read_only=True, data_only=True)
    except Exception as exc:
        raise ValidasiGagal("Berkas harus CSV atau XLSX yang valid.") from exc
    lembar = list(buku.worksheets)
    bernama_data = [ws for ws in lembar if ws.title.strip().lower() == "data"]
    if bernama_data:  # templat: hanya lembar 'data' yang diimpor
        lembar = bernama_data
    else:
        lembar = [ws for ws in lembar if ws.title.strip().lower() not in _LEMBAR_ABAIKAN]
    hasil = []
    for ws in lembar:
        baris: list[list[str]] = []
        for r in ws.iter_rows(max_row=_MAKS_BARIS_MENTAH):
            baris.append([aturan.format_sel(getattr(c, "value", None), getattr(c, "number_format", None)) for c in r])
        hasil.append(Lembar(ws.title, baris))
    return hasil


@dataclass
class _Tata:
    kolom: dict[str, int]  # bidang → indeks kolom
    tahun: dict[int, str]  # indeks kolom → '2026/2027'
    awal_data: int  # indeks baris pertama berisi data


def _deteksi(baris: list[list[str]]) -> _Tata | None:
    for i, r in enumerate(baris[:12]):
        kolom: dict[str, int] = {}
        for j, sel in enumerate(r):
            bidang = _ALIAS.get(aturan.normalisasi(sel))
            if bidang and bidang not in kolom:
                kolom[bidang] = j
        if "butir" in kolom and "pernyataan" in kolom:
            tahun = {j: t for j, sel in enumerate(r) if (t := aturan.kunci_tahun(sel))}
            awal = i + 1
            if not tahun and i + 1 < len(baris):  # judul dua baris: tahun berada di bawah 'Target Capaian'
                tahun = {j: t for j, sel in enumerate(baris[i + 1]) if (t := aturan.kunci_tahun(sel))}
                if tahun:
                    awal = i + 2
            return _Tata(kolom, tahun, awal)
    return None


def _sel(r: list[str], tata: _Tata, bidang: str) -> str:
    j = tata.kolom.get(bidang)
    return r[j] if j is not None and j < len(r) else ""


def uraikan(lembar: Iterable[Lembar], daftar_lam: list[LamRingkas]) -> tuple[list[ButirMentah], list[GalatBaris], int]:
    """Mengubah baris berkas menjadi butir beserta luarannya. Mengembalikan (butir, galat umum, jumlah baris data)."""
    butir: list[ButirMentah] = []
    galat_umum: list[GalatBaris] = []
    jumlah = 0
    dikenali = False
    for lb in lembar:
        tata = _deteksi(lb.baris)
        if tata is None:
            continue
        dikenali = True
        if "standar" not in tata.kolom:
            galat_umum.append(GalatBaris(lb.nama, 1, "Standar", "Kolom 'Standar' tidak ada pada judul."))
            continue
        standar: tuple[str, str] | None = None
        saat_ini: ButirMentah | None = None
        nama_kelompok = None if (lb.nama or "").strip().lower() == "data" else lb.nama  # lembar templat bukan kelompok
        for idx in range(tata.awal_data, len(lb.baris)):
            r, no = lb.baris[idx], idx + 1
            if not any(r):
                continue
            jumlah += 1
            sel_standar = _sel(r, tata, "standar")
            if sel_standar:
                try:
                    standar = aturan.urai_standar(sel_standar)
                except ValueError as exc:
                    galat_umum.append(GalatBaris(lb.nama, no, "Standar", str(exc)))
                    standar, saat_ini = None, None
                    continue
            nomor = _sel(r, tata, "butir")
            jenis = _sel(r, tata, "luaran")
            target = {t: r[j] for j, t in tata.tahun.items() if j < len(r) and r[j]}
            if nomor:
                if standar is None:
                    galat_umum.append(GalatBaris(lb.nama, no, "Standar", "Standar belum disebut pada baris ini maupun di atasnya."))
                    saat_ini = None
                    continue
                kelompok = _sel(r, tata, "kelompok") or nama_kelompok or None
                saat_ini = ButirMentah(
                    lb.nama,
                    no,
                    standar[0],
                    standar[1],
                    nomor,
                    _sel(r, tata, "pernyataan"),
                    kelompok,
                    None,
                    _sel(r, tata, "referensi") or None,
                    _sel(r, tata, "status") or None,
                )
                butir.append(saat_ini)
                if len(nomor) > 40:
                    saat_ini.galat.append(GalatBaris(lb.nama, no, "Butir Standar", "Nomor butir terlalu panjang (maks 40 karakter)."))
                if len(saat_ini.pernyataan) < 3:
                    saat_ini.galat.append(GalatBaris(lb.nama, no, "Pernyataan Isi Standar", "Pernyataan wajib diisi (minimal 3 karakter)."))
                sel_lam = _sel(r, tata, "lam")
                if aturan.normalisasi(sel_lam) in _SEMUA_PRODI:
                    saat_ini.lam = aturan.cocokkan_lam(kelompok or "", daftar_lam)  # draf: LAM tersirat pada nama lembar
                else:
                    saat_ini.lam = aturan.cocokkan_lam(sel_lam, daftar_lam)
                    if saat_ini.lam is None:
                        saat_ini.galat.append(
                            GalatBaris(
                                lb.nama,
                                no,
                                "LAM",
                                f"LAM '{sel_lam}' tidak dikenal (lihat lembar 'lam' pada templat; kosongkan = semua prodi).",
                            )
                        )
            else:
                if saat_ini is None:
                    galat_umum.append(GalatBaris(lb.nama, no, "Butir Standar", "Baris lanjutan tanpa butir di atasnya."))
                    continue
                if _sel(r, tata, "pernyataan"):
                    saat_ini.galat.append(
                        GalatBaris(lb.nama, no, "Butir Standar", "Pernyataan terisi tetapi Butir Standar kosong; isi nomor butirnya.")
                    )
                    continue
                saat_ini.referensi = saat_ini.referensi or _sel(r, tata, "referensi") or None
                saat_ini.status = saat_ini.status or _sel(r, tata, "status") or None
            if jenis:
                saat_ini.luaran.append(LuaranMentah(jenis, target))
            elif target:
                saat_ini.galat.append(GalatBaris(lb.nama, no, "Jenis Luaran", "Target terisi tetapi Jenis Luaran kosong."))
    if not dikenali:
        raise ValidasiGagal(
            "Judul kolom tidak dikenali. Gunakan templat dari tombol 'Unduh templat' atau tata letak rekap standar "
            "(kolom Standar, Butir Standar, Pernyataan Isi Standar, Jenis Luaran, tahun target, Referensi, Status Indikator Kinerja)."
        )
    return butir, galat_umum, jumlah


# ---------------------------------------------------------------- layanan
class ImporKatalog:
    def __init__(self, uow: UnitOfWork):
        self.uow, self.session = uow, uow.session

    async def impor(self, pemanggil: Pemanggil | None, nama: str, isi: bytes, *, atomik: bool = False) -> dict[str, Any]:
        daftar_lam = [LamRingkas(lam.id, lam.kode) for lam in await referensi.daftar_lam(self.session)]
        butir, galat_umum, jumlah = uraikan(baca_berkas(nama, isi), daftar_lam)
        if jumlah > MAKS_BARIS:
            raise ValidasiGagal(f"Maksimal {MAKS_BARIS} baris per impor.")
        galat = galat_umum + [g for b in butir for g in b.galat]
        sah = [b for b in butir if not b.galat]
        if galat and atomik:
            return self._hasil("dibatalkan", [], 0, 0, [], galat)

        standar_ada = {s.kode: s for s in (await self.session.execute(select(StandarSpm))).scalars()}
        nomor_ada: dict[Any, set[str]] = {}
        for sid, nomor in (await self.session.execute(select(ButirStandarSpm.standar_id, ButirStandarSpm.nomor))).all():
            nomor_ada.setdefault(sid, set()).add(nomor)

        standar_baru: list[str] = []
        dilewati: list[dict[str, Any]] = []
        n_butir = n_luaran = 0
        tersentuh: set[Any] = set()
        async with self.uow:
            terlihat: set[tuple[str, str]] = set()
            for b in sah:
                if (b.standar_kode, b.nomor) in terlihat:
                    dilewati.append(self._lewati(b, "Nomor ganda dalam berkas; baris pertama yang dipakai."))
                    continue
                terlihat.add((b.standar_kode, b.nomor))
                s = standar_ada.get(b.standar_kode)
                if s is None:
                    s = StandarSpm(
                        kode=b.standar_kode,
                        nama=b.standar_nama,
                        dokumen_sumber=nama,
                        created_by=pemanggil.id if pemanggil else None,
                    )
                    self.session.add(s)
                    await self.session.flush()
                    standar_ada[s.kode] = s
                    standar_baru.append(s.kode)
                if b.nomor in nomor_ada.get(s.id, set()):
                    dilewati.append(self._lewati(b, "Sudah ada di katalog; tidak diubah."))
                    continue
                obj = ButirStandarSpm(
                    standar_id=s.id,
                    nomor=b.nomor,
                    pernyataan=b.pernyataan,
                    kelompok=b.kelompok,
                    lam_id=b.lam.id if b.lam else None,
                    referensi=b.referensi,
                    status_indikator=b.status,
                )
                self.session.add(obj)
                try:
                    await self.session.flush()
                except IntegrityError as exc:  # pragma: no cover - balapan dengan impor lain
                    raise ValidasiGagal(f"Butir {b.nomor} bertabrakan dengan data lain; ulangi impor.") from exc
                for urut, lu in enumerate(b.luaran, start=1):
                    self.session.add(LuaranButirSpm(butir_standar_id=obj.id, urutan=urut, jenis_luaran=lu.jenis, target=lu.target))
                    n_luaran += 1
                nomor_ada.setdefault(s.id, set()).add(b.nomor)
                tersentuh.add(s.id)
                n_butir += 1
            for s in standar_ada.values():
                if s.id in tersentuh:
                    s.divalidasi_oleh = s.divalidasi_pada = None  # katalog berubah → perlu divalidasi ulang Dekan
            await audit.catat(
                self.session,
                "standar_spm.impor",
                pemanggil=pemanggil,
                entitas="standar_spm",
                detail={
                    "berkas": nama,
                    "butir_ditambahkan": n_butir,
                    "luaran_ditambahkan": n_luaran,
                    "standar_baru": standar_baru,
                    "dilewati": len(dilewati),
                    "gagal": len(galat),
                },
            )
        return self._hasil("selesai", standar_baru, n_butir, n_luaran, dilewati, galat)

    @staticmethod
    def _lewati(b: ButirMentah, alasan: str) -> dict[str, Any]:
        return {"lembar": b.lembar, "baris": b.baris, "standar": b.standar_kode, "nomor": b.nomor, "alasan": alasan}

    @staticmethod
    def _hasil(
        status: str, standar_baru: list[str], n_butir: int, n_luaran: int, dilewati: list[dict[str, Any]], galat: list[GalatBaris]
    ) -> dict[str, Any]:
        return {
            "status": status,
            "standar_baru": standar_baru,
            "butir_ditambahkan": n_butir,
            "luaran_ditambahkan": n_luaran,
            "butir_dilewati": dilewati,
            "baris_gagal": [g.dict() for g in galat],
        }


__all__ = ["ImporKatalog", "baca_berkas", "uraikan", "MAKS_BARIS"]
