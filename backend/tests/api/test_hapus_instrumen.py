"""Dekan menghapus versi instrumen (mis. contoh demo): langsung bila tidak dipakai, bersama siklusnya bila disetujui, dengan pagar."""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import text

from app.core.database import get_session_factory
from tests.fabrik import buka_siklus, instrumen_lamsama, tahun_akademik

pytestmark = pytest.mark.db


async def hitung(sql: str, **kw) -> int:
    async with get_session_factory()() as s:
        return (await s.execute(text(sql), kw)).scalar_one()


async def test_hanya_dekan_dapat_menghapus_dan_melihat_pemakai(dunia):
    ids = await instrumen_lamsama(aktif=False, kode="draf", dekan_id=dunia.id["dekan"])
    for siapa in ("k_kimia", "sp_kimia", "sf", "it"):
        assert (await dunia.delete(siapa, f"/instrumen/{ids['versi']}")).status_code == 403, siapa
        assert (await dunia.get(siapa, f"/instrumen/{ids['versi']}/pemakai")).status_code == 403, siapa
    assert await hitung("SELECT count(*) FROM instrumen_versi WHERE id = :i", i=ids["versi"]) == 1
    assert (await dunia.delete("dekan", f"/instrumen/{UUID(int=0)}")).status_code == 404


async def test_instrumen_tidak_terpakai_dihapus_langsung_beserta_isinya(dunia):
    ids = await instrumen_lamsama(aktif=True, kode="demo", dekan_id=dunia.id["dekan"])
    pemakai = (await dunia.get("dekan", f"/instrumen/{ids['versi']}/pemakai")).json()
    assert pemakai["siklus"] == [] and pemakai["dapat_dihapus"] is True and pemakai["instrumen"]["status"] == "aktif"
    n_butir = await hitung("SELECT count(*) FROM instrumen_butir WHERE instrumen_versi_id = :i", i=ids["versi"])
    assert n_butir == 3
    r = await dunia.delete("dekan", f"/instrumen/{ids['versi']}")
    assert r.status_code == 200 and r.json()["siklus_dihapus"] == 0
    assert await hitung("SELECT count(*) FROM instrumen_versi WHERE id = :i", i=ids["versi"]) == 0
    for tabel in ("instrumen_butir", "instrumen_kriteria", "instrumen_peringkat"):
        assert await hitung(f"SELECT count(*) FROM {tabel} WHERE instrumen_versi_id = :i", i=ids["versi"]) == 0
    assert await hitung("SELECT count(*) FROM pemetaan_butir") == 0  # aturan pemetaan ikut terhapus
    assert all(v["id"] != str(ids["versi"]) for v in (await dunia.get("dekan", "/instrumen")).json())
    audit = (await dunia.get("dekan", "/log-audit?aksi=instrumen.hapus")).json()
    assert audit["meta"]["total"] == 1 and audit["data"][0]["detail"]["siklus_dihapus"] == []


