"""Ringkasan dan grafik data inti: cakupan prodi, tanpa hitung ganda, perbandingan antarprodi, dan data kosong."""

from __future__ import annotations

from uuid import UUID

import pytest

from app.core.database import get_session_factory
from app.modules.tridharma import models as m
from tests.fabrik import tahun_akademik

pytestmark = pytest.mark.db

SUMBER = [
    "dosen",
    "statistik-mahasiswa",
    "statistik-lulusan",
    "kurikulum",
    "penelitian",
    "pkm",
    "publikasi",
    "kerja-sama",
    "sarana",
    "keuangan",
]


def seri(g: dict, nama: str | None = None) -> list:
    return next(s for s in g["seri"] if nama is None or s["nama"] == nama)["nilai"]


def cari(r: dict, id_: str) -> dict:
    return next(g for g in r["grafik"] if g["id"] == id_)


async def isi(dunia, prodi_id):
    ta = (await tahun_akademik())[-2:]  # 2024/2025 dan 2025/2026
    pk, pi = str(await prodi_id("KIMIA")), str(await prodi_id("ILKOM"))
    t24, t25 = str(ta[0]), str(ta[1])

    def ok(r):
        assert r.status_code in (200, 201), r.text
        return r.json()

    # dosen: dua di Kimia (satu bersertifikat S3), satu di Ilkom
    for who, pid, nama, kw in (
        ("k_kimia", pk, "Dosen Satu", {"punya_sertifikat_pendidik": True, "pendidikan_tertinggi": "s3", "jabatan_akademik": "lektor"}),
        ("k_kimia", pk, "Dosen Dua", {"pendidikan_tertinggi": "s2", "status_kepegawaian": "tidak_tetap"}),
        ("k_ilkom", pi, "Dosen Tiga", {"pendidikan_tertinggi": "s2", "jabatan_akademik": "asisten_ahli"}),
    ):
        ok(
            await dunia.post(
                who,
                "/dosen",
                json={
                    "nama": nama,
                    "status_kepegawaian": "tetap",
                    "afiliasi": [{"prodi_id": pid, "tahun_akademik_id": t25}],
                    **{"pendidikan_tertinggi": "s2", **kw},
                },
            )
        )
    # statistik mahasiswa dan lulusan
    for who, pid, tahun, pendaftar, lulus, baru, reg, tra, asing in (
        ("k_kimia", pk, t24, 100, 40, 35, 120, 10, None),
        ("k_kimia", pk, t25, 120, 50, 45, 130, 12, 5),
        ("k_ilkom", pi, t25, 200, 80, 70, 300, 0, 15),
    ):
        ok(
            await dunia.post(
                who,
                "/statistik-mahasiswa",
                json={
                    "prodi_id": pid,
                    "tahun_akademik_id": tahun,
                    "daya_tampung": 60,
                    "pendaftar": pendaftar,
                    "lulus_seleksi": lulus,
                    "maba_reguler": baru,
                    "maba_transfer": 0,
                    "aktif_reguler": reg,
                    "aktif_transfer": tra,
                    "mahasiswa_asing": asing,
                },
            )
        )
    for who, pid, tahun, n, tepat, ipk in (("k_kimia", pk, t25, 40, 30, "3.40"), ("k_ilkom", pi, t25, 60, 30, "3.20")):
        ok(
            await dunia.post(
                who,
                "/statistik-lulusan",
                json={
                    "prodi_id": pid,
                    "tahun_akademik_id": tahun,
                    "jumlah_lulusan": n,
                    "lulus_tepat_waktu": tepat,
                    "ipk_rata": ipk,
                    "masa_studi_rata_tahun": "4.5",
                },
            )
        )
    # kurikulum Kimia: dua mata kuliah (satu ber-RPS)
    kur = ok(await dunia.post("k_kimia", "/kurikulum", json={"prodi_id": pk, "nama": "Kurikulum 2024", "tahun_berlaku": 2024}))
    ok(
        await dunia.post(
            "k_kimia",
            f"/kurikulum/{kur['id']}/mata-kuliah",
            json={"kode": "KIM101", "nama": "Kimia Dasar", "sks": 3, "semester": 1, "ada_rps": True},
        )
    )
    ok(
        await dunia.post(
            "k_kimia",
            f"/kurikulum/{kur['id']}/mata-kuliah",
            json={"kode": "KIM201", "nama": "Kimia Organik", "sks": 4, "semester": 3, "jenis": "pilihan"},
        )
    )
    # penelitian dan publikasi lintas prodi tidak dapat dibuat satu pengguna lewat API (wewenang tulis per prodi), jadi disisipkan langsung
    async with get_session_factory()() as sesi:
        kegiatan = m.KegiatanTridharma(
            jenis="penelitian",
            judul="Penelitian Lintas Prodi",
            tahun_akademik_id=ta[1],
            sumber_dana="dalam_negeri",
            jumlah_dana=50000000,
            jumlah_mahasiswa=3,
        )
        artikel = m.Publikasi(
            judul="Artikel Bersama Dua Prodi",
            jenis="jurnal",
            tingkat="internasional",
            tahun_terbit=2025,
            tahun_akademik_id=ta[1],
            jumlah_sitasi=7,
        )
        sesi.add_all([kegiatan, artikel])
        await sesi.flush()
        for pid in (pk, pi):
            sesi.add(m.KegiatanProdi(kegiatan_id=kegiatan.id, prodi_id=UUID(pid), proporsi=0.5))
            sesi.add(m.PublikasiProdi(publikasi_id=artikel.id, prodi_id=UUID(pid), proporsi=0.5))
        await sesi.commit()
    ok(
        await dunia.post(
            "k_kimia",
            "/pkm",
            json={
                "judul": "Penyuluhan Air Bersih",
                "tahun_akademik_id": t24,
                "sumber_dana": "pt_mandiri",
                "jumlah_dana": "10000000",
                "jumlah_mahasiswa": 5,
            },
        )
    )
    ok(
        await dunia.post(
            "k_kimia",
            "/publikasi",
            json={
                "judul": "Artikel Khusus Kimia",
                "jenis": "prosiding",
                "tingkat": "nasional",
                "tahun_terbit": 2024,
                "tahun_akademik_id": t24,
                "jumlah_sitasi": 2,
            },
        )
    )
    # kerja sama, sarana, keuangan
    ok(
        await dunia.post(
            "k_kimia",
            "/kerja-sama",
            json={
                "nama_mitra": "Mitra A",
                "tingkat": "nasional",
                "judul_kegiatan": "Magang",
                "bidang_pendidikan": True,
                "bidang_pkm": True,
                "tanggal_mulai": "2025-01-01",
                "prodi_ids": [pk],
            },
        )
    )
    ok(
        await dunia.post(
            "k_ilkom",
            "/kerja-sama",
            json={
                "nama_mitra": "Mitra B",
                "tingkat": "internasional",
                "judul_kegiatan": "Riset",
                "bidang_penelitian": True,
                "tanggal_mulai": "2024-03-01",
                "tanggal_selesai": "2999-01-01",
                "prodi_ids": [pi],
            },
        )
    )
    ok(
        await dunia.post(
            "k_kimia", "/sarana", json={"nama": "Lab Kimia Dasar", "jenis": "laboratorium", "jumlah": 2, "kapasitas": 30, "prodi_ids": [pk]}
        )
    )
    ok(
        await dunia.post(
            "k_kimia",
            "/sarana",
            json={"nama": "Spektrometer", "jenis": "peralatan", "jumlah": 1, "kondisi": "rusak_ringan", "prodi_ids": [pk]},
        )
    )
    for who, pid, arah, kategori, jumlah in (
        ("k_kimia", pk, "perolehan", "operasional_pendidikan", "900000000"),
        ("k_kimia", pk, "penggunaan", "operasional_pendidikan", "600000000"),
        ("k_kimia", pk, "penggunaan", "penelitian", "150000000"),
        ("k_ilkom", pi, "perolehan", "operasional_pendidikan", "400000000"),
    ):
        ok(
            await dunia.post(
                who, "/keuangan", json={"prodi_id": pid, "tahun_akademik_id": t25, "arah": arah, "kategori": kategori, "jumlah": jumlah}
            )
        )
    return pk, pi


