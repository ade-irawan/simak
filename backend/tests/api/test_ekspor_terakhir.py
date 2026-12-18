"""Ekspor dokumen: hanya dokumen terakhir per siklus dan jenis yang disimpan, dan dapat diunduh ulang kapan saja."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.core.database import get_session_factory
from app.core.unit_of_work import UnitOfWork
from app.infrastructure.documents import PerenderBerkas
from app.modules.laporan.application.ekspor import LayananEkspor
from app.modules.laporan.infrastructure.models import EksporDokumen
from app.modules.laporan.infrastructure.penyusun_cuplikan import PenyusunCuplikanDb
from tests.fabrik import buka_siklus, instrumen_lamsama, tahun_akademik

pytestmark = pytest.mark.db


async def _siklus(dunia):
    ta = await tahun_akademik()
    await instrumen_lamsama(dekan_id=dunia.id["dekan"])
    return await buka_siklus(dunia, "KIMIA", ta[-1])


async def _buat(dunia, storage, siapa, sid, jenis="led", fmt="docx", proses=True, final=False) -> dict:
    r = await dunia.post(siapa, f"/siklus/{sid}/ekspor", json={"jenis": jenis, "format": fmt, "final": final})
    assert r.status_code == 202, r.text
    if proses:
        async with get_session_factory()() as s:
            await LayananEkspor(UnitOfWork(s), PenyusunCuplikanDb(s), storage, PerenderBerkas()).proses(UUID(r.json()["id"]))
    return r.json()


async def _baris() -> list[EksporDokumen]:
    async with get_session_factory()() as s:
        return list((await s.execute(select(EksporDokumen).order_by(EksporDokumen.created_at))).scalars())


async def test_dokumen_baru_menggantikan_yang_lama_berkas_dan_catatannya(dunia, storage, antrean):
    sk = await _siklus(dunia)
    pertama = await _buat(dunia, storage, "k_kimia", sk["id"], "led", "docx")
    kunci_lama = next(iter(storage.objek))
    kedua = (
        await _buat(dunia, storage, "k_kimia", sk["id"], "led", "pdf")
        if False
        else await _buat(dunia, storage, "k_kimia", sk["id"], "led", "docx")
    )
    # hanya satu berkas LED yang tersisa di penyimpanan, dan satu catatan di basis data
    assert len(storage.objek) == 1 and kunci_lama not in storage.objek
    baris = await _baris()
    assert [str(b.id) for b in baris] == [kedua["id"]] and kedua["id"] != pertama["id"]
    # id lama tidak lagi dikenal
    assert (await dunia.get("k_kimia", f"/ekspor/{pertama['id']}")).status_code == 404
    # dokumen terakhir tampil di daftar dan dapat diunduh
    d = (await dunia.get("k_kimia", f"/siklus/{sk['id']}/ekspor/terakhir")).json()
    assert [x["jenis"] for x in d] == ["led"] and d[0]["dokumen"]["id"] == kedua["id"] and d[0]["permintaan_baru"] is None
    assert d[0]["dokumen"]["diminta_oleh"] == "K_Kimia" and d[0]["dokumen"]["ukuran_byte"] > 1000
    u = await dunia.get("k_kimia", f"/ekspor/{kedua['id']}/unduh")
    assert u.status_code == 200 and u.json()["url"].startswith("http://storage.test/unduh/ekspor/")


async def test_jenis_berbeda_masing_masing_disimpan_satu(dunia, storage, antrean):
    sk = await _siklus(dunia)
    await _buat(dunia, storage, "k_kimia", sk["id"], "led", "docx")
    await _buat(dunia, storage, "k_kimia", sk["id"], "data_kuantitatif", "xlsx")
    ulang = await _buat(dunia, storage, "k_kimia", sk["id"], "led", "docx")  # menggantikan LED sebelumnya
    d = {x["jenis"]: x for x in (await dunia.get("k_kimia", f"/siklus/{sk['id']}/ekspor/terakhir")).json()}
    assert set(d) == {"led", "data_kuantitatif"} and d["led"]["dokumen"]["id"] == ulang["id"]
    assert len(storage.objek) == 2
    # gap analysis hanya tampil bagi Dekan
    await _buat(dunia, storage, "dekan", sk["id"], "gap_analysis", "xlsx")
    assert "gap_analysis" not in {x["jenis"] for x in (await dunia.get("k_kimia", f"/siklus/{sk['id']}/ekspor/terakhir")).json()}
    assert "gap_analysis" in {x["jenis"] for x in (await dunia.get("dekan", f"/siklus/{sk['id']}/ekspor/terakhir")).json()}


async def test_dokumen_lama_tetap_ada_selama_yang_baru_belum_jadi_atau_gagal(dunia, storage, antrean):
    sk = await _siklus(dunia)
    lama = await _buat(dunia, storage, "k_kimia", sk["id"])
    baru = await _buat(dunia, storage, "k_kimia", sk["id"], proses=False)  # masih antre
    d = (await dunia.get("k_kimia", f"/siklus/{sk['id']}/ekspor/terakhir")).json()[0]
    assert d["dokumen"]["id"] == lama["id"] and d["permintaan_baru"]["id"] == baru["id"] and d["permintaan_baru"]["status"] == "antre"
    assert (await dunia.get("k_kimia", f"/ekspor/{lama['id']}/unduh")).status_code == 200  # tetap dapat diunduh
    # permintaan baru gagal → dokumen lama tidak disentuh
    async with get_session_factory()() as s:
        await s.execute(update(EksporDokumen).where(EksporDokumen.id == UUID(baru["id"])).values(status="gagal", galat="rusak"))
        await s.commit()
    d = (await dunia.get("k_kimia", f"/siklus/{sk['id']}/ekspor/terakhir")).json()[0]
    assert d["dokumen"]["id"] == lama["id"] and d["permintaan_baru"]["status"] == "gagal" and len(storage.objek) == 1
    # perapian malam membuang catatan gagal, dokumen sukses tetap
    async with get_session_factory()() as s:
        assert await LayananEkspor(UnitOfWork(s), None, storage).pangkas_semua() == 1  # type: ignore[arg-type]
    assert [str(b.id) for b in await _baris()] == [lama["id"]] and len(storage.objek) == 1


async def test_pangkas_semua_menyisakan_yang_terbaru_dan_membuang_permintaan_macet(dunia, storage, antrean):
    sk = await _siklus(dunia)
    a = await _buat(dunia, storage, "k_kimia", sk["id"], "led", "docx")
    b = await _buat(dunia, storage, "k_kimia", sk["id"], "data_kuantitatif", "xlsx")
    # sisipkan paksa dua dokumen led "lama" (mis. sisa sebelum aturan ini ada) dan satu permintaan macet
    async with get_session_factory()() as s:
        asli = (await s.execute(select(EksporDokumen).where(EksporDokumen.id == UUID(a["id"])))).scalar_one()
        for i in range(2):
            key = f"ekspor/{asli.siklus_id}/lama-{i}.docx"
            storage.objek[key] = b"x"
            s.add(
                EksporDokumen(
                    siklus_id=asli.siklus_id,
                    jenis=asli.jenis,
                    format=asli.format,
                    status="selesai",
                    objek_key=key,
                    ukuran_byte=1,
                    diminta_oleh=asli.diminta_oleh,
                    created_at=datetime.now(UTC) - timedelta(days=3 + i),
                )
            )
        s.add(
            EksporDokumen(
                siklus_id=asli.siklus_id,
                jenis="gap_analysis",
                format="xlsx",
                status="diproses",
                diminta_oleh=asli.diminta_oleh,
                created_at=datetime.now(UTC) - timedelta(days=2),
            )
        )
        await s.commit()
    async with get_session_factory()() as s:
        assert await LayananEkspor(UnitOfWork(s), None, storage).pangkas_semua() == 3  # type: ignore[arg-type]
    assert {str(x.id) for x in await _baris()} == {a["id"], b["id"]}
    assert len(storage.objek) == 2 and not any("lama-" in k for k in storage.objek)


async def test_dokumen_terakhir_dapat_dilihat_tim_prodi_tetapi_tidak_prodi_lain(dunia, storage, antrean):
    sk = await _siklus(dunia)
    e = await _buat(dunia, storage, "sp_kimia", sk["id"])
    for siapa in ("k_kimia", "sp_kimia", "dekan", "sf"):
        assert (await dunia.get(siapa, f"/siklus/{sk['id']}/ekspor/terakhir")).status_code == 200, siapa
        assert (await dunia.get(siapa, f"/ekspor/{e['id']}/unduh")).status_code == 200, siapa
    for siapa in ("k_ilkom", "sp_ilkom"):
        assert (await dunia.get(siapa, f"/siklus/{sk['id']}/ekspor/terakhir")).status_code == 403, siapa
        assert (await dunia.get(siapa, f"/ekspor/{e['id']}/unduh")).status_code == 403, siapa
    assert (await dunia.get("it", f"/siklus/{sk['id']}/ekspor/terakhir")).status_code == 403
    assert (await dunia.get("k_kimia", f"/siklus/{UUID(int=0)}/ekspor/terakhir")).status_code == 404
    # gap analysis tidak dapat diunduh siapa pun selain Dekan
    g = await _buat(dunia, storage, "dekan", sk["id"], "gap_analysis", "xlsx")
    assert (await dunia.get("k_kimia", f"/ekspor/{g['id']}/unduh")).status_code == 403
    assert (await dunia.get("dekan", f"/ekspor/{g['id']}/unduh")).status_code == 200


async def test_berkas_yatim_di_penyimpanan_dibuang_tetapi_yang_baru_dibiarkan(dunia, storage, antrean):
    sk = await _siklus(dunia)
    e = await _buat(dunia, storage, "k_kimia", sk["id"])
    # berkas tanpa catatan: satu sudah lama (mis. sisa kegagalan hapus), satu baru saja disimpan (catatannya belum tercommit)
    storage.objek["ekspor/x/yatim-lama.docx"] = b"x"
    storage.objek["ekspor/x/baru-disimpan.docx"] = b"x"
    storage.objek["bukti/2026/10/bukan-ekspor.pdf"] = b"x"
    storage.waktu["ekspor/x/yatim-lama.docx"] = datetime.now(UTC) - timedelta(days=3)
    storage.waktu["bukti/2026/10/bukan-ekspor.pdf"] = datetime.now(UTC) - timedelta(days=30)
    async with get_session_factory()() as s:
        assert await LayananEkspor(UnitOfWork(s), None, storage).buang_objek_yatim() == 1  # type: ignore[arg-type]
    assert "ekspor/x/yatim-lama.docx" not in storage.objek
    assert {"ekspor/x/baru-disimpan.docx", "bukti/2026/10/bukan-ekspor.pdf"} <= set(storage.objek)  # hanya awalan ekspor/ yang disapu
    assert any(k.endswith(f"{e['id']}-led-draf.docx") for k in storage.objek)  # dokumen terakhir yang sah tetap
