"""Katalog standar SPM: templat, impor yang hanya menambah, hapus massal, dan cakupan LAM per prodi."""

import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from app.core.database import get_session_factory
from tests.conftest import DB_DIR
from tests.fabrik import tahun_akademik

pytestmark = pytest.mark.db

DRAF = DB_DIR / "standar_spm_v3.xlsx"
CSV_JUDUL = (
    "Standar,Butir Standar,Pernyataan Isi Standar,Jenis Luaran,2026/2027,2027/2028,Referensi,Status Indikator Kinerja,Kelompok,LAM\n"
)


def berkas_csv(isi: str, nama: str = "k.csv"):
    return {"berkas": (nama, ("﻿" + CSV_JUDUL + isi).encode("utf-8"), "text/csv")}


async def katalog(dunia, kode: str | None = None):
    semua = (await dunia.get("sf", "/standar-spm")).json()
    return semua if kode is None else next(s for s in semua if s["kode"] == kode)


def butir_nomor(standar: dict) -> dict:
    return {b["nomor"]: b for b in standar["butir"]}


# ------------------------------------------------------------------ templat
async def test_templat_xlsx_berisi_judul_draf_dan_lima_tahun(dunia):
    r = await dunia.get("sf", "/standar-spm/impor/templat")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["data", "petunjuk", "contoh", "standar", "lam"]  # 'data' pertama: itulah yang diimpor
    judul = [c.value for c in wb["data"][1]]
    assert judul[:4] == ["Standar", "Butir Standar", "Pernyataan Isi Standar", "Jenis Luaran"]
    tahun = [j for j in judul if j and "/" in j]
    assert len(tahun) == 5 and tahun == sorted(tahun)
    assert judul[-4:] == ["Referensi", "Status Indikator Kinerja", "Kelompok", "LAM"]
    assert wb["data"].max_row == 1  # hanya judul; contoh di lembar lain agar tidak terimpor
    assert wb["contoh"].max_row == 3  # judul + butir + baris lanjutan luaran
    lam = {r[0].value: r[2].value for r in wb["lam"].iter_rows(min_row=2)}
    assert lam["LAMSAMA"] == "Sains Aktuaria, Kimia" and lam["LAM_INFOKOM"] == "Ilmu Komputer"
    csv = await dunia.get("sf", "/standar-spm/impor/templat", params={"format": "csv"})
    assert csv.content.startswith(b"\xef\xbb\xbfStandar,Butir Standar,Pernyataan Isi Standar,Jenis Luaran,")


async def test_templat_dan_impor_hanya_untuk_staf_fakultas(dunia):
    for peran in ("dekan", "k_kimia", "sp_kimia", "it"):
        assert (await dunia.get(peran, "/standar-spm/impor/templat")).status_code == 403
        assert (await dunia.post(peran, "/standar-spm/impor", files=berkas_csv(""))).status_code == 403
        assert (await dunia.post(peran, "/butir-standar/hapus", json={"ids": ["00000000-0000-0000-0000-000000000000"]})).status_code == 403


