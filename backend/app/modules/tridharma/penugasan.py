"""Penugasan dosen per tahun akademik.

Seorang dosen dicatat sekali di ``dosen`` (identitas), sedangkan keanggotaannya pada suatu prodi di suatu tahun akademik
adalah satu baris ``dosen_prodi``. Jumlah dosen yang berbeda tiap tahun karenanya cukup berupa baris penugasan, tanpa
menggandakan identitas. Modul ini memuat dua jalan pintas agar mengisi tahun berikutnya tidak berarti mengetik ulang:

* ``PenugasanDosen.salin``: menyalin penugasan satu tahun ke tahun lain (dengan pratinjau).
* ``pisahkan_penugasan``: memetakan kolom penugasan pada baris impor dosen; dosen yang sudah dikenal dari NIDN/NUPTK hanya
  ditambah penugasannya.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import audit
from app.core.exceptions import AksesDitolak, LaporanTerkunci, ValidasiGagal
from app.core.permissions import SF, Pemanggil
from app.core.unit_of_work import UnitOfWork
from app.modules.laporan import public as laporan
from app.modules.referensi import public as referensi
from app.modules.tridharma import models as m
from app.modules.tridharma.schemas import SalinPenugasanIn

#: Total proporsi beban seorang dosen pada satu tahun tidak boleh melebihi 1 (toleransi pembulatan), agar tidak terhitung ganda (EC-01).
BATAS_PROPORSI = Decimal("1.0001")
BATAS_DILEWATI = 100

#: Kolom penugasan pada berkas impor dosen (``jenis_penugasan`` = ``jenis`` pada ``AfiliasiIn``, diberi awalan agar tidak ambigu).
KOLOM_PENUGASAN_IMPOR = ("prodi_kode", "tahun_akademik", "jenis_penugasan", "proporsi_beban", "sks_diampu")
_KOLOM_DARI_SKEMA = {"prodi_id": "prodi_kode", "tahun_akademik_id": "tahun_akademik", "jenis": "jenis_penugasan"}

ALASAN = {
    "nonaktif": "Dosen sudah ditandai tidak aktif.",
    "homebase_ada": "Dosen sudah punya homebase di tahun tujuan.",
    "proporsi_melebihi": "Total proporsi beban dosen di tahun tujuan akan melebihi 1.",
    "laporan_terkunci": "Laporan prodi sedang dikunci (menunggu validasi atau sudah disetujui).",
}


class KolomBermasalah(ValueError):
    """Isian baris impor tidak sah pada kolom tertentu; kolomnya ikut dilaporkan ke pengguna."""

    def __init__(self, kolom: str, pesan: str):
        super().__init__(pesan)
        self.kolom = kolom


def nama_kolom_impor(kolom: str) -> str:
    """``afiliasi.0.tahun_akademik_id`` → ``tahun_akademik``: galat validasi dilaporkan dengan nama kolom berkas, bukan nama skema."""
    bagian = kolom.split(".")
    return _KOLOM_DARI_SKEMA.get(bagian[-1], bagian[-1]) if bagian[0] == "afiliasi" else kolom


def pisahkan_penugasan(
    baris: dict[str, Any], prodi_kode: dict[str, UUID], tahun_kode: dict[str, UUID]
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Memisahkan kolom penugasan dari baris impor dosen: (baris tanpa kolom penugasan, isian ``AfiliasiIn`` atau None)."""
    sisa = {k: v for k, v in baris.items() if k not in KOLOM_PENUGASAN_IMPOR}
    isi: dict[str, Any] = {}
    for k in KOLOM_PENUGASAN_IMPOR:
        v = baris.get(k)
        v = v.strip() if isinstance(v, str) else v
        if v not in ("", None):
            isi[k] = v
    if not isi:
        return sisa, None
    if "prodi_kode" not in isi or "tahun_akademik" not in isi:
        kurang = "prodi_kode" if "prodi_kode" not in isi else "tahun_akademik"
        raise KolomBermasalah(
            kurang, "Penugasan tidak lengkap: isi prodi_kode dan tahun_akademik bersama-sama, atau kosongkan semua kolom penugasan."
        )
    kode = str(isi["prodi_kode"]).strip().upper()
    if "," in kode:
        raise KolomBermasalah(
            "prodi_kode", "Satu baris hanya boleh satu prodi; tulis dosen yang sama pada baris lain untuk prodi berikutnya."
        )
    pid = prodi_kode.get(kode)
    if pid is None:
        raise KolomBermasalah("prodi_kode", f"Kode prodi tidak dikenal: {isi['prodi_kode']} (lihat lembar 'referensi' pada templat).")
    tid = tahun_kode.get(str(isi["tahun_akademik"]).strip().upper())
    if tid is None:
        raise KolomBermasalah(
            "tahun_akademik", f"Tahun akademik tidak dikenal: {isi['tahun_akademik']} (lihat lembar 'referensi' pada templat)."
        )
    afiliasi: dict[str, Any] = {"prodi_id": pid, "tahun_akademik_id": tid}
    if "jenis_penugasan" in isi:
        afiliasi["jenis"] = str(isi["jenis_penugasan"]).strip().lower()
    for k in ("proporsi_beban", "sks_diampu"):
        if k in isi:
            afiliasi[k] = isi[k]
    return sisa, afiliasi


async def proporsi_terpakai(session: Any, dosen_id: UUID, tahun_id: UUID) -> Decimal:
    """Jumlah proporsi beban dosen pada satu tahun akademik, lintas semua prodi."""
    total = (
        await session.execute(
            select(func.coalesce(func.sum(m.DosenProdi.proporsi_beban), 0)).where(
                m.DosenProdi.dosen_id == dosen_id, m.DosenProdi.tahun_akademik_id == tahun_id
            )
        )
    ).scalar_one()
    return Decimal(total)


