"""Backup & pemulihan: hanya Admin IT, konfirmasi eksplisit, dan nama backup dari URL divalidasi."""

import json
from datetime import UTC, datetime

import pytest

from app.core.config import get_settings
from app.infrastructure.backup import status
from app.infrastructure.backup.manifest import Meta, buat_nama

pytestmark = pytest.mark.db


@pytest.fixture
def folder_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    get_settings.cache_clear()
    sekarang = datetime.now(UTC)
    nama = buat_nama(sekarang, "harian")
    d = tmp_path / nama
    d.mkdir()
    (d / "db.dump").write_bytes(b"dump")
    (d / "objek.json").write_text("[]")
    meta = Meta(nama, "harian", sekarang, None, "t", None, 4, "x", 0, 0, True)
    (d / "meta.json").write_text(json.dumps(meta.ke_dict()))
    # Redis tidak tersedia pada uji: tak ada tugas berjalan, antrean ditangkap
    terkirim: list[tuple] = []
    monkeypatch.setattr(status, "baca_tugas", lambda: None)
    monkeypatch.setattr(status, "sedang_bekerja", lambda: False)
    monkeypatch.setattr("app.modules.pemeliharaan.application.layanan.kirim_tugas", lambda *a, **k: terkirim.append((a, k)) or "id")
    yield nama, terkirim
    get_settings.cache_clear()


async def test_hanya_admin_it_melihat_dan_menjalankan_backup(dunia, folder_backup):
    nama, terkirim = folder_backup
    for peran in ("dekan", "sf", "k_kimia", "sp_kimia"):
        assert (await dunia.get(peran, "/pemeliharaan/backup")).status_code == 403
        assert (await dunia.post(peran, "/pemeliharaan/backup")).status_code == 403
        isi = {"konfirmasi": "PULIHKAN", "alasan": "uji coba pemulihan"}
        assert (await dunia.post(peran, f"/pemeliharaan/backup/{nama}/pulihkan", json=isi)).status_code == 403
    r = await dunia.get("it", "/pemeliharaan/backup")
    assert r.status_code == 200
    isi = r.json()
    assert [b["nama"] for b in isi["data"]] == [nama]
    assert isi["pengaturan"]["retensi_hari"] == 14 and isi["pengaturan"]["aktif"] is True
    assert (await dunia.post("it", "/pemeliharaan/backup")).status_code == 202
    assert terkirim[0][0][0] == "simak.backup_manual" and terkirim[0][1] == {"antrean": "periodik"}


async def test_pemulihan_butuh_konfirmasi_alasan_dan_nama_yang_sah(dunia, folder_backup):
    nama, terkirim = folder_backup
    jalur = f"/pemeliharaan/backup/{nama}/pulihkan"
    # tanpa frasa konfirmasi / alasan terlalu pendek
    assert (await dunia.post("it", jalur, json={"konfirmasi": "ya", "alasan": "uji coba pemulihan"})).status_code == 422
    assert (await dunia.post("it", jalur, json={"konfirmasi": "PULIHKAN", "alasan": "x"})).status_code == 422
    # nama tidak sah dan nama yang tidak ada
    assert (
        await dunia.post("it", "/pemeliharaan/backup/sembarang/pulihkan", json={"konfirmasi": "PULIHKAN", "alasan": "uji coba"})
    ).status_code == 400
    r = await dunia.post(
        "it", "/pemeliharaan/backup/20200101-000000-harian/pulihkan", json={"konfirmasi": "PULIHKAN", "alasan": "uji coba"}
    )
    assert r.status_code == 404
    assert not terkirim
    # benar: tugas dikirim dan permintaan tercatat di audit
    r = await dunia.post("it", jalur, json={"konfirmasi": "PULIHKAN", "alasan": "salah hapus data prodi"})
    assert r.status_code == 202
    a, k = terkirim[0]
    assert a[0] == "simak.pulihkan" and a[1] == nama and a[4] == "salah hapus data prodi" and k == {"antrean": "periodik"}
    from tests.api.test_auth import aksi_audit

    assert await aksi_audit("pemeliharaan.pulih_diminta") == 1


async def test_status_terbuka_dan_mode_pemeliharaan_menolak_api(dunia, folder_backup, monkeypatch):
    assert (await dunia.klien.get("/api/v1/pemeliharaan/status")).json() == {"tugas": None}

    async def aktif() -> bool:
        return True

    monkeypatch.setattr("app.main.mode_aktif", aktif)
    r = await dunia.get("it", "/pemeliharaan/backup")
    assert r.status_code == 503 and r.json()["error"]["code"] == "SISTEM_DIPULIHKAN"
    assert (await dunia.klien.get("/api/v1/health")).status_code == 200  # pemantauan tetap jalan
    assert (await dunia.klien.get("/api/v1/pemeliharaan/status")).status_code == 200
