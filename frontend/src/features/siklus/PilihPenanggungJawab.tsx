import type { Rec } from "@/shared/api/types";
import { useApi } from "@/shared/lib/hooks";

/** Pilihan penanggung jawab menurut wewenang pemakai (daftar dari server: Dekan → dirinya/Kaprodi/Staf Fakultas/Staf Prodi;
 *  Kaprodi → dirinya/Staf Prodi prodinya). Pemeriksaan di server memakai daftar yang sama. */
export function PilihPenanggungJawab({ siklusId, pengelola, nilai, onUbah }: { siklusId: string; pengelola: string; nilai: string; onUbah: (v: string) => void }) {
  const q = useApi<Rec[]>(`/siklus/${siklusId}/calon-penanggung-jawab`, { pengelola });
  const ada = q.data?.some((g) => g.pengguna.some((u: Rec) => u.id === nilai));
  return (
    <select value={nilai} onChange={(e) => onUbah(e.target.value)} aria-label="Penanggung jawab">
      <option value="">— Belum ditugaskan —</option>
      {nilai && q.data && !ada && <option value={nilai}>(penanggung jawab saat ini)</option>}
      {q.data?.map((g) => (
        <optgroup key={g.peran} label={g.label}>
          {g.pengguna.map((u: Rec) => <option key={u.id} value={u.id}>{g.peran === "dekan" ? `${u.nama} (saya)` : u.nama}</option>)}
        </optgroup>
      ))}
    </select>
  );
}
