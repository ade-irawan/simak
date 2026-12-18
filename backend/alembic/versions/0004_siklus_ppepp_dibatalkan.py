"""Siklus PPEPP dapat dibatalkan Dekan: nilai status baru ``dibatalkan``

Revision ID: 0004
Revises: 0003

Idempoten: pada pemasangan baru ``db/schema.sql`` (revisi 0001) sudah memuat nilainya, sehingga migrasi ini tidak
mengubah apa pun. Pada basis data yang sudah berjalan, migrasi hanya MENAMBAH satu nilai enum; tidak ada data berubah.
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nilai enum baru tidak boleh dipakai dalam transaksi yang sama dengan penambahannya; blok otokomit menjamin itu.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE status_siklus_ppepp ADD VALUE IF NOT EXISTS 'dibatalkan'")


def downgrade() -> None:
    # PostgreSQL tidak dapat membuang nilai enum; nilai yang tak terpakai tidak berbahaya, jadi dibiarkan.
    pass
