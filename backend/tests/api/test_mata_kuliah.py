"""Mata kuliah per kurikulum: impor CSV/XLSX, validasi ubah, dan dampaknya ke grafik pemantauan kurikulum."""

import io

import pytest
from openpyxl import load_workbook

pytestmark = pytest.mark.db

CSV = "kode,nama,sks,semester,jenis,ada_rps\n"


def berkas(isi: str):
    return {"berkas": ("mk.csv", ("﻿" + CSV + isi).encode("utf-8"), "text/csv")}


async def kurikulum(dunia, prodi_id, kode="KIMIA", pemilik="k_kimia"):
    pk = str(await prodi_id(kode))
    r = await dunia.post(pemilik, "/kurikulum", json={"prodi_id": pk, "nama": "Kurikulum 2024", "tahun_berlaku": 2024})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_templat_mengikuti_skema_dan_hanya_untuk_penulis_kurikulum(dunia, prodi_id):
    kid = await kurikulum(dunia, prodi_id)
    r = await dunia.get("sp_kimia", f"/kurikulum/{kid}/mata-kuliah/impor/templat")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    assert [c.value for c in ws[1]] == ["kode", "nama", "sks", "semester", "jenis", "ada_rps"]
    assert (await dunia.get("sp_kimia", f"/kurikulum/{kid}/mata-kuliah/impor/templat", params={"format": "csv"})).status_code == 200
    # Kaprodi tidak mengimpor (konsisten dengan impor data inti lain); prodi lain dan Dekan tidak boleh menulis
    for peran in ("k_kimia", "dekan", "sp_ilkom"):
        assert (await dunia.get(peran, f"/kurikulum/{kid}/mata-kuliah/impor/templat")).status_code == 403, peran


async def test_impor_menambah_mata_kuliah_dan_melaporkan_baris_bermasalah(dunia, prodi_id):
    kid = await kurikulum(dunia, prodi_id)
    isi = (
        "KIM101,Kimia Dasar,3,1,wajib,TRUE\n"
        "KIM201,Kimia Organik,4,3,pilihan,ya\n"
        "KIM301,Tanpa SKS,0,5,wajib,FALSE\n"  # sks harus > 0
        "KIM101,Kimia Dasar Lagi,3,1,wajib,FALSE\n"  # kode ganda pada berkas yang sama
        "KIM401,Semester Salah,2,20,wajib,FALSE\n"  # semester 1–14
        "101,Kode Angka,2,,wajib,\n"  # kode berupa angka murni, semester dan RPS kosong
    )
    r = await dunia.post("sp_kimia", f"/kurikulum/{kid}/mata-kuliah/impor", files=berkas(isi))
    assert r.status_code == 202, r.text
    hasil = r.json()
    assert hasil["status"] == "selesai" and hasil["baris_berhasil"] == 3
    assert sorted(g["baris"] for g in hasil["baris_gagal"]) == [4, 5, 6]  # baris 1 = judul
    daftar = (await dunia.get("k_kimia", f"/kurikulum/{kid}/mata-kuliah")).json()
    assert sorted(x["kode"] for x in daftar) == ["101", "KIM101", "KIM201"]
    kim101 = next(x for x in daftar if x["kode"] == "KIM101")
    assert kim101["ada_rps"] is True and next(x for x in daftar if x["kode"] == "KIM201")["ada_rps"] is True  # 'ya' diterima
    # angkanya langsung tampil di grafik pemantauan kurikulum
    kur = (await dunia.get("k_kimia", "/kurikulum/ringkasan")).json()
    assert [k["nilai"] for k in kur["kartu"]][1:3] == [3, 9]  # 3 mata kuliah; 3 + 4 + 2 SKS


async def test_impor_atomik_membatalkan_semuanya_dan_prodi_lain_ditolak(dunia, prodi_id):
    kid = await kurikulum(dunia, prodi_id)
    isi = "KIM101,Kimia Dasar,3,1,wajib,TRUE\nKIM102,Salah,-1,1,wajib,TRUE\n"
    r = await dunia.post("sp_kimia", f"/kurikulum/{kid}/mata-kuliah/impor", files=berkas(isi), params={"atomik": "true"})
    assert r.json()["status"] == "dibatalkan" and r.json()["baris_berhasil"] == 0
    assert (await dunia.get("k_kimia", f"/kurikulum/{kid}/mata-kuliah")).json() == []
    assert (await dunia.post("sp_ilkom", f"/kurikulum/{kid}/mata-kuliah/impor", files=berkas(isi))).status_code == 403


async def test_ubah_mata_kuliah_divalidasi_dan_kode_tidak_boleh_ganda(dunia, prodi_id):
    kid = await kurikulum(dunia, prodi_id)
    for kode in ("A1", "A2"):
        r = await dunia.post("k_kimia", f"/kurikulum/{kid}/mata-kuliah", json={"kode": kode, "nama": f"MK {kode}", "sks": 2})
        assert r.status_code == 201, r.text
    mk = {x["kode"]: x["id"] for x in (await dunia.get("k_kimia", f"/kurikulum/{kid}/mata-kuliah")).json()}
    for rusak in ({"sks": 0}, {"sks": "abc"}, {"semester": 99}, {"jenis": "bebas"}, {"nama": ""}):
        r = await dunia.patch("k_kimia", f"/mata-kuliah/{mk['A1']}", json=rusak)
        assert r.status_code == 422, (rusak, r.status_code, r.text)
    assert (await dunia.patch("k_kimia", f"/mata-kuliah/{mk['A1']}", json={"kode": "A2"})).status_code == 422  # sudah dipakai
    r = await dunia.patch("k_kimia", f"/mata-kuliah/{mk['A1']}", json={"sks": 3, "ada_rps": True, "semester": 2})
    assert r.status_code == 200 and r.json()["ada_rps"] is True and float(r.json()["sks"]) == 3
    # penulis di prodi lain tidak boleh mengubah
    assert (await dunia.patch("k_ilkom", f"/mata-kuliah/{mk['A1']}", json={"sks": 1})).status_code == 403