async def test_semua_sumber_kosong_tetap_valid(dunia):
    for sumber in SUMBER:
        r = await dunia.get("dekan", f"/{sumber}/ringkasan")
        assert r.status_code == 200, (sumber, r.text)
        d = r.json()
        assert d["sumber"] == sumber and isinstance(d["kartu"], list) and d["grafik"], sumber
        for g in d["grafik"]:
            assert g["jenis"] in {"donat", "batang", "batang_tumpuk", "garis"}
            assert all(len(s["nilai"]) == len(g["kategori"]) for s in g["seri"]), (sumber, g["id"])


async def test_bentuk_dan_angka_per_sumber_bagi_dekan(dunia, prodi_id):
    pk, pi = await isi(dunia, prodi_id)
    d = {s: (await dunia.get("dekan", f"/{s}/ringkasan")).json() for s in SUMBER}
    for sumber, r in d.items():
        for g in r["grafik"]:
            assert all(len(s["nilai"]) == len(g["kategori"]) for s in g["seri"]), (sumber, g["id"])
    # dosen: tiga aktif; dua prodi → ada perbandingan antarprodi
    assert d["dosen"]["kartu"][0]["nilai"] == 3
    assert dict(zip(cari(d["dosen"], "status")["kategori"], seri(cari(d["dosen"], "status")), strict=True)) == {
        "Tetap": 2,
        "Tidak tetap": 1,
    }
    assert sorted(seri(cari(d["dosen"], "per_prodi"))) == [0, 1, 2]  # tiga prodi; Aktuaria belum punya dosen
    # mahasiswa: total semua prodi per tahun akademik, urut tahun
    pen = cari(d["statistik-mahasiswa"], "penerimaan")
    assert pen["kategori"] == ["2024/2025", "2025/2026"] and seri(pen, "Pendaftar") == [100, 320] and seri(pen, "Daya tampung") == [60, 120]
    assert seri(cari(d["statistik-mahasiswa"], "aktif"), "Reguler") == [120, 430]
    assert d["statistik-mahasiswa"]["kartu"][0]["nilai"] == 442  # aktif TA terakhir = 130+12+300
    # mahasiswa asing: grafik dan kartu sendiri, tidak ikut menambah mahasiswa aktif
    asing = cari(d["statistik-mahasiswa"], "asing")
    assert asing["kategori"] == ["2024/2025", "2025/2026"] and seri(asing) == [0, 20]
    assert next(k for k in d["statistik-mahasiswa"]["kartu"] if k["label"] == "Mahasiswa asing")["nilai"] == 20
    # lulusan: tepat waktu 60 / 100
    assert seri(cari(d["statistik-lulusan"], "tepat_waktu")) == [60.0] and seri(cari(d["statistik-lulusan"], "jumlah")) == [100]
    assert seri(cari(d["statistik-lulusan"], "ipk_masa_studi"), "IPK rata-rata") == [3.28]  # berbobot jumlah lulusan
    # kurikulum aktif Kimia
    kur = d["kurikulum"]
    assert [k["nilai"] for k in kur["kartu"]] == [1, 2, 7, 50.0]
    assert dict(zip(cari(kur, "sks_semester")["kategori"], seri(cari(kur, "sks_semester")), strict=True)) == {"Smt 1": 3, "Smt 3": 4}
    # penelitian lintas prodi dihitung sekali pada total, sekali per prodi
    pen = d["penelitian"]
    assert pen["kartu"][0]["nilai"] == 1 and sorted(seri(cari(pen, "per_prodi"))) == [0, 1, 1]
    assert d["pkm"]["kartu"][0]["nilai"] == 1 and d["pkm"]["kartu"][1]["nilai"] == 10000000
    # publikasi
    pub = d["publikasi"]
    assert pub["kartu"][0]["nilai"] == 2 and pub["kartu"][1]["nilai"] == 9
    assert cari(pub, "per_tahun")["kategori"] == ["2024", "2025"] and sorted(seri(cari(pub, "per_prodi"))) == [0, 1, 2]
    # kerja sama: dua, keduanya masih berlaku (satu tanpa tanggal selesai, satu 2999)
    ks = d["kerja-sama"]
    assert [k["nilai"] for k in ks["kartu"]][:2] == [2, 2] and seri(cari(ks, "bidang")) == [1, 1, 1]
    # sarana: 3 unit, 2/3 baik
    sa = d["sarana"]
    assert sa["kartu"][0]["nilai"] == 3 and sa["kartu"][1]["nilai"] == 66.7
    # keuangan: perolehan 1,3 M, penggunaan 750 jt pada TA terakhir
    ke = d["keuangan"]
    assert seri(cari(ke, "arus"), "Perolehan dana") == [1300000000] and seri(cari(ke, "arus"), "Penggunaan dana") == [750000000]
    assert ke["kartu"][2]["nilai"] == 57.7
    assert sorted(seri(cari(ke, "per_prodi"))) == [0, 0, 750000000]  # penggunaan TA terakhir per prodi (Aktuaria dan Ilkom nol)


