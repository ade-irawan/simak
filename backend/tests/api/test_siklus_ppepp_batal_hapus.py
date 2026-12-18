"""Dekan membatalkan atau menghapus siklus PPEPP: pagar status, konfirmasi bila berisi, dan rantai baseline."""
# ruff: noqa: F811  (fixture `katalog` diimpor dari test_ppepp lalu dipakai sebagai argumen uji)

import pytest
from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.modules.ppepp.infrastructure.models import PenetapanButir, SiklusPpepp, TahapanPpepp
from tests.api.test_ppepp import katalog, penetapan, siklus  # noqa: F401

pytestmark = pytest.mark.db


async def _validasi(dunia, katalog):
    (await dunia.post("dekan", f"/standar-spm/{katalog['standar']}/validasi")).raise_for_status()


async def _hitung(model, **kondisi):
    async with get_session_factory()() as s:
        stmt = select(func.count()).select_from(model)
        for kolom, nilai in kondisi.items():
            stmt = stmt.where(getattr(model, kolom) == nilai)
        return (await s.execute(stmt)).scalar_one()


async def _siklus_pada(dunia, katalog, nama, mulai, selesai):
    """Siklus dengan tanggal berbeda: baseline bawaan memilih siklus terbaru menurut tanggal mulai."""
    r = await dunia.post(
        "dekan",
        "/siklus-ppepp",
        json={"nama": nama, "tahun_akademik_id": str(katalog["ta"][-1]), "tanggal_mulai": mulai, "tanggal_selesai": selesai},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _siklus_tetapkan(dunia, katalog, nama="PPEPP 2025/2026"):
    sk = await siklus(dunia, katalog, nama)
    pid = (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog))).json()["id"]
    (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/tetapkan")).raise_for_status()
    return sk, pid


# ---------------------------------------------------------------- batalkan
async def test_dekan_membatalkan_siklus_dan_isinya_terkunci(dunia, katalog):
    await _validasi(dunia, katalog)
    sk, pid = await _siklus_tetapkan(dunia, katalog)
    assert (await dunia.post("k_kimia", f"/siklus-ppepp/{sk['id']}/batalkan", json={})).status_code == 403
    r = await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/batalkan", json={"alasan": "  Salah tahun akademik  "})
    assert r.status_code == 200 and r.json()["status"] == "dibatalkan"
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/batalkan")).status_code == 409  # sudah dibatalkan
    log = (await dunia.get("dekan", "/log-audit?aksi=siklus_ppepp.batal")).json()["data"][0]["detail"]
    assert log["alasan"] == "Salah tahun akademik" and log["status_sebelumnya"] == "ditetapkan"
    # tidak ada lagi perubahan: butir sasaran, penetapan resmi, selesai, maupun isian tahapan
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/penetapan", json=penetapan(katalog))).status_code == 409
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/tetapkan")).status_code == 409
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/selesai")).status_code == 409
    assert (await dunia.patch("dekan", f"/penetapan/{pid}", json={"row_version": 1, "target_nilai": 3})).status_code == 409
    assert (await dunia.delete("dekan", f"/penetapan/{pid}")).status_code == 409
    t = (await dunia.get("k_kimia", f"/penetapan/{pid}/tahapan")).json()["tahapan"]
    kimia = next(x for x in t if x["tahap"] == "pelaksanaan")
    r = await dunia.put(
        "sp_kimia",
        f"/penetapan/{pid}/tahapan/pelaksanaan?prodi_id={kimia['prodi_id']}",
        json={"row_version": kimia["row_version"], "status": "berjalan"},
    )
    assert r.status_code == 409
    # tetap terdaftar sebagai arsip dengan status dibatalkan
    daftar = (await dunia.get("dekan", "/siklus-ppepp")).json()
    assert [s["status"] for s in daftar if s["id"] == sk["id"]] == ["dibatalkan"]


async def test_siklus_selesai_tidak_dapat_dibatalkan_tetapi_dapat_dihapus(dunia, katalog):
    await _validasi(dunia, katalog)
    sk, _ = await _siklus_tetapkan(dunia, katalog)
    (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/selesai")).raise_for_status()
    assert (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/batalkan")).status_code == 409


async def test_siklus_dibatalkan_bukan_sumber_baseline(dunia, katalog, prodi_id):
    await _validasi(dunia, katalog)
    kimia = str(await prodi_id("KIMIA"))
    lama = await siklus(dunia, katalog, "PPEPP 2024/2025")
    pid = (await dunia.post("dekan", f"/siklus-ppepp/{lama['id']}/penetapan", json=penetapan(katalog, prodi_id=kimia))).json()["id"]
    (await dunia.post("dekan", f"/siklus-ppepp/{lama['id']}/tetapkan")).raise_for_status()
    pen = next(x for x in (await dunia.get("k_kimia", f"/penetapan/{pid}/tahapan")).json()["tahapan"] if x["tahap"] == "peningkatan")
    (
        await dunia.put(
            "sp_kimia",
            f"/penetapan/{pid}/tahapan/peningkatan?prodi_id={kimia}",
            json={"row_version": pen["row_version"], "status": "selesai", "capaian_nilai": 0.7},
        )
    ).raise_for_status()
    (await dunia.post("dekan", f"/siklus-ppepp/{lama['id']}/batalkan")).raise_for_status()
    baru = await siklus(dunia, katalog, "PPEPP 2025/2026")
    assert baru["siklus_sebelumnya_id"] is None  # bawaan tidak memilih siklus yang dibatalkan
    # dipilih eksplisit pun, nilainya tidak menjadi baseline
    r = await dunia.post("dekan", f"/siklus-ppepp/{baru['id']}/penetapan", json=penetapan(katalog, prodi_id=kimia))
    assert r.status_code == 201 and r.json()["baseline_nilai"] is None


# ---------------------------------------------------------------- hapus
async def test_hapus_siklus_kosong_langsung_dan_hanya_dekan(dunia, katalog):
    sk = await siklus(dunia, katalog)
    assert (await dunia.delete("k_kimia", f"/siklus-ppepp/{sk['id']}")).status_code == 403
    assert (await dunia.get("k_kimia", f"/siklus-ppepp/{sk['id']}/dampak")).status_code == 403
    d = (await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/dampak")).json()
    assert d["perlu_konfirmasi"] is False and d["penetapan"] == 0
    r = await dunia.delete("dekan", f"/siklus-ppepp/{sk['id']}")
    assert r.status_code == 200 and r.json()["nama"] == sk["nama"]
    assert [s for s in (await dunia.get("dekan", "/siklus-ppepp")).json() if s["id"] == sk["id"]] == []
    assert (await dunia.delete("dekan", f"/siklus-ppepp/{sk['id']}")).status_code == 404
    log = (await dunia.get("dekan", "/log-audit?aksi=siklus_ppepp.hapus")).json()["data"][0]
    assert log["detail"]["nama"] == sk["nama"]


async def test_hapus_siklus_berisi_wajib_konfirmasi_dan_ikut_menghapus_isinya(dunia, katalog):
    await _validasi(dunia, katalog)
    sk, pid = await _siklus_tetapkan(dunia, katalog)
    (await dunia.post("dekan", f"/siklus-ppepp/{sk['id']}/selesai")).raise_for_status()  # seperti data demo: selesai, tahapan kosong
    d = (await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/dampak")).json()
    assert (d["penetapan"], d["penetapan_ditetapkan"], d["tahapan"], d["tahapan_terisi"]) == (1, 1, 12, 0)
    assert d["perlu_konfirmasi"] is True
    r = await dunia.delete("dekan", f"/siklus-ppepp/{sk['id']}")
    assert r.status_code == 409 and r.json()["error"]["details"][0]["penetapan_ditetapkan"] == 1
    assert await _hitung(SiklusPpepp, id=sk["id"]) == 1  # belum terhapus
    r = await dunia.delete("dekan", f"/siklus-ppepp/{sk['id']}?dengan_isian=true")
    assert r.status_code == 200 and (r.json()["penetapan"], r.json()["tahapan"]) == (1, 12)
    assert await _hitung(SiklusPpepp, id=sk["id"]) == 0
    assert await _hitung(PenetapanButir, siklus_ppepp_id=sk["id"]) == 0
    assert await _hitung(TahapanPpepp, penetapan_butir_id=pid) == 0
    assert (await dunia.get("dekan", f"/siklus-ppepp/{sk['id']}/penetapan")).status_code == 404
    # katalog tidak ikut terhapus
    assert any(s["id"] == katalog["standar"] for s in (await dunia.get("dekan", "/standar-spm")).json())


async def test_hapus_siklus_yang_menjadi_baseline_menyambung_rantai(dunia, katalog, prodi_id):
    await _validasi(dunia, katalog)
    kimia = str(await prodi_id("KIMIA"))
    a = await _siklus_pada(dunia, katalog, "PPEPP 2023/2024", "2023-09-01", "2024-08-31")
    pid = (await dunia.post("dekan", f"/siklus-ppepp/{a['id']}/penetapan", json=penetapan(katalog, prodi_id=kimia))).json()["id"]
    (await dunia.post("dekan", f"/siklus-ppepp/{a['id']}/tetapkan")).raise_for_status()
    pen = next(x for x in (await dunia.get("k_kimia", f"/penetapan/{pid}/tahapan")).json()["tahapan"] if x["tahap"] == "peningkatan")
    (
        await dunia.put(
            "sp_kimia",
            f"/penetapan/{pid}/tahapan/peningkatan?prodi_id={kimia}",
            json={"row_version": pen["row_version"], "status": "selesai", "capaian_nilai": 0.6},
        )
    ).raise_for_status()
    (await dunia.post("dekan", f"/siklus-ppepp/{a['id']}/selesai")).raise_for_status()
    b = await _siklus_pada(dunia, katalog, "PPEPP 2024/2025", "2024-09-01", "2025-08-31")
    pb = (await dunia.post("dekan", f"/siklus-ppepp/{b['id']}/penetapan", json=penetapan(katalog, prodi_id=kimia))).json()
    assert float(pb["baseline_nilai"]) == pytest.approx(0.6)
    c = await _siklus_pada(dunia, katalog, "PPEPP 2025/2026", "2025-09-01", "2026-08-31")
    assert c["siklus_sebelumnya_id"] == b["id"]
    # hapus A: B kehilangan sumber baseline-nya; hapus B: C tersambung ke pendahulu B
    d = (await dunia.get("dekan", f"/siklus-ppepp/{a['id']}/dampak")).json()
    assert d["baseline_terpakai"] == 1 and [x["nama"] for x in d["siklus_turunan"]] == ["PPEPP 2024/2025"]
    r = await dunia.delete("dekan", f"/siklus-ppepp/{a['id']}?dengan_isian=true")
    assert r.status_code == 200 and r.json()["baseline_dilepas"] == 1
    pb_baru = next(p for p in (await dunia.get("dekan", f"/siklus-ppepp/{b['id']}/penetapan")).json())
    assert pb_baru["baseline_nilai"] is None and not pb_baru.get("baseline_dari")
    daftar = {s["id"]: s for s in (await dunia.get("dekan", "/siklus-ppepp")).json()}
    assert daftar[b["id"]]["siklus_sebelumnya_id"] is None
    (await dunia.delete("dekan", f"/siklus-ppepp/{b['id']}?dengan_isian=true")).raise_for_status()
    daftar = {s["id"]: s for s in (await dunia.get("dekan", "/siklus-ppepp")).json()}
    assert list(daftar) == [c["id"]] and daftar[c["id"]]["siklus_sebelumnya_id"] is None
