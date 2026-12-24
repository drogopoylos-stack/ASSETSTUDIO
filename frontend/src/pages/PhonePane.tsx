// Settings -> Phone: switch it on, make a code, scan it. The rules live in backend phone.py.
import { useEffect, useMemo, useState } from "react";
import { ExternalLink, Smartphone, Trash2 } from "lucide-react";
import qrcode from "qrcode-generator";
import { api, type PhoneStatus } from "../api/client";
import { Section, Spinner, cls } from "../components/ui";

function Qr({ text }: { text: string }) {
  const { path, size } = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    const n = q.getModuleCount();
    let d = "";
    for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) if (q.isDark(y, x)) d += `M${x + 4} ${y + 4}h1v1h-1z`;
    return { path: d, size: n + 8 };
  }, [text]);
  return (
    <svg viewBox={`0 0 ${size} ${size}`} className="w-44 h-44 rounded-xl shrink-0" role="img"
      aria-label="QR code for the phone" shapeRendering="crispEdges">
      <rect width={size} height={size} fill="#fff" /><path d={path} fill="#000" />
    </svg>
  );
}

const when = (t: number) => {
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 2 ? "now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};

/** The steps to an address outside the house. The Team page shows the same ones. */
export function AwaySetup({ st, busy, setAway }: {
  st: PhoneStatus; busy: boolean; setAway: (kind: "" | "cloudflare" | "tailscale", install?: boolean) => void;
}) {
  const away = st.away, brand = away.kind === "tailscale" ? "Tailscale" : "Cloudflare";
  return (
    <>
      {!away.kind && (
        <div className="grid gap-3 sm:grid-cols-2">
          {([["cloudflare", "Cloudflare", "The fastest. Sign in once with your own free Cloudflare account."],
             ["tailscale", "Tailscale", "Sign in once with your own free Tailscale account. A little slower."]] as const).map(([k, name, what]) => (
            <div key={k} className="rounded-xl border border-line p-3 flex flex-col gap-2">
              <div className="text-sm font-semibold">{name}</div>
              <p className="text-xs text-muted flex-1">{what}</p>
              <button className="btn self-start" disabled={busy} onClick={() => setAway(k)}>Use {name}</button>
            </div>
          ))}
        </div>
      )}
      {away.step === "install" && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span>{brand} is not on this PC.</span>
          <button className="btn btn-primary" disabled={busy} onClick={() => away.kind && setAway(away.kind, true)}>Install {brand}</button>
        </div>
      )}
      {(away.step === "signin" || away.step === "approve") && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <Spinner size={14} />
          <span>{away.step === "approve" ? "Allow Funnel once on the Tailscale page."
            : away.kind === "cloudflare" ? "Sign in on the Cloudflare page in your browser and select Allow."
            : "Sign in on the Tailscale page."}</span>
          {away.link && <a className="btn btn-primary" href={away.link} target="_blank" rel="noreferrer"><ExternalLink size={13} /> Open the page</a>}
        </div>
      )}
      {(away.step === "starting" || away.step === "installing") && (
        <div className="flex items-center gap-2 text-sm"><Spinner size={14} />{away.step === "installing" ? `Installing ${brand}…` : "Connecting… A new address needs up to five minutes the first time."}</div>
      )}
      {away.step === "ready" && <p className="text-sm">Ready with {brand}: <span className="font-mono select-all break-all">{away.url}</span></p>}
      {away.step === "error" && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-warn">{away.error}</span>
          <button className="btn" disabled={busy} onClick={() => away.kind && setAway(away.kind)}>Try again</button>
        </div>
      )}
    </>
  );
}