async def test_templat_terisi_dapat_diimpor_kembali(dunia):
    wb = load_workbook(io.BytesIO((await dunia.get("sf", "/standar-spm/impor/templat")).content))
    judul = [c.value for c in wb["data"][1]]
    t0, t1 = [j for j in judul if j and "/" in j][:2]

    def baris(**isi):
        return [isi.get(j) for j in judul]

    wb["data"].append(
        baris(
            **{
                "Standar": "T TESTING",
                "Butir Standar": "T.01.01",
                "Pernyataan Isi Standar": "Dekan memastikan A.",
                "Jenis Luaran": "Dokumen a",
                t0: "Tersedia",
                t1: "Terlaksana",
            }
        )
    )
    wb["data"].append(baris(**{"Jenis Luaran": "Dokumen b", t0: "Tersedia"}))  # baris lanjutan
    wb["data"].append(
        baris(
            **{
                "Butir Standar": "T.01.02",
                "Pernyataan Isi Standar": "Dekan memastikan B.",
                "Jenis Luaran": "Dokumen c",
                "LAM": "LAM_INFOKOM",
            }
        )
    )
    buf = io.BytesIO()
    wb.save(buf)
    r = await dunia.post("sf", "/standar-spm/impor", files={"berkas": ("terisi.xlsx", buf.getvalue(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    assert r.json()["butir_ditambahkan"] == 2 and r.json()["luaran_ditambahkan"] == 3 and r.json()["standar_baru"] == ["T"]
    t = butir_nomor(await katalog(dunia, "T"))
    assert [lu["jenis_luaran"] for lu in t["T.01.01"]["luaran"]] == ["Dokumen a", "Dokumen b"]
    assert t["T.01.01"]["luaran"][0]["target"] == {t0: "Tersedia", t1: "Terlaksana"} and t["T.01.01"]["lam"] is None
    assert t["T.01.02"]["lam"]["kode"] == "LAM_INFOKOM"


# ------------------------------------------------------------------ impor draf
async def test_draf_diimpor_utuh_dengan_cakupan_lam_dan_belum_divalidasi(dunia):
    r = await dunia.post("sf", "/standar-spm/impor", files={"berkas": (DRAF.name, DRAF.read_bytes(), "application/octet-stream")})
    assert r.status_code == 200, r.text
    hasil = r.json()
    assert hasil["status"] == "selesai" and hasil["baris_gagal"] == [] and hasil["butir_dilewati"] == []
    assert hasil["butir_ditambahkan"] == 95 and hasil["luaran_ditambahkan"] == 107
    assert sorted(hasil["standar_baru"]) == ["A", "F", "O"]
    o = await katalog(dunia, "O")
    assert o["nama"] == "Akreditasi Unggul" and o["divalidasi_pada"] is None and o["dokumen_sumber"] == DRAF.name
    butir = butir_nomor(o)
    assert butir["O.03.01"]["lam"]["kode"] == "LAMSAMA" and butir["O.05.01d"]["lam"]["kode"] == "LAM_INFOKOM"
    assert butir["O.01.16b"]["lam"] is None and butir["O.07.02"]["lam"] is None  # Institusi & BAN-PT: semua prodi
    assert butir["O.07.01"]["kelompok"] == "Akreditasi Unggul Prodi BAN-PT" and len(butir["O.07.01"]["luaran"]) == 4
    assert butir["O.03.01"]["luaran"][0]["target"]["2026/2027"] == "≥75%" and butir["O.03.01"]["status_indikator"] == "IKT"
    assert list(butir)[:3] == ["O.01.16b", "O.01.28b", "O.01.29b"]  # urut alami nomor
    # dibaca Dekan pun sama
    assert len(butir_nomor(await katalog(dunia, "A"))) == 18


async def test_impor_ulang_hanya_menambah_tidak_mengganti_yang_ada(dunia):
    files = {"berkas": (DRAF.name, DRAF.read_bytes(), "application/octet-stream")}
    (await dunia.post("sf", "/standar-spm/impor", files=files)).raise_for_status()
    a = await katalog(dunia, "A")
    butir = butir_nomor(a)["A.01.02b"]
    # staf mengubah satu butir dan menghapus satu butir lain
    (
        await dunia.patch(
            "sf", f"/butir-standar/{butir['id']}", json={"pernyataan": "Teks yang sudah disunting staf.", "referensi": "Ref baru"}
        )
    ).raise_for_status()
    hapus = butir_nomor(a)["A.03.07b"]["id"]
    assert (await dunia.post("sf", "/butir-standar/hapus", json={"ids": [hapus]})).json()["dihapus"] == 1
    r = await dunia.post("sf", "/standar-spm/impor", files={"berkas": (DRAF.name, DRAF.read_bytes(), "application/octet-stream")})
    hasil = r.json()
    assert hasil["butir_ditambahkan"] == 1 and len(hasil["butir_dilewati"]) == 94 and hasil["standar_baru"] == []
    assert {d["alasan"] for d in hasil["butir_dilewati"]} == {"Sudah ada di katalog; tidak diubah."}
    a = butir_nomor(await katalog(dunia, "A"))
    assert a["A.01.02b"]["pernyataan"] == "Teks yang sudah disunting staf." and a["A.01.02b"]["referensi"] == "Ref baru"  # tidak ditimpa
    assert "A.03.07b" in a and len(a) == 18  # yang dihapus kembali, selain itu tetap
    assert len(butir_nomor(await katalog(dunia, "O"))) == 76  # tidak bertambah dua kali


async def test_impor_csv_menambah_melewati_duplikat_dan_melaporkan_baris_salah(dunia):
    (await dunia.post("sf", "/standar-spm", json={"kode": "Z", "nama": "Standar Z"})).raise_for_status()
    st = await katalog(dunia, "Z")
    (
        await dunia.post("sf", f"/standar-spm/{st['id']}/butir", json={"nomor": "Z.01", "pernyataan": "Isi lama yang harus tetap."})
    ).raise_for_status()
    (await dunia.post("dekan", f"/standar-spm/{st['id']}/validasi")).raise_for_status()
    isi = (
        "Z Standar Z,Z.01,Isi baru yang TIDAK boleh menimpa,Luaran,Ada,,,,,\n"
        ",Z.02,Isi dua,Luaran a,Tersedia,Tersedia,Ref,IKU,Kel,\n"
        ",,,Luaran b,Terlaksana,,,,,\n"
        ",Z.02,Nomor ganda dalam berkas,Luaran,Ada,,,,,\n"
        ",Z.03,Isi tiga,Luaran,Ada,,,,,LAM_TAK_ADA\n"
        ",Z.04,Isi empat,Luaran,Ada,,,,,lamsama\n"
    )
    r = await dunia.post("sf", "/standar-spm/impor", files=berkas_csv(isi))
    assert r.status_code == 200, r.text
    hasil = r.json()
    assert hasil["butir_ditambahkan"] == 2 and hasil["luaran_ditambahkan"] == 3 and hasil["standar_baru"] == []
    assert sorted((d["nomor"], d["alasan"][:12]) for d in hasil["butir_dilewati"]) == [("Z.01", "Sudah ada di"), ("Z.02", "Nomor ganda ")]
    assert [(g["baris"], g["kolom"]) for g in hasil["baris_gagal"]] == [(6, "LAM")]  # baris 1 = judul
    z = butir_nomor(await katalog(dunia, "Z"))
    assert z["Z.01"]["pernyataan"] == "Isi lama yang harus tetap." and z["Z.01"]["luaran"] == []
    assert [lu["jenis_luaran"] for lu in z["Z.02"]["luaran"]] == ["Luaran a", "Luaran b"] and z["Z.02"]["kelompok"] == "Kel"
    assert z["Z.04"]["lam"]["kode"] == "LAMSAMA"
    assert "Z.03" not in z
    assert (await katalog(dunia, "Z"))["divalidasi_pada"] is None  # katalog berubah → Dekan validasi ulang


async def test_impor_atomik_membatalkan_semuanya_bila_ada_baris_salah(dunia):
    isi = "Y Standar Y,Y.01,Isi satu,Luaran,Ada,,,,,\n,Y.02,Isi dua,Luaran,Ada,,,,,LAM_TAK_ADA\n"
    r = await dunia.post("sf", "/standar-spm/impor?atomik=true", files=berkas_csv(isi))
    assert r.json()["status"] == "dibatalkan" and r.json()["butir_ditambahkan"] == 0 and len(r.json()["baris_gagal"]) == 1
    assert [s["kode"] for s in await katalog(dunia)] == []
    r = await dunia.post("sf", "/standar-spm/impor", files=berkas_csv(isi))
    assert r.json()["butir_ditambahkan"] == 1  # tanpa atomik: baris sah tetap masuk
    # berkas yang bukan katalog ditolak dengan pesan jelas
    r = await dunia.post("sf", "/standar-spm/impor", files={"berkas": ("x.csv", b"a,b\n1,2\n", "text/csv")})
    assert r.status_code == 422


# ------------------------------------------------------------------ sunting & hapus massal
async def test_staf_menyunting_tiap_kolom_butir_termasuk_luaran(dunia):
    (await dunia.post("sf", "/standar-spm/impor", files=berkas_csv("S Standar S,S.01,Isi satu,Luaran,Ada,,,,,\n"))).raise_for_status()
    s = await katalog(dunia, "S")
    b = butir_nomor(s)["S.01"]
    (await dunia.post("dekan", f"/standar-spm/{s['id']}/validasi")).raise_for_status()
    r = await dunia.patch(
        "sf",
        f"/butir-standar/{b['id']}",
        json={
            "nomor": "S.01a",
            "pernyataan": "Isi satu yang baru",
            "kelompok": "Kelompok S",
            "referensi": "Permen X",
            "status_indikator": "IKU 2",
            "luaran": [
                {"jenis_luaran": "Luaran 1", "target": {"2026/2027": "Tersedia", "2027/2028": "  "}},
                {"jenis_luaran": "Luaran 2", "target": {"2026/2027": "≥ 75%"}},
            ],
        },
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["nomor"], d["kelompok"], d["referensi"], d["status_indikator"]) == ("S.01a", "Kelompok S", "Permen X", "IKU 2")
    assert [(lu["urutan"], lu["jenis_luaran"], lu["target"]) for lu in d["luaran"]] == [
        (1, "Luaran 1", {"2026/2027": "Tersedia"}),  # sel kosong dibuang
        (2, "Luaran 2", {"2026/2027": "≥ 75%"}),
    ]
    assert (await katalog(dunia, "S"))["divalidasi_pada"] is None
    # tahun tidak sah ditolak; kolom lain tidak ikut berubah bila tidak dikirim
    assert (
        await dunia.patch("sf", f"/butir-standar/{b['id']}", json={"luaran": [{"jenis_luaran": "x", "target": {"2026/2028": "a"}}]})
    ).status_code == 422
    assert (await dunia.patch("sf", f"/butir-standar/{b['id']}", json={"referensi": None})).json()["referensi"] is None
    assert butir_nomor(await katalog(dunia, "S"))["S.01a"]["pernyataan"] == "Isi satu yang baru"
    assert (await dunia.patch("k_kimia", f"/butir-standar/{b['id']}", json={"referensi": "x"})).status_code == 403


async def test_hapus_massal_melewati_butir_yang_sudah_ditetapkan(dunia):
    ta = await tahun_akademik()
    isi = "".join(f"H Standar H,H.0{i},Isi {i},Luaran,Ada,,,,,\n" if i == 1 else f",H.0{i},Isi {i},Luaran,Ada,,,,,\n" for i in range(1, 6))
    (await dunia.post("sf", "/standar-spm/impor", files=berkas_csv(isi))).raise_for_status()
    h = await katalog(dunia, "H")
    ids = {n: b["id"] for n, b in butir_nomor(h).items()}
    (await dunia.post("dekan", f"/standar-spm/{h['id']}/validasi")).raise_for_status()
    sk = (
        await dunia.post(
            "dekan",
            "/siklus-ppepp",
            json={"nama": "PPEPP uji", "tahun_akademik_id": str(ta[-1]), "tanggal_mulai": "2025-08-01", "tanggal_selesai": "2026-07-31"},
        )
    ).json()
    r = await dunia.post(
        "dekan",
        f"/siklus-ppepp/{sk['id']}/penetapan",
        json={"butir_standar_id": ids["H.01"], "nomor_butir": "H.01", "isi": "Isi 1", "indikator": "Luaran"},
    )
    assert r.status_code == 201, r.text
    # hapus H.01 (dipakai), H.02, H.03, id ganda, dan id yang tidak ada
    kirim = [ids["H.01"], ids["H.02"], ids["H.03"], ids["H.03"], "00000000-0000-0000-0000-000000000000"]
    r = await dunia.post("sf", "/butir-standar/hapus", json={"ids": kirim})
    assert r.status_code == 200, r.text
    hasil = r.json()
    assert hasil["dihapus"] == 2
    assert {(d["nomor"], d["alasan"][:6]) for d in hasil["dilewati"]} == {("H.01", "Sudah "), (None, "Tidak ")}
    sisa = butir_nomor(await katalog(dunia, "H"))
    assert sorted(sisa) == ["H.01", "H.04", "H.05"]
    assert (await katalog(dunia, "H"))["divalidasi_pada"] is None
    async with get_session_factory()() as s:  # luaran butir terhapus ikut hilang (CASCADE)
        assert (await s.execute(text("SELECT count(*) FROM luaran_butir_spm"))).scalar_one() == 3
    # batas permintaan
    assert (await dunia.post("sf", "/butir-standar/hapus", json={"ids": []})).status_code == 422
    from tests.api.test_auth import aksi_audit

    assert await aksi_audit("butir_standar.hapus") == 1


# ------------------------------------------------------------------ satu prodi satu LAM
async def test_setiap_prodi_memakai_tepat_satu_lam():
    async with get_session_factory()() as s:
        baris = (await s.execute(text("SELECT p.kode, l.kode FROM prodi p JOIN lam l ON l.id = p.lam_id ORDER BY p.kode"))).all()
        assert [(p, lam) for p, lam in baris] == [("AKTUARIA", "LAMSAMA"), ("ILKOM", "LAM_INFOKOM"), ("KIMIA", "LAMSAMA")]
        tanpa_lam = (await s.execute(text("SELECT count(*) FROM prodi WHERE lam_id IS NULL"))).scalar_one()
        assert tanpa_lam == 0


async def _siapkan_butir_lam(dunia):
    """Standar L divalidasi dengan satu butir LAMSAMA, satu LAM_INFOKOM, dan satu untuk semua prodi."""
    isi = (
        "L Standar L,L.SAMA,Khusus LAMSAMA,Luaran,Ada,,,,,LAMSAMA\n"
        ",L.INFO,Khusus LAMINFOKOM,Luaran,Ada,,,,,LAM_INFOKOM\n"
        ",L.SEMUA,Semua prodi,Luaran,Ada,,,,,\n"
    )
    (await dunia.post("sf", "/standar-spm/impor", files=berkas_csv(isi))).raise_for_status()
    l = await katalog(dunia, "L")
    (await dunia.post("dekan", f"/standar-spm/{l['id']}/validasi")).raise_for_status()
    ta = await tahun_akademik()
    sk = (
        await dunia.post(
            "dekan",
            "/siklus-ppepp",
            json={"nama": "PPEPP LAM", "tahun_akademik_id": str(ta[-1]), "tanggal_mulai": "2025-08-01", "tanggal_selesai": "2026-07-31"},
        )
    ).json()
    return butir_nomor(l), sk


def _pen(b, **kw):
    return {"butir_standar_id": b["id"], "nomor_butir": b["nomor"], "isi": b["pernyataan"], "indikator": "Luaran", **kw}


async def test_butir_lam_hanya_diterapkan_ke_prodi_yang_memakai_lam_itu(dunia, prodi_id):
    butir, sk = await _siapkan_butir_lam(dunia)
    ilkom, kimia = str(await prodi_id("ILKOM")), str(await prodi_id("KIMIA"))
    # menunjuk satu prodi di luar LAM butir ditolak
    r = await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=_pen(butir["L.SAMA"], prodi_id=ilkom))
    assert r.status_code == 422 and "LAMSAMA" in r.text
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=_pen(butir["L.INFO"], prodi_id=kimia))).status_code == 422
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=_pen(butir["L.SAMA"], prodi_id=kimia))).status_code == 201
    # batalkan penetapan di atas agar uji 'semua prodi' berikut bersih
    pid_sama = (await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/penetapan")).json()[0]["id"]
    (await dunia.delete("dekan", f"/penetapan/{pid_sama}")).raise_for_status()
    # 'semua prodi' pada butir LAM = semua prodi ber-LAM itu saja
    for b in ("L.SAMA", "L.INFO", "L.SEMUA"):
        assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=_pen(butir[b]))).status_code == 201, b
    r = await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/tetapkan")
    assert r.status_code == 200, r.text
    # LAMSAMA: KIMIA + AKTUARIA (2); LAM_INFOKOM: ILKOM (1); semua: 3 → 6 butir-prodi × 4 tahap
    assert r.json()["butir_ditetapkan"] == 3 and r.json()["tahapan_dibuat"] == 24

    def lihat(peran):
        return dunia.get(peran, f"/siklus-ppepp/{sk['id']}/penetapan")

    assert sorted(p["nomor_butir"] for p in (await lihat("k_kimia")).json()) == ["L.SAMA", "L.SEMUA"]
    assert sorted(p["nomor_butir"] for p in (await lihat("k_ilkom")).json()) == ["L.INFO", "L.SEMUA"]
    assert {p["nomor_butir"]: p["lam_kode"] for p in (await lihat("dekan")).json()} == {
        "L.SAMA": "LAMSAMA",
        "L.INFO": "LAM_INFOKOM",
        "L.SEMUA": None,
    }
    # Dekan yang menyaring per prodi mendapat butir yang berlaku bagi prodi itu
    r = await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", params={"prodi_id": ilkom})
    assert sorted(p["nomor_butir"] for p in r.json()) == ["L.INFO", "L.SEMUA"]
    # rekap per prodi mengikuti LAM-nya
    rekap = {
        p["prodi"]["kode"]: sorted(b["nomor_butir"] for b in p["butir"])
        for p in (await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/rekap")).json()["prodi"]
    }
    assert rekap == {"AKTUARIA": ["L.SAMA", "L.SEMUA"], "ILKOM": ["L.INFO", "L.SEMUA"], "KIMIA": ["L.SAMA", "L.SEMUA"]}
    # ringkasan dasbor prodi memakai cakupan yang sama
    from app.modules.ppepp import public as ppepp

    async with get_session_factory()() as s:
        assert (await ppepp.ringkasan_prodi(s, await prodi_id("ILKOM")))["butir_sasaran"] == 2
        assert (await ppepp.ringkasan_prodi(s, await prodi_id("KIMIA")))["butir_sasaran"] == 2
    # tahapan butir LAMSAMA tidak ada untuk prodi ILKOM
    pid = next(p["id"] for p in (await lihat("dekan")).json() if p["nomor_butir"] == "L.SAMA")
    ada = (await dunia.get("dekan", f"/penetapan/{pid}/tahapan")).json()["tahapan"]
    assert {t["prodi_id"] for t in ada} == {str(await prodi_id("KIMIA")), str(await prodi_id("AKTUARIA"))}


async def test_lam_butir_tidak_dapat_diubah_setelah_dipakai_penetapan(dunia):
    butir, sk = await _siapkan_butir_lam(dunia)
    sama, bebas = butir["L.SAMA"], butir["L.SEMUA"]
    (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=_pen(sama))).raise_for_status()
    r = await dunia.patch("sf", f"/butir-standar/{sama['id']}", json={"lam_id": None})
    assert r.status_code == 422  # sudah dipakai: cakupannya terkunci
    assert (await dunia.patch("sf", f"/butir-standar/{sama['id']}", json={"pernyataan": "Isi diperbaiki saja"})).status_code == 200
    # butir yang belum dipakai bebas diubah cakupannya
    infokom = butir["L.INFO"]["lam"]["id"]
    r = await dunia.patch("sf", f"/butir-standar/{bebas['id']}", json={"lam_id": infokom})
    assert r.status_code == 200 and r.json()["lam"]["kode"] == "LAM_INFOKOM"
    assert (
        await dunia.patch("sf", f"/butir-standar/{bebas['id']}", json={"lam_id": "00000000-0000-0000-0000-000000000000"})
    ).status_code == 422


