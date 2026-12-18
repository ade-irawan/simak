"""Ringkasan data inti untuk grafik pemantauan Kaprodi dan Dekan.

Setiap sumber data inti menghasilkan kartu angka dan beberapa grafik yang siap digambar klien. Cakupan prodi mengikuti daftar
datanya (``Penangan.saring`` + ``cakupan_baca``), jadi Kaprodi hanya melihat prodinya dan angka totalnya tidak menghitung ganda
data yang diatribusikan ke beberapa prodi. Perbandingan antarprodi hanya muncul bila ada lebih dari satu prodi dalam cakupan.

Bentuk grafik::

    {"id": "status", "judul": "...", "jenis": "donat|batang|batang_tumpuk|garis", "satuan": "orang" | "Rp" | "%" | None,
     "kategori": ["2024/2025", ...], "seri": [{"nama": "Pendaftar", "nilai": [120, 140]}], "catatan": None}
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Select, distinct, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AksesDitolak, TidakDitemukan
from app.core.permissions import Pemanggil
from app.modules.referensi import public as referensi
from app.modules.tridharma import models as m
from app.modules.tridharma.registry import Spec

LABEL: dict[str, str] = {
    "tetap": "Tetap",
    "tidak_tetap": "Tidak tetap",
    "praktisi": "Praktisi",
    "tenaga_pengajar": "Tenaga pengajar",
    "asisten_ahli": "Asisten ahli",
    "lektor": "Lektor",
    "lektor_kepala": "Lektor kepala",
    "guru_besar": "Guru besar",
    "s1": "S1",
    "s2": "S2",
    "s3": "S3",
    "profesi": "Profesi",
    "spesialis": "Spesialis",
    "ruang_kuliah": "Ruang kuliah",
    "laboratorium": "Laboratorium",
    "perpustakaan": "Perpustakaan",
    "peralatan": "Peralatan",
    "perangkat_lunak": "Perangkat lunak",
    "lainnya": "Lainnya",
    "baik": "Baik",
    "rusak_ringan": "Rusak ringan",
    "rusak_berat": "Rusak berat",
    "perolehan": "Perolehan dana",
    "penggunaan": "Penggunaan dana",
    "wajib": "Wajib",
    "pilihan": "Pilihan",
    "internasional": "Internasional",
    "nasional": "Nasional",
    "lokal": "Lokal",
    "wilayah": "Wilayah",
    "pt_mandiri": "Perguruan tinggi (mandiri)",
    "dalam_negeri": "Dalam negeri",
    "luar_negeri": "Luar negeri",
    "internasional_bereputasi": "Internasional bereputasi",
    "nasional_terakreditasi": "Nasional terakreditasi",
    "bab_buku": "Bab buku",
    "paten_sederhana": "Paten sederhana",
    "hak_cipta": "Hak cipta",
    "desain_industri": "Desain industri",
    "teknologi_tepat_guna": "Teknologi tepat guna",
}
URUTAN_TETAP: dict[str, list[str]] = {
    "jabatan": ["tenaga_pengajar", "asisten_ahli", "lektor", "lektor_kepala", "guru_besar"],
    "pendidikan": ["s1", "s2", "spesialis", "profesi", "s3"],
    "kondisi": ["baik", "rusak_ringan", "rusak_berat"],
}


def label(kode: Any) -> str:
    if kode is None or kode == "":
        return "Tidak diisi"
    teks = str(kode)
    return LABEL.get(teks) or teks.replace("_", " ").capitalize()


def angka(x: Any) -> float | int:
    if x is None:
        return 0
    if isinstance(x, Decimal):
        return float(x) if x != x.to_integral_value() else int(x)
    return x


def grafik(
    id_: str,
    judul: str,
    jenis: str,
    kategori: Sequence[str],
    seri: list[tuple[str, Sequence[Any]]],
    satuan: str | None = None,
    catatan: str | None = None,
) -> dict[str, Any]:
    return {
        "id": id_,
        "judul": judul,
        "jenis": jenis,
        "satuan": satuan,
        "kategori": list(kategori),
        "seri": [{"nama": n, "nilai": [angka(v) for v in nilai]} for n, nilai in seri],
        "catatan": catatan,
    }


def kartu(label_: str, nilai: Any, satuan: str | None = None, ket: str | None = None) -> dict[str, Any]:
    return {"label": label_, "nilai": angka(nilai) if not isinstance(nilai, str) else nilai, "satuan": satuan, "keterangan": ket}


def persen(bagian: Any, total: Any) -> float | None:
    return round(float(bagian) * 100 / float(total), 1) if total else None


def urutkan(pasangan: list[tuple[Any, Any]], urutan: list[str] | None = None) -> list[tuple[Any, Any]]:
    if urutan:
        indeks = {k: i for i, k in enumerate(urutan)}
        return sorted(pasangan, key=lambda p: (indeks.get(p[0], len(indeks)), str(p[0])))
    return sorted(pasangan, key=lambda p: -float(p[1] or 0))


class Konteks:
    """Bahan bersama penyusun grafik: sesi, cakupan, prodi yang terlihat, dan peta nama tahun."""

    def __init__(self, session: AsyncSession, spec: Spec, pemanggil: Pemanggil, prodi_id: UUID | None, tahun_id: UUID | None = None):
        self.session, self.spec = session, spec
        self.cakupan = pemanggil.cakupan_baca()
        self.prodi_id = prodi_id
        #: hanya bermakna bagi sumber yang keanggotaannya per tahun (dosen); sumber lain menampilkan deret semua tahun
        self.tahun_id = tahun_id
        self.prodi: dict[UUID, Any] = {}
        self.prodi_ids: list[UUID] = []
        self.tahun: dict[UUID, str] = {}

    async def muat(self) -> None:
        semua = await referensi.daftar_prodi(self.session)
        if self.prodi_id:
            terlihat = [p for p in semua if p.id == self.prodi_id]
        elif self.cakupan.semua:
            terlihat = semua
        else:
            terlihat = [p for p in semua if p.id in self.cakupan.prodi_ids]
        self.prodi = {p.id: p for p in terlihat}
        self.prodi_ids = [p.id for p in terlihat]
        self.tahun = {t.id: t.kode for t in await referensi.daftar_tahun_akademik(self.session)}
        if self.tahun_id and self.tahun_id not in self.tahun:
            raise TidakDitemukan("Tahun akademik tidak ditemukan.")

    @property
    def banyak_prodi(self) -> bool:
        return len(self.prodi_ids) > 1

    def dasar(self) -> Select[Any]:
        """Data sumber yang boleh dibaca pemanggil (tanpa yang dihapus lunak), sama dengan daftar datanya."""
        model = self.spec.model
        stmt = select(model)
        if hasattr(model, "deleted_at"):
            stmt = stmt.where(model.deleted_at.is_(None))
        for kolom, nilai in self.spec.tetap.items():
            stmt = stmt.where(getattr(model, kolom) == nilai)
        return self.spec.penangan.saring(stmt, model, self.cakupan, self.prodi_id, self.tahun_id)

    async def semua(self, stmt: Select[Any]) -> list[Any]:
        return list((await self.session.execute(stmt)).all())

    async def skalar(self, stmt: Select[Any]) -> Any:
        return (await self.session.execute(stmt)).scalar_one()

    def nama_tahun(self, tid: UUID) -> str:
        return self.tahun.get(tid, "?")

    def per_prodi(
        self, judul: str, id_: str, hitung: dict[UUID, Any], satuan: str | None, catatan: str | None = None
    ) -> dict[str, Any] | None:
        """Grafik batang perbandingan antarprodi; hanya bila cakupan lebih dari satu prodi."""
        if not self.banyak_prodi:
            return None
        urut = sorted(self.prodi_ids, key=lambda p: self.prodi[p].nama)
        return grafik(
            id_, judul, "batang", [self.prodi[p].nama for p in urut], [("Jumlah", [hitung.get(p, 0) for p in urut])], satuan, catatan
        )


Penyusun = Callable[[Konteks], Any]


def _tahun_urut(k: Konteks, ids: set[UUID]) -> list[UUID]:
    return sorted(ids, key=lambda t: k.nama_tahun(t))


# ----------------------------------------------------------------------------------------------------- dosen
CATATAN_ATRIBUT_DOSEN = "Menurut data dosen saat ini, bukan riwayat."


async def _dosen(k: Konteks) -> dict[str, Any]:
    """Tanpa tahun: dosen yang masih aktif. Dengan tahun: dosen yang bertugas pada tahun itu (``dosen_prodi``), termasuk yang
    kini sudah tidak aktif, karena jumlah dosen tahun lalu tidak boleh berubah hanya karena seseorang pindah."""
    tahun = k.tahun_id
    sufiks = f" (TA {k.nama_tahun(tahun)})" if tahun else ""
    dasar = k.dasar()
    if not tahun:
        dasar = dasar.where(m.Dosen.is_aktif.is_(True))
    sub = dasar.subquery()
    total = await k.skalar(select(func.count()).select_from(sub))
    bersertifikat = await k.skalar(select(func.count()).select_from(sub).where(sub.c.punya_sertifikat_pendidik.is_(True)))
    s3 = await k.skalar(select(func.count()).select_from(sub).where(sub.c.pendidikan_tertinggi == "s3"))

    async def kelompok(kolom: str, urutan: list[str] | None = None) -> tuple[list[str], list[int]]:
        baris = [(r[0], r[1]) for r in await k.semua(select(sub.c[kolom], func.count()).group_by(sub.c[kolom]))]
        baris = urutkan(baris, urutan)
        return [label(b[0]) for b in baris], [b[1] for b in baris]

    catatan = CATATAN_ATRIBUT_DOSEN if tahun else None
    grafik_ = []
    # Jumlah dosen berbeda dari tahun ke tahun; dosen yang sama di beberapa tahun / beberapa prodi dihitung sekali per tahun.
    per_tahun = await k.semua(
        select(m.DosenProdi.tahun_akademik_id, func.count(distinct(m.DosenProdi.dosen_id)))
        .join(m.Dosen, m.Dosen.id == m.DosenProdi.dosen_id)
        .where(m.Dosen.deleted_at.is_(None), m.DosenProdi.prodi_id.in_(k.prodi_ids))
        .group_by(m.DosenProdi.tahun_akademik_id)
    )
    if per_tahun:
        per_tahun.sort(key=lambda r: k.nama_tahun(r[0]))
        grafik_.append(
            grafik(
                "per_tahun",
                "Jumlah dosen per tahun akademik",
                "batang",
                [k.nama_tahun(r[0]) for r in per_tahun],
                [("Dosen", [r[1] for r in per_tahun])],
                "orang",
                "Dosen yang bertugas pada tahun itu; dosen lintas prodi dihitung sekali." if k.banyak_prodi else None,
            )
        )
    kat, nilai = await kelompok("status_kepegawaian")
    grafik_.append(grafik("status", f"Status kepegawaian{sufiks}", "donat", kat, [("Dosen", nilai)], "orang", catatan))
    kat, nilai = await kelompok("jabatan_akademik", URUTAN_TETAP["jabatan"])
    grafik_.append(grafik("jabatan", f"Jabatan akademik{sufiks}", "batang", kat, [("Dosen", nilai)], "orang", catatan))
    kat, nilai = await kelompok("pendidikan_tertinggi", URUTAN_TETAP["pendidikan"])
    grafik_.append(grafik("pendidikan", f"Pendidikan tertinggi{sufiks}", "batang", kat, [("Dosen", nilai)], "orang", catatan))
    if k.banyak_prodi:
        per_prodi = (
            select(m.DosenProdi.prodi_id, func.count(distinct(m.DosenProdi.dosen_id)))
            .join(m.Dosen, m.Dosen.id == m.DosenProdi.dosen_id)
            .where(m.Dosen.deleted_at.is_(None), m.DosenProdi.prodi_id.in_(k.prodi_ids))
            .group_by(m.DosenProdi.prodi_id)
        )
        per_prodi = per_prodi.where(m.DosenProdi.tahun_akademik_id == tahun) if tahun else per_prodi.where(m.Dosen.is_aktif.is_(True))
        hitung = dict((r[0], r[1]) for r in await k.semua(per_prodi))
        g = k.per_prodi(
            f"Dosen per program studi{sufiks}" if tahun else "Dosen aktif per program studi",
            "per_prodi",
            hitung,
            "orang",
            "Dosen yang bertugas di lebih dari satu prodi dihitung di tiap prodi.",
        )
        if g:
            grafik_.append(g)
    return {
        "kartu": [
            kartu("Dosen" if tahun else "Dosen aktif", total, "orang", f"TA {k.nama_tahun(tahun)}" if tahun else None),
            kartu("Bersertifikat pendidik", persen(bersertifikat, total) or 0, "%"),
            kartu("Berpendidikan S3", persen(s3, total) or 0, "%"),
        ],
        "grafik": grafik_,
    }


# ------------------------------------------------------------------------------------------ statistik mahasiswa
async def _mahasiswa(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    baris = await k.semua(
        select(
            sub.c.tahun_akademik_id,
            func.coalesce(func.sum(sub.c.daya_tampung), 0),
            func.coalesce(func.sum(sub.c.pendaftar), 0),
            func.coalesce(func.sum(sub.c.lulus_seleksi), 0),
            func.coalesce(func.sum(func.coalesce(sub.c.maba_reguler, 0) + func.coalesce(sub.c.maba_transfer, 0)), 0),
            func.coalesce(func.sum(sub.c.aktif_reguler), 0),
            func.coalesce(func.sum(sub.c.aktif_transfer), 0),
            func.sum(sub.c.mahasiswa_asing),  # NULL bila tidak pernah diisi, agar beda dari "0 mahasiswa asing"
        ).group_by(sub.c.tahun_akademik_id)
    )
    baris.sort(key=lambda r: k.nama_tahun(r[0]))
    tahun = [k.nama_tahun(r[0]) for r in baris]
    grafik_ = [
        grafik(
            "penerimaan",
            "Penerimaan mahasiswa baru",
            "garis",
            tahun,
            [
                ("Daya tampung", [r[1] for r in baris]),
                ("Pendaftar", [r[2] for r in baris]),
                ("Lulus seleksi", [r[3] for r in baris]),
                ("Mahasiswa baru", [r[4] for r in baris]),
            ],
            "orang",
        ),
        grafik(
            "aktif",
            "Mahasiswa aktif",
            "batang_tumpuk",
            tahun,
            [("Reguler", [r[5] for r in baris]), ("Transfer", [r[6] for r in baris])],
            "orang",
        ),
    ]
    if any(r[7] is not None for r in baris):
        grafik_.append(
            grafik(
                "asing",
                "Mahasiswa asing",
                "batang",
                tahun,
                [("Mahasiswa asing", [r[7] for r in baris])],
                "orang",
                "Dicatat terpisah; tidak dijumlahkan ke mahasiswa aktif reguler/transfer.",
            )
        )
    kartu_: list[dict[str, Any]] = []
    if baris:
        t = baris[-1]
        kartu_ = [
            kartu("Mahasiswa aktif", t[5] + t[6], "orang", f"TA {tahun[-1]}"),
            kartu("Pendaftar per daya tampung", round(float(t[2]) / float(t[1]), 2) if t[1] else "—", "×", f"TA {tahun[-1]}"),
            kartu("Pendaftar yang lulus seleksi", persen(t[3], t[2]) if t[2] else "—", "%" if t[2] else None, f"TA {tahun[-1]}"),
        ]
        if t[7] is not None:
            kartu_.append(kartu("Mahasiswa asing", t[7], "orang", f"TA {tahun[-1]}"))
        if k.banyak_prodi:
            terakhir = max(baris, key=lambda r: k.nama_tahun(r[0]))[0]
            per = dict(
                (r[0], r[1])
                for r in await k.semua(
                    select(sub.c.prodi_id, func.coalesce(sub.c.aktif_reguler, 0) + func.coalesce(sub.c.aktif_transfer, 0)).where(
                        sub.c.tahun_akademik_id == terakhir
                    )
                )
            )
            g = k.per_prodi(f"Mahasiswa aktif per program studi (TA {k.nama_tahun(terakhir)})", "per_prodi", per, "orang")
            if g:
                grafik_.append(g)
    return {"kartu": kartu_, "grafik": grafik_}


# --------------------------------------------------------------------------------------------- statistik lulusan
async def _lulusan(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    rows = await k.semua(
        select(
            sub.c.tahun_akademik_id,
            sub.c.jumlah_lulusan,
            sub.c.lulus_tepat_waktu,
            sub.c.ipk_rata,
            sub.c.masa_studi_rata_tahun,
            sub.c.prodi_id,
        )
    )
    per: dict[UUID, list[Any]] = defaultdict(list)
    for r in rows:
        per[r[0]].append(r)
    tahun_ids = _tahun_urut(k, set(per))
    jumlah, tepat, ipk, masa = [], [], [], []
    for t in tahun_ids:
        rs = per[t]
        n = sum(r[1] or 0 for r in rs)
        jumlah.append(n)
        tepat.append(persen(sum(r[2] or 0 for r in rs), n))

        def rata(idx: int, rs: list[Any] = rs, n: int = n) -> float | None:
            ada = [(float(r[idx]), r[1] or 0) for r in rs if r[idx] is not None]
            if not ada:
                return None
            bobot = sum(b for _, b in ada)
            return round(sum(v * b for v, b in ada) / bobot, 2) if bobot else round(sum(v for v, _ in ada) / len(ada), 2)

        ipk.append(rata(3))
        masa.append(rata(4))
    tahun = [k.nama_tahun(t) for t in tahun_ids]
    grafik_ = [
        grafik("jumlah", "Jumlah lulusan per tahun", "batang", tahun, [("Lulusan", jumlah)], "orang"),
        grafik("tepat_waktu", "Lulusan tepat waktu", "garis", tahun, [("Tepat waktu", tepat)], "%"),
        grafik(
            "ipk_masa_studi",
            "IPK rata-rata dan masa studi",
            "garis",
            tahun,
            [("IPK rata-rata", ipk), ("Masa studi (tahun)", masa)],
            None,
            "Dirata-rata berbobot jumlah lulusan.",
        ),
    ]
    kartu_: list[dict[str, Any]] = []
    if tahun_ids:
        kartu_ = [
            kartu("Lulusan", jumlah[-1], "orang", f"TA {tahun[-1]}"),
            kartu("Tepat waktu", tepat[-1] if tepat[-1] is not None else "—", "%" if tepat[-1] is not None else None, f"TA {tahun[-1]}"),
            kartu("IPK rata-rata", ipk[-1] if ipk[-1] is not None else "—", None, f"TA {tahun[-1]}"),
        ]
        if k.banyak_prodi:
            hitung: dict[UUID, Any] = defaultdict(int)
            for r in per[tahun_ids[-1]]:
                hitung[r[5]] += r[1] or 0
            g = k.per_prodi(f"Lulusan per program studi (TA {tahun[-1]})", "per_prodi", hitung, "orang")
            if g:
                grafik_.append(g)
    return {"kartu": kartu_, "grafik": grafik_}


# ---------------------------------------------------------------------------------------------------- kurikulum
async def _kurikulum(k: Konteks) -> dict[str, Any]:
    kurikulum_aktif = select(m.Kurikulum.id, m.Kurikulum.prodi_id).where(
        m.Kurikulum.deleted_at.is_(None), m.Kurikulum.is_aktif.is_(True), m.Kurikulum.prodi_id.in_(k.prodi_ids)
    )
    ids_aktif = select(kurikulum_aktif.subquery().c.id)
    n_kurikulum = await k.skalar(select(func.count()).select_from(kurikulum_aktif.subquery()))
    mk = select(m.MataKuliah).where(m.MataKuliah.kurikulum_id.in_(ids_aktif)).subquery()
    n_mk = await k.skalar(select(func.count()).select_from(mk))
    sks = await k.skalar(select(func.coalesce(func.sum(mk.c.sks), 0)).select_from(mk))
    rps = await k.skalar(select(func.count()).select_from(mk).where(mk.c.ada_rps.is_(True)))
    per_semester = await k.semua(select(mk.c.semester, func.sum(mk.c.sks)).group_by(mk.c.semester).order_by(mk.c.semester))
    per_jenis = urutkan([(r[0], r[1]) for r in await k.semua(select(mk.c.jenis, func.count()).group_by(mk.c.jenis))], ["wajib", "pilihan"])
    grafik_ = [
        grafik(
            "sks_semester",
            "Beban SKS per semester",
            "batang",
            [f"Smt {r[0]}" if r[0] else "Tanpa semester" for r in per_semester],
            [("SKS", [r[1] for r in per_semester])],
            "SKS",
        ),
        grafik(
            "jenis",
            "Jenis mata kuliah",
            "donat",
            [label(j[0]) for j in per_jenis],
            [("Mata kuliah", [j[1] for j in per_jenis])],
            "mata kuliah",
        ),
        grafik(
            "rps",
            "Kelengkapan RPS",
            "donat",
            ["Sudah ada RPS", "Belum ada RPS"],
            [("Mata kuliah", [rps, n_mk - rps])],
            "mata kuliah",
            "RPS = rencana pembelajaran semester.",
        ),
    ]
    if k.banyak_prodi:
        hitung = dict(
            (r[0], r[1])
            for r in await k.semua(
                select(m.Kurikulum.prodi_id, func.count(m.MataKuliah.id))
                .join(m.MataKuliah, m.MataKuliah.kurikulum_id == m.Kurikulum.id)
                .where(m.Kurikulum.id.in_(ids_aktif))
                .group_by(m.Kurikulum.prodi_id)
            )
        )
        g = k.per_prodi("Mata kuliah per program studi (kurikulum aktif)", "per_prodi", hitung, "mata kuliah")
        if g:
            grafik_.append(g)
    return {
        "kartu": [
            kartu("Kurikulum aktif", n_kurikulum),
            kartu("Mata kuliah", n_mk),
            kartu("Total SKS", sks, "SKS"),
            kartu("Memiliki RPS", persen(rps, n_mk) or 0, "%"),
        ],
        "grafik": grafik_,
    }


# ------------------------------------------------------------------------------------- penelitian dan pengabdian
async def _kegiatan(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    per_tahun = await k.semua(
        select(
            sub.c.tahun_akademik_id,
            func.count(),
            func.coalesce(func.sum(sub.c.jumlah_dana), 0),
            func.coalesce(func.sum(sub.c.jumlah_mahasiswa), 0),
        ).group_by(sub.c.tahun_akademik_id)
    )
    per_tahun.sort(key=lambda r: k.nama_tahun(r[0]))
    tahun = [k.nama_tahun(r[0]) for r in per_tahun]
    dana_sumber = await k.semua(
        select(sub.c.tahun_akademik_id, sub.c.sumber_dana, func.sum(sub.c.jumlah_dana)).group_by(sub.c.tahun_akademik_id, sub.c.sumber_dana)
    )
    peta: dict[str, dict[UUID, Any]] = defaultdict(dict)
    for t, s, v in dana_sumber:
        peta[s][t] = v
    urut_tahun = [r[0] for r in per_tahun]
    seri_dana = [(label(s), [peta[s].get(t, 0) for t in urut_tahun]) for s in sorted(peta)]
    total_sumber = urutkan([(s, sum(float(v or 0) for v in peta[s].values())) for s in peta])
    grafik_ = [
        grafik("jumlah", "Jumlah kegiatan per tahun akademik", "batang", tahun, [("Kegiatan", [r[1] for r in per_tahun])], "kegiatan"),
        grafik("dana", "Dana per tahun akademik menurut sumber", "batang_tumpuk", tahun, seri_dana, "Rp"),
        grafik(
            "sumber", "Komposisi sumber dana", "donat", [label(s[0]) for s in total_sumber], [("Dana", [s[1] for s in total_sumber])], "Rp"
        ),
        grafik("mahasiswa", "Mahasiswa yang terlibat", "batang", tahun, [("Mahasiswa", [r[3] for r in per_tahun])], "orang"),
    ]
    if k.banyak_prodi:
        hitung = dict(
            (r[0], r[1])
            for r in await k.semua(
                select(m.KegiatanProdi.prodi_id, func.count())
                .where(m.KegiatanProdi.kegiatan_id.in_(select(sub.c.id)), m.KegiatanProdi.prodi_id.in_(k.prodi_ids))
                .group_by(m.KegiatanProdi.prodi_id)
            )
        )
        g = k.per_prodi(
            "Kegiatan per program studi", "per_prodi", hitung, "kegiatan", "Kegiatan lintas prodi dihitung di tiap prodi yang terlibat."
        )
        if g:
            grafik_.append(g)
    total = sum(r[1] for r in per_tahun)
    return {
        "kartu": [
            kartu("Kegiatan", total),
            kartu("Total dana", sum(float(r[2]) for r in per_tahun), "Rp"),
            kartu("Mahasiswa terlibat", sum(r[3] for r in per_tahun), "orang"),
        ],
        "grafik": grafik_,
    }


# ---------------------------------------------------------------------------------------------------- publikasi
async def _publikasi(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    per = await k.semua(select(sub.c.tahun_terbit, sub.c.jenis, func.count()).group_by(sub.c.tahun_terbit, sub.c.jenis))
    tahun = sorted({r[0] for r in per})
    jenis = sorted({r[1] for r in per})
    peta = {(r[0], r[1]): r[2] for r in per}
    sitasi = dict(
        (r[0], r[1])
        for r in await k.semua(select(sub.c.tahun_terbit, func.coalesce(func.sum(sub.c.jumlah_sitasi), 0)).group_by(sub.c.tahun_terbit))
    )
    tingkat = urutkan([(r[0], r[1]) for r in await k.semua(select(sub.c.tingkat, func.count()).group_by(sub.c.tingkat))])
    total = await k.skalar(select(func.count()).select_from(sub))
    grafik_ = [
        grafik(
            "per_tahun",
            "Publikasi per tahun terbit menurut jenis",
            "batang_tumpuk",
            [str(t) for t in tahun],
            [(label(j), [peta.get((t, j), 0) for t in tahun]) for j in jenis],
            "publikasi",
        ),
        grafik(
            "tingkat", "Tingkat publikasi", "donat", [label(t[0]) for t in tingkat], [("Publikasi", [t[1] for t in tingkat])], "publikasi"
        ),
        grafik(
            "sitasi",
            "Jumlah sitasi menurut tahun terbit",
            "batang",
            [str(t) for t in tahun],
            [("Sitasi", [sitasi.get(t, 0) for t in tahun])],
            "sitasi",
        ),
    ]
    if k.banyak_prodi:
        hitung = dict(
            (r[0], r[1])
            for r in await k.semua(
                select(m.PublikasiProdi.prodi_id, func.count())
                .where(m.PublikasiProdi.publikasi_id.in_(select(sub.c.id)), m.PublikasiProdi.prodi_id.in_(k.prodi_ids))
                .group_by(m.PublikasiProdi.prodi_id)
            )
        )
        g = k.per_prodi(
            "Publikasi per program studi", "per_prodi", hitung, "publikasi", "Publikasi lintas prodi dihitung di tiap prodi yang terlibat."
        )
        if g:
            grafik_.append(g)
    return {"kartu": [kartu("Publikasi", total), kartu("Total sitasi", sum(sitasi.values()), "sitasi")], "grafik": grafik_}


# --------------------------------------------------------------------------------------------------- kerja sama
async def _kerja_sama(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    hari = date.today()
    total = await k.skalar(select(func.count()).select_from(sub))
    berlaku = (sub.c.tanggal_selesai.is_(None)) | (sub.c.tanggal_selesai >= hari)
    n_berlaku = await k.skalar(select(func.count()).select_from(sub).where(berlaku))
    segera = await k.skalar(
        select(func.count()).select_from(sub).where(sub.c.tanggal_selesai >= hari, sub.c.tanggal_selesai <= hari + timedelta(days=180))
    )
    tingkat = urutkan([(r[0], r[1]) for r in await k.semua(select(sub.c.tingkat, func.count()).group_by(sub.c.tingkat))])
    per_tahun = await k.semua(
        select(extract("year", sub.c.tanggal_mulai), func.count())
        .group_by(extract("year", sub.c.tanggal_mulai))
        .order_by(extract("year", sub.c.tanggal_mulai))
    )
    bidang = await k.semua(
        select(
            func.count().filter(sub.c.bidang_pendidikan.is_(True)),
            func.count().filter(sub.c.bidang_penelitian.is_(True)),
            func.count().filter(sub.c.bidang_pkm.is_(True)),
        )
    )
    b = bidang[0] if bidang else (0, 0, 0)
    grafik_ = [
        grafik(
            "tingkat",
            "Tingkat kerja sama",
            "donat",
            [label(t[0]) for t in tingkat],
            [("Kerja sama", [t[1] for t in tingkat])],
            "kerja sama",
        ),
        grafik(
            "per_tahun",
            "Kerja sama baru per tahun",
            "batang",
            [str(int(r[0])) for r in per_tahun],
            [("Kerja sama", [r[1] for r in per_tahun])],
            "kerja sama",
            "Menurut tahun tanggal mulai.",
        ),
        grafik(
            "bidang",
            "Bidang kerja sama",
            "batang",
            ["Pendidikan", "Penelitian", "Pengabdian"],
            [("Kerja sama", list(b))],
            "kerja sama",
            "Satu kerja sama dapat mencakup lebih dari satu bidang.",
        ),
    ]
    if k.banyak_prodi:
        hitung = dict(
            (r[0], r[1])
            for r in await k.semua(
                select(m.KerjaSamaProdi.prodi_id, func.count())
                .where(m.KerjaSamaProdi.kerja_sama_id.in_(select(sub.c.id)), m.KerjaSamaProdi.prodi_id.in_(k.prodi_ids))
                .group_by(m.KerjaSamaProdi.prodi_id)
            )
        )
        g = k.per_prodi("Kerja sama per program studi", "per_prodi", hitung, "kerja sama")
        if g:
            grafik_.append(g)
    return {
        "kartu": [
            kartu("Kerja sama", total),
            kartu("Masih berlaku", n_berlaku),
            kartu("Berakhir ≤ 6 bulan", segera, None, "perlu perpanjangan"),
        ],
        "grafik": grafik_,
    }


# --------------------------------------------------------------------------------------------------------- sarana
async def _sarana(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    unit = await k.skalar(select(func.coalesce(func.sum(sub.c.jumlah), 0)).select_from(sub))
    baik = await k.skalar(select(func.coalesce(func.sum(sub.c.jumlah), 0)).select_from(sub).where(sub.c.kondisi == "baik"))
    bersama = await k.skalar(select(func.count()).select_from(sub).where(sub.c.is_bersama.is_(True)))
    kapasitas = await k.skalar(select(func.coalesce(func.sum(sub.c.kapasitas * sub.c.jumlah), 0)).select_from(sub))
    jenis = urutkan([(r[0], r[1]) for r in await k.semua(select(sub.c.jenis, func.sum(sub.c.jumlah)).group_by(sub.c.jenis))])
    kondisi = urutkan(
        [(r[0], r[1]) for r in await k.semua(select(sub.c.kondisi, func.sum(sub.c.jumlah)).group_by(sub.c.kondisi))],
        URUTAN_TETAP["kondisi"],
    )
    grafik_ = [
        grafik("jenis", "Jenis sarana dan prasarana", "donat", [label(j[0]) for j in jenis], [("Unit", [j[1] for j in jenis])], "unit"),
        grafik("kondisi", "Kondisi sarana", "batang", [label(c[0]) for c in kondisi], [("Unit", [c[1] for c in kondisi])], "unit"),
    ]
    if k.banyak_prodi:
        hitung = dict(
            (r[0], r[1])
            for r in await k.semua(
                select(m.SaranaProdi.prodi_id, func.count())
                .where(m.SaranaProdi.sarana_id.in_(select(sub.c.id)), m.SaranaProdi.prodi_id.in_(k.prodi_ids))
                .group_by(m.SaranaProdi.prodi_id)
            )
        )
        g = k.per_prodi(
            "Sarana yang dapat dipakai per program studi", "per_prodi", hitung, "butir", "Sarana bersama dihitung di tiap prodi pemakainya."
        )
        if g:
            grafik_.append(g)
    return {
        "kartu": [
            kartu("Total unit", unit, "unit"),
            kartu("Kondisi baik", persen(baik, unit) or 0, "%"),
            kartu("Sarana bersama", bersama, None, "tercatat milik fakultas dan dipakai banyak prodi"),
            kartu("Kapasitas total", kapasitas, "orang"),
        ],
        "grafik": grafik_,
    }


# ------------------------------------------------------------------------------------------------------- keuangan
async def _keuangan(k: Konteks) -> dict[str, Any]:
    sub = k.dasar().subquery()
    per = await k.semua(select(sub.c.tahun_akademik_id, sub.c.arah, func.sum(sub.c.jumlah)).group_by(sub.c.tahun_akademik_id, sub.c.arah))
    tahun_ids = _tahun_urut(k, {r[0] for r in per})
    peta = {(r[0], r[1]): r[2] for r in per}
    tahun = [k.nama_tahun(t) for t in tahun_ids]
    perolehan = [peta.get((t, "perolehan"), 0) for t in tahun_ids]
    penggunaan = [peta.get((t, "penggunaan"), 0) for t in tahun_ids]
    grafik_ = [
        grafik(
            "arus", "Perolehan dan penggunaan dana", "batang", tahun, [("Perolehan dana", perolehan), ("Penggunaan dana", penggunaan)], "Rp"
        ),
        grafik(
            "serapan",
            "Serapan dana (penggunaan ÷ perolehan)",
            "garis",
            tahun,
            [("Serapan", [persen(u, p) for u, p in zip(penggunaan, perolehan, strict=True)])],
            "%",
        ),
    ]
    kartu_: list[dict[str, Any]] = []
    if tahun_ids:
        terakhir = tahun_ids[-1]
        kategori = urutkan(
            [
                (r[0], r[1])
                for r in await k.semua(
                    select(sub.c.kategori, func.sum(sub.c.jumlah))
                    .where(sub.c.tahun_akademik_id == terakhir, sub.c.arah == "penggunaan")
                    .group_by(sub.c.kategori)
                )
            ]
        )
        if k.banyak_prodi:
            per = {
                r[0]: r[1]
                for r in await k.semua(
                    select(sub.c.prodi_id, func.sum(sub.c.jumlah))
                    .where(sub.c.tahun_akademik_id == terakhir, sub.c.arah == "penggunaan", sub.c.prodi_id.is_not(None))
                    .group_by(sub.c.prodi_id)
                )
            }
            g = k.per_prodi(
                f"Penggunaan dana per program studi (TA {tahun[-1]})",
                "per_prodi",
                per,
                "Rp",
                "Belum termasuk dana tingkat fakultas (tanpa prodi).",
            )
            if g:
                grafik_.append(g)
        grafik_.append(
            grafik(
                "kategori",
                f"Penggunaan dana menurut kategori (TA {tahun[-1]})",
                "donat",
                [label(c[0]) for c in kategori],
                [("Dana", [c[1] for c in kategori])],
                "Rp",
            )
        )
        kartu_ = [
            kartu("Perolehan dana", perolehan[-1], "Rp", f"TA {tahun[-1]}"),
            kartu("Penggunaan dana", penggunaan[-1], "Rp", f"TA {tahun[-1]}"),
            kartu(
                "Serapan",
                persen(penggunaan[-1], perolehan[-1]) if perolehan[-1] else "—",
                "%" if perolehan[-1] else None,
                f"TA {tahun[-1]}",
            ),
        ]
    return {"kartu": kartu_, "grafik": grafik_}


PENYUSUN: dict[str, Penyusun] = {
    "dosen": _dosen,
    "statistik-mahasiswa": _mahasiswa,
    "statistik-lulusan": _lulusan,
    "kurikulum": _kurikulum,
    "penelitian": _kegiatan,
    "pkm": _kegiatan,
    "publikasi": _publikasi,
    "kerja-sama": _kerja_sama,
    "sarana": _sarana,
    "keuangan": _keuangan,
}


async def ringkas(
    spec: Spec, session: AsyncSession, pemanggil: Pemanggil, prodi_id: UUID | None, tahun_id: UUID | None = None
) -> dict[str, Any]:
    """Kartu dan grafik pemantauan untuk satu sumber data inti, dalam cakupan baca pemanggil (atau satu prodi di dalamnya).
    ``tahun_id`` memilih tahun akademik bagi komposisi dosen; sumber lain selalu menampilkan deret semua tahun."""
    k = Konteks(session, spec, pemanggil, prodi_id, tahun_id)
    if prodi_id and not k.cakupan.mengizinkan(prodi_id):
        raise AksesDitolak(alasan="di_luar_cakupan_prodi")
    await k.muat()
    hasil = await PENYUSUN[spec.path](k)
    return {
        "sumber": spec.path,
        "nama": spec.nama,
        "prodi": [{"id": p.id, "kode": p.kode, "nama": p.nama} for p in k.prodi.values()],
        **hasil,
    }
