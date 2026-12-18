import { useEffect, useRef, useState } from "react";
import { api } from "@/shared/api/client";
import type { Rec } from "@/shared/api/types";
import { useAuth } from "@/shared/auth/AuthProvider";
import { ukuranBerkas, waktu } from "@/shared/lib/format";
import { useAksi, useApi, useInvalidate } from "@/shared/lib/hooks";
import { Alert, Button, Card, ErrorBox, Field, Icon, Modal, Muat, PageHead, Pill, Tabel, type Kolom } from "@/shared/ui";

const INV = ["/pemeliharaan/backup"];
const JENIS: Record<string, { label: string; warna: "lime" | "blue" | "amber" }> = {
  harian: { label: "Otomatis", warna: "lime" },
  manual: { label: "Manual", warna: "blue" },
  "pra-pulih": { label: "Pengaman pemulihan", warna: "amber" },
};
const AKSI_RIWAYAT: Record<string, string> = { backup: "Backup", hapus: "Dihapus otomatis", pulihkan: "Pemulihan" };

const kedaluwarsa = (dibuat: string, hari: number) => waktu(new Date(new Date(dibuat).getTime() + hari * 86_400_000).toISOString());

export function BackupPage() {
  const { keluar } = useAuth();
  const inv = useInvalidate();
  const [pulih, setPulih] = useState<Rec | null>(null);
  // Status terbuka: tetap terbaca saat basis data sedang diganti dan API lain menjawab 503.
  const status = useApi<{ tugas: Rec | null }>("/pemeliharaan/status", undefined, { refetchInterval: 2500 });
  const tugas = status.data?.tugas ?? null;
  const berjalan = tugas?.status === "berjalan";
  const daftar = useApi<Rec>("/pemeliharaan/backup", undefined, { refetchInterval: berjalan ? undefined : 30_000 });
  const sebelum = useRef(false);
  useEffect(() => {
    if (sebelum.current && !berjalan) inv(...INV);
    sebelum.current = berjalan;
  }, [berjalan, inv]);

  const backup = useAksi(() => api.post("/pemeliharaan/backup"), { sukses: "Backup dimulai", invalidate: INV, onSuccess: () => status.refetch() });
  const retensi: number = daftar.data?.pengaturan?.retensi_hari ?? 14;

  const kolom: Kolom<Rec>[] = [
    { kunci: "waktu", judul: "Dibuat", render: (b) => <div><div className="cell-title">{waktu(b.dibuat_pada)}</div><div className="cell-sub mono">{b.nama}</div></div> },
    { kunci: "jenis", judul: "Jenis", render: (b) => <Pill warna={JENIS[b.jenis]?.warna}>{JENIS[b.jenis]?.label ?? b.jenis}</Pill> },
    { kunci: "db", judul: "Basis data", render: (b) => ukuranBerkas(b.ukuran_db) },
    { kunci: "berkas", judul: "Berkas bukti", render: (b) => (b.sertakan_berkas ? `${b.jumlah_objek} berkas · ${ukuranBerkas(b.ukuran_objek)}` : <span className="faint">tidak disertakan</span>) },
    { kunci: "hapus", judul: "Dihapus otomatis", render: (b) => kedaluwarsa(b.dibuat_pada, retensi) },
    { kunci: "aksi", judul: "", render: (b) => <div className="row" style={{ justifyContent: "flex-end" }}><Button size="sm" variant="danger" disabled={berjalan} onClick={() => setPulih(b)}><Icon name="refresh" size={14} /> Pulihkan</Button></div> },
  ];

  return (
    <div className="stack">
      <PageHead judul="Backup & pemulihan" sub="Basis data dan berkas bukti dicadangkan otomatis setiap tengah malam. Backup yang lebih tua dari masa retensi dihapus sendiri."
        aksi={<Button onClick={() => backup.mutate()} disabled={berjalan || backup.isPending}><Icon name="download" size={15} /> Backup sekarang</Button>} />

      {berjalan && (
        <Alert jenis="info" judul={tugas?.jenis === "pulih" ? `Memulihkan dari ${tugas.nama}` : "Backup sedang berjalan"}>
          <span className="spinner" /> {tugas?.tahap}
          {tugas?.jenis === "pulih" && " — sistem tidak dapat dipakai pengguna lain sampai selesai. Jangan menutup layanan."}
        </Alert>
      )}
      {!berjalan && tugas?.status === "gagal" && <Alert jenis="danger" judul={tugas.jenis === "pulih" ? "Pemulihan gagal" : "Backup gagal"}>{tugas.pesan}</Alert>}
      {!berjalan && tugas?.status === "selesai" && tugas.jenis === "pulih" && (
        <Alert jenis="ok" judul={`Pemulihan dari ${tugas.nama} selesai`}>
          Data sistem kini sama dengan backup tersebut. Sesi masuk dan akun dapat berbeda dari sebelumnya.
          <div style={{ marginTop: "0.5rem" }}><Button size="sm" onClick={() => keluar()}>Masuk kembali</Button></div>
        </Alert>
      )}

      <Muat q={daftar}>{(d) => (
        <>
          <div className="grid grid--3">
            <Card><div className="cell-sub">Jadwal otomatis</div><div className="cell-title">{d.pengaturan.aktif ? d.pengaturan.jadwal : "Dinonaktifkan (BACKUP_AKTIF=false)"}</div></Card>
            <Card><div className="cell-sub">Disimpan</div><div className="cell-title">{d.pengaturan.retensi_hari} hari terakhir</div></Card>
            <Card><div className="cell-sub">Backup terakhir</div><div className="cell-title">{d.data[0] ? waktu(d.data[0].dibuat_pada) : "Belum ada"}</div></Card>
          </div>
          {!d.pengaturan.sertakan_berkas && <Alert jenis="warn" judul="Berkas bukti tidak ikut dicadangkan">BACKUP_SERTAKAN_BERKAS=false: hanya basis data yang dicadangkan.</Alert>}
          {backup.error && <ErrorBox error={backup.error} />}
          {d.data.length ? <Tabel kolom={kolom} baris={d.data} id={(b) => b.nama} /> : <Alert jenis="warn" judul="Belum ada backup">Backup pertama dibuat tengah malam nanti, atau klik “Backup sekarang”.</Alert>}
          {d.riwayat.length > 0 && (
            <Card>
              <strong>Riwayat operasi</strong>
              <div className="muted" style={{ fontSize: "0.82rem", marginBottom: "0.5rem" }}>Disimpan di berkas terpisah, sehingga tetap ada setelah basis data dipulihkan.</div>
              <div className="table-wrap"><table className="table"><thead><tr><th>Waktu</th><th>Operasi</th><th>Hasil</th><th>Backup</th></tr></thead><tbody>
                {d.riwayat.slice(0, 12).map((r: Rec, i: number) => (
                  <tr key={i}><td>{waktu(r.waktu)}</td><td>{AKSI_RIWAYAT[r.aksi] ?? r.aksi}{r.oleh ? ` · ${r.oleh}` : ""}</td><td><Pill warna={r.status === "berhasil" ? "lime" : "red"}>{r.status}</Pill></td><td className="mono">{r.nama ?? "-"}</td></tr>
                ))}
              </tbody></table></div>
            </Card>
          )}
        </>
      )}</Muat>
      {pulih && <PulihkanModal backup={pulih} onTutup={() => setPulih(null)} onMulai={() => { setPulih(null); status.refetch(); }} />}
    </div>
  );
}

