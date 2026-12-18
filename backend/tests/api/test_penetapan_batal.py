"""Dekan mengeluarkan butir sasaran yang masih draf sebelum ditetapkan; yang sudah ditetapkan tidak dapat dikeluarkan."""
# ruff: noqa: F811  (fixture `katalog` diimpor dari test_ppepp lalu dipakai sebagai argumen uji)

import pytest

from tests.api.test_ppepp import katalog, penetapan, siklus  # noqa: F401

pytestmark = pytest.mark.db


async def _daftar(dunia, sid, peran="dekan"):
    return (await dunia.get(peran, f"/siklus-ppepp/{sid}/penetapan")).json()


async def test_dekan_menghapus_butir_draf_dan_dapat_memilihnya_lagi(dunia, katalog):
    (await dunia.post("dekan", f"/standar-spm/{katalog['standar']}/validasi")).raise_for_status()
    sk = await siklus(dunia, katalog)
    pid = (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog))).json()["id"]
    assert (await dunia.delete("k_kimia", f"/penetapan/{pid}")).status_code == 403
    assert (await dunia.delete("dekan", f"/penetapan/{pid}")).status_code == 200
    assert await _daftar(dunia, sk["id"]) == []
    assert (await dunia.delete("dekan", f"/penetapan/{pid}")).status_code == 404  # sudah tidak ada
    log = (await dunia.get("dekan", "/log-audit?aksi=penetapan.batal")).json()["data"][0]["detail"]
    assert log["nomor_butir"] == "STD-PEN-03"
    # butir yang sama dapat dipilih lagi pada cakupan yang sama, dan tidak ada yang tersisa untuk ditetapkan sebelum itu
    r = await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog))
    assert r.status_code == 201 and len(await _daftar(dunia, sk["id"])) == 1


async def test_butir_yang_sudah_ditetapkan_tidak_dapat_dihapus_tetapi_butir_draf_baru_masih_bisa(dunia, katalog, prodi_id):
    (await dunia.post("dekan", f"/standar-spm/{katalog['standar']}/validasi")).raise_for_status()
    sk = await siklus(dunia, katalog)
    ditetapkan = (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog))).json()["id"]
    (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/tetapkan")).raise_for_status()
    assert (await dunia.delete("dekan", f"/penetapan/{ditetapkan}")).status_code == 409
    assert len(await _daftar(dunia, sk["id"])) == 1  # tetap ada beserta tahapannya
    # siklus yang sudah berjalan tetap boleh menerima butir baru, dan butir draf itu bisa dikeluarkan lagi
    kimia = str(await prodi_id("KIMIA"))
    baru = (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog, prodi_id=kimia))).json()["id"]
    assert (await dunia.delete("dekan", f"/penetapan/{baru}")).status_code == 200
    assert [p["id"] for p in await _daftar(dunia, sk["id"])] == [ditetapkan]
