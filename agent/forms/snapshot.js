() => {
  const lab = (e) => {
    const al = e.getAttribute('aria-label'); if (al) return al;
    if (e.id) { const l = document.querySelector(`label[for="${CSS.escape(e.id)}"]`); if (l && l.innerText.trim()) return l.innerText; }
    const cl = e.closest('label'); if (cl && cl.innerText.trim()) return cl.innerText;
    let n = e.closest('div,fieldset');
    for (let i = 0; i < 3 && n; i++) { const lb = n.querySelector('label,legend,.text,[class*=application-label]'); if (lb && lb.innerText.trim()) return lb.innerText; n = n.parentElement; }
    return e.placeholder || e.name || '';
  };
  const norm = (t) => (t || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  // A file input's own label often just says "Attach"; then the nearest section naming the document counts.
  const doc = /\br[eé]sum[eé]|\bcv\b|curriculum vitae|\bcover\b/i;
  const fileLab = (e) => {
    const own = norm(lab(e));
    if (own && (doc.test(own) || !/^(attach|upload|choose|browse|select|drop|drag|add|file)\b/i.test(own))) return own;
    const named = `${e.id} ${e.name}`.replace(/[_-]+/g, ' ');   // Greenhouse: id="cover_letter", labelled only "Attach"
    if (doc.test(named)) return norm(named);
    let n = e.closest('div,section,fieldset');
    for (let i = 0; i < 4 && n; i++) { const t = (n.innerText || '').slice(0, 120); if (doc.test(t)) return norm(t); n = n.parentElement; }
    return 'resume';
  };
  const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  const req = (e, L) => e.required || e.getAttribute('aria-required') === 'true' || /[*✱]/.test(L);
  window.__aa = window.__aa || 0;
  const out = [], radios = {};
  for (const e of document.querySelectorAll('input, textarea, select')) {
    const tag = e.tagName.toLowerCase(), typ = (e.type || 'text').toLowerCase();
    if (['hidden', 'submit', 'button', 'search'].includes(typ)) continue;
    if (typ !== 'file' && !vis(e)) continue;
    if (typ === 'text' && tag === 'input' && e.getAttribute('aria-hidden') === 'true') continue;  // e.g. react-select's validation shadow input
    let L = norm(lab(e));
    if (typ === 'file') {
      const F = fileLab(e);
      e.dataset.aa = ++window.__aa;
      out.push({ aa: window.__aa, kind: 'file', label: F, required: /resume|résumé|\bcv\b/i.test(F.slice(0, 40)) ? !/optional/i.test(F) : req(e, F), name: e.name || '', id: e.id || '', options: [] });
      continue;
    }
    if (typ === 'radio') {
      e.dataset.aa = ++window.__aa;
      (radios[e.name] = radios[e.name] || { kind: 'radio-group', label: '', required: false, name: e.name, id: '', options: [], aa: window.__aa })
        .options.push([L, window.__aa]);
      const fs = e.closest('fieldset'); const gl = fs && fs.querySelector('legend');
      radios[e.name].label = radios[e.name].label || norm(gl ? gl.innerText : '');
      radios[e.name].required = radios[e.name].required || req(e, L);
      continue;
    }
    e.dataset.aa = ++window.__aa;
    const f = { aa: window.__aa, kind: tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea'
      : ({ checkbox: 'checkbox', email: 'email', tel: 'tel' }[typ] || 'text'),
      label: L, required: req(e, L), name: e.name || '', id: e.id || '', options: [] };
    if (tag === 'select') f.options = [...e.options].map(o => [o.text.trim(), o.value])
      .filter(([t]) => t && !/^(--|select|please)/i.test(t));
    out.push(f);
  }
  return out.concat(Object.values(radios));
}
