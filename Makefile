# Pintasan pengembangan. Jalankan `make` untuk daftar target.
.DEFAULT_GOAL := bantuan
COMPOSE ?= docker compose
PG_URL   = postgresql+asyncpg://$$(grep ^POSTGRES_USER ../.env | cut -d= -f2):$$(grep ^POSTGRES_PASSWORD ../.env | cut -d= -f2)@localhost:5432

bantuan: ## Tampilkan daftar target
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

env: ## Buat .env dari contoh dengan rahasia acak
	@test -f .env || (cp .env.example .env && python3 scripts/buat_rahasia.py .env && echo ".env dibuat")

naik: env ## Bangun dan jalankan semua layanan (http://localhost:8088)
	$(COMPOSE) up -d --build

turun: ## Hentikan semua layanan (data tetap)
	$(COMPOSE) down

reset: ## Hentikan dan HAPUS seluruh data (volume), TERMASUK backup
	$(COMPOSE) down -v

log: ## Ikuti log api dan worker
	$(COMPOSE) logs -f api worker

seed-demo: ## Data contoh (akun semua peran, instrumen demo). Sandi acak, atau: make seed-demo DEMO_PASSWORD='...'
	$(COMPOSE) exec -T $(if $(DEMO_PASSWORD),-e DEMO_PASSWORD='$(DEMO_PASSWORD)') api python -m app.cli seed-demo

seed-standar: ## Muat katalog standar SPM dari db/standar_spm_v3.xlsx (hanya menambah, aman diulang). Perlu divalidasi Dekan
	$(COMPOSE) exec -T api python -m app.cli seed-standar

buat-dekan: ## Buat akun Dekan awal: make buat-dekan EMAIL=dekan@kampus.ac.id NAMA="Prof. X"
	$(COMPOSE) exec api python -m app.cli buat-pengguna --email $(EMAIL) --nama "$(NAMA)" --peran dekan

backup: ## Backup manual sekarang (basis data + berkas bukti)
	$(COMPOSE) exec -T worker python -m app.cli backup

daftar-backup: ## Daftar backup yang tersedia
	$(COMPOSE) exec -T worker python -m app.cli daftar-backup

pulihkan: ## Pulihkan dari backup (darurat, bila web tak bisa dipakai): make pulihkan NAMA=20261021-000000-harian
	@test -n "$(NAMA)" || (echo "Isi NAMA=<nama backup> (lihat: make daftar-backup)"; exit 1)
	$(COMPOSE) exec worker python -m app.cli pulihkan $(NAMA)

ambil-backup: ## Salin semua backup ke folder di mesin ini (untuk disimpan di luar mesin): make ambil-backup DIR=/mnt/arsip
	@test -n "$(DIR)" || (echo "Isi DIR=<folder tujuan>"; exit 1)
	mkdir -p "$(DIR)" && $(COMPOSE) cp worker:/backup/. "$(DIR)"

masukkan-backup: ## Kembalikan backup dari folder ke volume (mesin baru): make masukkan-backup DIR=/mnt/arsip
	@test -d "$(DIR)" || (echo "Isi DIR=<folder berisi backup>"; exit 1)
	$(COMPOSE) cp "$(DIR)/." worker:/backup
	$(COMPOSE) exec -u root worker chown -R simak:simak /backup

psql: ## Konsol PostgreSQL
	$(COMPOSE) exec postgres psql -U $${POSTGRES_USER:-simak} -d $${POSTGRES_DB:-simak}

migrasi: ## Jalankan migrasi Alembic di kontainer api
	$(COMPOSE) exec api alembic upgrade head

uji: ## Uji backend (unit + API; butuh Postgres dari compose)
	$(COMPOSE) up -d postgres
	$(COMPOSE) exec -T postgres psql -U $${POSTGRES_USER:-simak} -d postgres -c "DROP DATABASE IF EXISTS simak_test" -c "CREATE DATABASE simak_test"
	cd backend && TEST_DATABASE_URL="$(PG_URL)/simak_test" uv run pytest -q

uji-unit: ## Uji unit saja (tanpa basis data)
	cd backend && uv run pytest tests/unit -q

lint: ## Ruff (backend)
	cd backend && uv run ruff check . && uv run ruff format --check .

tipe-fe: ## Pemeriksaan tipe frontend (lewat Docker)
	docker run --rm -v "$$PWD/frontend":/app -w /app node:22-alpine sh -c "npm install --no-audit --no-fund >/dev/null && npx tsc --noEmit"

.PHONY: bantuan env naik turun reset log seed-demo seed-standar buat-dekan backup daftar-backup pulihkan ambil-backup masukkan-backup psql migrasi uji uji-unit lint tipe-fe