# ------------------------------------------------------------------ keterbacaan untuk semua peran
async def test_pernyataan_isi_standar_dapat_dibaca_semua_peran_tetapi_hanya_sf_menulis(dunia):
    from datetime import UTC, datetime, timedelta

    st = (await dunia.post("sf", "/standar-spm", json={"kode": "A", "nama": "PENDIDIKAN"})).json()
    badan = {
        "nomor": "A.01.01",
        "pernyataan": "Program studi menetapkan capaian pembelajaran lulusan.",
        "luaran": [{"jenis_luaran": "Dokumen CPL", "target": {"2026/2027": "Tersedia"}}],
    }
    (await dunia.post("sf", f"/standar-spm/{st['id']}/butir", json=badan)).raise_for_status()
    sekarang = datetime.now(UTC)
    await dunia.akun("asesor", "asesor", "KIMIA", berlaku=(sekarang - timedelta(days=1), sekarang + timedelta(days=30)))
    await dunia.masuk("asesor")
    for peran in ("dekan", "k_kimia", "sp_kimia", "sf", "asesor", "it"):
        r = await dunia.get(peran, "/standar-spm")
        assert r.status_code == 200, peran
        butir = next(s for s in r.json() if s["kode"] == "A")["butir"][0]
        assert butir["pernyataan"] == badan["pernyataan"] and butir["luaran"][0]["jenis_luaran"] == "Dokumen CPL", peran
    # menulis tetap terbatas pada Staf Fakultas (validasi pada Dekan)
    for peran in ("k_kimia", "sp_kimia", "asesor", "it", "dekan"):
        assert (await dunia.post(peran, f"/standar-spm/{st['id']}/butir", json={**badan, "nomor": "A.01.02"})).status_code == 403, peran
