"""Penanggung jawab butir: Dekan menugaskan ke dirinya/Kaprodi/Staf Fakultas, Kaprodi ke dirinya/Staf Prodi — dengan pagar wewenang."""

from __future__ import annotations

import pytest

from tests.fabrik import buka_siklus, instrumen_lamsama, tahun_akademik

pytestmark = pytest.mark.db


async def _siklus(dunia) -> tuple[dict, dict[str, str]]:
    ta = await tahun_akademik()
    await instrumen_lamsama(dekan_id=dunia.id["dekan"])
    sk = await buka_siklus(dunia, "KIMIA", ta[-1])
    butir = {b["butir"]["kode"]: b["id"] for b in (await dunia.get("dekan", f"/siklus/{sk['id']}/butir")).json()["data"]}
    return sk, butir


def _tugaskan(dunia, siapa: str, butir: str, pj: str | None, pengelola: str | None = None):
    body: dict = {"penanggung_jawab_id": str(dunia.id[pj]) if pj else None}
    if pengelola:
        body["pengelola"] = pengelola
    return dunia.put(siapa, f"/butir-siklus/{butir}/penugasan", json=body)


async def test_calon_penanggung_jawab_menurut_wewenang(dunia):
    sk, _ = await _siklus(dunia)
    # Dekan: dirinya, Kaprodi prodi itu, Staf Fakultas, dan Staf Prodi prodi itu (butir kelolaan prodi)
    r = await dunia.get("dekan", f"/siklus/{sk['id']}/calon-penanggung-jawab?pengelola=prodi")
    assert r.status_code == 200
    grup = {g["peran"]: {u["id"] for u in g["pengguna"]} for g in r.json()}
    assert list(grup) == ["dekan", "kaprodi", "staf_fakultas", "staf_prodi"]
    assert grup["dekan"] == {str(dunia.id["dekan"])}
    assert grup["kaprodi"] == {str(dunia.id["k_kimia"])}  # bukan Kaprodi ILKOM
    assert grup["staf_fakultas"] == {str(dunia.id["sf"])}
    assert grup["staf_prodi"] == {str(dunia.id["sp_kimia"])}  # bukan Staf Prodi ILKOM
    # butir kelolaan fakultas: hanya Dekan sendiri dan Staf Fakultas
    r = await dunia.get("dekan", f"/siklus/{sk['id']}/calon-penanggung-jawab?pengelola=fakultas")
    assert [g["peran"] for g in r.json()] == ["dekan", "staf_fakultas"]
    # Kaprodi: dirinya dan Staf Prodi prodinya
    r = await dunia.get("k_kimia", f"/siklus/{sk['id']}/calon-penanggung-jawab")
    grup = {g["peran"]: {u["id"] for u in g["pengguna"]} for g in r.json()}
    assert grup == {"kaprodi": {str(dunia.id["k_kimia"])}, "staf_prodi": {str(dunia.id["sp_kimia"])}}
    # Kaprodi prodi lain, staf, dan Admin IT tidak berwenang
    for siapa in ("k_ilkom", "sp_kimia", "sf", "it"):
        assert (await dunia.get(siapa, f"/siklus/{sk['id']}/calon-penanggung-jawab")).status_code == 403, siapa


async def test_dekan_menugaskan_ke_dirinya_kaprodi_atau_staf_fakultas(dunia):
    sk, butir = await _siklus(dunia)
    for pj in ("dekan", "k_kimia", "sf", "sp_kimia"):
        r = await _tugaskan(dunia, "dekan", butir["1"], pj)
        assert r.status_code == 200, (pj, r.text)
        assert r.json()["penanggung_jawab"]["id"] == str(dunia.id[pj])
    # Kaprodi prodi lain dan Staf Prodi prodi lain ditolak
    assert (await _tugaskan(dunia, "dekan", butir["1"], "k_ilkom")).status_code == 422
    assert (await _tugaskan(dunia, "dekan", butir["1"], "sp_ilkom")).status_code == 422
    # Admin IT bukan penanggung jawab yang sah
    assert (await _tugaskan(dunia, "dekan", butir["1"], "it")).status_code == 422
    # butir kelolaan fakultas: Dekan sendiri atau Staf Fakultas, bukan Kaprodi
    assert (await _tugaskan(dunia, "dekan", butir["3"], "dekan", "fakultas")).status_code == 200
    assert (await _tugaskan(dunia, "dekan", butir["3"], "sf", "fakultas")).status_code == 200
    assert (await _tugaskan(dunia, "dekan", butir["3"], "k_kimia", "fakultas")).status_code == 422
    # tanpa penanggung jawab = membatalkan penugasan; pengelola dipertahankan bila tidak disebut
    r = await _tugaskan(dunia, "dekan", butir["3"], None)
    assert r.status_code == 200 and r.json()["penanggung_jawab"] is None and r.json()["pengelola"] == "fakultas"