export default function PhonePane() {
  const [st, setSt] = useState<PhoneStatus | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState<{ text: string; until: number } | null>(null);
  const [ip, setIp] = useState("");
  const [now, setNow] = useState(Date.now());

  const run = async (job: () => Promise<void>) => {
    setBusy(true); setErr("");
    try { await job(); } catch (e) { setErr(String((e as Error)?.message || e)); }
    setBusy(false);
  };
  useEffect(() => {
    api.phoneStatus().then(setSt).catch(() => setErr("Restart the backend once to use this page."));
  }, []);

  // While a code is on screen: count down, and notice the phone that used it.
  useEffect(() => {
    if (!code) return;
    const t = window.setInterval(() => {
      setNow(Date.now());
      if (Date.now() > code.until) { setCode(null); return; }
      api.phoneStatus().then((s) => { setSt(s); if (!s.code_live) setCode(null); }).catch(() => {});
    }, 1500);
    return () => window.clearInterval(t);
  }, [code]);

  // The address outside the house is set up on somebody else's page: follow it until it settles.
  const away = st?.away;
  const moving = !!away && ["installing", "signin", "approve", "starting", "error"].includes(away.step);
  useEffect(() => {
    if (!moving) return;
    const t = window.setInterval(() => api.phoneStatus().then(setSt).catch(() => {}), 1500);
    return () => window.clearInterval(t);
  }, [moving]);

  const home = st?.addresses.find((a) => a.ip === ip) || st?.addresses[0];
  const url = away?.url || (away?.kind ? "" : home?.url) || "";
  const left = code ? Math.max(0, Math.round((code.until - now) / 1000)) : 0;
  const flip = () => run(async () => { setCode(null); setSt(await api.phoneSwitch(!st?.on)); });
  const make = () => run(async () => {
    const c = await api.phoneCode();
    setNow(Date.now());
    setCode({ text: c.code, until: Date.now() + c.seconds * 1000 });
  });

  const setAway = (kind: "" | "cloudflare" | "tailscale", install = false) =>
    run(async () => { setCode(null); setSt(await api.phoneAway(kind, install)); });

  return (
    <>
      <Section title="Phone access"
        desc="Read your chats, answer them and stop them from your phone. Your phone connects to this PC only."
        right={
          <button className={cls("btn", st?.on && "btn-primary")} disabled={!st || busy} aria-pressed={!!st?.on} onClick={flip}>
            {st?.on ? "On" : "Off"}
          </button>
        }>
        {err && <p className="text-xs text-warn mb-2">{err}</p>}
        {st?.on && st.error && <p className="text-xs text-warn mb-2">{st.error}</p>}
        {st?.on && !url && !away?.kind && <p className="text-xs text-warn mb-2">This PC has no home network connection.</p>}
        {st?.on && st.running && url && (
          <div className="space-y-3">
            {!away?.kind && home && st.addresses.length > 1 && (
              <div className="max-w-xs">
                <label className="label">Network your phone uses</label>
                <select className="input" value={home.ip} onChange={(e) => setIp(e.target.value)}>
                  {st.addresses.map((a) => (
                    <option key={a.ip} value={a.ip}>{a.ip} · {a.network}{a.away ? " (also away from home)" : ""}</option>
                  ))}
                </select>
              </div>
            )}
            {code ? (
              <div className="flex flex-wrap items-center gap-5">
                <Qr text={`${url}/#${code.text}`} />
                <div className="space-y-2 text-sm min-w-0">
                  <div className="font-mono text-3xl tracking-widest select-all">{code.text}</div>
                  <div className="text-xs text-muted">Works once. {Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")} left.</div>
                  <div>Scan the picture, or open <span className="font-mono select-all break-all">{url}</span> on the phone and type the code.</div>
                  <div className="text-xs text-muted">iPhone: add the page to the Home Screen first, then type the code there.</div>
                </div>
              </div>
            ) : (
              <button className="btn btn-primary" disabled={busy} onClick={make}>Make a code</button>
            )}
            <p className="text-xs text-muted">
              {away?.kind
                ? "Works on any network while this PC is on and awake. The address is always the same."
                : "Works only on the same Wi-Fi as this PC, without the microphone, and it is not encrypted. Set up the address below for everything."}
            </p>
          </div>
        )}
      </Section>

      {st?.on && st.running && away && (
        <Section title="Use it anywhere" desc="A fixed, encrypted address for your phone. It also switches the microphone on."
          right={away.kind ? <button className="btn" disabled={busy} onClick={() => setAway("")}>Switch off</button> : undefined}>
          <AwaySetup st={st} busy={busy} setAway={setAway} />
        </Section>
      )}

      {st?.on && st.running && (
        <Section title="Keep the PC awake" desc="A sleeping PC does not answer the phone. The screen can still go dark.">
          <select className="input max-w-xs" aria-label="Keep the PC awake" value={st.awake} disabled={busy}
            onChange={(e) => { const mode = e.target.value as PhoneStatus["awake"]; void run(async () => setSt(await api.phoneAwake(mode))); }}>
            <option value="work">While an agent works</option>
            <option value="always">Always, while phone access is on</option>
            <option value="off">Never</option>
          </select>
        </Section>
      )}

      {!!st?.devices.length && (
        <Section title="Connected phones" desc="A removed phone needs a new code.">
          <div className="divide-y divide-line">
            {st.devices.map((d) => (
              <div key={d.id} className="flex items-center gap-3 py-2 text-sm">
                <Smartphone size={15} className="text-muted shrink-0" />
                <div className="flex-1 min-w-0">
                  <div className="truncate">{d.name}</div>
                  <div className="text-xs text-muted">Last used {when(d.seen)} · {d.ip}{d.notify ? " · notifications on" : ""}</div>
                </div>
                <button className="btn" disabled={busy} aria-label={`Remove ${d.name}`}
                  onClick={() => run(async () => setSt(await api.phoneForget(d.id)))}>
                  <Trash2 size={13} /> Remove
                </button>
              </div>
            ))}
          </div>
        </Section>
      )}
    </>
  );
}
