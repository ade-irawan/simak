"""Tahun akademik: Dekan dan Staf Admin Fakultas mengelola; semua peran konten membaca; kode dan keaktifan dijaga."""

import pytest

pytestmark = pytest.mark.db

BADAN = {"kode": "2026/2027", "tanggal_mulai": "2026-09-01", "tanggal_selesai": "2027-08-31"}


async def test_dekan_dan_staf_fakultas_menambah_tahun_pembaca_lain_ditolak(dunia):
    r = await dunia.post("dekan", "/tahun-akademik", json=BADAN)
    assert r.status_code == 201 and r.json()["kode"] == "2026/2027" and r.json()["is_aktif"] is False
    r = await dunia.post(
        "sf", "/tahun-akademik", json={**BADAN, "kode": "2027/2028", "tanggal_mulai": "2027-09-01", "tanggal_selesai": "2028-08-31"}
    )
    assert r.status_code == 201
    assert (await dunia.post("k_kimia", "/tahun-akademik", json={**BADAN, "kode": "2030/2031"})).status_code == 403
    assert (await dunia.patch("sp_kimia", f"/tahun-akademik/{r.json()['id']}", json={"is_aktif": True})).status_code == 403
    for peran in ("dekan", "sf", "k_kimia", "sp_kimia"):  # semua peran konten boleh membaca daftar
        kode = [t["kode"] for t in (await dunia.get(peran, "/tahun-akademik")).json()]
        assert kode == ["2027/2028", "2026/2027"]  # terbaru lebih dulu
    log = (await dunia.get("dekan", "/log-audit?aksi=tahun_akademik.buat")).json()["data"]
    assert len(log) == 2


async def test_kode_tahun_dinormalisasi_dan_harus_berurutan_serta_unik(dunia):
    r = await dunia.post("dekan", "/tahun-akademik", json={**BADAN, "kode": " 2026 / 2027 "})
    assert r.status_code == 201 and r.json()["kode"] == "2026/2027"
    for salah in ("2026/2028", "2026-2027", "26/27", "tahun ini", ""):
        assert (await dunia.post("dekan", "/tahun-akademik", json={**BADAN, "kode": salah})).status_code == 422, salah
    assert (await dunia.post("dekan", "/tahun-akademik", json=BADAN)).status_code == 422  # kode ganda
    assert (
        await dunia.post("dekan", "/tahun-akademik", json={**BADAN, "kode": "2027/2028", "tanggal_selesai": "2026-09-01"})
    ).status_code == 422


async def test_hanya_satu_tahun_aktif_dan_perubahan_kode_dijaga(dunia):
    a = (
        await dunia.post(
            "dekan",
            "/tahun-akademik",
            json={**BADAN, "kode": "2025/2026", "tanggal_mulai": "2025-09-01", "tanggal_selesai": "2026-08-31", "is_aktif": True},
        )
    ).json()
    b = (await dunia.post("dekan", "/tahun-akademik", json=BADAN)).json()
    r = await dunia.patch("sf", f"/tahun-akademik/{b['id']}", json={"is_aktif": True})
    assert r.status_code == 200 and r.json()["is_aktif"] is True
    aktif = {t["kode"]: t["is_aktif"] for t in (await dunia.get("dekan", "/tahun-akademik")).json()}
    assert aktif == {"2026/2027": True, "2025/2026": False}  # yang lama otomatis nonaktif
    # kode tidak boleh bentrok dan tetap berbentuk tahun akademik
    assert (await dunia.patch("dekan", f"/tahun-akademik/{b['id']}", json={"kode": a["kode"]})).status_code == 422
    assert (await dunia.patch("dekan", f"/tahun-akademik/{b['id']}", json={"kode": "2026/2030"})).status_code == 422
    assert (await dunia.patch("dekan", f"/tahun-akademik/{b['id']}", json={"tanggal_selesai": "2026-01-01"})).status_code == 422
    r = await dunia.patch("dekan", f"/tahun-akademik/{b['id']}", json={"tanggal_mulai": "2026-08-15"})
    assert r.status_code == 200 and r.json()["tanggal_mulai"] == "2026-08-15"
    assert (await dunia.patch("dekan", "/tahun-akademik/00000000-0000-0000-0000-000000000000", json={"is_aktif": True})).status_code == 404