async def test_dekan_penanggung_jawab_dapat_menyunting_butirnya_saja(dunia):
    sk, butir = await _siklus(dunia)
    # sebelum ditugaskan, Dekan hanya membaca
    b = (await dunia.get("dekan", f"/butir-siklus/{butir['1']}")).json()
    assert b["dapat_disunting"] is False and b["dapat_menugaskan"] is True
    assert (
        await dunia.patch("dekan", f"/butir-siklus/{butir['1']}", json={"row_version": b["row_version"], "catatan": "x"})
    ).status_code == 403
    (await _tugaskan(dunia, "dekan", butir["1"], "dekan")).raise_for_status()
    b = (await dunia.get("dekan", f"/butir-siklus/{butir['1']}")).json()
    assert b["dapat_disunting"] is True
    r = await dunia.patch(
        "dekan",
        f"/butir-siklus/{butir['1']}",
        json={"row_version": b["row_version"], "status_kelengkapan": "draft", "catatan": "Saya tangani"},
    )
    assert r.status_code == 200 and r.json()["catatan"] == "Saya tangani"
    # butir lain tetap tertutup, dan narasi tetap hanya milik Kaprodi (EC-30)
    b2 = (await dunia.get("dekan", f"/butir-siklus/{butir['2']}")).json()
    assert (
        await dunia.patch("dekan", f"/butir-siklus/{butir['2']}", json={"row_version": b2["row_version"], "catatan": "x"})
    ).status_code == 403
    assert (await dunia.put("dekan", f"/butir-siklus/{butir['1']}/narasi/utama", json={"isi": "tidak boleh"})).status_code == 403
    # dilepas dari Dekan → hak sunting hilang
    (await _tugaskan(dunia, "dekan", butir["1"], "k_kimia")).raise_for_status()
    assert (await dunia.get("dekan", f"/butir-siklus/{butir['1']}")).json()["dapat_disunting"] is False


async def test_kaprodi_menugaskan_ke_dirinya_atau_staf_prodi(dunia):
    sk, butir = await _siklus(dunia)
    r = await _tugaskan(dunia, "k_kimia", butir["1"], "k_kimia")
    assert r.status_code == 200 and r.json()["penanggung_jawab"]["id"] == str(dunia.id["k_kimia"])
    r = await _tugaskan(dunia, "k_kimia", butir["1"], "sp_kimia")
    assert r.status_code == 200 and r.json()["penanggung_jawab"]["id"] == str(dunia.id["sp_kimia"])
    # bukan staf prodinya, bukan Staf Fakultas, bukan Dekan, bukan Kaprodi lain
    for pj in ("sp_ilkom", "sf", "dekan", "k_ilkom"):
        assert (await _tugaskan(dunia, "k_kimia", butir["1"], pj)).status_code == 422, pj
    # boleh mengosongkan penugasan
    r = await _tugaskan(dunia, "k_kimia", butir["1"], None)
    assert r.status_code == 200 and r.json()["penanggung_jawab"] is None
    # penugasan tercatat di audit atas nama Kaprodi
    audit = (await dunia.get("dekan", "/log-audit?aksi=butir_siklus.penugasan")).json()
    assert audit["meta"]["total"] == 3 and {a["pengguna"]["nama"] for a in audit["data"] if a.get("pengguna")} <= {"K_Kimia"}


async def test_kaprodi_tidak_berwenang_di_luar_butir_prodinya(dunia):
    sk, butir = await _siklus(dunia)
    # Kaprodi prodi lain tidak boleh menugaskan butir prodi ini
    assert (await _tugaskan(dunia, "k_ilkom", butir["1"], "k_ilkom")).status_code == 403
    # staf tidak berwenang menugaskan
    for siapa in ("sp_kimia", "sf", "it"):
        assert (await _tugaskan(dunia, siapa, butir["1"], siapa if siapa != "it" else None)).status_code == 403, siapa
    # butir kelolaan fakultas hanya dapat ditugaskan Dekan
    (await _tugaskan(dunia, "dekan", butir["3"], "sf", "fakultas")).raise_for_status()
    b3 = (await dunia.get("k_kimia", f"/butir-siklus/{butir['3']}")).json()
    assert b3["dapat_menugaskan"] is False
    assert (await _tugaskan(dunia, "k_kimia", butir["3"], "k_kimia")).status_code == 403
    # Kaprodi tidak dapat memindahkan butir ke fakultas, dan butir prodi tetap bisa
    assert (await _tugaskan(dunia, "k_kimia", butir["1"], "k_kimia", "fakultas")).status_code == 403
    assert (await _tugaskan(dunia, "k_kimia", butir["1"], "k_kimia", "prodi")).status_code == 200


