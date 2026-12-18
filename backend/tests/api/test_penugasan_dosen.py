"""Dosen per tahun akademik: satu orang dientri sekali, keanggotaannya per tahun (daftar, grafik, salin, impor)."""

from __future__ import annotations

import io

import pytest
from openpyxl import load_workbook

from tests.fabrik import tahun_akademik

pytestmark = pytest.mark.db

HEADER = "nama,pendidikan_tertinggi,status_kepegawaian,nidn,prodi_kode,tahun_akademik,jenis_penugasan,proporsi_beban,sks_diampu\n"


def csv(isi: str):
    return {"berkas": ("dosen.csv", ("﻿" + HEADER + isi).encode("utf-8"), "text/csv")}


def afiliasi(prodi, tahun, jenis="homebase", proporsi=1, sks=None):
    return {"prodi_id": str(prodi), "tahun_akademik_id": str(tahun), "jenis": jenis, "proporsi_beban": proporsi, "sks_diampu": sks}


async def buat(dunia, who, nama, *aff, **kw):
    r = await dunia.post(
        who, "/dosen", json={"nama": nama, "pendidikan_tertinggi": "s3", "status_kepegawaian": "tetap", "afiliasi": list(aff), **kw}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def total(dunia, who, tahun=None, **q):
    params = {"tahun_akademik_id": str(tahun)} if tahun else {}
    r = await dunia.get(who, "/dosen", params={**params, **q})
    assert r.status_code == 200, r.text
    return r.json()["meta"]["total"]


async def dunia_dosen(dunia, prodi_id):
    """Kimia: A (3 tahun), B (2024), C (2025). Dosen bersama D tanpa penugasan."""
    t23, t24, t25 = await tahun_akademik()
    pk = await prodi_id("KIMIA")
    a = await buat(dunia, "k_kimia", "Dosen A", afiliasi(pk, t23))
    assert (
        await dunia.put("k_kimia", f"/dosen/{a}/afiliasi", json=[afiliasi(pk, t23), afiliasi(pk, t24), afiliasi(pk, t25)])
    ).status_code == 200
    b = await buat(dunia, "k_kimia", "Dosen B", afiliasi(pk, t24))
    c = await buat(dunia, "k_kimia", "Dosen C", afiliasi(pk, t25))
    d = (
        await dunia.post("sf", "/dosen", json={"nama": "Dosen Bersama", "pendidikan_tertinggi": "s2", "status_kepegawaian": "tetap"})
    ).json()["id"]
    return {"t": (t23, t24, t25), "pk": pk, "a": a, "b": b, "c": c, "d": d}


async def test_daftar_dosen_dapat_disaring_menurut_tahun_akademik(dunia, prodi_id):
    x = await dunia_dosen(dunia, prodi_id)
    t23, t24, t25 = x["t"]
    # jumlah dosen berbeda per tahun, dan tiap dosen hanya satu baris (identitas tidak digandakan)
    assert [await total(dunia, "k_kimia", t) for t in (t23, t24, t25)] == [1, 2, 2]
    assert await total(dunia, "k_kimia") == 3
    # dosen bersama (tanpa penugasan) hanya terlihat tanpa saringan tahun, dan hanya oleh Staf Fakultas/Dekan
    assert await total(dunia, "sf") == 4 and await total(dunia, "sf", t24) == 2
    assert await total(dunia, "dekan") == 4
    # Kaprodi prodi lain tidak melihat penugasan Kimia pada tahun mana pun
    assert [await total(dunia, "k_ilkom", t) for t in (t23, t24, t25)] == [0, 0, 0]
    # rincian satu dosen memuat penugasannya per tahun
    rincian = (await dunia.get("k_kimia", f"/dosen/{x['a']}")).json()
    assert sorted(a["tahun_akademik_id"] for a in rincian["afiliasi"]) == sorted(str(t) for t in x["t"])


async def test_ringkasan_dosen_memuat_jumlah_per_tahun_dan_komposisi_tahun_terpilih(dunia, prodi_id):
    x = await dunia_dosen(dunia, prodi_id)
    t23, t24, t25 = x["t"]
    pi = await prodi_id("ILKOM")
    # E bertugas di dua prodi pada 2025/2026 (lintas prodi), F hanya di Ilkom
    await buat(
        dunia, "sf", "Dosen E", afiliasi(x["pk"], t25, "homebase", 0.6), afiliasi(pi, t25, "pengampu", 0.4), pendidikan_tertinggi="s2"
    )
    await buat(dunia, "sf", "Dosen F", afiliasi(pi, t25))

    ringkas = (await dunia.get("dekan", "/dosen/ringkasan")).json()
    per_tahun = next(g for g in ringkas["grafik"] if g["id"] == "per_tahun")
    assert per_tahun["kategori"] == ["2023/2024", "2024/2025", "2025/2026"]
    assert per_tahun["seri"][0]["nilai"] == [1, 2, 4]  # 2025: A, C, E, F — E dihitung sekali walau di dua prodi
    # tanpa tahun: perilaku lama, yaitu semua dosen aktif yang terlihat (termasuk dosen bersama tanpa penugasan)
    assert ringkas["kartu"][0]["label"] == "Dosen aktif" and ringkas["kartu"][0]["nilai"] == 6

    th = (await dunia.get("dekan", f"/dosen/ringkasan?tahun_akademik_id={t25}")).json()
    assert th["kartu"][0]["nilai"] == 4 and th["kartu"][0]["keterangan"] == "TA 2025/2026"
    status = next(g for g in th["grafik"] if g["id"] == "pendidikan")
    assert "2025/2026" in status["judul"] and "saat ini" in status["catatan"]
    # perbandingan antarprodi mengikuti tahun terpilih: Kimia A, C, E = 3; Ilkom E, F = 2
    per_prodi = next(g for g in th["grafik"] if g["id"] == "per_prodi")
    assert sorted(per_prodi["seri"][0]["nilai"]) == [0, 2, 3]
    assert (await dunia.get("dekan", f"/dosen/ringkasan?tahun_akademik_id={t23}")).json()["kartu"][0]["nilai"] == 1

    # dosen yang kini tidak aktif tetap dihitung pada tahun ia bertugas, tetapi tidak pada tampilan 'aktif'
    row = (await dunia.get("k_kimia", f"/dosen/{x['b']}")).json()
    assert (
        await dunia.patch("k_kimia", f"/dosen/{x['b']}", json={"is_aktif": False, "row_version": row["row_version"]})
    ).status_code == 200
    assert (await dunia.get("dekan", f"/dosen/ringkasan?tahun_akademik_id={t24}")).json()["kartu"][0]["nilai"] == 2
    assert (await dunia.get("dekan", "/dosen/ringkasan")).json()["kartu"][0]["nilai"] == 5

    # Kaprodi hanya melihat prodinya; tahun yang tidak ada ditolak
    kimia = (await dunia.get("k_kimia", f"/dosen/ringkasan?tahun_akademik_id={t25}")).json()
    assert kimia["kartu"][0]["nilai"] == 3 and all(g["id"] != "per_prodi" for g in kimia["grafik"])
    assert (await dunia.get("dekan", "/dosen/ringkasan?tahun_akademik_id=00000000-0000-0000-0000-000000000000")).status_code == 404


async def test_ringkasan_dosen_tanpa_penugasan_tidak_memuat_grafik_per_tahun(dunia):
    ringkas = (await dunia.get("dekan", "/dosen/ringkasan")).json()
    assert all(g["id"] != "per_tahun" for g in ringkas["grafik"])


async def test_salin_penugasan_menambah_tanpa_menggandakan_dosen(dunia, prodi_id):
    t23, t24, t25 = await tahun_akademik()
    pk, pi = await prodi_id("KIMIA"), await prodi_id("ILKOM")
    a = await buat(dunia, "k_kimia", "Dosen A", afiliasi(pk, t24, sks=12))
    b = await buat(dunia, "k_kimia", "Dosen B", afiliasi(pk, t24))
    c = await buat(dunia, "k_kimia", "Dosen C", afiliasi(pk, t24))
    d = await buat(dunia, "k_kimia", "Dosen D", afiliasi(pk, t24, "pengampu", 0.5))
    row = (await dunia.get("k_kimia", f"/dosen/{b}")).json()
    assert (await dunia.patch("k_kimia", f"/dosen/{b}", json={"is_aktif": False, "row_version": row["row_version"]})).status_code == 200
    # C sudah punya homebase di Ilkom pada 2025/2026; D sudah terbebani 0,6 di Ilkom sehingga +0,5 melebihi 1
    assert (await dunia.put("sf", f"/dosen/{c}/afiliasi", json=[afiliasi(pk, t24), afiliasi(pi, t25)])).status_code == 200
    assert (
        await dunia.put("sf", f"/dosen/{d}/afiliasi", json=[afiliasi(pk, t24, "pengampu", 0.5), afiliasi(pi, t25, "homebase", 0.6)])
    ).status_code == 200

    badan = {"dari_tahun_id": str(t24), "ke_tahun_id": str(t25), "pratinjau": True}
    r = await dunia.post("sp_kimia", "/dosen/penugasan/salin", json=badan)
    assert r.status_code == 200, r.text
    h = r.json()
    assert h["pratinjau"] and h["disalin"] == 1 and h["dosen"] == 1 and h["dari"] == "2024/2025" and h["ke"] == "2025/2026"
    assert {x["nama"]: x["alasan"] for x in h["dilewati"]} == {
        "Dosen B": "nonaktif",
        "Dosen C": "homebase_ada",
        "Dosen D": "proporsi_melebihi",
    }
    assert await total(dunia, "k_kimia", t25) == 0  # pratinjau tidak menyimpan

    r = await dunia.post("sp_kimia", "/dosen/penugasan/salin", json={**badan, "pratinjau": False})
    assert r.status_code == 200 and r.json()["disalin"] == 1
    assert await total(dunia, "k_kimia", t25) == 1  # hanya A; C dan D bertugas di Ilkom pada tahun itu
    salinan = next(x for x in (await dunia.get("k_kimia", f"/dosen/{a}")).json()["afiliasi"] if x["tahun_akademik_id"] == str(t25))
    assert salinan["jenis"] == "homebase" and salinan["sks_diampu"] is None  # SKS tidak ikut: berbeda tiap tahun
    # identitas tidak digandakan: tetap satu baris A di seluruh daftar
    assert [x["nama"] for x in (await dunia.get("sf", "/dosen", params={"q": "Dosen A"})).json()["data"]] == ["Dosen A"]

    # idempoten: menjalankan lagi tidak menambah apa pun
    r = await dunia.post("sp_kimia", "/dosen/penugasan/salin", json={**badan, "pratinjau": False})
    assert r.json()["disalin"] == 0 and r.json()["sudah_ada"] == 1

    # dosen nonaktif ikut bila diminta (mengisi riwayat)
    r = await dunia.post("sp_kimia", "/dosen/penugasan/salin", json={**badan, "pratinjau": False, "hanya_aktif": False})
    assert r.json()["disalin"] == 1 and {x["nama"] for x in r.json()["dilewati"]} == {"Dosen C", "Dosen D"}

    # t23 → t24 untuk tahun kosong: tidak ada yang disalin, bukan galat
    r = await dunia.post("sp_kimia", "/dosen/penugasan/salin", json={"dari_tahun_id": str(t23), "ke_tahun_id": str(t24)})
    assert r.status_code == 200 and r.json()["disalin"] == 0


async def test_salin_penugasan_menghormati_cakupan_dan_validasi(dunia, prodi_id):
    t23, t24, t25 = await tahun_akademik()
    pk, pi = await prodi_id("KIMIA"), await prodi_id("ILKOM")
    await buat(dunia, "k_kimia", "Dosen Kimia", afiliasi(pk, t24))
    await buat(dunia, "k_ilkom", "Dosen Ilkom", afiliasi(pi, t24))
    badan = {"dari_tahun_id": str(t24), "ke_tahun_id": str(t25)}

    assert (await dunia.post("dekan", "/dosen/penugasan/salin", json=badan)).status_code == 403  # Dekan hanya membaca
    assert (await dunia.post("sp_ilkom", "/dosen/penugasan/salin", json={**badan, "prodi_id": str(pk)})).status_code == 403
    assert (await dunia.post("sp_ilkom", "/dosen/penugasan/salin", json={**badan, "ke_tahun_id": str(t24)})).status_code == 422
    assert (
        await dunia.post("sp_ilkom", "/dosen/penugasan/salin", json={**badan, "ke_tahun_id": "00000000-0000-0000-0000-000000000000"})
    ).status_code == 404
    # tanpa prodi, Staf Prodi hanya menyalin prodinya sendiri
    r = await dunia.post("sp_ilkom", "/dosen/penugasan/salin", json=badan)
    assert r.json()["disalin"] == 1 and await total(dunia, "k_kimia", t25) == 0 and await total(dunia, "k_ilkom", t25) == 1
    # Staf Fakultas menyalin semua prodi sekaligus (Ilkom sudah, tersisa Kimia)
    r = await dunia.post("sf", "/dosen/penugasan/salin", json=badan)
    assert r.json()["disalin"] == 1 and r.json()["sudah_ada"] == 1 and await total(dunia, "dekan", t25) == 2


async def test_templat_impor_dosen_memuat_kolom_penugasan(dunia):
    r = await dunia.get("sp_kimia", "/dosen/impor/templat")
    assert r.status_code == 200
    kolom = [c.value for c in load_workbook(io.BytesIO(r.content)).worksheets[0][1]]
    assert kolom[-5:] == ["prodi_kode", "tahun_akademik", "jenis_penugasan", "proporsi_beban", "sks_diampu"] and "nidn" in kolom
    assert "afiliasi" not in kolom
    csv_ = await dunia.get("sp_kimia", "/dosen/impor/templat", params={"format": "csv"})
    assert b"tahun_akademik" in csv_.content


async def test_impor_dosen_per_tahun_mengenali_dosen_yang_sama(dunia, prodi_id):
    t23, t24, t25 = await tahun_akademik()
    # tahun pertama: dua dosen baru
    r = await dunia.post(
        "sp_kimia",
        "/dosen/impor",
        files=csv("Dr. Satu,s3,tetap,0011110001,KIMIA,2023/2024,homebase,1,12\nDr. Dua,s2,tetap,0011110002,KIMIA,2023/2024,,,\n"),
    )
    assert r.status_code == 202 and r.json()["rincian"] == {"baru": 2, "penugasan_ditambah": 0, "sudah_ada": 0}, r.text
    # tahun berikutnya: dua dosen yang sama (NIDN sama, data pribadi di berkas berbeda), satu dosen baru, satu tanpa NIDN
    r = await dunia.post(
        "sp_kimia",
        "/dosen/impor",
        files=csv(
            "Dr. Satu (nama beda),s2,tidak_tetap,0011110001,KIMIA,2024/2025,,,\n"
            "Dr. Dua,s2,tetap,0011110002,KIMIA,2024/2025,,,\n"
            "Dr. Tiga,s3,tetap,0011110003,KIMIA,2024/2025,,,\n"
            "Pak Praktisi,s2,praktisi,,KIMIA,2024/2025,,,\n"
        ),
    )
    h = r.json()
    assert h["baris_berhasil"] == 4 and not h["baris_gagal"], h
    assert h["rincian"] == {"baru": 2, "penugasan_ditambah": 2, "sudah_ada": 0}
    # identitas tidak digandakan: empat orang (bukan enam baris), dan jumlah per tahun berbeda
    assert await total(dunia, "k_kimia") == 4
    assert [await total(dunia, "k_kimia", t) for t in (t23, t24)] == [2, 4]
    daftar = {d["nidn"]: d for d in (await dunia.get("k_kimia", "/dosen", params={"per_page": 50})).json()["data"] if d["nidn"]}
    assert daftar["0011110001"]["nama"] == "Dr. Satu" and daftar["0011110001"]["pendidikan_tertinggi"] == "s3"  # data pribadi tidak ditimpa
    assert len(daftar["0011110001"]["afiliasi"]) == 2

    # impor ulang berkas yang sama: tidak ada perubahan, bukan galat dan bukan duplikat
    r = await dunia.post("sp_kimia", "/dosen/impor", files=csv("Dr. Dua,s2,tetap,0011110002,KIMIA,2024/2025,,,\n"))
    assert r.json()["rincian"] == {"baru": 0, "penugasan_ditambah": 0, "sudah_ada": 1}
    assert await total(dunia, "k_kimia") == 4


async def test_impor_dosen_menolak_baris_penugasan_yang_tidak_sah(dunia, prodi_id):
    await tahun_akademik()
    await dunia.post("sp_kimia", "/dosen/impor", files=csv("Dr. Satu,s3,tetap,0011110001,KIMIA,2023/2024,homebase,1,\n"))
    isi = (
        "Dr. Satu,s3,tetap,0011110001,KIMIA,2023/2024,pengampu,1,\n"  # sudah ada sebagai homebase: isian berbeda
        "Dr. Dua,s3,tetap,0011110002,KIMIA,,,,\n"  # prodi tanpa tahun
        "Dr. Tiga,s3,tetap,0011110003,,2024/2025,,,\n"  # tahun tanpa prodi
        "Dr. Empat,s3,tetap,0011110004,KIMIA,1999/2000,,,\n"  # tahun tidak dikenal
        "Dr. Lima,s3,tetap,0011110005,KIMIA,2024/2025,lainnya,,\n"  # jenis tidak sah
        "Dr. Enam,s3,tetap,0011110006,KIMIA,2024/2025,homebase,1.5,\n"  # proporsi > 1
        "Dr. Tujuh,s3,tetap,0011110007,ILKOM,2024/2025,,,\n"  # prodi lain: di luar cakupan Staf Prodi Kimia
        "Dr. Satu,s3,tetap,0011110001,KIMIA,2024/2025,homebase,0.7,\n"
        "Dr. Satu,s3,tetap,0011110001,KIMIA,2024/2025,homebase,0.7,\n"  # sama persis: aman
    )
    r = await dunia.post("sp_kimia", "/dosen/impor", files=csv(isi))
    h = r.json()
    gagal = {g["baris"]: g for g in h["baris_gagal"]}
    assert sorted(gagal) == [2, 3, 4, 5, 6, 7, 8], gagal
    assert "isian berbeda" in gagal[2]["pesan"]
    assert "tidak lengkap" in gagal[3]["pesan"] and "tidak lengkap" in gagal[4]["pesan"]
    assert gagal[5]["kolom"] == "tahun_akademik" and "Tahun akademik tidak dikenal" in gagal[5]["pesan"]
    assert gagal[3]["kolom"] == "tahun_akademik" and gagal[4]["kolom"] == "prodi_kode"  # kolom yang kurang disebutkan
    assert gagal[2]["kolom"] == "jenis_penugasan"
    assert gagal[6]["kolom"] == "jenis_penugasan"  # nama kolom berkas, bukan nama skema
    assert gagal[7]["kolom"] == "proporsi_beban"
