"""Backup dan pemulihan: basis data (pg_dump) dan berkas bukti (MinIO).

Susunan di ``BACKUP_DIR``::

    20261021-000000-harian/        satu folder per backup (nama = waktu WIB + jenis)
        db.dump                    pg_dump format kustom
        meta.json                  ringkasan (dibaca untuk daftar)
        objek.json                 daftar berkas bukti beserta kunci kolamnya
    _objek/                        kolam berkas bukti yang dipakai bersama semua backup
        indeks.json
        <hash-kunci>-<etag>        satu berkas = satu versi objek; hanya objek baru yang disalin
    riwayat.jsonl                  catatan operasi (tetap ada walau basis data dipulihkan)

Berkas bukti tidak diduplikasi per backup: kolam hanya menambah objek baru dan membuang yang tak lagi dirujuk
backup mana pun. Semua fungsi di sini sinkron (dipanggil dari tugas Celery dan CLI).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from minio import Minio
from minio.error import S3Error
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.infrastructure.backup.manifest import Meta, berkas_terpakai, buat_nama, nama_valid, pilih_hapus

logger = logging.getLogger(__name__)
REGION = "us-east-1"
FOLDER_BACKEND = Path(__file__).resolve().parents[3]  # .../backend (berisi alembic.ini)
Tahap = Callable[[str], None]


class GalatBackup(Exception):
    """Galat yang pesannya aman ditampilkan kepada Admin IT."""


class GalatFatal(GalatBackup):
    """Pemulihan gagal dan keadaan semula tidak dapat dikembalikan otomatis; perlu tindakan manual."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for blok in iter(lambda: f.read(1024 * 1024), b""):
            h.update(blok)
    return h.hexdigest()


def _versi_app() -> str:
    from app.main import VERSI

    return VERSI