function PulihkanModal({ backup, onTutup, onMulai }: { backup: Rec; onTutup: () => void; onMulai: () => void }) {
  const [alasan, setAlasan] = useState("");
  const [frasa, setFrasa] = useState("");
  const mulai = useAksi(() => api.post(`/pemeliharaan/backup/${backup.nama}/pulihkan`, { konfirmasi: frasa, alasan }), { sukses: "Pemulihan dimulai", onSuccess: onMulai });
  const sah = frasa === "PULIHKAN" && alasan.trim().length >= 5;
  return (
    <Modal judul="Pulihkan dari backup" onTutup={onTutup} footer={<><Button variant="ghost" onClick={onTutup}>Batal</Button><Button variant="danger" disabled={!sah || mulai.isPending} onClick={() => mulai.mutate()}>Pulihkan sekarang</Button></>}>
      <Alert jenis="danger" judul={`Seluruh data akan diganti dengan backup ${waktu(backup.dibuat_pada)}`}>
        <ul style={{ margin: "0.4rem 0 0 1.1rem" }}>
          <li>Semua perubahan <strong>sesudah</strong> backup itu hilang: data, bukti, akun, dan log audit.</li>
          <li>Sistem tidak dapat dipakai siapa pun selama pemulihan (beberapa menit); semua pengguna perlu masuk ulang.</li>
          <li>Sebelum menimpa, sistem membuat backup pengaman keadaan sekarang. Bila pemulihan gagal, keadaan semula dikembalikan otomatis.</li>
          <li>Dekan diberi tahu bahwa pemulihan dilakukan.</li>
        </ul>
      </Alert>
      <div className="stack" style={{ marginTop: "1rem" }}>
        <Field label="Alasan pemulihan" wajib bantuan="Dicatat di audit. Mis. “Data prodi KIMIA terhapus tidak sengaja”.">
          <textarea rows={2} value={alasan} onChange={(e) => setAlasan(e.target.value)} />
        </Field>
        <Field label="Ketik PULIHKAN untuk mengonfirmasi" wajib>
          <input value={frasa} onChange={(e) => setFrasa(e.target.value)} autoComplete="off" spellCheck={false} />
        </Field>
        {mulai.error && <ErrorBox error={mulai.error} />}
      </div>
    </Modal>
  );
}
