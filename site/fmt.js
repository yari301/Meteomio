/* Formattazione: orari sempre in Europe/Rome, numeri con trattino quando il dato manca. */
const Fmt = (() => {
  const TZ = 'Europe/Rome';
  let dtf;
  try {
    dtf = new Intl.DateTimeFormat('it-IT', {
      timeZone: TZ, weekday: 'short', day: '2-digit', month: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23', year: 'numeric',
    });
  } catch (e) { dtf = null; }

  function parts(ts) {
    const o = {};
    if (dtf) {
      for (const x of dtf.formatToParts(new Date(ts * 1000))) o[x.type] = x.value;
    } else {
      const d = new Date(ts * 1000);
      o.hour = String(d.getHours()).padStart(2, '0'); o.minute = String(d.getMinutes()).padStart(2, '0');
      o.day = String(d.getDate()).padStart(2, '0'); o.month = String(d.getMonth() + 1).padStart(2, '0');
      o.year = String(d.getFullYear()); o.weekday = ['dom', 'lun', 'mar', 'mer', 'gio', 'ven', 'sab'][d.getDay()];
    }
    if (o.hour === '24') o.hour = '00';
    return o;
  }
  const hm = ts => { const p = parts(ts); return p.hour + ':' + p.minute; };
  const hour = ts => parseInt(parts(ts).hour, 10);
  const wd = ts => (parts(ts).weekday || '').replace('.', '').toLowerCase();
  const dm = ts => { const p = parts(ts); return p.day + '/' + p.month; };
  const dateKey = ts => { const p = parts(ts); return p.year + '-' + p.month + '-' + p.day; };
  const wdhm = ts => wd(ts) + ' ' + hm(ts);

  function dur(sec) {                      // durata leggibile: "12 min", "2 h 05", "3 g"
    sec = Math.max(0, Math.round(sec));
    const m = Math.round(sec / 60);
    if (m < 1) return 'meno di 1 min';
    if (m < 60) return m + ' min';
    const h = Math.floor(m / 60);
    if (h < 48) return h + ' h' + (m % 60 ? ' ' + String(m % 60).padStart(2, '0') + ' min' : '');
    return Math.floor(h / 24) + ' g';
  }
  const ago = (ts, now) => {
    const d = (now ?? Date.now() / 1000) - ts;
    return d < -90 ? 'nel futuro?' : dur(d) + ' fa';
  };
  const isNum = v => typeof v === 'number' && isFinite(v);
  function num(v, d = 0, unit = '') {
    if (!isNum(v)) return '—';
    let s = v.toFixed(d);
    if (/^-0(\.0+)?$/.test(s)) s = s.slice(1);          // niente "-0"
    return s + unit;
  }
  const isoTs = s => { const t = Date.parse(s); return isNaN(t) ? null : t / 1000; };
  const plur = (n, one, many) => n + ' ' + (n === 1 ? one : many);
  return { TZ, plur, parts, hm, hour, wd, dm, dateKey, wdhm, dur, ago, num, isNum, isoTs };
})();