async def test_kaprodi_hanya_prodinya_dan_tanpa_perbandingan(dunia, prodi_id):
    pk, pi = await isi(dunia, prodi_id)
    kimia = {s: (await dunia.get("k_kimia", f"/{s}/ringkasan")).json() for s in SUMBER}
    assert [p["kode"] for p in kimia["dosen"]["prodi"]] == ["KIMIA"]
    assert kimia["dosen"]["kartu"][0]["nilai"] == 2 and all(g["id"] != "per_prodi" for r in kimia.values() for g in r["grafik"])
    assert seri(cari(kimia["statistik-mahasiswa"], "penerimaan"), "Pendaftar") == [100, 120]  # tanpa Ilkom
    assert kimia["publikasi"]["kartu"][0]["nilai"] == 2 and kimia["penelitian"]["kartu"][0]["nilai"] == 1
    assert kimia["keuangan"]["kartu"][0]["nilai"] == 900000000
    ilkom = {s: (await dunia.get("k_ilkom", f"/{s}/ringkasan")).json() for s in SUMBER}
    assert ilkom["dosen"]["kartu"][0]["nilai"] == 1 and ilkom["kurikulum"]["kartu"][1]["nilai"] == 0  # kurikulum Kimia tak terlihat
    # Dekan menyaring satu prodi → sama dengan yang dilihat Kaprodinya
    saring = (await dunia.get("dekan", f"/statistik-mahasiswa/ringkasan?prodi_id={pk}")).json()
    assert seri(cari(saring, "penerimaan"), "Pendaftar") == [100, 120] and all(g["id"] != "per_prodi" for g in saring["grafik"])
    # Staf Prodi mengikuti prodinya; Staf Fakultas melihat semua prodi
    assert (await dunia.get("sp_kimia", "/dosen/ringkasan")).json()["kartu"][0]["nilai"] == 2
    assert (await dunia.get("sf", "/dosen/ringkasan")).json()["kartu"][0]["nilai"] == 3