async def test_instrumen_dipakai_siklus_ditolak_kecuali_dengan_persetujuan(dunia, storage):
    ta = await tahun_akademik()
    ids = await instrumen_lamsama(dekan_id=dunia.id["dekan"])
    sk = await buka_siklus(dunia, "KIMIA", ta[-1])
    # bukti, narasi, dan berkas ekspor milik siklus itu
    butir = (await dunia.get("dekan", f"/siklus/{sk['id']}/butir")).json()["data"][0]["id"]
    (await dunia.put("k_kimia", f"/butir-siklus/{butir}/narasi/utama", json={"isi": "Narasi yang akan ikut terhapus."})).raise_for_status()
    prodi = (await dunia.get("k_kimia", "/auth/me")).json()["peran"][0]["prodi"]["id"]
    bukti = (
        await dunia.post(
            "k_kimia",
            "/bukti",
            json={"jenis": "tautan", "judul": "Laman prodi", "url": "https://contoh.test/prodi", "berlaku_untuk": [prodi]},
        )
    ).json()
    (await dunia.put("k_kimia", f"/butir-siklus/{butir}/bukti/{bukti['id']}", json={})).raise_for_status()
    storage.objek["ekspor/x/led.docx"] = b"x"
    async with get_session_factory()() as s:
        await s.execute(
            text(
                "INSERT INTO ekspor_dokumen (siklus_id, jenis, format, status, objek_key, diminta_oleh) "
                "VALUES (:s, 'led', 'docx', 'selesai', 'ekspor/x/led.docx', :u)"
            ),
            {"s": sk["id"], "u": dunia.id["dekan"]},
        )
        await s.commit()

    info = (await dunia.get("dekan", f"/instrumen/{ids['versi']}/pemakai")).json()
    assert [x["nama"] for x in info["siklus"]] == ["Siklus KIMIA"] and info["siklus"][0]["prodi"]["kode"] == "KIMIA"
    assert info["dapat_dihapus"] is True
    r = await dunia.delete("dekan", f"/instrumen/{ids['versi']}")
    assert r.status_code == 409 and "Siklus KIMIA" in r.json()["error"]["message"]
    assert await hitung("SELECT count(*) FROM siklus_akreditasi") == 1  # tidak ada yang berubah

    r = await dunia.delete("dekan", f"/instrumen/{ids['versi']}", params={"dengan_siklus": "true"})
    assert r.status_code == 200 and r.json()["siklus_dihapus"] == 1
    assert await hitung("SELECT count(*) FROM instrumen_versi WHERE id = :i", i=ids["versi"]) == 0
    for tabel in ("siklus_akreditasi", "butir_siklus", "narasi_butir", "laporan", "ekspor_dokumen", "bukti_butir"):
        assert await hitung(f"SELECT count(*) FROM {tabel}") == 0, tabel
    assert "ekspor/x/led.docx" not in storage.objek  # berkas ekspor siklus dibersihkan dari penyimpanan
    # bukti tetap ada di pustaka, hanya tautannya ke butir yang hilang
    assert (await dunia.get("k_kimia", f"/bukti/{bukti['id']}")).status_code == 200
    # prodi tidak lagi punya siklus
    assert (await dunia.get("k_kimia", "/siklus")).json() == []
    audit = (await dunia.get("dekan", "/log-audit?aksi=instrumen.hapus")).json()["data"][0]["detail"]
    assert audit["siklus_dihapus"] == ["Siklus KIMIA"]


async def test_laporan_diajukan_menghalangi_penghapusan_siklus(dunia):
    ta = await tahun_akademik()
    ids = await instrumen_lamsama(dekan_id=dunia.id["dekan"])
    sk = await buka_siklus(dunia, "KIMIA", ta[-1])
    async with get_session_factory()() as s:
        await s.execute(text("UPDATE laporan SET status = 'menunggu_validasi' WHERE siklus_id = :s"), {"s": sk["id"]})
        await s.commit()
    info = (await dunia.get("dekan", f"/instrumen/{ids['versi']}/pemakai")).json()
    assert info["dapat_dihapus"] is False and info["siklus"][0]["terkunci"] is True
    r = await dunia.delete("dekan", f"/instrumen/{ids['versi']}", params={"dengan_siklus": "true"})
    assert r.status_code == 409 and "menunggu validasi" in r.json()["error"]["message"]
    assert await hitung("SELECT count(*) FROM siklus_akreditasi") == 1
    assert await hitung("SELECT count(*) FROM instrumen_versi WHERE id = :i", i=ids["versi"]) == 1
    # setelah dikembalikan ke draf, penghapusan dapat dilanjutkan
    async with get_session_factory()() as s:
        await s.execute(text("UPDATE laporan SET status = 'draft' WHERE siklus_id = :s"), {"s": sk["id"]})
        await s.commit()
    assert (await dunia.delete("dekan", f"/instrumen/{ids['versi']}", params={"dengan_siklus": "true"})).status_code == 200


async def test_siklus_instrumen_lain_tidak_ikut_terhapus(dunia):
    ta = await tahun_akademik()
    kimia = await instrumen_lamsama(dekan_id=dunia.id["dekan"], kode="a")
    from tests.fabrik import instrumen_infokom

    await instrumen_infokom(dekan_id=dunia.id["dekan"])
    await buka_siklus(dunia, "KIMIA", ta[-1])
    await buka_siklus(dunia, "ILKOM", ta[-1])
    assert (await dunia.delete("dekan", f"/instrumen/{kimia['versi']}", params={"dengan_siklus": "true"})).status_code == 200
    sisa = (await dunia.get("dekan", "/siklus")).json()
    assert [s["prodi"]["kode"] for s in sisa] == ["ILKOM"]