class LayananBackup:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.akar = Path(self.cfg.backup_dir)
        self.kolam = self.akar / "_objek"
        self.riwayat_berkas = self.akar / "riwayat.jsonl"

    # ------------------------------------------------------------------ alat bantu
    def _db(self) -> Any:
        return make_url(self.cfg.database_url_sinkron)

    def _env(self) -> dict[str, str]:
        return {**os.environ, "PGPASSWORD": self._db().password or ""}

    def _pg(self, perintah: str, *argumen: str, timeout: int = 6 * 3600) -> str:
        u = self._db()
        lengkap = [perintah, "-h", str(u.host), "-p", str(u.port or 5432), "-U", str(u.username), *argumen]
        try:
            hasil = subprocess.run(lengkap, env=self._env(), capture_output=True, text=True, timeout=timeout, check=False)
        except FileNotFoundError as exc:
            raise GalatBackup(f"{perintah} tidak ditemukan di kontainer; bangun ulang image backend.") from exc
        except subprocess.TimeoutExpired as exc:
            raise GalatBackup(f"{perintah} melewati batas waktu.") from exc
        if hasil.returncode != 0:
            raise GalatBackup(f"{perintah} gagal: {(hasil.stderr or hasil.stdout).strip()[-600:]}")
        return hasil.stdout

    def _sql(self, perintah: str) -> str:
        return self._pg("psql", "-d", str(self._db().database), "-v", "ON_ERROR_STOP=1", "-tA", "-c", perintah)

    def _klien_minio(self) -> Minio:
        c = self.cfg
        return Minio(c.minio_endpoint, c.minio_root_user, c.minio_root_password, secure=c.minio_secure, region=REGION)

    def catat_riwayat(self, aksi: str, status: str, **isi: Any) -> None:
        try:
            self.akar.mkdir(parents=True, exist_ok=True)
            baris = {"waktu": datetime.now(UTC).isoformat(), "aksi": aksi, "status": status, **isi}
            with self.riwayat_berkas.open("a", encoding="utf-8") as f:
                f.write(json.dumps(baris, ensure_ascii=False) + "\n")
        except OSError:
            logger.exception("Gagal menulis riwayat backup")

    def riwayat(self, jumlah: int = 30) -> list[dict[str, Any]]:
        if not self.riwayat_berkas.exists():
            return []
        baris = self.riwayat_berkas.read_text(encoding="utf-8").splitlines()[-jumlah:]
        hasil = []
        for b in baris:
            try:
                hasil.append(json.loads(b))
            except ValueError:
                continue
        return list(reversed(hasil))

    # ------------------------------------------------------------------ daftar
    def daftar(self) -> list[Meta]:
        """Backup yang utuh, terbaru lebih dulu."""
        if not self.akar.exists():
            return []
        hasil = []
        for d in self.akar.iterdir():
            if not (d.is_dir() and nama_valid(d.name) and (d / "meta.json").exists() and (d / "db.dump").exists()):
                continue
            try:
                hasil.append(Meta.dari_dict(json.loads((d / "meta.json").read_text(encoding="utf-8"))))
            except (ValueError, TypeError, KeyError):
                logger.warning("meta.json rusak pada %s; dilewati", d.name)
        return sorted(hasil, key=lambda m: m.dibuat_pada, reverse=True)

    def ambil(self, nama: str) -> Meta:
        if not nama_valid(nama):
            raise GalatBackup("Nama backup tidak sah.")
        for m in self.daftar():
            if m.nama == nama:
                return m
        raise GalatBackup("Backup tidak ditemukan.")

    def _revisi_saat_ini(self) -> str | None:
        try:
            return self._sql("SELECT version_num FROM alembic_version").strip() or None
        except GalatBackup:
            return None

    @staticmethod
    def _revisi_dikenal() -> set[str]:
        cfg = Config(str(FOLDER_BACKEND / "alembic.ini"))
        cfg.set_main_option("script_location", str(FOLDER_BACKEND / "alembic"))
        return {s.revision for s in ScriptDirectory.from_config(cfg).walk_revisions()}

    # ------------------------------------------------------------------ buat
    def buat(self, jenis: str, oleh: str | None = None, *, tahap: Tahap | None = None, pangkas: bool = True) -> Meta:
        """Membuat satu backup lengkap. Ditulis ke folder sementara lalu diganti namanya, sehingga backup setengah
        jadi tidak pernah muncul di daftar."""
        lapor = tahap or (lambda _: None)
        sekarang = datetime.now(UTC)
        nama = buat_nama(sekarang, jenis)
        akhir, sementara = self.akar / nama, self.akar / f".{nama}.tmp"
        if akhir.exists():
            raise GalatBackup(f"Backup {nama} sudah ada; tunggu satu detik lalu ulangi.")
        self.akar.mkdir(parents=True, exist_ok=True)
        os.chmod(self.akar, 0o700)
        self._bersihkan_sisa()
        sementara.mkdir(mode=0o700)
        try:
            lapor("menyalin basis data")
            dump = sementara / "db.dump"
            self._pg(
                "pg_dump",
                "-d",
                str(self._db().database),
                "-Fc",
                "-Z",
                "6",
                "--no-owner",
                "--no-privileges",
                "-f",
                str(dump),
            )
            objek: list[dict[str, Any]] = []
            if self.cfg.backup_sertakan_berkas:
                lapor("menyalin berkas bukti")
                objek = self._sinkron_kolam()
            (sementara / "objek.json").write_text(json.dumps(objek), encoding="utf-8")
            meta = Meta(
                nama=nama,
                jenis=jenis,
                dibuat_pada=sekarang,
                oleh=oleh,
                versi_app=_versi_app(),
                revisi_alembic=self._revisi_saat_ini(),
                ukuran_db=dump.stat().st_size,
                sha256_db=_sha256(dump),
                jumlah_objek=len(objek),
                ukuran_objek=sum(int(o["size"]) for o in objek),
                sertakan_berkas=self.cfg.backup_sertakan_berkas,
            )
            (sementara / "meta.json").write_text(json.dumps(meta.ke_dict(), indent=2), encoding="utf-8")
            sementara.rename(akhir)
        except BaseException:
            shutil.rmtree(sementara, ignore_errors=True)
            raise
        self.catat_riwayat(
            "backup", "berhasil", nama=nama, jenis=jenis, oleh=oleh, ukuran_db=meta.ukuran_db, jumlah_objek=meta.jumlah_objek
        )
        if pangkas:
            lapor("menghapus backup lama")
            self.pangkas()
        return meta

    def _bersihkan_sisa(self) -> None:
        """Folder sementara dari proses yang terhenti di tengah jalan."""
        batas = datetime.now(UTC).timestamp() - 86400
        for d in self.akar.glob(".*.tmp"):
            if d.is_dir() and d.stat().st_mtime < batas:
                shutil.rmtree(d, ignore_errors=True)

    def _sinkron_kolam(self) -> list[dict[str, Any]]:
        """Menyalin objek baru ke kolam dan mengembalikan daftar objek saat ini."""
        klien = self._klien_minio()
        bucket = self.cfg.minio_bucket
        self.kolam.mkdir(mode=0o700, exist_ok=True)
        indeks_path = self.kolam / "indeks.json"
        indeks: dict[str, dict[str, Any]] = json.loads(indeks_path.read_text(encoding="utf-8")) if indeks_path.exists() else {}
        hasil: list[dict[str, Any]] = []
        try:
            if not klien.bucket_exists(bucket):
                return []
            for o in klien.list_objects(bucket, recursive=True):
                etag = (o.etag or "").strip('"')
                berkas = f"{hashlib.sha1(o.object_name.encode()).hexdigest()[:16]}-{etag}"  # noqa: S324 - bukan untuk keamanan
                if not (self.kolam / berkas).exists():
                    sementara = self.kolam / f".{berkas}.tmp"
                    st = klien.fget_object(bucket, o.object_name, str(sementara))
                    sementara.rename(self.kolam / berkas)
                    indeks[berkas] = {"key": o.object_name, "content_type": st.content_type}
                hasil.append(
                    {
                        "key": o.object_name,
                        "etag": etag,
                        "size": int(o.size or 0),
                        "berkas": berkas,
                        "content_type": indeks.get(berkas, {}).get("content_type"),
                    }
                )
        except S3Error as exc:
            raise GalatBackup(f"Gagal membaca penyimpanan berkas: {exc.code}") from exc
        indeks_path.write_text(json.dumps(indeks), encoding="utf-8")
        return hasil

    # ------------------------------------------------------------------ pangkas
    def pangkas(self) -> list[str]:
        """Menghapus backup yang lebih tua dari BACKUP_RETENSI_HARI, lalu berkas kolam yang tak lagi dirujuk."""
        hapus = pilih_hapus(self.daftar(), datetime.now(UTC), self.cfg.backup_retensi_hari)
        for nama in hapus:
            shutil.rmtree(self.akar / nama, ignore_errors=True)
            self.catat_riwayat("hapus", "berhasil", nama=nama, alasan=f"lebih dari {self.cfg.backup_retensi_hari} hari")
        self._pangkas_kolam()
        return hapus

    def _pangkas_kolam(self) -> None:
        if not self.kolam.exists():
            return
        terpakai = berkas_terpakai([self._objek(m.nama) for m in self.daftar()])
        indeks_path = self.kolam / "indeks.json"
        indeks = json.loads(indeks_path.read_text(encoding="utf-8")) if indeks_path.exists() else {}
        for f in self.kolam.iterdir():
            if f.name == "indeks.json" or f.name in terpakai:
                continue
            if f.name.startswith(".") and f.stat().st_mtime > datetime.now(UTC).timestamp() - 86400:
                continue  # unduhan yang sedang berjalan
            f.unlink(missing_ok=True)
            indeks.pop(f.name, None)
        indeks_path.write_text(json.dumps(indeks), encoding="utf-8")

    def _objek(self, nama: str) -> list[dict[str, Any]]:
        p = self.akar / nama / "objek.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    # ------------------------------------------------------------------ pulihkan
    def periksa_pulih(self, nama: str) -> Meta:
        """Pemeriksaan murah sebelum apa pun diubah: backup ada, utuh bentuknya, dan berasal dari versi skema yang dikenal."""
        meta = self.ambil(nama)
        if meta.revisi_alembic and meta.revisi_alembic not in self._revisi_dikenal():
            raise GalatBackup(
                f"Backup berasal dari versi aplikasi yang lebih baru (skema {meta.revisi_alembic}); perbarui aplikasi lebih dulu."
            )
        return meta

    def pulihkan(self, nama: str, oleh: str | None = None, *, tahap: Tahap | None = None) -> tuple[Meta, Meta]:
        """Mengganti seluruh isi basis data (dan mengembalikan berkas bukti) dengan isi backup.

        Mengembalikan (backup yang dipulihkan, backup pengaman yang dibuat sebelumnya). Bila penerapan gagal, keadaan
        semula dikembalikan dari backup pengaman; bila itu pun gagal, ``GalatFatal``.
        """
        lapor = tahap or (lambda _: None)
        meta = self.periksa_pulih(nama)
        sumber = self.akar / nama
        lapor("memeriksa keutuhan berkas backup")
        if _sha256(sumber / "db.dump") != meta.sha256_db:
            raise GalatBackup("Berkas backup rusak (checksum tidak cocok); pulihkan dari backup lain.")
        lapor("menguji pemulihan pada basis data sementara")
        self._uji_pulih(sumber)
        lapor("membuat backup pengaman keadaan saat ini")
        pengaman = self.buat("pra-pulih", oleh, pangkas=False)
        lapor("memutus koneksi aplikasi")
        self._putus_koneksi()
        try:
            self._terapkan(sumber, meta, lapor)
        except Exception as exc:
            logger.exception("Pemulihan %s gagal; mengembalikan dari %s", nama, pengaman.nama)
            lapor("pemulihan gagal; mengembalikan keadaan semula")
            try:
                self._terapkan(self.akar / pengaman.nama, pengaman, lapor)
                self._putus_koneksi()
            except Exception as exc2:
                self.catat_riwayat("pulihkan", "gagal-fatal", nama=nama, oleh=oleh, pengaman=pengaman.nama, galat=str(exc2)[-300:])
                raise GalatFatal(
                    f"Pemulihan gagal dan keadaan semula tidak dapat dikembalikan otomatis. Pulihkan manual dari '{pengaman.nama}' "
                    f"(perintah: make pulihkan NAMA={pengaman.nama})."
                ) from exc2
            self.catat_riwayat("pulihkan", "gagal-dikembalikan", nama=nama, oleh=oleh, galat=str(exc)[-300:])
            raise GalatBackup(f"Pemulihan gagal; data dikembalikan ke keadaan sebelumnya. Penyebab: {exc}") from exc
        self._putus_koneksi()
        self.catat_riwayat("pulihkan", "berhasil", nama=nama, oleh=oleh, pengaman=pengaman.nama)
        return meta, pengaman

    def _uji_pulih(self, sumber: Path) -> None:
        """Geladi bersih: memulihkan dump ke basis data sementara. Bila tidak bisa dipulihkan di server ini, penolakan
        terjadi SEBELUM data asli disentuh. Dilewati (dengan peringatan) bila akun DB tak boleh membuat basis data."""
        sementara = f"{self._db().database}_uji_{secrets.token_hex(3)}"
        try:
            self._sql(f'CREATE DATABASE "{sementara}"')
        except GalatBackup as exc:
            logger.warning("Geladi pemulihan dilewati (tidak dapat membuat basis data sementara): %s", exc)
            return
        try:
            self._pg("pg_restore", "-d", sementara, "--no-owner", "--no-privileges", "--exit-on-error", str(sumber / "db.dump"))
        except GalatBackup as exc:
            raise GalatBackup(f"Backup tidak dapat dipulihkan di server ini; data Anda tidak diubah. {exc}") from exc
        finally:
            self._sql(f'DROP DATABASE IF EXISTS "{sementara}" WITH (FORCE)')

    def _putus_koneksi(self) -> None:
        """Memutus semua koneksi lain ke basis data: menghapus cache tipe yang basi di pool API/worker (koneksi
        baru dibuka otomatis berkat pool_pre_ping)."""
        self._sql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")

    def _terapkan(self, sumber: Path, meta: Meta, lapor: Tahap) -> None:
        db = str(self._db().database)
        lapor("mengosongkan basis data")
        self._sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        lapor("memulihkan basis data")
        self._pg("pg_restore", "-d", db, "--no-owner", "--no-privileges", "--exit-on-error", str(sumber / "db.dump"))
        lapor("menyesuaikan skema ke versi aplikasi")
        hasil = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=FOLDER_BACKEND, capture_output=True, text=True, check=False
        )
        if hasil.returncode != 0:
            raise GalatBackup(f"Migrasi skema gagal: {(hasil.stderr or hasil.stdout).strip()[-400:]}")
        if meta.sertakan_berkas:
            lapor("mengembalikan berkas bukti")
            self._pulihkan_objek(sumber.name)

    def _pulihkan_objek(self, nama: str) -> None:
        """Mengunggah ulang berkas yang hilang atau berbeda; berkas lain di bucket dibiarkan."""
        klien = self._klien_minio()
        bucket = self.cfg.minio_bucket
        if not klien.bucket_exists(bucket):
            klien.make_bucket(bucket)
        for o in self._objek(nama):
            try:
                ada = klien.stat_object(bucket, o["key"])
                if (ada.etag or "").strip('"') == o["etag"]:
                    continue
            except S3Error as exc:
                if exc.code not in {"NoSuchKey", "NoSuchObject"}:
                    raise
            sumber = self.kolam / o["berkas"]
            if not sumber.exists():
                raise GalatBackup(f"Berkas bukti '{o['key']}' tidak ada di kolam backup.")
            klien.fput_object(bucket, o["key"], str(sumber), content_type=o.get("content_type") or "application/octet-stream")