async def test_penugasan_massal_oleh_kaprodi(dunia):
    sk, butir = await _siklus(dunia)
    r = await dunia.post(
        "k_kimia",
        f"/siklus/{sk['id']}/penugasan-massal",
        json={"butir_siklus_ids": [butir["1"], butir["2"]], "penanggung_jawab_id": str(dunia.id["sp_kimia"])},
    )
    assert r.status_code == 200 and r.json()["jumlah"] == 2
    papan = (await dunia.get("sp_kimia", "/saya/butir")).json()
    assert {b["kode"] for b in papan["ditugaskan"]} == {"1", "2"}
    # butir kelolaan fakultas di dalam pilihan → seluruh permintaan ditolak, tidak ada yang berubah
    (await _tugaskan(dunia, "dekan", butir["3"], "sf", "fakultas")).raise_for_status()
    r = await dunia.post(
        "k_kimia",
        f"/siklus/{sk['id']}/penugasan-massal",
        json={"butir_siklus_ids": [butir["1"], butir["3"]], "penanggung_jawab_id": str(dunia.id["k_kimia"])},
    )
    assert r.status_code == 403
    assert (await dunia.get("k_kimia", f"/butir-siklus/{butir['1']}")).json()["penanggung_jawab"]["id"] == str(dunia.id["sp_kimia"])
    # Kaprodi prodi lain ditolak; staf ditolak
    for siapa in ("k_ilkom", "sp_kimia", "sf"):
        r = await dunia.post(
            siapa, f"/siklus/{sk['id']}/penugasan-massal", json={"butir_siklus_ids": [butir["1"]], "penanggung_jawab_id": None}
        )
        assert r.status_code == 403, siapa


async def test_papan_kerja_dan_antrean_untuk_dekan_dan_kaprodi(dunia):
    sk, butir = await _siklus(dunia)
    (await _tugaskan(dunia, "dekan", butir["1"], "dekan")).raise_for_status()
    (await _tugaskan(dunia, "dekan", butir["2"], "k_kimia")).raise_for_status()
    papan_d = (await dunia.get("dekan", "/saya/butir")).json()
    assert {b["kode"] for b in papan_d["ditugaskan"]} == {"1"} and papan_d["antrean_belum_bertuan"] == []
    papan_k = (await dunia.get("k_kimia", "/saya/butir")).json()
    # butir 3 belum bertuan dan dikelola prodi → ada di antrean Kaprodi
    assert {b["kode"] for b in papan_k["ditugaskan"]} == {"2"} and {b["kode"] for b in papan_k["antrean_belum_bertuan"]} == {"3"}
    assert (await dunia.get("k_ilkom", "/saya/butir")).json() == {"ditugaskan": [], "antrean_belum_bertuan": []}
    assert (await dunia.get("it", "/saya/butir")).status_code == 403
    # Kaprodi melihat antrean "belum ditugaskan" prodinya; prodi lain tidak
    antre = (await dunia.get("k_kimia", f"/siklus/{sk['id']}/butir-belum-ditugaskan")).json()
    assert [b["kode"] for b in antre] == ["3"]
    assert (await dunia.get("k_ilkom", f"/siklus/{sk['id']}/butir-belum-ditugaskan")).status_code == 403


async def test_notifikasi_ke_penerima_bukan_ke_diri_sendiri(dunia):
    sk, butir = await _siklus(dunia)
    (await _tugaskan(dunia, "dekan", butir["1"], "dekan")).raise_for_status()
    (await _tugaskan(dunia, "k_kimia", butir["2"], "sp_kimia")).raise_for_status()
    ke_dekan = [n for n in (await dunia.get("dekan", "/notifikasi")).json()["data"] if n["jenis"] == "butir.ditugaskan"]
    ke_sp = [n for n in (await dunia.get("sp_kimia", "/notifikasi")).json()["data"] if n["jenis"] == "butir.ditugaskan"]
    assert ke_dekan == [] and len(ke_sp) == 1 and "K_Kimia" in ke_sp[0]["isi"]
