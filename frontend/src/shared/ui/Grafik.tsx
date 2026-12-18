import { useMemo, type ReactNode } from "react";
import { angka, rupiah } from "../lib/format";
import { Card } from "./Display";

/** Grafik SVG ringan (tanpa pustaka): batang, batang bertumpuk, garis, dan donat. Warna mengikuti token tema (--c1…--c6). */
export interface SeriGrafik {
  nama: string;
  nilai: (number | null)[];
}
export interface DataGrafik {
  id: string;
  judul: string;
  jenis: "donat" | "batang" | "batang_tumpuk" | "garis";
  satuan: string | null;
  kategori: string[];
  seri: SeriGrafik[];
  catatan?: string | null;
}

const WARNA = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)"];
const warna = (i: number) => WARNA[i % WARNA.length];
const KOMPAK = new Intl.NumberFormat("id-ID", { notation: "compact", maximumFractionDigits: 1 });

/** Angka pendek untuk sumbu dan label ("1,3 M", "50 jt"). */
export function ringkasAngka(v: number, satuan?: string | null): string {
  if (satuan === "Rp") return `Rp ${KOMPAK.format(v)}`;
  if (Math.abs(v) >= 10000) return KOMPAK.format(v);
  return angka(v, 2);
}

/** Angka lengkap untuk keterangan (tooltip dan tabel akses). */
export function lengkapAngka(v: number | null, satuan?: string | null): string {
  if (v === null || v === undefined) return "—";
  if (satuan === "Rp") return rupiah(v);
  if (satuan === "%") return `${angka(v, 1)}%`;
  return `${angka(v, 2)}${satuan ? ` ${satuan}` : ""}`;
}

/** Skala sumbu Y. `bulat`: semua nilai bilangan bulat (cacah), jadi garis bantu tidak boleh pecahan (mis. 0,5 kegiatan). */
function sumbu(maks: number, bulat = false, n = 4): { atas: number; langkah: number } {
  if (!(maks > 0)) return { atas: bulat ? 1 : 1, langkah: bulat ? 1 : 0.25 };
  const kasar = maks / n;
  const pangkat = 10 ** Math.floor(Math.log10(kasar));
  const f = kasar / pangkat;
  let langkah = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * pangkat;
  if (bulat) langkah = Math.max(1, Math.round(langkah));
  return { atas: Math.ceil(maks / langkah - 1e-9) * langkah, langkah };
}

const semuaBulat = (g: DataGrafik) => g.seri.every((s) => s.nilai.every((v) => v === null || v === undefined || Number.isInteger(v)));

/** Membagi label kategori menjadi paling banyak dua baris; sisanya dipotong dengan "…". */
function bungkus(teks: string, maks: number): string[] {
  if (teks.length <= maks) return [teks];
  const kata = teks.split(" ");
  const baris: string[] = [""];
  for (const k of kata) {
    const akhir = baris[baris.length - 1];
    if (!akhir) baris[baris.length - 1] = k;
    else if ((akhir + " " + k).length <= maks) baris[baris.length - 1] = `${akhir} ${k}`;
    else baris.push(k);
  }
  const dua = baris.slice(0, 2).map((b) => (b.length > maks ? `${b.slice(0, Math.max(1, maks - 1))}…` : b));
  if (baris.length > 2) dua[1] = `${dua[1].replace(/…$/, "").slice(0, Math.max(1, maks - 1))}…`;
  return dua;
}

const W = 560;
const H = 250;

function KerangkaXY({ g, maks, kiri, dalam }: { g: DataGrafik; maks: number; kiri: number; dalam: (p: { x0: number; lebarGrup: number; y: (v: number) => number; dasar: number }) => ReactNode }) {
  const atas = 12;
  const bawah = 46;
  const kanan = 12;
  const { atas: puncak, langkah } = sumbu(maks, semuaBulat(g));
  const tinggi = H - atas - bawah;
  const lebar = W - kiri - kanan;
  const lebarGrup = lebar / Math.max(1, g.kategori.length);
  const y = (v: number) => atas + tinggi - (v / puncak) * tinggi;
  const garis: number[] = [];
  for (let v = 0; v <= puncak + 1e-9; v += langkah) garis.push(Math.round(v * 1e6) / 1e6);
  const maksHuruf = Math.max(4, Math.floor(lebarGrup / 6.2));
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="grafik__svg" role="img" aria-label={`${g.judul}. Rincian ada pada tabel di bawah.`}>
      {garis.map((v) => (
        <g key={v}>
          <line x1={kiri} x2={W - kanan} y1={y(v)} y2={y(v)} className="grafik__grid" />
          <text x={kiri - 8} y={y(v) + 4} textAnchor="end" className="grafik__sumbu">{ringkasAngka(v, g.satuan)}</text>
        </g>
      ))}
      {dalam({ x0: kiri, lebarGrup, y, dasar: y(0) })}
      {g.kategori.map((k, i) => {
        const baris = bungkus(k, maksHuruf);
        return (
          <text key={`${k}-${i}`} x={kiri + (i + 0.5) * lebarGrup} y={H - bawah + 16} textAnchor="middle" className="grafik__sumbu">
            <title>{k}</title>
            {baris.map((b, j) => <tspan key={j} x={kiri + (i + 0.5) * lebarGrup} dy={j === 0 ? 0 : 13}>{b}</tspan>)}
          </text>
        );
      })}
    </svg>
  );
}

