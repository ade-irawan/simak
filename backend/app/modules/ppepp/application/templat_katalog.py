"""Templat impor katalog standar SPM (XLSX/CSV). Urutan kolom A–K sama dengan rekap standar; Kelompok dan LAM di ujung."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select

from app.infrastructure.documents.templat_impor import TIPE_CSV, TIPE_XLSX, KolomImpor, buat_csv, buat_xlsx
from app.modules.ppepp.domain import katalog as aturan
from app.modules.ppepp.infrastructure.models import ButirStandarSpm, LuaranButirSpm, StandarSpm
from app.modules.referensi import public as referensi

CATATAN = [
    "6. Satu butir dapat memiliki beberapa Jenis Luaran (a, b, c, …) dengan target berbeda: tulis butirnya di baris pertama, "
    "lalu pada baris berikutnya KOSONGKAN Standar, Butir Standar, dan Pernyataan; isi hanya Jenis Luaran dan target tahunnya.",
    "7. Standar boleh ditulis sekali di baris pertama; baris di bawahnya yang kosong mengikuti baris di atasnya. Format: kode lalu nama, "
    "mis. 'A PENDIDIKAN'. Standar yang belum ada akan dibuat.",
    "8. Impor hanya MENAMBAH. Butir yang nomornya sudah ada pada standar yang sama dilewati dan tidak diubah; "
    "butir lain di katalog tidak disentuh. Untuk mengganti butir lama, hapus butir tersebut lebih dulu di halaman katalog.",
    "9. Kolom LAM: kode LAM bila butir hanya berlaku untuk prodi ber-LAM tersebut (lihat lembar 'lam'); KOSONG = berlaku untuk semua prodi. "
    "Satu prodi hanya memakai satu LAM, sehingga butir LAM lain tidak akan muncul pada prodinya.",
    "10. Kolom tahun (mis. 2026/2027) boleh diganti atau ditambah dengan tahun akademik lain berformat AAAA/AAAA+1. Isi sel bebas, mis. 'Tersedia' atau '≥ 75%'.",
    "11. Setelah impor, standar yang bertambah butirnya perlu divalidasi ulang oleh Dekan sebelum bisa dipakai pada penetapan PPEPP.",
]


async def tahun_target(session: Any) -> list[str]:
    """Tahun pada katalog saat ini; bila belum ada, lima tahun akademik mulai dari tahun akademik berjalan."""
    baris = (await session.execute(select(func.jsonb_object_keys(LuaranButirSpm.target)).distinct())).scalars().all()
    ada = sorted(t for t in baris if aturan.kunci_tahun(t))
    if ada:
        return ada
    hari = date.today()
    return aturan.rentang_tahun(aturan.tahun_akademik_dari(hari.year, hari.month), 5)


def kolom_templat(tahun: list[str]) -> list[KolomImpor]:
    return [
        KolomImpor(
            "Standar", True, "teks", "Kode dan nama standar, mis. 'A PENDIDIKAN'. Boleh kosong pada baris lanjutan.", "A PENDIDIKAN"
        ),
        KolomImpor(
            "Butir Standar",
            True,
            "teks",
            "Nomor butir, unik dalam satu standar (maks 40 karakter). Kosong = baris lanjutan luaran.",
            "A.01.02b",
        ),
        KolomImpor(
            "Pernyataan Isi Standar",
            True,
            "teks panjang",
            "Isi butir standar. Baris baru di dalam sel diperbolehkan.",
            "Dekan menetapkan capaian pembelajaran lulusan program studi.",
        ),
        KolomImpor("Jenis Luaran", False, "teks panjang", "Bukti/luaran yang menunjukkan butir terpenuhi.", "Pedoman penyusunan kurikulum"),
        *[KolomImpor(t, False, "teks", f"Target capaian tahun akademik {t}.", "Tersedia") for t in tahun],
        KolomImpor(
            "Referensi", False, "teks panjang", "Dasar hukum atau lampiran peraturan.", "Permendiktisaintek No. 39 Tahun 2025 Pasal 7"
        ),
        KolomImpor("Status Indikator Kinerja", False, "teks", "Mis. IKU, IKT, atau IKU 1.", "IKU"),
        KolomImpor(
            "Kelompok",
            False,
            "teks",
            "Subkelompok dalam standar, mis. 'Akreditasi Unggul LAMSAMA'. Untuk menampilkan butir berkelompok.",
            "Pendidikan",
        ),
        KolomImpor("LAM", False, "kode LAM", "Kode LAM yang membatasi butir; kosong = semua prodi.", ""),
    ]


async def buat_templat(session: Any, format: str) -> tuple[bytes, str, str]:
    """(isi, tipe media, nama berkas)."""
    tahun = await tahun_target(session)
    kolom = kolom_templat(tahun)
    if format == "csv":
        return buat_csv(kolom), TIPE_CSV, "templat-impor-standar-spm.csv"

    t0 = tahun[0]
    baris_lanjutan = [None] * len(kolom)
    nama = [k.nama for k in kolom]
    baris_lanjutan[nama.index("Jenis Luaran")] = "Keterlaksanaan penyampaian informasi (luaran kedua butir yang sama)"
    for t in tahun:
        baris_lanjutan[nama.index(t)] = "Terlaksana" if t != t0 else "Tersedia"

    standar = (
        await session.execute(
            select(StandarSpm.kode, StandarSpm.nama, func.count(ButirStandarSpm.id))
            .outerjoin(ButirStandarSpm, ButirStandarSpm.standar_id == StandarSpm.id)
            .group_by(StandarSpm.id)
            .order_by(StandarSpm.kode)
        )
    ).all()
    prodi = await referensi.daftar_prodi(session)
    lam_prodi: dict[str, list[str]] = {}
    for p in prodi:
        lam_prodi.setdefault(p.lam_kode, []).append(p.nama)
    ref = {
        "standar": (["kode (tulis di kolom Standar)", "nama", "jumlah butir saat ini"], [[k, n, j] for k, n, j in standar]),
        "lam": (
            ["kode (tulis di kolom LAM)", "nama", "prodi yang memakai LAM ini"],
            [[lam.kode, lam.nama, ", ".join(lam_prodi.get(lam.kode, []))] for lam in await referensi.daftar_lam(session)],
        ),
    }
    return (
        buat_xlsx("Katalog standar SPM", kolom, catatan=CATATAN, referensi=ref, contoh_tambahan=[baris_lanjutan]),
        TIPE_XLSX,
        "templat-impor-standar-spm.xlsx",
    )