class PenugasanDosen:
    def __init__(self, uow: UnitOfWork):
        self.uow, self.session = uow, uow.session

    async def salin(self, pemanggil: Pemanggil, data: SalinPenugasanIn) -> dict[str, Any]:
        """Menyalin penugasan (prodi, jenis, proporsi beban) dari tahun asal ke tahun tujuan.

        Hanya menambah: penugasan yang sudah ada di tahun tujuan tidak disentuh, dan ``sks_diampu`` tidak ikut disalin karena
        beban SKS berbeda tiap tahun (angka lama yang basi lebih menyesatkan daripada kosong). Data dosen sendiri tidak berubah.
        """
        dari = await referensi.ambil_tahun_akademik(self.session, data.dari_tahun_id)
        ke = await referensi.ambil_tahun_akademik(self.session, data.ke_tahun_id)
        prodi = {p.id: p for p in await referensi.daftar_prodi(self.session)}
        boleh = set(prodi) if pemanggil.punya(SF) else set(pemanggil.cakupan_tulis().prodi_ids) & set(prodi)
        if data.prodi_id:
            if data.prodi_id not in boleh:
                raise AksesDitolak(alasan="di_luar_cakupan_prodi")
            boleh = {data.prodi_id}
        if not boleh:
            raise AksesDitolak(alasan="di_luar_cakupan_prodi")

        sumber = (
            await self.session.execute(
                select(m.DosenProdi, m.Dosen)
                .join(m.Dosen, m.Dosen.id == m.DosenProdi.dosen_id)
                .where(m.Dosen.deleted_at.is_(None), m.DosenProdi.tahun_akademik_id == dari.id, m.DosenProdi.prodi_id.in_(boleh))
                .order_by(m.Dosen.nama, m.DosenProdi.jenis, m.DosenProdi.id)  # homebase lebih dulu daripada pengampu
            )
        ).all()

        # Keadaan dosen di tahun tujuan (semua prodi, bukan hanya yang disalin) agar aturan homebase dan proporsi tetap terjaga.
        keadaan: dict[UUID, dict[str, Any]] = {}
        if sumber:
            baris_tujuan = (
                await self.session.execute(
                    select(m.DosenProdi).where(
                        m.DosenProdi.tahun_akademik_id == ke.id, m.DosenProdi.dosen_id.in_({d.id for _, d in sumber})
                    )
                )
            ).scalars()
            for b in baris_tujuan:
                k = keadaan.setdefault(b.dosen_id, {"prodi": set(), "homebase": False, "proporsi": Decimal(0)})
                k["prodi"].add(b.prodi_id)
                k["homebase"] = k["homebase"] or b.jenis == "homebase"
                k["proporsi"] += b.proporsi_beban

        terkunci: set[UUID] = set()
        for pid in {b.prodi_id for b, _ in sumber}:
            try:
                await laporan.wajib_tidak_terkunci(self.session, pid)
            except LaporanTerkunci:
                terkunci.add(pid)

        tambah: list[m.DosenProdi] = []
        dilewati: list[dict[str, Any]] = []
        sudah_ada = 0
        for b, d in sumber:
            k = keadaan.setdefault(d.id, {"prodi": set(), "homebase": False, "proporsi": Decimal(0)})
            alasan: str | None = None
            if b.prodi_id in k["prodi"]:
                sudah_ada += 1
                continue
            if data.hanya_aktif and not d.is_aktif:
                alasan = "nonaktif"
            elif b.prodi_id in terkunci:
                alasan = "laporan_terkunci"
            elif b.jenis == "homebase" and k["homebase"]:
                alasan = "homebase_ada"
            elif k["proporsi"] + b.proporsi_beban > BATAS_PROPORSI:
                alasan = "proporsi_melebihi"
            if alasan:
                dilewati.append(
                    {"dosen_id": d.id, "nama": d.nama, "prodi_kode": prodi[b.prodi_id].kode, "alasan": alasan, "pesan": ALASAN[alasan]}
                )
                continue
            k["prodi"].add(b.prodi_id)
            k["homebase"] = k["homebase"] or b.jenis == "homebase"
            k["proporsi"] += b.proporsi_beban
            tambah.append(
                m.DosenProdi(dosen_id=d.id, prodi_id=b.prodi_id, tahun_akademik_id=ke.id, jenis=b.jenis, proporsi_beban=b.proporsi_beban)
            )

        hasil = {
            "pratinjau": data.pratinjau,
            "dari": dari.kode,
            "ke": ke.kode,
            "disalin": len(tambah),
            "dosen": len({t.dosen_id for t in tambah}),
            "sudah_ada": sudah_ada,
            "jumlah_dilewati": len(dilewati),
            "dilewati": dilewati[:BATAS_DILEWATI],
        }
        if data.pratinjau or not tambah:
            return hasil
        async with self.uow:
            self.session.add_all(tambah)
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise ValidasiGagal(
                    "Penugasan bentrok dengan data yang baru saja diubah pengguna lain; periksa ulang lalu coba lagi."
                ) from exc
            await audit.catat(
                self.session,
                "dosen.salin_penugasan",
                pemanggil=pemanggil,
                entitas="dosen",
                prodi_id=data.prodi_id,
                detail={"dari": dari.kode, "ke": ke.kode, "disalin": len(tambah), "dilewati": len(dilewati)},
            )
        return hasil