function Batang({ g, tumpuk }: { g: DataGrafik; tumpuk: boolean }) {
  const nilai = (s: SeriGrafik, i: number) => s.nilai[i] ?? 0;
  const maks = useMemo(() => {
    if (tumpuk) return Math.max(0, ...g.kategori.map((_, i) => g.seri.reduce((a, s) => a + nilai(s, i), 0)));
    return Math.max(0, ...g.seri.flatMap((s) => s.nilai.map((v) => v ?? 0)));
  }, [g, tumpuk]);
  const kiri = Math.max(44, 9 * ringkasAngka(sumbu(maks, semuaBulat(g)).atas, g.satuan).length + 6);
  return (
    <KerangkaXY
      g={g}
      maks={maks}
      kiri={kiri}
      dalam={({ x0, lebarGrup, y, dasar }) =>
        g.kategori.map((k, i) => {
          const pusat = x0 + (i + 0.5) * lebarGrup;
          if (tumpuk) {
            const lebar = Math.min(lebarGrup * 0.6, 56);
            let kumulatif = 0;
            return (
              <g key={`${k}-${i}`}>
                {g.seri.map((s, j) => {
                  const v = nilai(s, i);
                  if (!v) return null;
                  const atas = y(kumulatif + v);
                  const bawah = y(kumulatif);
                  kumulatif += v;
                  return (
                    <rect key={s.nama} x={pusat - lebar / 2} y={atas} width={lebar} height={Math.max(0, bawah - atas)} fill={warna(j)} className="grafik__bar">
                      <title>{`${k} · ${s.nama}: ${lengkapAngka(v, g.satuan)}`}</title>
                    </rect>
                  );
                })}
              </g>
            );
          }
          const n = g.seri.length;
          const lebar = Math.min((lebarGrup * 0.72) / n, 44);
          const awal = pusat - (lebar * n) / 2;
          return (
            <g key={`${k}-${i}`}>
              {g.seri.map((s, j) => {
                const v = nilai(s, i);
                const atas = y(v);
                return (
                  <g key={s.nama}>
                    <rect x={awal + j * lebar} y={atas} width={Math.max(2, lebar - 2)} height={Math.max(0, dasar - atas)} rx={3} fill={warna(j)} className="grafik__bar">
                      <title>{`${k}${n > 1 ? ` · ${s.nama}` : ""}: ${lengkapAngka(v, g.satuan)}`}</title>
                    </rect>
                    {n === 1 && g.kategori.length <= 14 && v > 0 && (
                      <text x={awal + j * lebar + (lebar - 2) / 2} y={atas - 5} textAnchor="middle" className="grafik__nilai">{ringkasAngka(v, g.satuan)}</text>
                    )}
                  </g>
                );
              })}
            </g>
          );
        })
      }
    />
  );
}

function Garis({ g }: { g: DataGrafik }) {
  const maks = Math.max(0, ...g.seri.flatMap((s) => s.nilai.map((v) => v ?? 0)));
  const kiri = Math.max(44, 9 * ringkasAngka(sumbu(maks, semuaBulat(g)).atas, g.satuan).length + 6);
  return (
    <KerangkaXY
      g={g}
      maks={maks}
      kiri={kiri}
      dalam={({ x0, lebarGrup, y }) =>
        g.seri.map((s, j) => {
          const titik = s.nilai.map((v, i) => (v === null || v === undefined ? null : { x: x0 + (i + 0.5) * lebarGrup, y: y(v), v, k: g.kategori[i] }));
          // putus di nilai kosong: satu polyline per rentang yang bersambung
          const ruas: { x: number; y: number }[][] = [];
          titik.forEach((t) => {
            if (!t) return void ruas.push([]);
            if (!ruas.length) ruas.push([]);
            ruas[ruas.length - 1].push(t);
          });
          return (
            <g key={s.nama}>
              {ruas.filter((r) => r.length > 1).map((r, i) => <polyline key={i} points={r.map((p) => `${p.x},${p.y}`).join(" ")} fill="none" stroke={warna(j)} strokeWidth={2.4} strokeLinejoin="round" strokeLinecap="round" />)}
              {titik.map((t, i) => t && (
                <circle key={i} cx={t.x} cy={t.y} r={4} fill="var(--bg-raised)" stroke={warna(j)} strokeWidth={2.4} className="grafik__titik">
                  <title>{`${t.k} · ${s.nama}: ${lengkapAngka(t.v, g.satuan)}`}</title>
                </circle>
              ))}
            </g>
          );
        })
      }
    />
  );
}