async def test_ringkasan_menolak_prodi_lain_dan_peran_tanpa_akses(dunia, prodi_id):
    pk, pi = await isi(dunia, prodi_id)
    assert (await dunia.get("k_kimia", f"/dosen/ringkasan?prodi_id={pi}")).status_code == 403
    assert (await dunia.get("sp_kimia", f"/publikasi/ringkasan?prodi_id={pi}")).status_code == 403
    assert (await dunia.get("it", "/dosen/ringkasan")).status_code == 403
    assert (await dunia.get("dekan", "/dosen/ringkasan?prodi_id=bukan-uuid")).status_code == 422


async def test_grafik_mahasiswa_asing_hanya_bila_pernah_diisi(dunia, prodi_id):
    # tanpa data sama sekali: tidak ada grafik/kartu asing (bukan deretan nol yang menyesatkan)
    kosong = (await dunia.get("dekan", "/statistik-mahasiswa/ringkasan")).json()
    assert all(g["id"] != "asing" for g in kosong["grafik"])
    pk, _ = await isi(dunia, prodi_id)
    kimia = (await dunia.get("k_kimia", "/statistik-mahasiswa/ringkasan")).json()
    assert seri(cari(kimia, "asing")) == [0, 5]  # hanya prodinya; TA tanpa isian tampil 0
