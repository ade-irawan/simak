"""Katalog standar SPM: luaran & target per tahun, referensi, status indikator, kelompok, dan cakupan LAM

Revision ID: 0003
Revises: 0002

Idempoten: pada pemasangan baru ``db/schema.sql`` (revisi 0001) sudah memuat semuanya, sehingga migrasi ini tidak
mengubah apa pun. Pada basis data yang sudah berjalan, migrasi hanya MENAMBAH kolom dan tabel; kolom lama
(``indikator``, ``target_default``, ``satuan``) tetap ada dan isinya disalin ke ``luaran_butir_spm`` agar tidak ada
data yang hilang. Kolom lama dibuang pada rilis berikutnya.
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_SQL = """
ALTER TABLE butir_standar_spm
  ADD COLUMN IF NOT EXISTS kelompok         text,
  ADD COLUMN IF NOT EXISTS lam_id           uuid REFERENCES lam(id),
  ADD COLUMN IF NOT EXISTS referensi        text,
  ADD COLUMN IF NOT EXISTS status_indikator text;
CREATE INDEX IF NOT EXISTS idx_butir_standar_lam ON butir_standar_spm (lam_id);

CREATE TABLE IF NOT EXISTS luaran_butir_spm (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  butir_standar_id  uuid NOT NULL REFERENCES butir_standar_spm(id) ON DELETE CASCADE,
  urutan            integer NOT NULL DEFAULT 1,
  jenis_luaran      text NOT NULL,
  target            jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ck_luaran_target_objek CHECK (jsonb_typeof(target) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_luaran_butir ON luaran_butir_spm (butir_standar_id, urutan);

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_luaran_butir_spm_updated_at') THEN
    CREATE TRIGGER trg_luaran_butir_spm_updated_at BEFORE UPDATE ON luaran_butir_spm
      FOR EACH ROW EXECUTE FUNCTION set_updated_at();
  END IF;
END $$;

-- Salin isi kolom lama menjadi satu luaran per butir (hanya untuk butir yang belum punya luaran).
INSERT INTO luaran_butir_spm (butir_standar_id, urutan, jenis_luaran)
SELECT b.id, 1,
       CASE
         WHEN b.indikator IS NULL THEN 'Target bawaan: ' || b.target_default || coalesce(' ' || b.satuan, '')
         WHEN b.target_default IS NULL THEN b.indikator
         ELSE b.indikator || ' (target bawaan: ' || b.target_default || coalesce(' ' || b.satuan, '') || ')'
       END
FROM butir_standar_spm b
WHERE (b.indikator IS NOT NULL OR b.target_default IS NOT NULL)
  AND NOT EXISTS (SELECT 1 FROM luaran_butir_spm l WHERE l.butir_standar_id = b.id);
"""


def upgrade() -> None:
    # Lewat koneksi psycopg mentah tanpa parameter (beberapa pernyataan + blok DO), seperti revisi 0001.
    op.get_bind().connection.driver_connection.execute(_SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS luaran_butir_spm")
    op.execute("DROP INDEX IF EXISTS idx_butir_standar_lam")
    op.execute(
        "ALTER TABLE butir_standar_spm DROP COLUMN IF EXISTS kelompok, DROP COLUMN IF EXISTS lam_id, "
        "DROP COLUMN IF EXISTS referensi, DROP COLUMN IF EXISTS status_indikator"
    )