function Donat({ g }: { g: DataGrafik }) {
  const nilai = g.kategori.map((_, i) => g.seri[0]?.nilai[i] ?? 0);
  const total = nilai.reduce((a, b) => a + b, 0);
  const totalTeks = ringkasAngka(total, g.satuan);
  const R = 62;
  const keliling = 2 * Math.PI * R;
  let akumulasi = 0;
  return (
    <div className="grafik__donat">
      <svg viewBox="0 0 200 200" className="grafik__svg grafik__svg--donat" role="img" aria-label={`${g.judul}. Rincian ada pada tabel di bawah.`}>
        <circle cx={100} cy={100} r={R} fill="none" stroke="var(--wash-4)" strokeWidth={26} />
        {nilai.map((v, i) => {
          if (!v) return null;
          const panjang = (v / total) * keliling;
          const geser = akumulasi;
          akumulasi += panjang;
          return (
            <circle key={g.kategori[i]} cx={100} cy={100} r={R} fill="none" stroke={warna(i)} strokeWidth={26} strokeDasharray={`${Math.max(0, panjang - (nilai.filter(Boolean).length > 1 ? 1.5 : 0))} ${keliling}`} strokeDashoffset={-geser} transform="rotate(-90 100 100)" className="grafik__bar">
              <title>{`${g.kategori[i]}: ${lengkapAngka(v, g.satuan)} (${angka((v / total) * 100, 1)}%)`}</title>
            </circle>
          );
        })}
        <text x={100} y={98} textAnchor="middle" className="grafik__total" style={{ fontSize: totalTeks.length >= 8 ? 14 : totalTeks.length >= 6 ? 17 : 22 }}>{totalTeks}</text>
        <text x={100} y={116} textAnchor="middle" className="grafik__sumbu">{g.satuan === "Rp" ? "total" : g.satuan ?? "total"}</text>
      </svg>
      <ul className="grafik__legenda grafik__legenda--donat">
        {g.kategori.map((k, i) => (
          <li key={`${k}-${i}`}>
            <span className="grafik__kotak" style={{ background: warna(i) }} />
            <span className="grafik__nama">{k}</span>
            <span className="grafik__angka">{lengkapAngka(nilai[i], g.satuan)}<em>{total ? ` · ${angka((nilai[i] / total) * 100, 0)}%` : ""}</em></span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function adaData(g: DataGrafik): boolean {
  return g.kategori.length > 0 && g.seri.some((s) => s.nilai.some((v) => v !== null && v !== undefined && v !== 0));
}

/** Satu grafik dalam kartu, lengkap dengan legenda dan tabel angka untuk pembaca layar. */
export function KartuGrafik({ g }: { g: DataGrafik }) {
  const ada = adaData(g);
  return (
    <Card judul={g.judul} sub={g.catatan ?? undefined} className="grafik">
      {!ada ? (
        <div className="grafik__kosong">Belum ada data untuk ditampilkan.</div>
      ) : (
        <>
          {g.jenis === "donat" ? <Donat g={g} /> : g.jenis === "garis" ? <Garis g={g} /> : <Batang g={g} tumpuk={g.jenis === "batang_tumpuk"} />}
          {g.jenis !== "donat" && g.seri.length > 1 && (
            <ul className="grafik__legenda">
              {g.seri.map((s, i) => <li key={s.nama}><span className="grafik__kotak" style={{ background: warna(i) }} />{s.nama}</li>)}
            </ul>
          )}
          <table className="sr-only">
            <caption>{g.judul}</caption>
            <thead><tr><th>Kategori</th>{g.seri.map((s) => <th key={s.nama}>{s.nama}</th>)}</tr></thead>
            <tbody>{g.kategori.map((k, i) => <tr key={`${k}-${i}`}><th>{k}</th>{g.seri.map((s) => <td key={s.nama}>{lengkapAngka(s.nilai[i] ?? null, g.satuan)}</td>)}</tr>)}</tbody>
          </table>
        </>
      )}
    </Card>
  );
}

export interface DataKartuAngka {
  label: string;
  nilai: number | string;
  satuan?: string | null;
  keterangan?: string | null;
}

/** Angka ringkas di atas grafik (mis. "Dosen aktif 24"). */
export function KartuAngka({ k }: { k: DataKartuAngka }) {
  const teks = typeof k.nilai === "number" ? ringkasAngka(k.nilai, k.satuan) : k.nilai;
  const satuan = k.satuan && k.satuan !== "Rp" && typeof k.nilai === "number" ? k.satuan : "";
  return (
    <div className="kartu-angka" title={typeof k.nilai === "number" ? lengkapAngka(k.nilai, k.satuan) : undefined}>
      <div className="kartu-angka__nilai">{teks}{satuan && <small>{satuan === "%" ? "%" : ` ${satuan}`}</small>}</div>
      <div className="kartu-angka__label">{k.label}</div>
      {k.keterangan && <div className="kartu-angka__ket">{k.keterangan}</div>}
    </div>
  );
}
